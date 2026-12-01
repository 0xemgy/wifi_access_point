"""Simulated WiFi hardware. Never touches the real system: no subprocesses, no sockets, no files."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from wap.backends.base import ApplyError
from wap.core.models import (
    BssRuntime,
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
    usable_channels,
)
from wap.core.render import bridge_name
from wap.core.validate import validate_state

from .profile import Faults, MockProfile

STEP_SECONDS = 5.0


@dataclass
class _SimClient:
    mac: str
    connected_at: float
    base_signal: int
    has_ip: bool


class MockBackend:
    mode: Literal["mock"] = "mock"

    def __init__(self, profile: MockProfile, clock: Callable[[], float] = time.time) -> None:
        self.profile = profile
        self.faults: Faults = replace(profile.faults)
        self._clock = clock
        self._started = clock()
        self._lock = threading.RLock()
        self._rng = random.Random(profile.clients.seed)  # noqa: S311  # simulation, not security  # nosec B311
        self._running: DesiredState | None = None
        self._previous: DesiredState | None = None
        self._failed = False
        self._applied_at = self._started
        self._clients: dict[str, dict[str, _SimClient]] = {}  # ifname -> mac -> client
        self._last_tick = self._started
        self.apply_count = 0

    # ------------------------------------------------------------------ hardware view

    def capabilities(self) -> list[RadioCapabilities]:
        return [r for r in self.profile.radios if r.id not in self.faults.missing_radios]

    def uplinks(self) -> list[UplinkInfo]:
        return [replace(u, up=u.up and u.name not in self.faults.down_uplinks) for u in self.profile.uplinks]

    def regulatory(self) -> Regulatory:
        return Regulatory(
            country=self.profile.regulatory_country,
            dfs_region=self.profile.dfs_region,
            source="simulated",
            note="Simulated regulatory domain.",
        )

    # ------------------------------------------------------------------ apply / rollback

    def apply(self, desired: DesiredState) -> None:
        with self._lock:
            self.apply_count += 1
            result = validate_state(desired, self.capabilities(), self.uplinks())
            if not result.ok:
                raise ApplyError("; ".join(i.message for i in result.errors))
            self._previous = self._running
            if self.faults.fail_apply_count > 0:
                self.faults.fail_apply_count -= 1
                self._running = desired
                self._failed = True
                raise ApplyError("Simulated failure: hostapd did not start.")
            self._set_running(desired)

    def rollback(self) -> None:
        with self._lock:
            if self.faults.fail_rollback:
                self._failed = True
                raise ApplyError("Simulated failure: rollback could not restore the previous configuration.")
            self._set_running(self._previous)

    def _set_running(self, state: DesiredState | None) -> None:
        self._running = state
        self._failed = False
        self._applied_at = self._clock()
        active = {ifname for _, ifname, _ in self._active_bss()}
        self._clients = {k: v for k, v in self._clients.items() if k in active}

    # ------------------------------------------------------------------ runtime

    def _active_bss(self) -> list[tuple[str, str, str]]:
        """(radio_id, ifname, uplink) of every BSS that is currently up."""
        if self._running is None or self._failed:
            return []
        present = {r.id for r in self.capabilities()}
        out = []
        for radio in self._running.radios:
            if not radio.enabled or radio.radio_id not in present or self._dfs_waiting(radio.radio_id):
                continue
            for bss, ifname in zip(radio.networks, radio.bss_ifnames(), strict=True):
                out.append((radio.radio_id, ifname, bss.uplink))
        return out

    def _dfs_waiting(self, radio_id: str) -> bool:
        if self._running is None or self.profile.dfs_cac_seconds <= 0:
            return False
        radio = next((r for r in self._running.radios if r.radio_id == radio_id), None)
        cap = next((c for c in self.profile.radios if c.id == radio_id), None)
        if radio is None or cap is None or radio.channel == 0:
            return False
        band = cap.band(radio.band)
        ch = band.channel(radio.channel) if band else None
        return bool(ch and ch.radar and self._clock() - self._applied_at < self.profile.dfs_cac_seconds)

    def runtime(self) -> list[RadioRuntime]:
        with self._lock:
            present = {r.id for r in self.capabilities()}
            running = {r.radio_id: r for r in (self._running.radios if self._running else ())}
            out: list[RadioRuntime] = []
            for cap in self.profile.radios:
                desired = running.get(cap.id)
                if cap.id not in present:
                    out.append(RadioRuntime(cap.id, "missing", message="Radio not found in the system."))
                elif desired is None or not desired.enabled or not desired.networks:
                    out.append(RadioRuntime(cap.id, "off"))
                elif self._failed:
                    out.append(RadioRuntime(cap.id, "failed", message="hostapd is not running."))
                elif self._dfs_waiting(cap.id):
                    out.append(
                        RadioRuntime(
                            cap.id, "dfs_wait", desired.channel, message="Radar check (DFS CAC) in progress."
                        )
                    )
                else:
                    channel = desired.channel or self._acs_choice(cap, desired.band)
                    bss = tuple(
                        BssRuntime(n.network_id, ifname, n.ssid, n.uplink, _bssid(cap.id, i))
                        for i, (n, ifname) in enumerate(
                            zip(desired.networks, desired.bss_ifnames(), strict=True)
                        )
                    )
                    out.append(RadioRuntime(cap.id, "active", channel, bss=bss))
            return out

    @staticmethod
    def _acs_choice(cap: RadioCapabilities, band: str) -> int | None:
        usable = [c for c in usable_channels(cap, band) if not c.radar]
        return usable[len(usable) // 2].number if usable else None

    # ------------------------------------------------------------------ clients

    def tick(self) -> None:
        """Advance the client simulation to the current clock time."""
        with self._lock:
            now = self._clock()
            sim = self.profile.clients
            active = self._active_bss()
            for _, ifname, _ in active:
                if ifname not in self._clients:
                    count = self._rng.randint(sim.min_per_ssid, sim.max_per_ssid)
                    self._clients[ifname] = {}
                    for _ in range(count):
                        self._add_client(ifname, now - self._rng.randint(30, 4 * 3600))
            steps = min(int((now - self._last_tick) / STEP_SECONDS), 100)
            if steps > 0:
                self._last_tick = now
            for _ in range(steps):
                for _, ifname, _ in active:
                    clients = self._clients[ifname]
                    if self._rng.random() >= sim.churn:
                        continue
                    if clients and (len(clients) >= sim.max_per_ssid or self._rng.random() < 0.5):
                        if len(clients) > sim.min_per_ssid:
                            clients.pop(self._rng.choice(sorted(clients)))
                    elif len(clients) < sim.max_per_ssid:
                        self._add_client(ifname, now)

    def _add_client(self, ifname: str, connected_at: float) -> None:
        # locally administered unicast address (bit 1 set, bit 0 clear)
        octets = [0x02 | (self._rng.randrange(0, 64) << 2), *(self._rng.randrange(256) for _ in range(5))]
        mac = ":".join(f"{o:02x}" for o in octets)
        self._clients[ifname][mac] = _SimClient(
            mac, connected_at, self._rng.randint(-82, -38), self._rng.random() < 0.7
        )

    def stations(self) -> list[Station]:
        self.tick()
        with self._lock:
            now = self._clock()
            out = []
            for ifname, clients in self._clients.items():
                for c in clients.values():
                    jitter = self._rng.randint(-3, 3)
                    out.append(
                        Station(
                            mac=c.mac,
                            ifname=ifname,
                            connected_seconds=int(now - c.connected_at),
                            signal_dbm=max(-95, min(-20, c.base_signal + jitter)),
                            rx_bytes=int((now - c.connected_at) * 1500),
                            tx_bytes=int((now - c.connected_at) * 4200),
                        )
                    )
            return out

    def neighbors(self) -> list[Neighbor]:
        """Like a real AP: IPs are only known on the management network (where the AP has an address)."""
        self.tick()
        with self._lock:
            mgmt = {u.name for u in self.profile.uplinks if u.is_management}
            uplink_of = {ifname: uplink for _, ifname, uplink in self._active_bss()}
            out = []
            n = 100
            for ifname in sorted(self._clients):
                uplink = uplink_of.get(ifname)
                for c in self._clients[ifname].values():
                    n += 1
                    if uplink in mgmt and c.has_ip:
                        out.append(
                            Neighbor(ip=f"192.168.1.{n % 250 + 2}", mac=c.mac, ifname=bridge_name(uplink))
                        )
            return out

    # ------------------------------------------------------------------ system

    def interfaces(self) -> list[InterfaceInfo]:
        active = self._active_bss()
        bridges = sorted({uplink for _, _, uplink in active})
        out = [InterfaceInfo("lo", "loopback", up=True, addresses=("127.0.0.1/8",))]
        for u in self.uplinks():
            master = bridge_name(u.name) if u.name in bridges else None
            out.append(InterfaceInfo(u.name, "ethernet", u.mac, u.up, () if master else u.addresses, master))
        for uplink in bridges:
            mgmt = next((u for u in self.profile.uplinks if u.name == uplink and u.is_management), None)
            out.append(
                InterfaceInfo(
                    bridge_name(uplink), "bridge", up=True, addresses=mgmt.addresses if mgmt else ()
                )
            )
        for radio_id, ifname, uplink in active:
            out.append(InterfaceInfo(ifname, "wireless", _bssid(radio_id, 0), True, (), bridge_name(uplink)))
        return out

    def services(self) -> list[ServiceStatus]:
        out = [ServiceStatus("wap-helper", "running", "simulated")]
        for rt in self.runtime():
            if rt.state == "off":
                continue
            state = {"active": "running", "dfs_wait": "running", "failed": "failed"}.get(rt.state, "stopped")
            out.append(ServiceStatus(f"hostapd ({rt.radio_id})", state, "simulated"))  # type: ignore[arg-type]
        return out

    def system_info(self) -> SystemInfo:
        p = self.profile
        return SystemInfo(
            hostname=p.hostname,
            os_name=p.os_name,
            kernel=p.kernel,
            hostapd_version=p.hostapd_version,
            uptime_seconds=int(self._clock() - self._started) + 3600,
            simulated=True,
        )


def _bssid(radio_id: str, index: int) -> str:
    parts = radio_id.split(":")
    last = (int(parts[-1], 16) + index) % 256
    first = int(parts[0], 16) | (0x02 if index else 0)
    return ":".join([f"{first:02x}", *parts[1:-1], f"{last:02x}"])
