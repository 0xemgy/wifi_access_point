"""Plain data types describing hardware capabilities, desired state and runtime state.

Stdlib only (see package docstring). All types can be converted to/from JSON-compatible
dicts so they can travel over the helper socket.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Band = Literal["2g", "5g"]
Security = Literal["wpa2", "wpa2_wpa3", "wpa3"]
BANDS: tuple[Band, ...] = ("2g", "5g")
SECURITY_MODES: tuple[Security, ...] = ("wpa2", "wpa2_wpa3", "wpa3")
CHANNEL_WIDTHS: tuple[int, ...] = (20, 40, 80)


def channel_to_freq(band: Band, channel: int) -> int:
    if band == "2g":
        return 2484 if channel == 14 else 2407 + 5 * channel
    return 5000 + 5 * channel


# --------------------------------------------------------------------------- capabilities


@dataclass(frozen=True)
class Channel:
    number: int
    freq_mhz: int
    max_power_dbm: float
    disabled: bool = False
    no_ir: bool = False  # "no initiating radiation": AP mode not allowed (unless radar/DFS rules apply)
    radar: bool = False  # DFS channel: radar detection (CAC) required before transmitting


@dataclass(frozen=True)
class BandCapabilities:
    band: Band
    channels: tuple[Channel, ...]
    widths: tuple[int, ...] = (20,)
    standards: tuple[str, ...] = ("n",)  # subset of n, ac, ax

    def channel(self, number: int) -> Channel | None:
        return next((c for c in self.channels if c.number == number), None)


@dataclass(frozen=True)
class RadioCapabilities:
    id: str  # permanent MAC address, lower case
    phy: str
    model: str
    driver: str
    ap_supported: bool
    max_ap_interfaces: int
    bands: tuple[BandCapabilities, ...]
    acs_supported: bool = False
    dfs_supported: bool = False
    wpa3_supported: bool = False
    tx_power_settable: bool = False
    tx_power_min_dbm: int = 0
    tx_power_max_dbm: int = 20

    def band(self, band: str) -> BandCapabilities | None:
        return next((b for b in self.bands if b.band == band), None)

    def limitations(self) -> list[str]:
        """Human readable list of hardware limitations, shown in the UI."""
        notes: list[str] = []
        if not self.ap_supported:
            notes.append("This radio does not support access point (AP) mode.")
            return notes
        if self.max_ap_interfaces == 1:
            notes.append("Only one SSID (AP interface) is supported on this radio.")
        else:
            notes.append(f"Up to {self.max_ap_interfaces} SSIDs share one channel on this radio.")
        if len(self.bands) > 1:
            notes.append("The radio operates on one band at a time.")
        for b in self.bands:
            usable = [c for c in b.channels if _channel_usable_for_ap(c, self.dfs_supported)]
            if not usable:
                notes.append(
                    f"AP mode is not permitted on any {_band_label(b.band)} channel (regulatory/driver)."
                )
            elif len(usable) < len([c for c in b.channels if not c.disabled]):
                notes.append(f"Some {_band_label(b.band)} channels are not usable for AP mode.")
        if not self.acs_supported:
            notes.append("Automatic channel selection is not supported; choose a channel manually.")
        if not self.dfs_supported:
            notes.append("DFS (radar) channels are not supported.")
        if not self.wpa3_supported:
            notes.append("WPA3 is not supported; only WPA2-PSK is available.")
        if not self.tx_power_settable:
            notes.append("Transmit power cannot be changed (driver default is used).")
        return notes


def _band_label(band: str) -> str:
    return {"2g": "2.4 GHz", "5g": "5 GHz"}.get(band, band)


def _channel_usable_for_ap(ch: Channel, dfs_supported: bool) -> bool:
    if ch.disabled:
        return False
    if ch.radar:
        return dfs_supported
    return not ch.no_ir


def usable_channels(radio: RadioCapabilities, band: str) -> list[Channel]:
    b = radio.band(band)
    if b is None:
        return []
    return [c for c in b.channels if _channel_usable_for_ap(c, radio.dfs_supported)]


@dataclass(frozen=True)
class UplinkInfo:
    """A network connection visible in the container (e.g. eth1, a veth to a Proxmox bridge)."""

    name: str
    mac: str = ""
    up: bool = True
    addresses: tuple[str, ...] = ()
    is_management: bool = False


# --------------------------------------------------------------------------- desired state


@dataclass(frozen=True)
class DesiredBss:
    network_id: str
    ssid: str
    security: Security
    passphrase: str
    uplink: str
    hidden: bool = False


@dataclass(frozen=True)
class DesiredRadio:
    radio_id: str
    ifname: str  # base interface name, e.g. "wap0"; further BSS are "wap0_1", ...
    enabled: bool
    band: Band
    channel: int  # 0 = automatic channel selection
    width: int = 20
    tx_power_dbm: int | None = None
    networks: tuple[DesiredBss, ...] = ()

    def bss_ifnames(self) -> list[str]:
        return [self.ifname if i == 0 else f"{self.ifname}_{i}" for i in range(len(self.networks))]


@dataclass(frozen=True)
class DesiredState:
    radios: tuple[DesiredRadio, ...]
    country_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DesiredState:
        radios = []
        for r in data.get("radios", []):
            nets = tuple(DesiredBss(**n) for n in r.get("networks", []))
            radios.append(DesiredRadio(**{**r, "networks": nets}))
        return cls(radios=tuple(radios), country_code=data.get("country_code"))


# --------------------------------------------------------------------------- runtime state

RadioState = Literal["active", "off", "starting", "dfs_wait", "failed", "missing"]


@dataclass(frozen=True)
class BssRuntime:
    network_id: str
    ifname: str
    ssid: str
    uplink: str
    bssid: str = ""


@dataclass(frozen=True)
class RadioRuntime:
    radio_id: str
    state: RadioState
    channel: int | None = None
    message: str = ""
    bss: tuple[BssRuntime, ...] = ()


@dataclass(frozen=True)
class Station:
    mac: str
    ifname: str
    connected_seconds: int
    signal_dbm: int | None = None
    rx_bytes: int = 0
    tx_bytes: int = 0


@dataclass(frozen=True)
class Neighbor:
    ip: str
    mac: str
    ifname: str


@dataclass(frozen=True)
class InterfaceInfo:
    name: str
    kind: str  # ethernet | wireless | bridge | loopback | other
    mac: str = ""
    up: bool = False
    addresses: tuple[str, ...] = ()
    master: str | None = None


@dataclass(frozen=True)
class ServiceStatus:
    name: str
    state: Literal["running", "stopped", "failed", "unknown"]
    detail: str = ""


@dataclass(frozen=True)
class SystemInfo:
    hostname: str
    os_name: str
    kernel: str
    hostapd_version: str
    uptime_seconds: int
    simulated: bool


@dataclass(frozen=True)
class Regulatory:
    country: str  # "00" = world domain
    dfs_region: str = ""
    source: str = "host"
    note: str = ""


@dataclass
class Issue:
    """A validation finding. `path` points at the offending object, e.g. "radios/<id>/channel"."""

    severity: Literal["error", "warning"]
    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, path: str, message: str) -> None:
        self.issues.append(Issue("error", code, path, message))

    def warning(self, code: str, path: str, message: str) -> None:
        self.issues.append(Issue("warning", code, path, message))
