"""The helper's operations: hardware detection, apply/rollback, runtime status.

`HelperCore` implements the same operations as the `WifiBackend` interface; the socket server
(`wap.helper.server`) exposes exactly these, and `wap.backends.linux.LinuxBackend` calls them.
All system access goes through injectable objects (runner, launcher, control client, sysfs),
so the logic is unit-tested with fakes on any OS and integration-tested with mac80211_hwsim.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from wap.core.models import (
    BssRuntime,
    DesiredRadio,
    DesiredState,
    InterfaceInfo,
    Neighbor,
    RadioCapabilities,
    RadioRuntime,
    Regulatory,
    ServiceStatus,
    Station,
    SystemInfo,
    UplinkInfo,
)
from wap.core.render import RenderError, bridge_name, render_radio
from wap.core.validate import ifname_problem, validate_state
from wap.core.wire import WireError, decode, encode

from . import hostapd
from .hostapd import CtrlError, Launcher, StartError, Supervisor
from .network import Net, is_uplink_candidate
from .parsers import (
    PhyInfo,
    WirelessInterface,
    hostapd_version,
    parse_ip_neigh,
    parse_iw_dev,
    parse_iw_list,
    parse_iw_reg,
    parse_iw_reg_self_managed,
    phy_capabilities,
    survey_has_channel_time,
)
from .tools import CommandError, Runner

log = logging.getLogger("wap.helper")

PHY_RE = re.compile(r"^phy\d+$")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
READY_TIMEOUT = 30.0
ACS_READY_TIMEOUT = 90.0
CAPS_TTL = 3.0
REG_SET_WAIT = 2.0  # until `iw reg set` takes effect
SCAN_ATTEMPTS = 3
SCAN_TIMEOUT = 30.0
SCAN_REG_WAIT = 3.0  # until the firmware's domain shows up after a scan
COUNTRY_FAILURE_MARKERS = ("Failed to set country code", "Could not set country")
REGULATORY_NOTE = (
    "The regulatory domain is a setting of the Proxmox host (e.g. 'iw reg set DE' or the cfg80211 "
    "module option ieee80211_regdom=DE). Only in a privileged container the helper can set it itself."
)
FIRMWARE_NOTE = (
    "The firmware of this WiFi card determines the country by scanning for other networks. It cannot be set."
)


# Further BSS interfaces created by hostapd ("wap0_1"); never the card's own interface.
BSS_IFNAME_RE = re.compile(r"^wap\d+_\d+$")


class HelperError(Exception):
    """An operation failed; `code` is part of the wire protocol."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------------------- sysfs


class SysFS:
    """Read-only access to the few kernel files the helper needs."""

    def __init__(self, root: Path = Path("/")) -> None:
        self.root = Path(root)

    def _read(self, *parts: str) -> str:
        try:
            return self.root.joinpath(*parts).read_text(errors="replace").strip()
        except OSError:
            return ""

    def phy_mac(self, phy: str) -> str:
        return self._read("sys/class/ieee80211", phy, "macaddress").lower()

    def phy_driver(self, phy: str) -> str:
        try:
            return os.path.basename(
                os.path.realpath(self.root / "sys/class/ieee80211" / phy / "device" / "driver")
            )
        except OSError:
            return ""

    def phy_uevent(self, phy: str) -> dict[str, str]:
        text = self._read("sys/class/ieee80211", phy, "device", "uevent")
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def os_name(self) -> str:
        for line in self._read("etc/os-release").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
        return platform.system()

    def uptime(self) -> int:
        text = self._read("proc/uptime")
        try:
            return int(float(text.split()[0]))
        except (IndexError, ValueError):
            return 0


def model_name(driver: str, uevent: dict[str, str]) -> str:
    if driver == "mac80211_hwsim":
        return "mac80211_hwsim (simulated radio)"
    name = driver or "unknown driver"
    pci = uevent.get("PCI_ID", "")
    product = uevent.get("PRODUCT", "")
    if pci:
        return f"{name} (PCI {pci.lower()})"
    if product.count("/") >= 1:
        vid, pid = product.split("/")[:2]
        try:
            return f"{name} (USB {int(vid, 16):04x}:{int(pid, 16):04x})"
        except ValueError:
            pass
    return name


# --------------------------------------------------------------------------- plans


@dataclass(frozen=True)
class _Plan:
    radio: DesiredRadio
    cap: RadioCapabilities
    country: str | None
    conf: str
    key: str


@dataclass
class _Phy:
    info: PhyInfo
    cap: RadioCapabilities


@dataclass(frozen=True)
class _Domain:
    """Regulatory domain that applies to one phy."""

    global_country: str
    country: str
    self_managed: bool  # enforced by the card's firmware; `iw reg set` has no effect on it

    @property
    def determined(self) -> bool:
        return re.fullmatch("[A-Z]{2}", self.country) is not None  # not "00" (world)


def _relaxed(cap: RadioCapabilities) -> RadioCapabilities:
    """Capabilities without channel restrictions, for validation before the domain is known."""
    bands = tuple(
        replace(
            b,
            channels=tuple(replace(c, disabled=False, no_ir=c.radar, max_power_dbm=99) for c in b.channels),
        )
        for b in cap.bands
    )
    return replace(cap, bands=bands, tx_power_max_dbm=99)


class HelperCore:
    def __init__(
        self,
        runner: Runner,
        launcher: Launcher,
        ctrl: hostapd.Ctrl,
        run_dir: Path,
        sysfs: SysFS | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.runner = runner
        self.ctrl = ctrl
        self.run_dir = Path(run_dir)
        self.ctrl_dir = self.run_dir / "hostapd"
        self.conf_dir = self.run_dir / "conf"
        self.state_file = self.run_dir / "state.json"
        self.sysfs = sysfs or SysFS()
        self.clock = clock
        self.sleep = sleep
        self.sup = Supervisor(launcher, ctrl, clock, sleep)
        self.net = Net(runner)
        self._apply_lock = threading.Lock()
        self._lock = threading.RLock()
        self._current: DesiredState | None = None
        self._previous: DesiredState | None = None
        self._acs: dict[str, bool] = {}
        self._caps_cache: tuple[float, dict[str, _Phy]] | None = None
        self._hostapd_version: str | None = None
        self._notices: dict[str, str] = {}

    # ------------------------------------------------------------------ setup

    def prepare_dirs(self) -> None:
        for d, mode in ((self.run_dir, 0o755), (self.ctrl_dir, 0o750), (self.conf_dir, 0o700)):
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, mode)

    # ------------------------------------------------------------------ hardware detection

    def _phys(self, fresh: bool = False) -> dict[str, _Phy]:
        """radio id (permanent MAC) -> phy info + capabilities."""
        with self._lock:
            now = self.clock()
            if not fresh and self._caps_cache and now - self._caps_cache[0] < CAPS_TTL:
                return self._caps_cache[1]
            try:
                infos = parse_iw_list(self.runner.run("iw", ["list"]).stdout)
                devs = parse_iw_dev(self.runner.run("iw", ["dev"]).stdout)
            except CommandError as exc:
                # e.g. "nl80211 not found": no WiFi support in this kernel/container. Report no radios.
                log.warning("WiFi detection failed: %s", exc)
                infos, devs = [], []
            out: dict[str, _Phy] = {}
            for info in infos:
                if not PHY_RE.match(info.name):
                    continue
                mac = self.sysfs.phy_mac(info.name)
                if not MAC_RE.match(mac):
                    mac = next((d.addr for d in devs if d.phy_index == info.index and d.addr), "")
                if not MAC_RE.match(mac):
                    log.warning("ignoring %s: permanent MAC address unknown", info.name)
                    continue
                driver = self.sysfs.phy_driver(info.name)
                model = model_name(driver, self.sysfs.phy_uevent(info.name))
                acs = self._detect_acs(mac, info, devs)
                cap = phy_capabilities(info, mac, model, driver, acs)
                own = [
                    d.name
                    for d in devs
                    if d.phy_index == info.index
                    and not BSS_IFNAME_RE.match(d.name)
                    and ifname_problem(d.name) is None
                ]
                out[mac] = _Phy(info, replace(cap, ifname=own[0] if own else ""))
            self._caps_cache = (now, out)
            return out

    def _detect_acs(self, radio_id: str, info: PhyInfo, devs: list[WirelessInterface]) -> bool:
        if self._acs.get(radio_id):
            return True
        ifname = next(
            (d.name for d in devs if d.phy_index == info.index and ifname_problem(d.name) is None), None
        )
        if ifname is None:
            return False
        res = self.runner.run("iw", ["dev", ifname, "survey", "dump"], check=False)
        ok = res.returncode == 0 and survey_has_channel_time(res.stdout)
        self._acs[radio_id] = ok
        return ok

    def capabilities(self) -> list[RadioCapabilities]:
        return [p.cap for p in self._phys().values()]

    def uplinks(self) -> list[UplinkInfo]:
        links = self.net.links()
        wireless = self._wireless_names()
        by_name = {link.name: link for link in links}
        default_dev = self.net.default_dev()
        out = []
        for link in links:
            if not is_uplink_candidate(link, wireless):
                continue
            try:
                br = bridge_name(link.name)
            except RenderError:
                continue
            carrier = by_name.get(br) if link.master == br else None
            addrs = tuple(a.cidr for a in (carrier or link).addresses if a.scope == "global")
            mgmt = default_dev is not None and default_dev in (link.name, carrier.name if carrier else None)
            out.append(UplinkInfo(link.name, link.mac, link.up, addrs, mgmt))
        return out

    def _wireless_names(self) -> set[str]:
        res = self.runner.run("iw", ["dev"], check=False)
        return {d.name for d in parse_iw_dev(res.stdout)} if res.returncode == 0 else set()

    def regulatory(self) -> Regulatory:
        res = self.runner.run("iw", ["reg", "get"], check=False)
        firmware = parse_iw_reg_self_managed(res.stdout)
        indexes = [p.info.index for p in self._phys().values()]
        if len(indexes) == 1 and indexes[0] is not None and indexes[0] in firmware:
            country, dfs = firmware[indexes[0]]
            return Regulatory(country, dfs, "firmware", FIRMWARE_NOTE)
        country, dfs = parse_iw_reg(res.stdout)
        return Regulatory(country, dfs, "host", REGULATORY_NOTE)

    # ------------------------------------------------------------------ regulatory domain

    def _domain(self, info: PhyInfo) -> _Domain:
        res = self.runner.run("iw", ["reg", "get"], check=False)
        country, _ = parse_iw_reg(res.stdout)
        own = parse_iw_reg_self_managed(res.stdout).get(info.index) if info.index is not None else None
        return _Domain(country, own[0] if own else country, own is not None)

    def _await_domain(self, info: PhyInfo, done: Callable[[_Domain], bool], seconds: float) -> _Domain:
        deadline = self.clock() + seconds
        while True:
            domain = self._domain(info)
            if done(domain) or self.clock() >= deadline:
                return domain
            self.sleep(0.25)

    def _enter_ap_mode(self, ifname: str) -> None:
        """Switch to AP mode and set the interface up, before hostapd starts.

        The mode can only change while the interface is down, and going down makes some firmware (Intel)
        forget its regulatory domain. An interface that is already in AP mode is not taken down.
        """
        devs = parse_iw_dev(self.runner.run("iw", ["dev"]).stdout)
        dev = next((d for d in devs if d.name == ifname), None)
        if dev is None:
            raise StartError(f"interface {ifname} not found")
        if dev.type != "AP":
            self.runner.run("ip", ["link", "set", "dev", ifname, "down"])
            self.runner.run("iw", ["dev", ifname, "set", "type", "__ap"])
            self.runner.run("ip", ["link", "set", "dev", ifname, "up"])
        elif not any(link.name == ifname and link.up for link in self.net.links()):
            self.runner.run("ip", ["link", "set", "dev", ifname, "up"])

    def _prepare_radio(self, info: PhyInfo, ifname: str, country: str | None) -> str | None:
        """AP mode and a valid regulatory domain; returns the country code for hostapd's configuration.

        Firmware-managed domain: hostapd has to use the country the firmware reports, and the firmware may
        need a scan to find it. The interface must not go down after that.
        """
        self._enter_ap_mode(ifname)
        domain = self._domain(info)
        if country and domain.country != country and domain.global_country != country:
            res = self.runner.run("iw", ["reg", "set", country], check=False)
            if res.returncode == 0:
                domain = self._await_domain(info, lambda d: d.country == country, REG_SET_WAIT)
        if not domain.self_managed:
            return country  # e.g. unprivileged container: the domain of the host applies
        error = ""
        for _ in range(SCAN_ATTEMPTS):
            if domain.determined:
                break
            log.info("%s: the firmware has no regulatory domain yet, scanning", ifname)
            try:
                res = self.runner.run("iw", ["dev", ifname, "scan"], check=False, timeout=SCAN_TIMEOUT)
                error = f" (scan failed: {res.stderr.strip()[:200]})" if res.returncode != 0 else ""
            except CommandError as exc:  # timeout
                error = f" ({exc})"
            domain = self._await_domain(info, lambda d: d.determined, SCAN_REG_WAIT)
        with self._lock:
            self._caps_cache = None  # the domain changes which channels are allowed
        if not domain.determined:
            raise StartError(
                f"The WiFi card's firmware did not determine a regulatory domain after {SCAN_ATTEMPTS} scans"
                f"{error}. It needs to receive other WiFi networks that announce their country."
            )
        if country and domain.country != country:
            log.warning("%s: the firmware uses country %s, not %s", ifname, domain.country, country)
        return domain.country if country else None

    def _prepare_firmware_radios(self, desired: DesiredState, phys: dict[str, _Phy]) -> None:
        """Determine the domain of firmware-managed radios that are about to start."""
        pending = [
            (r, phys[r.radio_id])
            for r in desired.radios
            if r.enabled and r.networks and r.radio_id in phys and not self.sup.alive(r.radio_id)
        ]
        pending = [(r, p) for r, p in pending if p.cap.ap_supported and self._domain(p.info).self_managed]
        if not pending:
            return
        # Everything except channel permissions is checked before touching an interface.
        ids = {r.radio_id for r, _ in pending}
        self._validate(desired, [_relaxed(p.cap) if rid in ids else p.cap for rid, p in phys.items()])
        for radio, phy in pending:
            try:
                self._prepare_interfaces(phy.info, radio)
                self._prepare_radio(phy.info, radio.base, desired.country_code)
            except (CommandError, StartError) as exc:
                raise HelperError("apply_failed", f"{phy.cap.model}: {exc}") from exc

    def _prepare_idle_radios(self) -> None:
        """Start without a saved configuration: let firmware-managed cards find their domain, so that the
        reported capabilities are right."""
        with self._apply_lock:
            if self._current is not None:
                return
            for phy in self._phys(fresh=True).values():
                if not phy.cap.ap_supported or not self._domain(phy.info).self_managed:
                    continue
                try:
                    devs = parse_iw_dev(self.runner.run("iw", ["dev"]).stdout)
                    names = [d.name for d in devs if d.phy_index == phy.info.index]
                    if names and ifname_problem(names[0]) is None:
                        self._prepare_radio(phy.info, names[0], None)
                except (CommandError, StartError) as exc:
                    log.warning("%s: %s", phy.info.name, exc)

    def watchdog(self) -> None:
        """Restart crashed hostapd processes; skipped while an apply is running."""
        if not self._apply_lock.acquire(blocking=False):
            return
        try:
            self.sup.check(self._prepare_restart)
        finally:
            self._apply_lock.release()

    def _prepare_restart(self, inst: hostapd.Instance) -> None:
        phy = self._phys(fresh=True).get(inst.radio_id)
        if phy is not None and self._current is not None:
            self._prepare_radio(phy.info, inst.ifnames[0], self._current.country_code)

    # ------------------------------------------------------------------ apply / rollback

    def apply(self, desired: DesiredState) -> None:
        with self._apply_lock:
            try:
                desired = self._with_card_interfaces(desired, self._phys(fresh=True))
                self._prepare_firmware_radios(desired, self._phys(fresh=True))
                phys = self._phys(fresh=True)
                self._validate(desired, [p.cap for p in phys.values()])
            except HelperError:
                self._previous = self._current  # nothing applied: a rollback keeps the current state
                raise
            self._previous, self._current = self._current, desired
            self._converge(desired, phys)
            self._save_state(desired)

    def _validate(self, desired: DesiredState, caps: list[RadioCapabilities]) -> None:
        result = validate_state(desired, caps, self.uplinks())
        if not result.ok:
            raise HelperError("validation_failed", "; ".join(i.message for i in result.errors))

    def rollback(self) -> None:
        with self._apply_lock:
            phys = self._phys(fresh=True)
            target = self._with_card_interfaces(self._previous or DesiredState(radios=()), phys)
            self._current = target
            try:
                self._converge(target, phys)
            except HelperError as exc:
                raise HelperError("rollback_failed", exc.message) from exc
            self._save_state(target)

    def restore(self) -> None:
        """Re-apply the state saved by a previous helper process (e.g. after a helper restart)."""
        try:
            data = json.loads(self.state_file.read_text())
        except FileNotFoundError:
            self._prepare_idle_radios()
            return
        except (OSError, ValueError) as exc:
            log.error("cannot read %s: %s", self.state_file, exc)
            return
        try:
            self.apply(decode(DesiredState, data))
            log.info("restored the previously applied configuration")
        except (WireError, HelperError) as exc:
            log.error("restoring the previous configuration failed: %s", exc)

    def shutdown(self) -> None:
        self.sup.stop_all()

    def _save_state(self, state: DesiredState) -> None:
        # Contains passphrases, like the hostapd configs: root-only file on tmpfs (/run).
        tmp = self.state_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(encode(state), fh)
        os.replace(tmp, self.state_file)

    def _plan(self, radio: DesiredRadio, cap: RadioCapabilities, country: str | None) -> _Plan:
        conf = render_radio(radio, cap, country, str(self.ctrl_dir))
        key = hashlib.sha256(conf.encode()).hexdigest()
        return _Plan(radio, cap, country, conf, key)

    def _converge(self, state: DesiredState, phys: dict[str, _Phy]) -> None:
        plans: dict[str, _Plan] = {}
        for radio in state.radios:
            phy = phys.get(radio.radio_id)
            if radio.enabled and radio.networks and phy is not None and phy.cap.ap_supported:
                try:
                    plans[radio.radio_id] = self._plan(radio, phy.cap, state.country_code)
                except RenderError as exc:
                    raise HelperError("apply_failed", f"Invalid configuration: {exc}") from exc

        # 1. stop radios that are no longer wanted or whose configuration changed
        for radio_id in list(self.sup.instances):
            plan = plans.get(radio_id)
            if plan is None or not self._unchanged(plan):
                self.sup.stop(radio_id)
                self._notices.pop(radio_id, None)

        # 2. bridges
        needed = {n.uplink for p in plans.values() for n in p.radio.networks}
        try:
            uplinks = {u.name for u in self.uplinks()}
            self.net.sync(needed, uplinks)
        except CommandError as exc:
            raise HelperError("apply_failed", f"Network bridge setup failed: {exc}") from exc

        # 3. start changed radios, then wait for all of them
        errors: list[str] = []
        started: list[_Plan] = []
        for plan in plans.values():
            if self._unchanged(plan):
                continue
            try:
                self._start(plan, phys[plan.radio.radio_id], plan.country)
                started.append(plan)
            except (CommandError, OSError, StartError) as exc:
                errors.append(f"{plan.cap.model}: {exc}")
        for plan in started:
            try:
                self._wait_ready(plan, phys[plan.radio.radio_id])
            except StartError as exc:
                self.sup.stop(plan.radio.radio_id)
                errors.append(f"{plan.cap.model}: {exc}{_last_lines(exc.output)}")

        # 4. transmit power (does not need a hostapd restart)
        for plan in plans.values():
            if self.sup.alive(plan.radio.radio_id):
                self._set_tx_power(plan)

        if errors:
            raise HelperError("apply_failed", "; ".join(errors))

    def _unchanged(self, plan: _Plan) -> bool:
        inst = self.sup.get(plan.radio.radio_id)
        return inst is not None and inst.key == plan.key and self.sup.alive(plan.radio.radio_id)

    def _start(self, plan: _Plan, phy: _Phy, wanted: str | None) -> None:
        self._prepare_interfaces(phy.info, plan.radio)
        country = self._prepare_radio(phy.info, plan.radio.base, wanted)
        conf = plan.conf
        if country != plan.country:
            conf = render_radio(plan.radio, plan.cap, country, str(self.ctrl_dir))
        path = self.conf_dir / f"{plan.radio.ifname}.conf"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(conf)
        argv = [self.runner.path("hostapd"), str(path)]
        secrets = [n.passphrase for n in plan.radio.networks]
        inst = self.sup.start(plan.radio.radio_id, plan.key, argv, plan.radio.bss_ifnames(), secrets)
        if country and country != wanted:
            inst.notice = f"The WiFi card's firmware uses country {country} instead of {wanted}."

    def _wait_ready(self, plan: _Plan, phy: _Phy) -> None:
        timeout = ACS_READY_TIMEOUT if plan.radio.channel == 0 else READY_TIMEOUT
        try:
            self.sup.wait_ready(plan.radio.radio_id, timeout)
            return
        except StartError as exc:
            if not plan.country or not any(m in line for line in exc.output for m in COUNTRY_FAILURE_MARKERS):
                raise
            band = plan.cap.band(plan.radio.band)
            ch = band.channel(plan.radio.channel) if band and plan.radio.channel else None
            if ch is not None and ch.radar:
                raise StartError(
                    "The country code cannot be set from inside the container, and DFS channels need it. "
                    "Set the regulatory domain on the Proxmox host or choose a non-DFS channel.",
                    exc.output,
                ) from exc
        # Unprivileged container: hostapd may not change the (host-global) regulatory domain.
        # Retry without country_code; the host's regulatory domain applies anyway.
        log.warning("radio %s: country code rejected by the kernel; retrying without it", plan.radio.radio_id)
        self._start(plan, phy, None)
        self.sup.wait_ready(plan.radio.radio_id, timeout)
        inst = self.sup.get(plan.radio.radio_id)
        if inst is not None:
            inst.notice = (
                "The country code could not be set from inside the container; "
                "the regulatory domain of the Proxmox host is used."
            )

    def _with_card_interfaces(self, desired: DesiredState, phys: dict[str, _Phy]) -> DesiredState:
        """Fill in the interface each card already has. It is used as it is, never renamed: a renamed card
        returns to the Proxmox host under the new name when the container stops, and the container's
        `lxc.net.N.link` no longer finds it (first real deployment, 2026-12-03)."""
        try:
            devs = parse_iw_dev(self.runner.run("iw", ["dev"]).stdout)
        except CommandError as exc:
            log.warning("cannot list WiFi interfaces: %s", exc)
            return desired
        radios = []
        for radio in desired.radios:
            phy = phys.get(radio.radio_id)
            names: list[str] = []
            if phy is not None:
                extra = re.compile(rf"^{re.escape(radio.ifname)}_\d+$")
                on_phy = [d.name for d in devs if d.phy_index == phy.info.index]
                names = [n for n in on_phy if not extra.match(n) and ifname_problem(n) is None]
            base = radio.base_ifname if radio.base_ifname in names else (names[0] if names else "")
            radios.append(replace(radio, base_ifname=base))
        return replace(desired, radios=tuple(radios))

    def _prepare_interfaces(self, info: PhyInfo, radio: DesiredRadio) -> None:
        """Make sure the radio's first interface exists on its phy (never renamed); remove leftovers."""
        base = radio.base
        if ifname_problem(radio.ifname) or ifname_problem(base) or not PHY_RE.match(info.name):
            raise HelperError("apply_failed", "invalid interface or phy name")
        devs = parse_iw_dev(self.runner.run("iw", ["dev"]).stdout)
        extra = re.compile(rf"^{re.escape(radio.ifname)}_\d+$")
        on_phy = [d for d in devs if d.phy_index == info.index]
        for d in on_phy:
            if extra.match(d.name):  # BSS interface left behind by a crashed hostapd
                self.runner.run("iw", ["dev", d.name, "del"], check=False)
        if any(d.name == base for d in on_phy):
            self.runner.run("ip", ["link", "set", "dev", base, "nomaster"], check=False)
            return
        if any(d.name == base for d in devs):  # stale interface of ours on another phy
            self.runner.run("iw", ["dev", base, "del"])
        # The card has no interface at all (e.g. deleted by hand): create one.
        self.runner.run("iw", ["phy", info.name, "interface", "add", base, "type", "managed"])
        log.info("created %s on %s", base, info.name)

    def _set_tx_power(self, plan: _Plan) -> None:
        if not plan.cap.tx_power_settable:
            return
        dbm = plan.radio.tx_power_dbm
        args = ["fixed", str(int(dbm) * 100)] if dbm is not None else ["auto"]
        try:
            self.runner.run("iw", ["dev", plan.radio.base, "set", "txpower", *args])
        except CommandError as exc:
            log.warning("radio %s: setting transmit power failed: %s", plan.radio.radio_id, exc)
            inst = self.sup.get(plan.radio.radio_id)
            if inst is not None:
                inst.notice = "Transmit power could not be set; the driver default is used."

    # ------------------------------------------------------------------ runtime

    def runtime(self) -> list[RadioRuntime]:
        phys = self._phys()
        current = {r.radio_id: r for r in (self._current.radios if self._current else ())}
        out: list[RadioRuntime] = []
        for radio_id in [*phys, *(r for r in current if r not in phys)]:
            desired = current.get(radio_id)
            inst = self.sup.get(radio_id)
            if radio_id not in phys:
                if desired is not None and desired.enabled and desired.networks:
                    out.append(RadioRuntime(radio_id, "missing", message="Radio not found in the system."))
                continue
            if (
                desired is None
                or not desired.enabled
                or not desired.networks
                or not phys[radio_id].cap.ap_supported
            ):
                out.append(RadioRuntime(radio_id, "off"))
                continue
            if inst is None:
                out.append(RadioRuntime(radio_id, "failed", message="hostapd is not running."))
                continue
            if inst.failed:
                out.append(RadioRuntime(radio_id, "failed", message=inst.failed))
                continue
            if inst.proc.poll() is not None:
                out.append(RadioRuntime(radio_id, "starting", message="hostapd is restarting."))
                continue
            try:
                st = hostapd.status(self.ctrl, inst.ifnames[0])
            except CtrlError:
                out.append(RadioRuntime(radio_id, "starting", message=inst.notice))
                continue
            state = st.get("state", "")
            channel = _int(st.get("channel"))
            if state == "ENABLED":
                bss = tuple(
                    BssRuntime(n.network_id, ifname, n.ssid, n.uplink, _bssid(st, ifname))
                    for n, ifname in zip(desired.networks, desired.bss_ifnames(), strict=True)
                )
                out.append(RadioRuntime(radio_id, "active", channel, inst.notice, bss))
            elif state == "DFS":
                out.append(RadioRuntime(radio_id, "dfs_wait", channel, "Radar check (DFS CAC) in progress."))
            elif state in hostapd.STARTING_STATES:
                msg = "Selecting a channel automatically." if state == "ACS" else inst.notice
                out.append(RadioRuntime(radio_id, "starting", channel, msg))
            else:
                out.append(RadioRuntime(radio_id, "failed", channel, f"hostapd state: {state or 'unknown'}"))
        return out

    def stations(self) -> list[Station]:
        out = []
        for inst in list(self.sup.instances.values()):
            if inst.failed or inst.proc.poll() is not None:
                continue
            for ifname in inst.ifnames:
                try:
                    entries = hostapd.all_stations(self.ctrl, ifname)
                except CtrlError:
                    continue
                for mac, kv in entries:
                    if "flags" in kv and "[ASSOC]" not in kv["flags"]:
                        continue
                    out.append(
                        Station(
                            mac=mac,
                            ifname=ifname,
                            connected_seconds=_int(kv.get("connected_time")) or 0,
                            signal_dbm=_int(kv.get("signal")),
                            rx_bytes=_int(kv.get("rx_bytes")) or 0,
                            tx_bytes=_int(kv.get("tx_bytes")) or 0,
                        )
                    )
        return out

    def neighbors(self) -> list[Neighbor]:
        res = self.runner.run("ip", ["-j", "neigh", "show"], check=False)
        if res.returncode != 0:
            return []
        return [Neighbor(ip, mac, dev) for ip, mac, dev in parse_ip_neigh(res.stdout)]

    def interfaces(self) -> list[InterfaceInfo]:
        wireless = self._wireless_names()
        out = []
        for link in self.net.links():
            if link.link_type == "loopback":
                kind = "loopback"
            elif link.name in wireless:
                kind = "wireless"
            elif link.kind == "bridge":
                kind = "bridge"
            elif link.link_type == "ether":
                kind = "ethernet"
            else:
                kind = "other"
            addrs = tuple(a.cidr for a in link.addresses)
            out.append(InterfaceInfo(link.name, kind, link.mac, link.up, addrs, link.master))
        return out

    def services(self) -> list[ServiceStatus]:
        out = [ServiceStatus("wap-helper", "running", f"pid {os.getpid()}")]
        for radio_id, inst in sorted(self.sup.instances.items()):
            if inst.failed:
                out.append(ServiceStatus(f"hostapd ({radio_id})", "failed", inst.failed))
            elif inst.proc.poll() is None:
                out.append(ServiceStatus(f"hostapd ({radio_id})", "running", f"pid {inst.proc.pid}"))
            else:
                out.append(ServiceStatus(f"hostapd ({radio_id})", "stopped", "restarting"))
        return out

    def system_info(self) -> SystemInfo:
        if self._hostapd_version is None:
            try:
                res = self.runner.run("hostapd", ["-v"], check=False)
                self._hostapd_version = hostapd_version(res.stderr + res.stdout)
            except CommandError:
                self._hostapd_version = "not installed"
        return SystemInfo(
            hostname=socket.gethostname(),
            os_name=self.sysfs.os_name(),
            kernel=platform.release(),
            hostapd_version=self._hostapd_version,
            uptime_seconds=self.sysfs.uptime(),
            simulated=False,
        )


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _bssid(status: dict[str, str], ifname: str) -> str:
    for key, value in status.items():
        if key.startswith("bss[") and value == ifname:
            return status.get("bssid" + key[3:], "")
    return ""


FAILURE_HINTS = ("fail", "error", "invalid", "not permitted", "not supported", "could not", "unable")


def _last_lines(lines: list[str], n: int = 3) -> str:
    """The hostapd lines that explain a failed start: lines that report a failure, else the last ones.

    hostapd ends with generic lines ("CTRL-EVENT-TERMINATING", "deinit ...") after the real cause, e.g.
    "DFS start_dfs_cac() failed, -1" / "Interface initialization failed".
    """
    nonempty = [line for line in lines if line.strip()]
    failures = [line for line in nonempty if any(h in line.lower() for h in FAILURE_HINTS)]
    useful = (failures or nonempty)[-n:]
    return f" (hostapd: {' | '.join(useful)})" if useful else ""
