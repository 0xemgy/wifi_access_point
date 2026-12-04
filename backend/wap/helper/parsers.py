"""Parsers for the output of `iw`, `ip -j` and the hostapd control interface.

Pure functions without side effects, so they can be unit-tested with recorded output on any OS.
The `iw` text format is not a stable API; the parsers are tolerant (unknown lines are ignored)
and covered by fixtures from several iw versions in tests/fixtures/.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from wap.core.models import BandCapabilities, CapBand, Channel, RadioCapabilities

MAX_AP_INTERFACES = 16  # sanity cap; drivers like mac80211_hwsim report 2048
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")

# --------------------------------------------------------------------------- iw list


@dataclass
class _Band:
    channels: list[Channel] = field(default_factory=list)
    ht40: bool = False
    ht: bool = False
    vht: bool = False
    he_ap: bool = False


@dataclass
class Combination:
    groups: list[tuple[frozenset[str], int]]
    total: int
    channels: int
    radar: bool

    def ap_limit(self) -> int:
        limits = [n for modes, n in self.groups if "AP" in modes]
        return min(max(limits), self.total) if limits else 0


@dataclass
class PhyInfo:
    name: str
    index: int | None = None
    modes: set[str] = field(default_factory=set)
    ciphers: set[str] = field(default_factory=set)
    commands: set[str] = field(default_factory=set)
    combinations: list[Combination] = field(default_factory=list)
    tx_frames: dict[str, set[str]] = field(default_factory=dict)
    rx_frames: dict[str, set[str]] = field(default_factory=dict)
    ext_features: set[str] = field(default_factory=set)
    bands: list[_Band] = field(default_factory=list)

    @property
    def ap_supported(self) -> bool:
        return "AP" in self.modes

    @property
    def max_ap_interfaces(self) -> int:
        if not self.ap_supported:
            return 0
        if not self.combinations:
            return 1  # no combinations advertised: one interface at a time
        return max(1, min(MAX_AP_INTERFACES, max(c.ap_limit() for c in self.combinations)))

    @property
    def dfs_supported(self) -> bool:
        return any(c.radar and c.ap_limit() > 0 for c in self.combinations)

    @property
    def wpa3_supported(self) -> bool:
        # SAE in AP mode: hostapd handles authentication frames itself (mac80211 drivers: RX of
        # auth frames 0xb0 in AP mode) or the driver offloads SAE. WPA3 also requires management
        # frame protection, i.e. the BIP-CMAC-128 cipher (00-0f-ac:6).
        bip = "00-0f-ac:6" in self.ciphers
        sae = "0xb0" in self.rx_frames.get("AP", set()) or "SAE_OFFLOAD_AP" in self.ext_features
        return self.ap_supported and bip and sae

    @property
    def mac80211_style(self) -> bool:
        """hostapd sends management frames itself: TX power and channel handling via mac80211."""
        return bool(self.tx_frames.get("AP"))


_FREQ_RE = re.compile(r"^\*\s*(\d+(?:\.\d+)?)\s*MHz\s*\[(\d+)\](.*)$")
_POWER_RE = re.compile(r"\((\d+(?:\.\d+)?)\s*dBm\)")
_PAREN_RE = re.compile(r"\(([^()]*)\)")
_GROUP_RE = re.compile(r"#\{\s*([^}]*)\}\s*<=\s*(\d+)")
_TOTAL_RE = re.compile(r"total\s*<=\s*(\d+)")
_CHANNELS_RE = re.compile(r"#channels\s*<=\s*(\d+)")
_CIPHER_RE = re.compile(r"\(([0-9a-f]{2}-[0-9a-f]{2}-[0-9a-f]{2}:\d+)\)")
_EXT_RE = re.compile(r"^\*\s*\[\s*([A-Z0-9_]+)\s*\]")


def _depth(line: str) -> int:
    return len(line) - len(line.lstrip("\t"))


def parse_iw_list(text: str) -> list[PhyInfo]:
    phys: list[PhyInfo] = []
    phy: PhyInfo | None = None
    section = ""
    band: _Band | None = None
    band_sub = ""
    combo_lines: list[str] = []

    def flush_combo() -> None:
        if phy is not None and combo_lines:
            phy.combinations.append(_parse_combination(" ".join(combo_lines)))
        combo_lines.clear()

    for raw in text.splitlines():
        if not raw.strip():
            continue
        depth = _depth(raw)
        line = raw.strip()
        if depth == 0:
            m = re.match(r"^Wiphy\s+(\S+)", line)
            if m:
                flush_combo()
                phy = next((p for p in phys if p.name == m.group(1)), None)
                if phy is None:  # some iw versions print one phy in several blocks
                    phy = PhyInfo(name=m.group(1))
                    phys.append(phy)
                section, band = "", None
            continue
        if phy is None:
            continue
        if depth == 1:
            flush_combo()
            band = None
            m = re.match(r"^wiphy index:\s*(\d+)", line)
            if m:
                phy.index = int(m.group(1))
                section = ""
                continue
            m = re.match(r"^Band\s+\d+:", line)
            if m:
                band = _Band()
                phy.bands.append(band)
                section, band_sub = "band", ""
                continue
            section = line.rstrip(":").lower()
            continue
        # depth >= 2: content of the current section
        if section == "band" and band is not None:
            if depth == 2:
                band_sub = ""
                if line.startswith("Capabilities:"):
                    band.ht, band_sub = True, "ht"
                elif line.startswith("VHT Capabilities"):
                    band.vht = True
                elif line.startswith("HE Iftypes:"):
                    if "AP" in [t.strip() for t in line.split(":", 1)[1].split(",")]:
                        band.he_ap = True
                elif line.startswith("Frequencies:"):
                    band_sub = "freq"
                continue
            if band_sub == "ht" and depth == 3 and "HT40" in line:
                band.ht40 = True
            elif band_sub == "freq" and depth == 3:
                ch = _parse_channel(line)
                if ch is not None:
                    band.channels.append(ch)
            continue
        if section == "supported ciphers":
            m = _CIPHER_RE.search(line)
            if m:
                phy.ciphers.add(m.group(1))
        elif section == "supported interface modes":
            if line.startswith("*"):
                phy.modes.add(line.lstrip("* ").strip())
        elif section == "supported commands":
            if line.startswith("*"):
                phy.commands.add(line.lstrip("* ").strip())
        elif section == "valid interface combinations":
            if line.startswith("*"):
                flush_combo()
                combo_lines.append(line.lstrip("* "))
            elif combo_lines:
                combo_lines.append(line)
        elif section in ("supported tx frame types", "supported rx frame types"):
            m = re.match(r"^\*\s*([^:]+):\s*(.*)$", line)
            if m:
                target = phy.tx_frames if section.startswith("supported tx") else phy.rx_frames
                target[m.group(1).strip()] = set(m.group(2).split())
        elif section == "supported extended features":
            m = _EXT_RE.match(line)
            if m:
                phy.ext_features.add(m.group(1))
    flush_combo()
    return phys


def _parse_channel(line: str) -> Channel | None:
    m = _FREQ_RE.match(line)
    if not m:
        return None
    freq = int(float(m.group(1)))
    number = int(m.group(2))
    rest = m.group(3)
    power_m = _POWER_RE.search(rest)
    power = float(power_m.group(1)) if power_m else 0.0
    flags: set[str] = set()
    for group in _PAREN_RE.findall(rest):
        if "dBm" in group:
            continue
        flags.update(f.strip().lower() for f in group.split(","))
    disabled = "disabled" in flags
    radar = "radar detection" in flags
    no_ir = radar or bool(flags & {"no ir", "passive scanning", "no ibss", "no-ir"})
    return Channel(number, freq, power, disabled=disabled, no_ir=no_ir, radar=radar)


def _parse_combination(text: str) -> Combination:
    groups = [
        (frozenset(m.strip() for m in modes.split(",") if m.strip()), int(n))
        for modes, n in _GROUP_RE.findall(text)
    ]
    total_m = _TOTAL_RE.search(text)
    chan_m = _CHANNELS_RE.search(text)
    radar = bool(re.search(r"radar detect widths:\s*\{\s*[^}\s]", text))
    total = int(total_m.group(1)) if total_m else (sum(n for _, n in groups) or 1)
    return Combination(groups, total, int(chan_m.group(1)) if chan_m else 1, radar)


def band_of(freq_mhz: int) -> CapBand | None:
    if 2400 <= freq_mhz <= 2500:
        return "2g"
    if 5150 <= freq_mhz <= 5895:
        return "5g"
    if 5925 <= freq_mhz <= 7125:
        return "6g"  # shown, but not configurable (see CapBand)
    return None  # 60 GHz / 4.9 GHz public safety: not supported by this app


def phy_capabilities(phy: PhyInfo, radio_id: str, model: str, driver: str, acs: bool) -> RadioCapabilities:
    bands: list[BandCapabilities] = []
    max_power = 0.0
    for b in phy.bands:
        by_band: dict[CapBand, list[Channel]] = {}
        for ch in b.channels:
            kind = band_of(ch.freq_mhz)
            if kind is not None:
                by_band.setdefault(kind, []).append(ch)
                if not ch.disabled:
                    max_power = max(max_power, ch.max_power_dbm)
        for kind, channels in by_band.items():
            if any(x.band == kind for x in bands):
                continue
            widths = [20]
            if b.ht40:
                widths.append(40)
            if kind == "5g" and b.vht:
                widths.append(80)
            standards = [s for s, ok in (("n", b.ht), ("ac", b.vht and kind == "5g"), ("ax", b.he_ap)) if ok]
            bands.append(BandCapabilities(kind, tuple(channels), tuple(widths), tuple(standards)))
    bands.sort(key=lambda x: x.band)
    return RadioCapabilities(
        id=radio_id,
        phy=phy.name,
        model=model,
        driver=driver,
        ap_supported=phy.ap_supported and bool(bands),
        max_ap_interfaces=phy.max_ap_interfaces,
        bands=tuple(bands),
        acs_supported=acs,
        dfs_supported=phy.dfs_supported,
        wpa3_supported=phy.wpa3_supported,
        tx_power_settable=phy.mac80211_style,
        tx_power_min_dbm=1,
        tx_power_max_dbm=max(1, math.floor(max_power)) if max_power else 20,
    )


# --------------------------------------------------------------------------- iw dev / survey / reg


@dataclass(frozen=True)
class WirelessInterface:
    phy_index: int
    name: str
    type: str
    addr: str = ""


def parse_iw_dev(text: str) -> list[WirelessInterface]:
    out: list[WirelessInterface] = []
    phy_index: int | None = None
    current: dict[str, Any] | None = None

    def flush() -> None:
        if current is not None and phy_index is not None and current.get("name"):
            out.append(
                WirelessInterface(
                    phy_index, current["name"], current.get("type", ""), current.get("addr", "")
                )
            )

    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"^phy#(\d+)$", line)
        if m:
            flush()
            current = None
            phy_index = int(m.group(1))
            continue
        m = re.match(r"^Interface\s+(\S+)$", line)
        if m:
            flush()
            current = {"name": m.group(1)}
            continue
        if line.startswith("Unnamed/non-netdev interface"):
            flush()
            current = None
            continue
        if current is None:
            continue
        m = re.match(r"^addr\s+([0-9a-fA-F:]{17})$", line)
        if m:
            current["addr"] = m.group(1).lower()
        m = re.match(r"^type\s+(.+)$", line)
        if m:
            current["type"] = m.group(1).strip()
    flush()
    return out


def survey_has_channel_time(text: str) -> bool:
    """`iw dev <if> survey dump` reports channel busy times (needed by hostapd's ACS)."""
    return "channel active time" in text and "channel busy time" in text


def parse_iw_reg(text: str) -> tuple[str, str]:
    """Return (country, dfs_region) of the global regulatory domain."""
    for line in text.splitlines():
        m = re.match(r"^country\s+([0-9A-Z]{2}):\s*(\S+)?", line.strip())
        if m:
            dfs = (m.group(2) or "").removeprefix("DFS-")
            return m.group(1), "" if dfs == "UNSET" else dfs
    return "00", ""


def parse_iw_reg_self_managed(text: str) -> dict[int, tuple[str, str]]:
    """Return {phy index: (country, dfs_region)} of the cards whose firmware manages its own domain."""
    out: dict[int, tuple[str, str]] = {}
    for block in re.split(r"^(?=global|phy#)", text, flags=re.MULTILINE):
        m = re.match(r"phy#(\d+) \(self-managed\)", block)
        if m:
            out[int(m.group(1))] = parse_iw_reg(block)
    return out


# --------------------------------------------------------------------------- ip -j


@dataclass(frozen=True)
class Address:
    family: str  # inet | inet6
    local: str
    prefixlen: int
    scope: str
    dynamic: bool = False

    @property
    def cidr(self) -> str:
        return f"{self.local}/{self.prefixlen}"


@dataclass(frozen=True)
class Link:
    name: str
    link_type: str
    kind: str  # linkinfo.info_kind, "" if none
    mac: str
    up: bool
    master: str | None
    addresses: tuple[Address, ...] = ()


def _json_list(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    if not text:
        return []
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("unexpected ip -j output")
    return [d for d in data if isinstance(d, dict)]


def parse_ip_addr(text: str) -> list[Link]:
    out = []
    for d in _json_list(text):
        name = str(d.get("ifname", ""))
        if not name:
            continue
        flags = d.get("flags") or []
        addrs = tuple(
            Address(
                str(a.get("family", "")),
                str(a.get("local", "")),
                int(a.get("prefixlen", 0)),
                str(a.get("scope", "")),
                bool(a.get("dynamic", False)),
            )
            for a in d.get("addr_info") or []
            if a.get("local")
        )
        out.append(
            Link(
                name=name,
                link_type=str(d.get("link_type", "")),
                kind=str((d.get("linkinfo") or {}).get("info_kind", "")),
                mac=str(d.get("address", "")).lower(),
                up="UP" in flags and d.get("operstate") != "DOWN",
                master=d.get("master"),
                addresses=addrs,
            )
        )
    return out


@dataclass(frozen=True)
class Route:
    dst: str
    gateway: str | None
    dev: str | None
    protocol: str
    metric: int | None


def parse_ip_routes(text: str) -> list[Route]:
    out = []
    for d in _json_list(text):
        if d.get("type") not in (None, "unicast"):
            continue
        metric = d.get("metric")
        out.append(
            Route(
                dst=str(d.get("dst", "")),
                gateway=d.get("gateway"),
                dev=d.get("dev"),
                protocol=str(d.get("protocol", "")),
                metric=int(metric) if isinstance(metric, int) else None,
            )
        )
    return out


def parse_ip_neigh(text: str) -> list[tuple[str, str, str]]:
    """(ip, mac, dev) of resolved neighbor entries."""
    out = []
    for d in _json_list(text):
        mac = str(d.get("lladdr", "")).lower()
        state = set(d.get("state") or [])
        if not MAC_RE.match(mac) or state & {"FAILED", "INCOMPLETE", "NOARP"}:
            continue
        out.append((str(d.get("dst", "")), mac, str(d.get("dev", ""))))
    return out


# --------------------------------------------------------------------------- hostapd control interface


def parse_kv(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip()] = value.strip()
    return out


def parse_sta(text: str) -> tuple[str, dict[str, str]] | None:
    """Response to STA-FIRST / STA-NEXT: first line is the MAC, then key=value lines."""
    lines = text.splitlines()
    if not lines or not MAC_RE.match(lines[0].strip().lower()):
        return None
    return lines[0].strip().lower(), parse_kv("\n".join(lines[1:]))


def hostapd_version(text: str) -> str:
    m = re.search(r"hostapd v(\S+)", text)
    return m.group(1) if m else "unknown"
