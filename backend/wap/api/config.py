"""Configuration workflow and backup endpoints."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import select

from wap.api.deps import Admin, Ctx, Db, api_error, client_ip
from wap.api.schemas import ExportRequest
from wap.api.status import wifi_state
from wap.core.render import RenderError, render_radio
from wap.db.models import ConfigRevision
from wap.services import audit
from wap.services.backup import BackupError, export_backup, import_backup
from wap.services.config import latest_revision
from wap.timeutil import utcnow

router = APIRouter(tags=["config"])

MAX_BACKUP_BYTES = 1024 * 1024


@router.get("/config/changes")
def get_changes(_: Admin, ctx: Ctx, db: Db) -> dict[str, Any]:
    changes = ctx.apply.changes(db)
    result = ctx.apply.validate(db)
    return {
        "changes": changes,
        "issues": [i.to_dict() for i in result.issues],
        "can_apply": result.ok,
        "has_applied_revision": latest_revision(db) is not None,
    }


@router.post("/config/validate")
def validate(_: Admin, ctx: Ctx, db: Db) -> dict[str, Any]:
    result = ctx.apply.validate(db)
    return {"ok": result.ok, "issues": [i.to_dict() for i in result.issues]}


@router.post("/config/apply", status_code=202)
def apply(principal: Admin, request: Request, background: BackgroundTasks, ctx: Ctx) -> dict[str, Any]:
    if not ctx.apply.try_begin():
        api_error(409, "apply_in_progress", "Another apply is already in progress.")
    background.add_task(ctx.apply.run, principal.username, client_ip(request))
    return ctx.apply.status.to_dict()


@router.get("/config/state")
def state(_: Admin, ctx: Ctx, db: Db) -> dict[str, Any]:
    return {**ctx.apply.status.to_dict(), "wifi": wifi_state(ctx, db)}


@router.post("/config/discard")
def discard(principal: Admin, request: Request, ctx: Ctx, db: Db) -> dict[str, str]:
    if not ctx.apply.discard(db):
        api_error(409, "nothing_applied", "There is no applied configuration to return to yet.")
    audit.record(db, "config.discard", username=principal.username, client_ip=client_ip(request))
    db.commit()
    return {"message": "Unapplied changes were discarded."}


@router.get("/config/revisions")
def revisions(_: Admin, db: Db) -> list[dict[str, Any]]:
    rows = db.scalars(select(ConfigRevision).order_by(ConfigRevision.id.desc()).limit(100)).all()
    return [
        {
            "id": r.id,
            "created_at": r.created_at,
            "created_by": r.created_by,
            "state": r.state,
            "message": r.message,
            "network_count": len(r.snapshot.get("networks", [])),
        }
        for r in rows
    ]


@router.post("/config/revisions/{revision_id}/restore")
def restore_revision(
    revision_id: int, principal: Admin, request: Request, ctx: Ctx, db: Db
) -> dict[str, str]:
    if not ctx.apply.restore_revision(db, revision_id):
        api_error(404, "not_found", "Revision not found.")
    audit.record(
        db,
        "config.restore_revision",
        username=principal.username,
        target=f"revision {revision_id}",
        client_ip=client_ip(request),
    )
    db.commit()
    return {"message": f"Revision {revision_id} loaded. Review and apply it to activate."}


@router.get("/config/preview")
def preview(_: Admin, ctx: Ctx, db: Db) -> list[dict[str, Any]]:
    """Rendered hostapd configuration of the working copy (passphrases masked)."""
    _snapshot, desired = ctx.apply.desired_from_working_copy(db)
    caps = {c.id: c for c in ctx.backend.capabilities()}
    out = []
    for radio in desired.radios:
        if not radio.enabled or not radio.networks:
            continue
        cap = caps.get(radio.radio_id)
        if cap is not None:  # the helper uses the card's own interface (ADR-007)
            radio = replace(radio, base_ifname=cap.ifname)
        item: dict[str, Any] = {
            "radio_id": radio.radio_id,
            "ifname": radio.base,
            "config": None,
            "error": None,
        }
        try:
            if cap is None:
                raise RenderError("radio not present")
            item["config"] = render_radio(radio, cap, desired.country_code, mask_secrets=True)
        except RenderError as exc:
            item["error"] = str(exc)
        out.append(item)
    return out


# --------------------------------------------------------------------------- backup


@router.post("/backup/export")
def export(body: ExportRequest, principal: Admin, request: Request, ctx: Ctx, db: Db) -> JSONResponse:
    document = export_backup(db, ctx.secrets, body.password)
    audit.record(db, "backup.export", username=principal.username, client_ip=client_ip(request))
    db.commit()
    filename = f"wap-backup-{utcnow():%Y%m%d-%H%M%S}.json"
    return JSONResponse(document, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/backup/import")
async def import_(
    principal: Admin,
    request: Request,
    ctx: Ctx,
    db: Db,
    file: UploadFile = File(...),
    password: str = Form(..., max_length=256),
) -> dict[str, Any]:
    raw = await file.read(MAX_BACKUP_BYTES + 1)
    if len(raw) > MAX_BACKUP_BYTES:
        api_error(413, "file_too_large", "Backup file is too large.")
    try:
        document = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        api_error(400, "invalid_backup", "Not a valid backup file.")
    try:
        counts = import_backup(db, ctx.secrets, document, password)
    except BackupError as exc:
        db.rollback()
        audit.record(
            db,
            "backup.import",
            username=principal.username,
            result="failed",
            client_ip=client_ip(request),
            details={"reason": str(exc)},
        )
        db.commit()
        api_error(400, "invalid_backup", str(exc))
    audit.record(
        db, "backup.import", username=principal.username, client_ip=client_ip(request), details=counts
    )
    db.commit()
    return {"message": "Backup loaded. Review the changes and apply them to activate.", **counts}
