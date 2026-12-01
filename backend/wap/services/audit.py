"""Audit log: who changed what and when. Secrets are redacted before storing."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session as OrmSession

from wap.db.models import AuditEvent
from wap.security.redact import redact

log = logging.getLogger("wap.audit")


def record(
    db: OrmSession,
    action: str,
    *,
    username: str = "",
    target: str = "",
    details: dict[str, Any] | None = None,
    result: str = "ok",
    client_ip: str = "",
) -> AuditEvent:
    safe = redact(details or {})
    event = AuditEvent(
        username=username,
        action=action,
        target=target[:128],
        details=safe,
        result=result,
        client_ip=client_ip,
    )
    db.add(event)
    log.info("audit action=%s user=%s target=%s result=%s details=%s", action, username, target, result, safe)
    return event
