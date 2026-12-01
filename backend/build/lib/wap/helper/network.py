"""Container-local bridges `br-<uplink>` that connect SSIDs to wired uplinks.

hostapd adds each BSS interface to its bridge itself (`bridge=` option). This module creates
the bridges, adds the uplink as a port and, if the uplink carries IP addresses (management
connection), moves addresses and routes to the bridge, and back again when the bridge is
no longer needed (risk R4 in docs/architecture.md).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from wap.core.render import RenderError, bridge_name
from wap.core.validate import ifname_problem

from .parsers import Address, Link, Route, parse_ip_addr, parse_ip_routes
from .tools import CommandError, Runner

log = logging.getLogger("wap.helper.network")

WIFI_IFNAME_RE = re.compile(r"^wap\d+(_\d+)?$")
UPLINK_KINDS = {"", "veth", "vlan", "dummy"}
KEEP_ROUTE_PROTOCOLS = {"boot", "static", "dhcp", ""}


def is_uplink_candidate(link: Link, wireless: set[str]) -> bool:
    return (
        link.link_type == "ether"
        and link.kind in UPLINK_KINDS
        and link.name not in wireless
        and not link.name.startswith("br-")
        and not WIFI_IFNAME_RE.match(link.name)
        and ifname_problem(link.name) is None
    )


def movable(addresses: Iterable[Address]) -> list[Address]:
    """Addresses that must follow the uplink onto the bridge (link-local ones are re-created)."""
    return [a for a in addresses if a.scope == "global" and a.family in ("inet", "inet6")]


class Net:
    def __init__(self, runner: Runner) -> None:
        self.runner = runner

    # ------------------------------------------------------------------ queries

    def links(self) -> list[Link]:
        return parse_ip_addr(self.runner.run("ip", ["-j", "-d", "addr", "show"]).stdout)

    def routes(self, dev: str) -> list[tuple[str, Route]]:
        out = []
        for family in ("-4", "-6"):
            res = self.runner.run("ip", ["-j", family, "route", "show", "dev", dev], check=False)
            if res.returncode == 0:
                out += [(family, r) for r in parse_ip_routes(res.stdout)]
        return out

    def default_dev(self) -> str | None:
        res = self.runner.run("ip", ["-j", "-4", "route", "show", "default"], check=False)
        routes = parse_ip_routes(res.stdout) if res.returncode == 0 else []
        return next((r.dev for r in routes if r.dev), None)

    # ------------------------------------------------------------------ changes

    def sync(self, needed: set[str], uplinks: set[str]) -> None:
        """Ensure a bridge exists for each uplink in `needed`; remove bridges of other uplinks."""
        links = {link.name: link for link in self.links()}
        for uplink in sorted(uplinks):
            try:
                br = bridge_name(uplink)
            except RenderError:
                continue
            if uplink in needed:
                link = links.get(uplink)
                if link is None:
                    raise CommandError(["ip"], 1, f"uplink {uplink} not found")
                if br not in links or link.master != br:
                    self.ensure_bridge(link, links.get(br))
            elif br in links:
                self.release_bridge(links.get(uplink), links[br])

    def ensure_bridge(self, uplink: Link, bridge: Link | None) -> None:
        br = bridge_name(uplink.name)
        ip = self._ip
        if bridge is None:
            log.info("creating bridge %s for %s", br, uplink.name)
            ip("link", "add", "name", br, "type", "bridge")
            if uplink.mac:
                # Same MAC as the uplink: keeps DHCP reservations and the Proxmox MAC filter working.
                ip("link", "set", "dev", br, "address", uplink.mac)
        ip("link", "set", "dev", br, "up")
        if uplink.master == br:
            return
        addresses = movable(uplink.addresses)
        routes = self._custom_routes(uplink.name) if addresses else []
        for a in addresses:
            ip("addr", "del", a.cidr, "dev", uplink.name)
        try:
            ip("link", "set", "dev", uplink.name, "master", br)
            ip("link", "set", "dev", uplink.name, "up")
        except CommandError:
            for a in addresses:  # undo: the uplink keeps its addresses
                self._ip_quiet("addr", "add", a.cidr, "dev", uplink.name)
            self._restore_routes(routes, uplink.name)
            raise
        for a in addresses:
            ip("addr", "add", a.cidr, "dev", br)
        self._restore_routes(routes, br)
        if addresses:
            log.info("moved %d address(es) from %s to %s", len(addresses), uplink.name, br)

    def release_bridge(self, uplink: Link | None, bridge: Link) -> None:
        log.info("removing bridge %s", bridge.name)
        addresses = movable(bridge.addresses)
        routes = self._custom_routes(bridge.name) if addresses else []
        if uplink is not None and uplink.master == bridge.name:
            self._ip("link", "set", "dev", uplink.name, "nomaster")
        self._ip("link", "del", "dev", bridge.name)
        if uplink is not None:
            for a in addresses:
                self._ip("addr", "add", a.cidr, "dev", uplink.name)
            self._ip("link", "set", "dev", uplink.name, "up")
            self._restore_routes(routes, uplink.name)

    # ------------------------------------------------------------------ helpers

    def _custom_routes(self, dev: str) -> list[tuple[str, Route]]:
        return [
            (family, r)
            for family, r in self.routes(dev)
            if r.protocol in KEEP_ROUTE_PROTOCOLS and not r.dst.startswith(("fe80", "ff00", "multicast"))
        ]

    def _restore_routes(self, routes: list[tuple[str, Route]], dev: str) -> None:
        for family, r in routes:
            args = [family, "route", "replace", r.dst]
            if r.gateway:
                args += ["via", r.gateway]
            args += ["dev", dev]
            if r.metric is not None:
                args += ["metric", str(r.metric)]
            if r.protocol in ("boot", "static", "dhcp"):
                args += ["proto", r.protocol]
            self._ip_quiet(*args)

    def _ip(self, *args: str) -> None:
        self.runner.run("ip", list(args))

    def _ip_quiet(self, *args: str) -> None:
        try:
            self.runner.run("ip", list(args))
        except CommandError as exc:
            log.warning("%s", exc)
