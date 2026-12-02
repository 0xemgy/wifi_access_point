"""Dashboard status, system information, audit log, health check and mock-only controls."""

from __future__ import annotations

import platform
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from wap import __version__
from wap.api.deps import Admin, Ctx, Db, api_error
from wap.api.schemas import FaultsUpdate
from wap.context import AppContext
from wap.db.models import AuditEvent, Network, Radio
from wap.services.config import latest_revision, runtime_safe

router = APIRouter(tags=["status"])
mock_router = APIRouter(prefix="/mock", tags=["mock"])


def wifi_state(ctx: AppContext, db: OrmSession) -> dict[str, Any]:
    """Overall WiFi state derived from the last applied configuration and the live runtime."""
    applied = latest_revision(db)
    expected: set[str] = set()
    if applied is not None:
        enabled_nets = {n["radio_id"] for n in applied.snapshot["networks"] if n["enabled"]}
        expected = {r["id"] for r in applied.snapshot["radios"] if r["enabled"] and r["id"] in enabled_nets}
    runtime = {r.radio_id: r for r in runtime_safe(ctx.backend.runtime, [])}
    states = [runtime[r].state if r in runtime else "missing" for r in expected]
    if not expected:
        overall = "off"
    elif all(s == "active" for s in states):
        overall = "active"
    elif any(s == "active" for s in states):
        overall = "partial"
    elif all(s in ("dfs_wait", "starting") for s in states):
        overall = "starting"
    else:
        overall = "unavailable"
    return {
        "state": overall,
        "radios": {rid: (runtime[rid].state if rid in runtime else "missing") for rid in expected},
    }


@router.get("/healthz")
def healthz(ctx: Ctx) -> dict[str, bool]:
    """Public. `simulated` lets the login page show the mock-mode warning before anyone logs in."""
    return {"ok": True, "simulated": ctx.settings.is_mock}


@router.get("/status")
def status(_: Admin, ctx: Ctx, db: Db) -> dict[str, Any]:
    backend = ctx.backend
    runtime = runtime_safe(backend.runtime, [])
    uplinks = runtime_safe(backend.uplinks, [])
    stations = runtime_safe(backend.stations, [])
    info = runtime_safe(backend.system_info, None)
    active_bss = [b for r in runtime if r.state == "active" for b in r.bss]
    changes = ctx.apply.changes(db)
    radio_names = {r.id: r.name for r in db.scalars(select(Radio))}
    return {
        "mode": ctx.settings.mode,
        "simulated": ctx.settings.is_mock,
        "version": __version__,
        "wifi": wifi_state(ctx, db),
        "apply": ctx.apply.status.to_dict(),
        "unapplied_changes": len(changes),
        "networks": {
            "total": db.scalar(select(func.count()).select_from(Network)) or 0,
            "enabled": db.scalar(select(func.count()).select_from(Network).where(Network.enabled.is_(True)))
            or 0,
            "active": len(active_bss),
        },
        "clients": len(stations),
        "radios": [
            {
                "id": r.radio_id,
                "state": r.state,
                "channel": r.channel,
                "message": r.message,
                "name": radio_names.get(r.radio_id, r.radio_id),
            }
            for r in runtime
        ],
        "uplinks": [{"id": u.name, "up": u.up, "is_management": u.is_management} for u in uplinks],
        "system": {"hostname": info.hostname, "uptime_seconds": info.uptime_seconds} if info else None,
    }


@router.get("/system/info")
def system_info(_: Admin, ctx: Ctx) -> dict[str, Any]:
    info = ctx.backend.system_info()
    caps = runtime_safe(ctx.backend.capabilities, [])
    return {
        "hostname": info.hostname,
        "os_name": info.os_name,
        "kernel": info.kernel,
        "hostapd_version": info.hostapd_version,
        "uptime_seconds": info.uptime_seconds,
        "simulated": info.simulated,
        "mode": ctx.settings.mode,
        "app_version": __version__,
        "python_version": platform.python_version(),
        "wifi_hardware": [{"id": c.id, "phy": c.phy, "model": c.model, "driver": c.driver} for c in caps],
    }


@router.get("/system/interfaces")
def system_interfaces(_: Admin, ctx: Ctx) -> list[dict[str, Any]]:
    return [
        {
            "name": i.name,
            "kind": i.kind,
            "mac": i.mac,
            "up": i.up,
            "addresses": list(i.addresses),
            "master": i.master,
        }
        for i in runtime_safe(ctx.backend.interfaces, [])
    ]


@router.get("/system/services")
def system_services(_: Admin, ctx: Ctx) -> list[dict[str, str]]:
    return [
        {"name": s.name, "state": s.state, "detail": s.detail} for s in runtime_safe(ctx.backend.services, [])
    ]


@router.get("/system/regulatory")
def system_regulatory(_: Admin, ctx: Ctx) -> dict[str, Any]:
    reg = ctx.backend.regulatory()
    configured = ctx.settings.country_code
    note = reg.note
    if configured and reg.source == "host" and reg.country not in (configured, ""):
        note = (
            f"The system regulatory domain is '{reg.country}', but '{configured}' is configured for the "
            "access point. Set the regulatory domain on the Proxmox host (see documentation)."
        )
    return {
        "country": reg.country,
        "dfs_region": reg.dfs_region,
        "source": reg.source,
        "configured_country": configured,
        "note": note,
        "changeable_here": False,
    }


@router.get("/audit")
def audit_log(
    _: Admin,
    db: Db,
    limit: int = Query(default=100, ge=1, le=500),
    before: int | None = Query(default=None, ge=1),
) -> list[dict[str, Any]]:
    q = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)
    if before is not None:
        q = q.where(AuditEvent.id < before)
    return [
        {
            "id": e.id,
            "ts": e.ts,
            "username": e.username,
            "action": e.action,
            "target": e.target,
            "result": e.result,
            "client_ip": e.client_ip,
            "details": e.details,
        }
        for e in db.scalars(q)
    ]


# --------------------------------------------------------------------------- mock-only


@mock_router.get("/faults")
def get_faults(_: Admin, ctx: Ctx) -> dict[str, Any]:
    faults = getattr(ctx.backend, "faults", None)
    if faults is None:
        api_error(404, "not_found", "Not available.")
    return dict(vars(faults))


@mock_router.put("/faults")
def set_faults(body: FaultsUpdate, _: Admin, ctx: Ctx) -> dict[str, Any]:
    faults = getattr(ctx.backend, "faults", None)
    if faults is None:
        api_error(404, "not_found", "Not available.")
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(faults, k, v)
    return dict(vars(faults))
