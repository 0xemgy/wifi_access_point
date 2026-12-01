"""Radios, networks (SSIDs), uplinks (network connections) and connected clients."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from wap.api.deps import Admin, Ctx, Db, api_error, client_ip
from wap.api.schemas import (
    MAC_PATTERN,
    ChannelOut,
    NetworkCreate,
    NetworkOut,
    NetworkUpdate,
    PassphraseUpdate,
    RadioOut,
    RadioUpdate,
    UplinkOut,
    UplinkUpdate,
)
from wap.api.views import LiveData, channels_out, network_out, radio_out, uplinks_out
from wap.core.models import ValidationResult
from wap.core.validate import validate_radio_settings
from wap.db.models import Network, Radio, Uplink
from wap.services import audit
from wap.services.clients import list_clients
from wap.services.config import runtime_safe
from wap.services.inventory import default_channel, sync_hardware

router = APIRouter(tags=["wifi"])


def _sync(ctx: Any, db: Any) -> None:
    try:
        sync_hardware(db, ctx.backend)
        db.commit()
    except Exception:  # noqa: BLE001 - hardware detection must not break listing
        db.rollback()


# --------------------------------------------------------------------------- radios


@router.get("/radios", response_model=list[RadioOut])
def list_radios(_: Admin, ctx: Ctx, db: Db) -> list[RadioOut]:
    _sync(ctx, db)
    live = LiveData(ctx.backend)
    return [radio_out(r, live) for r in db.scalars(select(Radio).order_by(Radio.position))]


@router.get("/radios/{radio_id}", response_model=RadioOut)
def get_radio(radio_id: str, _: Admin, ctx: Ctx, db: Db) -> RadioOut:
    radio = db.get(Radio, radio_id)
    if radio is None:
        api_error(404, "not_found", "Radio not found.")
    return radio_out(radio, LiveData(ctx.backend))


@router.get("/radios/{radio_id}/channels", response_model=list[ChannelOut])
def radio_channels(
    radio_id: str, _: Admin, ctx: Ctx, band: str = Query(pattern="^(2g|5g)$")
) -> list[ChannelOut]:
    cap = LiveData(ctx.backend).caps.get(radio_id)
    if cap is None:
        api_error(404, "not_found", "Radio not present.")
    return channels_out(cap, band)


@router.patch("/radios/{radio_id}", response_model=RadioOut)
def update_radio(
    radio_id: str, body: RadioUpdate, principal: Admin, request: Request, ctx: Ctx, db: Db
) -> RadioOut:
    radio = db.get(Radio, radio_id)
    if radio is None:
        api_error(404, "not_found", "Radio not found.")
    live = LiveData(ctx.backend)
    cap = live.caps.get(radio_id)
    changes = body.model_dump(exclude_unset=True)
    if "band" in changes and changes["band"] != radio.band and "channel" not in changes:
        changes["channel"] = default_channel(cap, changes["band"]) if cap else 0
        if "width" not in changes:
            changes["width"] = 20
    new = {f: changes.get(f, getattr(radio, f)) for f in ("band", "channel", "width", "tx_power_dbm")}
    if cap is not None and any(f in changes for f in new):
        res = ValidationResult()
        validate_radio_settings(
            res, f"radios/{radio_id}", new["band"], new["channel"], new["width"], new["tx_power_dbm"], cap
        )
        if not res.ok:
            api_error(
                422, "unsupported_setting", res.errors[0].message, issues=[i.to_dict() for i in res.errors]
            )
    for f, v in changes.items():
        setattr(radio, f, v)
    audit.record(
        db,
        "radio.update",
        username=principal.username,
        target=radio.name,
        details={"changes": changes},
        client_ip=client_ip(request),
    )
    db.commit()
    return radio_out(radio, live)


# --------------------------------------------------------------------------- networks


def _check_refs(db: Any, radio_id: str | None, uplink_id: str | None) -> None:
    if radio_id is not None and db.get(Radio, radio_id) is None:
        api_error(422, "radio_unknown", "Unknown radio.")
    if uplink_id is not None and db.get(Uplink, uplink_id) is None:
        api_error(422, "uplink_unknown", "Unknown network connection.")


def _next_position(db: Any, radio_id: str) -> int:
    current = db.scalar(select(func.max(Network.position)).where(Network.radio_id == radio_id))
    return 0 if current is None else current + 1


@router.get("/networks", response_model=list[NetworkOut])
def list_networks(_: Admin, ctx: Ctx, db: Db) -> list[NetworkOut]:
    live = LiveData(ctx.backend, with_stations=True)
    nets = db.scalars(select(Network).join(Radio).order_by(Radio.position, Network.position)).all()
    return [network_out(n, live) for n in nets]


@router.get("/networks/{network_id}", response_model=NetworkOut)
def get_network(network_id: str, _: Admin, ctx: Ctx, db: Db) -> NetworkOut:
    net = db.get(Network, network_id)
    if net is None:
        api_error(404, "not_found", "Network not found.")
    return network_out(net, LiveData(ctx.backend, with_stations=True))


@router.post("/networks", response_model=NetworkOut, status_code=201)
def create_network(body: NetworkCreate, principal: Admin, request: Request, ctx: Ctx, db: Db) -> NetworkOut:
    _check_refs(db, body.radio_id, body.uplink_id)
    if (db.scalar(select(func.count()).select_from(Network)) or 0) >= 256:
        api_error(422, "too_many_networks", "Too many networks.")
    net = Network(
        ssid=body.ssid,
        enabled=body.enabled,
        security=body.security,
        hidden=body.hidden,
        passphrase_enc=ctx.secrets.encrypt(body.passphrase),
        radio_id=body.radio_id,
        uplink_id=body.uplink_id,
        position=_next_position(db, body.radio_id),
    )
    db.add(net)
    db.flush()
    audit.record(
        db,
        "network.create",
        username=principal.username,
        target=net.ssid,
        client_ip=client_ip(request),
        details={
            "id": net.id,
            "radio_id": net.radio_id,
            "uplink_id": net.uplink_id,
            "security": net.security,
            "enabled": net.enabled,
        },
    )
    db.commit()
    return network_out(net)


@router.patch("/networks/{network_id}", response_model=NetworkOut)
def update_network(
    network_id: str, body: NetworkUpdate, principal: Admin, request: Request, ctx: Ctx, db: Db
) -> NetworkOut:
    net = db.get(Network, network_id)
    if net is None:
        api_error(404, "not_found", "Network not found.")
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    _check_refs(db, changes.get("radio_id"), changes.get("uplink_id"))
    if "radio_id" in changes and changes["radio_id"] != net.radio_id:
        net.position = _next_position(db, changes["radio_id"])
    for f, v in changes.items():
        setattr(net, f, v)
    audit.record(
        db,
        "network.update",
        username=principal.username,
        target=net.ssid,
        details={"id": net.id, "changes": changes},
        client_ip=client_ip(request),
    )
    db.commit()
    return network_out(net, LiveData(ctx.backend))


@router.put("/networks/{network_id}/passphrase", status_code=204, response_model=None)
def set_passphrase(
    network_id: str, body: PassphraseUpdate, principal: Admin, request: Request, ctx: Ctx, db: Db
) -> None:
    net = db.get(Network, network_id)
    if net is None:
        api_error(404, "not_found", "Network not found.")
    net.passphrase_enc = ctx.secrets.encrypt(body.passphrase)
    audit.record(
        db,
        "network.passphrase_change",
        username=principal.username,
        target=net.ssid,
        details={"id": net.id},
        client_ip=client_ip(request),
    )
    db.commit()


@router.delete("/networks/{network_id}", status_code=204, response_model=None)
def delete_network(network_id: str, principal: Admin, request: Request, db: Db) -> None:
    net = db.get(Network, network_id)
    if net is None:
        api_error(404, "not_found", "Network not found.")
    db.delete(net)
    audit.record(
        db,
        "network.delete",
        username=principal.username,
        target=net.ssid,
        details={"id": network_id},
        client_ip=client_ip(request),
    )
    db.commit()


# --------------------------------------------------------------------------- uplinks


@router.get("/uplinks", response_model=list[UplinkOut])
def list_uplinks(_: Admin, ctx: Ctx, db: Db) -> list[UplinkOut]:
    _sync(ctx, db)
    return uplinks_out(db, LiveData(ctx.backend))


@router.patch("/uplinks/{uplink_id}", response_model=UplinkOut)
def update_uplink(
    uplink_id: str, body: UplinkUpdate, principal: Admin, request: Request, ctx: Ctx, db: Db
) -> UplinkOut:
    up = db.get(Uplink, uplink_id)
    if up is None:
        api_error(404, "not_found", "Network connection not found.")
    up.label = body.label
    audit.record(
        db,
        "uplink.update",
        username=principal.username,
        target=uplink_id,
        details={"label": body.label},
        client_ip=client_ip(request),
    )
    db.commit()
    return next(u for u in uplinks_out(db, LiveData(ctx.backend)) if u.id == uplink_id)


# --------------------------------------------------------------------------- clients


@router.get("/clients")
def clients(
    _: Admin,
    ctx: Ctx,
    db: Db,
    network: str | None = Query(default=None, max_length=36),
    radio: str | None = Query(default=None, pattern=MAC_PATTERN),
) -> list[dict[str, Any]]:
    return runtime_safe(lambda: list_clients(db, ctx.backend, network_id=network, radio_id=radio), [])
