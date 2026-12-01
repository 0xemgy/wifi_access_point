"""Synchronises detected hardware (radios, uplinks) into the working copy."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from wap.backends.base import WifiBackend
from wap.core.models import RadioCapabilities, usable_channels
from wap.db.models import Radio, Uplink


def default_band(cap: RadioCapabilities) -> str:
    for band in ("5g", "2g"):
        if usable_channels(cap, band):
            return band
    return cap.bands[0].band if cap.bands else "2g"


def default_channel(cap: RadioCapabilities, band: str) -> int:
    if cap.acs_supported:
        return 0
    usable = [c.number for c in usable_channels(cap, band) if not c.radar]
    if not usable:
        return 0
    for preferred in (6, 36, 1):
        if preferred in usable:
            return preferred
    return usable[0]


def sync_hardware(db: OrmSession, backend: WifiBackend) -> None:
    """Create working-copy rows for newly detected radios and uplinks. Never deletes rows."""
    existing = {r.id: r for r in db.scalars(select(Radio))}
    max_pos = db.scalar(select(func.max(Radio.position)))
    next_pos = 0 if max_pos is None else max_pos + 1
    for cap in backend.capabilities():
        radio = existing.get(cap.id)
        if radio is None:
            band = default_band(cap)
            radio = Radio(
                id=cap.id,
                name=cap.model[:64],
                position=next_pos,
                enabled=cap.ap_supported,
                band=band,
                channel=default_channel(cap, band),
                width=20,
                tx_power_dbm=None,
            )
            next_pos += 1
            db.add(radio)
        radio.last_seen_phy = cap.phy
        radio.last_seen_model = cap.model[:128]

    known_uplinks = set(db.scalars(select(Uplink.id)))
    for up in backend.uplinks():
        if up.name not in known_uplinks:
            db.add(Uplink(id=up.name, label=up.name))
