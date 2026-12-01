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
from dataclasses import dataclass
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
COUNTRY_FAILURE_MARKERS = ("Failed to set country code", "Could not set country")
REGULATORY_NOTE = (
    "The regulatory domain is a setting of the Proxmox host (e.g. 'iw reg set DE' or the cfg80211 "
    "module option ieee80211_regdom=DE). It cannot be changed from inside the container."
)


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


class HelperCore:
    def __init__(
        self,
        runner: Runner,
        launcher: Launcher,
        ctrl: hostapd.Ctrl,
        run_dir: Path,
        sysfs: SysFS | None = None,
        enable_ax: bool = False,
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
        self.enable_ax = enable_ax
        self.clock = clock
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
                out[mac] = _Phy(info, phy_capabilities(info, mac, model, driver, acs))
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
        country, dfs = parse_iw_reg(res.stdout)
        return Regulatory(country, dfs, "host", REGULATORY_NOTE)

    # ------------------------------------------------------------------ apply / rollback

    def apply(self, desired: DesiredState) -> None:
        with self._apply_lock:
            phys = self._phys(fresh=True)
            result = validate_state(desired, [p.cap for p in phys.values()], self.uplinks())
            if not result.ok:
                raise HelperError("validation_failed", "; ".join(i.message for i in result.errors))
            self._previous, self._current = self._current, desired
            self._converge(desired, phys)
            self._save_state(desired)

    def rollback(self) -> None:
        with self._apply_lock:
            target = self._previous or DesiredState(radios=())
            self._current = target
            try:
                self._converge(target, self._phys(fresh=True))
            except HelperError as exc:
                raise HelperError("rollback_failed", exc.message) from exc
            self._save_state(target)

    def restore(self) -> None:
        """Re-apply the state saved by a previous helper process (e.g. after a helper restart)."""
        try:
            data = json.loads(self.state_file.read_text())
        except FileNotFoundError:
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
        conf = render_radio(radio, cap, country, str(self.ctrl_dir), enable_ax=self.enable_ax)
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
                self._start(plan, plan.conf, phys[plan.radio.radio_id])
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

    def _start(self, plan: _Plan, conf: str, phy: _Phy) -> None:
        self._prepare_interfaces(phy.info, plan.radio)
        path = self.conf_dir / f"{plan.radio.ifname}.conf"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(conf)
        argv = [self.runner.path("hostapd"), str(path)]
        secrets = [n.passphrase for n in plan.radio.networks]
        self.sup.start(plan.radio.radio_id, plan.key, argv, plan.radio.bss_ifnames(), secrets)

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
        conf = render_radio(plan.radio, plan.cap, None, str(self.ctrl_dir), enable_ax=self.enable_ax)
        self._start(plan, conf, phy)
        self.sup.wait_ready(plan.radio.radio_id, timeout)
        inst = self.sup.get(plan.radio.radio_id)
        if inst is not None:
            inst.notice = (
                "The country code could not be set from inside the container; "
                "the regulatory domain of the Proxmox host is used."
            )

    def _prepare_interfaces(self, info: PhyInfo, radio: DesiredRadio) -> None:
        """Make sure the radio's base interface (e.g. wap0) exists on its phy; remove leftovers."""
        if ifname_problem(radio.ifname) or not PHY_RE.match(info.name):
            raise HelperError("apply_failed", "invalid interface or phy name")
        devs = parse_iw_dev(self.runner.run("iw", ["dev"]).stdout)
        base = radio.ifname
        extra = re.compile(rf"^{re.escape(base)}_\d+$")
        on_phy = [d for d in devs if d.phy_index == info.index]
        for d in on_phy:
            if extra.match(d.name):  # BSS interface left behind by a crashed hostapd
                self.runner.run("iw", ["dev", d.name, "del"], check=False)
        if any(d.name == base for d in on_phy):
            self.runner.run("ip", ["link", "set", "dev", base, "nomaster"], check=False)
            return
        if any(d.name == base for d in devs):  # stale interface of ours on another phy
            self.runner.run("iw", ["dev", base, "del"])
        candidates = [d for d in on_phy if not extra.match(d.name) and ifname_problem(d.name) is None]
        if candidates:
            old = candidates[0].name
            self.runner.run("ip", ["link", "set", "dev", old, "down"])
            self.runner.run("ip", ["link", "set", "dev", old, "name", base])
            log.info("renamed %s to %s", old, base)
        else:
            self.runner.run("iw", ["phy", info.name, "interface", "add", base, "type", "managed"])
            log.info("created %s on %s", base, info.name)

    def _set_tx_power(self, plan: _Plan) -> None:
        if not plan.cap.tx_power_settable:
            return
        dbm = plan.radio.tx_power_dbm
        args = ["fixed", str(int(dbm) * 100)] if dbm is not None else ["auto"]
        try:
            self.runner.run("iw", ["dev", plan.radio.ifname, "set", "txpower", *args])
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


def _last_lines(lines: list[str], n: int = 3) -> str:
    useful = [line for line in lines if line.strip()][-n:]
    return f" (hostapd: {' | '.join(useful)})" if useful else ""
