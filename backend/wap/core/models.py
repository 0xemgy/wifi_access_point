"""Plain data types describing hardware capabilities, desired state and runtime state.

Stdlib only (see package docstring). All types can be converted to/from JSON-compatible
dicts so they can travel over the helper socket.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Band = Literal["2g", "5g"]  # bands an access point can be configured on
# Bands a radio may report. 6 GHz is shown (2026-12-04, user's decision) but cannot be configured:
# this application does not generate 6 GHz access point configurations.
CapBand = Literal["2g", "5g", "6g"]
Security = Literal["wpa2", "wpa2_wpa3", "wpa3"]
BANDS: tuple[Band, ...] = ("2g", "5g")
SECURITY_MODES: tuple[Security, ...] = ("wpa2", "wpa2_wpa3", "wpa3")
CHANNEL_WIDTHS: tuple[int, ...] = (20, 40, 80)


def channel_to_freq(band: CapBand, channel: int) -> int:
    if band == "2g":
        return 2484 if channel == 14 else 2407 + 5 * channel
    if band == "6g":
        return 5950 + 5 * channel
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
    band: CapBand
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
    ifname: str = ""  # the card's current interface in the container (used as it is), "" if it has none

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
            if b.band not in BANDS:
                notes.append(_unsupported_band_note(b))
            elif not usable:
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
    return {"2g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz"}.get(band, band)


def _unsupported_band_note(b: BandCapabilities) -> str:
    label = _band_label(b.band)
    if any(not c.disabled and not c.no_ir for c in b.channels):
        return f"The radio supports {label}, but this application cannot run an access point on {label} yet."
    if any(not c.disabled for c in b.channels):
        return (
            f"The radio supports {label}, but access point operation is not permitted on any {label} "
            "channel: the card marks the channels allowed in this region as 'no IR' "
            "(usable as a client only)."
        )
    return f"The radio supports {label}, but all {label} channels are disabled in this region."


def _channel_usable_for_ap(ch: Channel, dfs_supported: bool) -> bool:
    if ch.disabled:
        return False
    if ch.radar:
        return dfs_supported
    return not ch.no_ir


def usable_channels(radio: RadioCapabilities, band: str) -> list[Channel]:
    b = radio.band(band)
    if b is None or band not in BANDS:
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
    ifname: str  # logical name, e.g. "wap0": used if the card has no interface; further BSS are "wap0_1", ...
    enabled: bool
    band: Band
    channel: int  # 0 = automatic channel selection
    width: int = 20
    tx_power_dbm: int | None = None
    networks: tuple[DesiredBss, ...] = ()
    # The interface the card already has (e.g. "wlp3s0"), filled in by the helper, which never renames it:
    # after a container stop the card returns to the host under its in-container name, and the container's
    # `lxc.net.N.link` must still find it (seen on the first real deployment, 2026-12-03).
    base_ifname: str = ""

    @property
    def base(self) -> str:
        """Interface of the first BSS."""
        return self.base_ifname or self.ifname

    def bss_ifnames(self) -> list[str]:
        # Further BSS keep the short "wap0_1" names: hostapd creates and removes them, and a long card name
        # such as "wlx001122334455" would leave no room for a suffix (15 characters at most).
        return [self.base if i == 0 else f"{self.ifname}_{i}" for i in range(len(self.networks))]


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
