"""Builders that turn DB rows + live hardware data into API response models."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from wap.api.schemas import BandOut, CapabilitiesOut, ChannelOut, NetworkOut, RadioOut, RuntimeOut, UplinkOut
from wap.core.models import RadioCapabilities, RadioRuntime, usable_channels
from wap.core.render import bridge_name
from wap.core.validate import ht40_secondary, vht80_block
from wap.db.models import Network, Radio, Uplink
from wap.services.config import runtime_safe


class LiveData:
    """Hardware data fetched once per request."""

    def __init__(self, backend: Any, with_stations: bool = False) -> None:
        self.caps: dict[str, RadioCapabilities] = {c.id: c for c in runtime_safe(backend.capabilities, [])}
        self.runtime: dict[str, RadioRuntime] = {r.radio_id: r for r in runtime_safe(backend.runtime, [])}
        self.uplinks = {u.name: u for u in runtime_safe(backend.uplinks, [])}
        self.active_networks = {
            b.network_id for r in self.runtime.values() if r.state == "active" for b in r.bss
        }
        self.clients_per_ifname: Counter[str] = Counter()
        self.ifname_to_network = {b.ifname: b.network_id for r in self.runtime.values() for b in r.bss}
        if with_stations:
            for st in runtime_safe(backend.stations, []):
                self.clients_per_ifname[st.ifname] += 1

    def clients_for_network(self, network_id: str) -> int:
        return sum(
            c for ifn, c in self.clients_per_ifname.items() if self.ifname_to_network.get(ifn) == network_id
        )


def capabilities_out(cap: RadioCapabilities) -> CapabilitiesOut:
    return CapabilitiesOut(
        phy=cap.phy,
        model=cap.model,
        driver=cap.driver,
        ap_supported=cap.ap_supported,
        max_ap_interfaces=cap.max_ap_interfaces,
        bands=[
            BandOut(
                band=b.band,
                widths=list(b.widths),
                standards=list(b.standards),
                usable_channel_count=len(usable_channels(cap, b.band)),
            )
            for b in cap.bands
        ],
        acs_supported=cap.acs_supported,
        dfs_supported=cap.dfs_supported,
        wpa3_supported=cap.wpa3_supported,
        tx_power_settable=cap.tx_power_settable,
        tx_power_min_dbm=cap.tx_power_min_dbm,
        tx_power_max_dbm=cap.tx_power_max_dbm,
    )


def radio_out(radio: Radio, live: LiveData) -> RadioOut:
    cap = live.caps.get(radio.id)
    rt = live.runtime.get(radio.id)
    nets = radio.networks
    return RadioOut(
        id=radio.id,
        name=radio.name,
        position=radio.position,
        ifname=(cap.ifname if cap is not None else "") or radio.ifname,
        enabled=radio.enabled,
        band=radio.band,  # type: ignore[arg-type]
        channel=radio.channel,
        width=radio.width,
        tx_power_dbm=radio.tx_power_dbm,
        present=cap is not None,
        capabilities=capabilities_out(cap) if cap else None,
        limitations=cap.limitations() if cap else ["This radio is currently not present in the system."],
        runtime=RuntimeOut(state=rt.state, channel=rt.channel, message=rt.message)
        if rt
        else RuntimeOut(state="missing" if cap is None else "off"),
        network_count=len(nets),
        enabled_network_count=sum(1 for n in nets if n.enabled),
    )


def channels_out(cap: RadioCapabilities, band: str) -> list[ChannelOut]:
    bcap = cap.band(band)
    if bcap is None:
        return []
    usable = {c.number for c in usable_channels(cap, band)}
    out = []
    for ch in bcap.channels:
        reason = ""
        if ch.disabled:
            reason = "Disabled (regulatory domain)."
        elif ch.radar and not cap.dfs_supported:
            reason = "DFS channel; radar detection not supported by this radio."
        elif ch.no_ir and not ch.radar:
            reason = "Access point operation not permitted (no-IR)."
        widths = []
        if ch.number in usable:
            widths.append(20)
            if 40 in bcap.widths and ht40_secondary(band, ch.number, usable) is not None:
                widths.append(40)
            block = vht80_block(ch.number) if band == "5g" else None
            if 80 in bcap.widths and block and all(c in usable for c in block):
                widths.append(80)
        out.append(
            ChannelOut(
                number=ch.number,
                freq_mhz=ch.freq_mhz,
                max_power_dbm=ch.max_power_dbm,
                usable=ch.number in usable,
                dfs=ch.radar,
                reason=reason,
                widths=widths,
            )
        )
    return out


def network_out(net: Network, live: LiveData | None = None) -> NetworkOut:
    status, clients = "not_applied", 0
    if live is not None:
        status = (
            "active" if net.id in live.active_networks else ("inactive" if not net.enabled else "not_active")
        )
        clients = live.clients_for_network(net.id)
    return NetworkOut(
        id=net.id,
        ssid=net.ssid,
        enabled=net.enabled,
        security=net.security,  # type: ignore[arg-type]
        hidden=net.hidden,
        radio_id=net.radio_id,
        uplink_id=net.uplink_id,
        position=net.position,
        created_at=net.created_at,
        updated_at=net.updated_at,
        status=status,
        client_count=clients,
    )


def uplinks_out(db: OrmSession, live: LiveData) -> list[UplinkOut]:
    counts = Counter(n.uplink_id for n in db.scalars(select(Network)))
    out = []
    for up in db.scalars(select(Uplink).order_by(Uplink.id)):
        info = live.uplinks.get(up.id)
        out.append(
            UplinkOut(
                id=up.id,
                label=up.label,
                present=info is not None,
                up=bool(info and info.up),
                mac=info.mac if info else "",
                addresses=list(info.addresses) if info else [],
                is_management=bool(info and info.is_management),
                bridge=bridge_name(up.id),
                network_count=counts.get(up.id, 0),
            )
        )
    return out
