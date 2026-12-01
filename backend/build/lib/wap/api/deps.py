"""Shared FastAPI dependencies: context, DB session, authentication, CSRF."""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any, NoReturn

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session as OrmSession

from wap.context import AppContext
from wap.db.models import Session, User

SESSION_COOKIE = "wap_session"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def api_error(
    status: int, code: str, message: str, headers: dict[str, str] | None = None, **extra: Any
) -> NoReturn:
    raise HTTPException(
        status_code=status, detail={"code": code, "message": message, **extra}, headers=headers
    )


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx  # type: ignore[no-any-return]


def get_db(ctx: Annotated[AppContext, Depends(get_ctx)]) -> Iterator[OrmSession]:
    with ctx.db.session() as s:
        yield s


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


@dataclass
class Principal:
    session: Session
    user: User

    @property
    def username(self) -> str:
        return self.user.username


def current_principal(
    request: Request,
    ctx: Annotated[AppContext, Depends(get_ctx)],
    db: Annotated[OrmSession, Depends(get_db)],
) -> Principal:
    s = ctx.auth.resolve(db, request.cookies.get(SESSION_COOKIE))
    db.commit()  # persist last-seen updates and removal of expired sessions
    if s is None:
        api_error(401, "not_authenticated", "Please log in.")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not hmac.compare_digest(sent, s.csrf_token):
            api_error(403, "csrf_failed", "Missing or invalid CSRF token. Reload the page.")
    return Principal(s, s.user)


def require_admin(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
    if principal.user.must_change_password:
        api_error(403, "password_change_required", "You must change your password first.")
    return principal


Ctx = Annotated[AppContext, Depends(get_ctx)]
Db = Annotated[OrmSession, Depends(get_db)]
Admin = Annotated[Principal, Depends(require_admin)]
AnyUser = Annotated[Principal, Depends(current_principal)]
