"""Loading of simulated hardware profiles (YAML files in the repository's `mock/` directory)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from wap.core.models import BandCapabilities, Channel, RadioCapabilities, UplinkInfo, channel_to_freq

DEFAULT_MAX_POWER = {"2g": 20.0, "5g": 23.0, "6g": 23.0}
_FLAG_NAMES = {"disabled", "no_ir", "radar"}


class ProfileError(ValueError):
    pass


@dataclass
class ClientSimulation:
    seed: int = 42
    min_per_ssid: int = 0
    max_per_ssid: int = 4
    churn: float = 0.05  # probability per simulated 5 s step that a client joins or leaves


@dataclass
class Faults:
    fail_apply_count: int = 0  # the next N apply calls fail
    fail_rollback: bool = False
    missing_radios: list[str] = field(default_factory=list)  # radio ids that "disappeared"
    down_uplinks: list[str] = field(default_factory=list)


@dataclass
class MockProfile:
    name: str
    description: str
    radios: list[RadioCapabilities]
    uplinks: list[UplinkInfo]
    regulatory_country: str = "DE"
    dfs_region: str = "ETSI"
    hostname: str = "wap-sim"
    os_name: str = "Alpine Linux (simulated)"
    kernel: str = "6.8.12-pve (simulated)"
    hostapd_version: str = "2.11 (simulated)"
    dfs_cac_seconds: int = 0
    clients: ClientSimulation = field(default_factory=ClientSimulation)
    faults: Faults = field(default_factory=Faults)


def _expand_range(band: str, spec: str) -> list[int]:
    step = 1 if band == "2g" else 4
    out: list[int] = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = (int(x) for x in part.split("-", 1))
            out.extend(range(lo, hi + 1, step))
        else:
            out.append(int(part))
    return out


def _parse_channels(band: str, entries: list[Any]) -> tuple[Channel, ...]:
    channels: dict[int, Channel] = {}
    for entry in entries:
        if isinstance(entry, str | int):
            entry = {"range": str(entry)}
        if not isinstance(entry, dict) or "range" not in entry:
            raise ProfileError(f"invalid channel entry: {entry!r}")
        flags = set(entry.get("flags", []))
        if unknown := flags - _FLAG_NAMES:
            raise ProfileError(f"unknown channel flags: {sorted(unknown)}")
        max_power = float(entry.get("max_power_dbm", DEFAULT_MAX_POWER[band]))
        for num in _expand_range(band, entry["range"]):
            channels[num] = Channel(
                number=num,
                freq_mhz=channel_to_freq(band, num),  # type: ignore[arg-type]
                max_power_dbm=max_power,
                disabled="disabled" in flags,
                no_ir="no_ir" in flags or "radar" in flags,
                radar="radar" in flags,
            )
    return tuple(channels[k] for k in sorted(channels))


def _parse_radio(data: dict[str, Any]) -> RadioCapabilities:
    try:
        bands = []
        for b in data["bands"]:
            band = b["band"]
            if band not in DEFAULT_MAX_POWER:
                raise ProfileError(f"unknown band {band!r}")
            bands.append(
                BandCapabilities(
                    band=band,
                    channels=_parse_channels(band, b["channels"]),
                    widths=tuple(b.get("widths", [20])),
                    standards=tuple(b.get("standards", ["n"])),
                )
            )
        tx = data.get("tx_power", {})
        return RadioCapabilities(
            id=str(data["mac"]).lower(),
            phy=data["phy"],
            model=data["model"],
            driver=data.get("driver", "unknown"),
            ap_supported=bool(data.get("ap", True)),
            max_ap_interfaces=int(data.get("max_ap_interfaces", 1)),
            bands=tuple(bands),
            acs_supported=bool(data.get("acs", False)),
            dfs_supported=bool(data.get("dfs", False)),
            wpa3_supported=bool(data.get("wpa3", False)),
            tx_power_settable=bool(tx.get("settable", False)),
            tx_power_min_dbm=int(tx.get("min_dbm", 0)),
            tx_power_max_dbm=int(tx.get("max_dbm", 20)),
        )
    except KeyError as exc:
        raise ProfileError(f"radio is missing field {exc}") from exc


def parse_profile(data: dict[str, Any]) -> MockProfile:
    if not isinstance(data, dict):
        raise ProfileError("profile must be a mapping")
    radios = [_parse_radio(r) for r in data.get("radios", [])]
    uplinks = [
        UplinkInfo(
            name=u["name"],
            mac=u.get("mac", ""),
            up=bool(u.get("up", True)),
            addresses=tuple(u.get("addresses", [])),
            is_management=bool(u.get("management", False)),
        )
        for u in data.get("uplinks", [])
    ]
    reg = data.get("regulatory", {})
    system = data.get("system", {})
    clients = ClientSimulation(**data.get("clients", {}))
    faults = Faults(**data.get("faults", {}))
    return MockProfile(
        name=data.get("name", "unnamed"),
        description=data.get("description", ""),
        radios=radios,
        uplinks=uplinks,
        regulatory_country=reg.get("country", "DE"),
        dfs_region=reg.get("dfs_region", ""),
        hostname=system.get("hostname", "wap-sim"),
        os_name=system.get("os_name", "Alpine Linux (simulated)"),
        kernel=system.get("kernel", "6.8.12-pve (simulated)"),
        hostapd_version=system.get("hostapd_version", "2.11 (simulated)"),
        dfs_cac_seconds=int(data.get("dfs_cac_seconds", 0)),
        clients=clients,
        faults=faults,
    )


def load_profile(path: str | Path) -> MockProfile:
    with open(path, encoding="utf-8") as fh:
        return parse_profile(yaml.safe_load(fh))
