"""Connected WiFi clients: hostapd/station data joined with the neighbor table and the configuration."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from wap.backends.base import WifiBackend
from wap.db.models import Radio, Uplink


def list_clients(
    db: OrmSession, backend: WifiBackend, network_id: str | None = None, radio_id: str | None = None
) -> list[dict[str, Any]]:
    bss_map: dict[str, tuple[str, Any]] = {}
    for rt in backend.runtime():
        for bss in rt.bss:
            bss_map[bss.ifname] = (rt.radio_id, bss)
    ip_by_mac: dict[str, str] = {}
    for n in backend.neighbors():
        # Prefer IPv4 for display, keep the first address otherwise.
        mac = n.mac.lower()
        if mac not in ip_by_mac or (":" in ip_by_mac[mac] and ":" not in n.ip):
            ip_by_mac[mac] = n.ip
    radio_names = {r.id: r.name for r in db.scalars(select(Radio))}
    uplink_labels = {u.id: u.label for u in db.scalars(select(Uplink))}

    out = []
    for st in backend.stations():
        entry = bss_map.get(st.ifname)
        if entry is None:
            continue
        rid, bss = entry
        if network_id and bss.network_id != network_id:
            continue
        if radio_id and rid != radio_id:
            continue
        out.append(
            {
                "mac": st.mac,
                "network_id": bss.network_id,
                "ssid": bss.ssid,
                "radio_id": rid,
                "radio_name": radio_names.get(rid, rid),
                "ifname": st.ifname,
                "uplink": bss.uplink,
                "uplink_label": uplink_labels.get(bss.uplink, bss.uplink),
                "connected_seconds": st.connected_seconds,
                "signal_dbm": st.signal_dbm,
                "rx_bytes": st.rx_bytes,
                "tx_bytes": st.tx_bytes,
                "ip": ip_by_mac.get(st.mac.lower()),
            }
        )
    out.sort(key=lambda c: (c["ssid"], c["mac"]))
    return out
