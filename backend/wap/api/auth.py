"""Authentication endpoints: login, logout, session info, password change, session management."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from sqlalchemy import delete, select

from wap.api.deps import SESSION_COOKIE, Admin, AnyUser, Ctx, Db, api_error, client_ip
from wap.api.schemas import LoginRequest, PasswordChangeRequest, SessionInfo, SessionListItem
from wap.context import AppContext
from wap.db.models import Session
from wap.services import audit
from wap.services.auth import LoginFailed, LoginLocked, NewSession, PasswordChangeError

router = APIRouter(prefix="/auth", tags=["auth"])


def _session_info(ctx: AppContext, s: Session) -> SessionInfo:
    return SessionInfo(
        username=s.user.username,
        csrf_token=s.csrf_token,
        must_change_password=s.user.must_change_password,
        expires_at=ctx.auth.expires_at(s),
        idle_timeout_minutes=ctx.settings.session_idle_minutes,
        mode=ctx.settings.mode,
    )


def _set_cookie(ctx: AppContext, response: Response, new: NewSession) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        new.token,
        httponly=True,
        secure=bool(ctx.settings.cookie_secure),
        samesite="strict",
        path="/",
        max_age=ctx.settings.session_absolute_hours * 3600,
    )


@router.post("/login", response_model=SessionInfo)
def login(body: LoginRequest, request: Request, response: Response, ctx: Ctx, db: Db) -> SessionInfo:
    ip = client_ip(request)
    try:
        new = ctx.auth.login(db, body.username, body.password, ip, request.headers.get("user-agent", ""))
    except LoginLocked as exc:
        audit.record(db, "auth.login", username=body.username[:64], result="locked", client_ip=ip)
        db.commit()
        api_error(
            429,
            "login_locked",
            "Too many failed attempts. Try again later.",
            headers={"Retry-After": str(exc.retry_after)},
            retry_after=exc.retry_after,
        )
    except LoginFailed:
        audit.record(db, "auth.login", username=body.username[:64], result="failed", client_ip=ip)
        db.commit()
        api_error(401, "invalid_credentials", "Invalid username or password.")
    audit.record(db, "auth.login", username=new.session.user.username, client_ip=ip)
    db.commit()
    _set_cookie(ctx, response, new)
    return _session_info(ctx, new.session)


@router.post("/logout", response_model=None, status_code=204)
def logout(principal: AnyUser, request: Request, response: Response, ctx: Ctx, db: Db) -> None:
    db.execute(delete(Session).where(Session.token_hash == principal.session.token_hash))
    audit.record(db, "auth.logout", username=principal.username, client_ip=client_ip(request))
    db.commit()
    response.delete_cookie(
        SESSION_COOKIE, path="/", secure=bool(ctx.settings.cookie_secure), httponly=True, samesite="strict"
    )


@router.get("/session", response_model=SessionInfo)
def session_info(principal: AnyUser, ctx: Ctx) -> SessionInfo:
    return _session_info(ctx, principal.session)


@router.post("/password", response_model=SessionInfo)
def change_password(
    body: PasswordChangeRequest, principal: AnyUser, request: Request, response: Response, ctx: Ctx, db: Db
) -> SessionInfo:
    ip = client_ip(request)
    current = db.get(Session, principal.session.token_hash)
    if current is None:
        api_error(401, "not_authenticated", "Please log in.")
    try:
        new = ctx.auth.change_password(
            db, current, body.current_password, body.new_password, ip, request.headers.get("user-agent", "")
        )
    except PasswordChangeError as exc:
        db.rollback()
        audit.record(db, "auth.password_change", username=principal.username, result="failed", client_ip=ip)
        db.commit()
        api_error(400, "password_change_failed", str(exc))
    audit.record(
        db,
        "auth.password_change",
        username=principal.username,
        client_ip=ip,
        details={"note": "all sessions were signed out"},
    )
    db.commit()
    _set_cookie(ctx, response, new)
    return _session_info(ctx, new.session)


@router.get("/sessions", response_model=list[SessionListItem])
def list_sessions(principal: Admin, db: Db) -> list[SessionListItem]:
    rows = db.scalars(
        select(Session).where(Session.user_id == principal.user.id).order_by(Session.last_seen_at.desc())
    ).all()
    return [
        SessionListItem(
            id=s.public_id,
            created_at=s.created_at,
            last_seen_at=s.last_seen_at,
            client_ip=s.client_ip,
            user_agent=s.user_agent,
            current=s.token_hash == principal.session.token_hash,
        )
        for s in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204, response_model=None)
def revoke_session(session_id: str, principal: Admin, request: Request, db: Db) -> None:
    s = db.scalar(
        select(Session).where(Session.public_id == session_id, Session.user_id == principal.user.id)
    )
    if s is None:
        api_error(404, "not_found", "Session not found.")
    db.delete(s)
    audit.record(
        db,
        "auth.session_revoke",
        username=principal.username,
        target=session_id,
        client_ip=client_ip(request),
    )
    db.commit()
