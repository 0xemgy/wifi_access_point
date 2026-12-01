"""FastAPI application factory."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from wap import __version__
from wap.api import auth, config, status, wifi
from wap.api.deps import SAFE_METHODS
from wap.backends.base import BackendError, WifiBackend
from wap.context import AppContext
from wap.db.database import Database
from wap.db.models import User
from wap.logging_setup import setup_logging
from wap.security.crypto import SecretBox
from wap.security.passwords import PasswordService
from wap.services.inventory import sync_hardware
from wap.settings import Settings, load_settings

log = logging.getLogger("wap")

API_PREFIX = "/api/v1"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def build_backend(settings: Settings) -> WifiBackend:
    if settings.is_mock:
        from wap.backends.mock import MockBackend, load_profile

        return MockBackend(load_profile(settings.mock_profile))
    from wap.backends.linux import LinuxBackend

    return LinuxBackend(settings)


def create_app(settings: Settings | None = None, backend: WifiBackend | None = None) -> FastAPI:
    settings = settings or load_settings()
    setup_logging()
    db = Database(settings.database_url)
    db.migrate()
    if settings.secret_key_file is None:  # set by Settings.__post_init__
        raise ValueError("secret_key_file is not configured")
    ctx = AppContext(
        settings=settings,
        db=db,
        backend=backend or build_backend(settings),
        secrets=SecretBox.from_file(settings.secret_key_file),
        passwords=PasswordService(
            settings.argon2_time_cost, settings.argon2_memory_kib, settings.argon2_parallelism
        ),
    )
    _initialise(ctx)

    app = FastAPI(
        title="WiFi Access Point",
        version=__version__,
        docs_url="/api/docs" if settings.is_mock else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.is_mock else None,
    )
    app.state.ctx = ctx
    for module in (auth, wifi, config, status):
        app.include_router(module.router, prefix=API_PREFIX)
    if settings.is_mock:
        app.include_router(status.mock_router, prefix=API_PREFIX)

    _install_handlers(app, settings)
    if settings.frontend_dist:
        _mount_frontend(app, settings.frontend_dist)
    return app


def _initialise(ctx: AppContext) -> None:
    with ctx.db.transaction() as s:
        try:
            sync_hardware(s, ctx.backend)
        except BackendError as exc:
            log.error("hardware detection failed: %s", exc)
        has_user = (s.scalar(select(func.count()).select_from(User)) or 0) > 0
        if not has_user and ctx.settings.is_mock:
            ctx.auth.create_user(s, "admin", ctx.settings.mock_admin_password, must_change=False)
            log.warning(
                "MOCK MODE: created user 'admin' with the configured mock password (default 'admin')."
            )
        elif not has_user:
            log.warning("No admin user exists yet. Create one with: wap-admin init-admin")
    if ctx.settings.is_mock:
        ctx.apply.restore_on_startup()
    else:  # the helper may still be starting (boot): retry in the background
        threading.Thread(
            target=ctx.apply.restore_on_startup, kwargs={"wait_seconds": 120.0}, name="restore", daemon=True
        ).start()


def _install_handlers(app: FastAPI, settings: Settings) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Do not echo submitted values back (they could contain passphrases).
        fields = [
            {
                "path": ".".join(str(p) for p in e.get("loc", ()) if p != "body"),
                "message": str(e.get("msg", "invalid")).removeprefix("Value error, "),
            }
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "invalid_input",
                    "message": fields[0]["message"] if fields else "Invalid input.",
                    "fields": fields,
                }
            },
        )

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": {"code": "origin_rejected", "message": "Cross-origin request rejected."}
                    },
                )
            length = request.headers.get("content-length")
            try:
                too_large = length is not None and int(length) > settings.max_body_bytes
            except ValueError:
                return JSONResponse(
                    status_code=400, content={"detail": {"code": "bad_request", "message": "Bad request."}}
                )
            if too_large:
                return JSONResponse(
                    status_code=413,
                    content={"detail": {"code": "too_large", "message": "Request too large."}},
                )
        response: Response = await call_next(request)
        h = response.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if not request.url.path.startswith("/api/docs"):
            h["Content-Security-Policy"] = CSP
        if request.url.path.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        if settings.tls_cert:
            h["Strict-Transport-Security"] = "max-age=31536000"
        return response


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    dist = dist.resolve()
    index = dist / "index.html"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if path.startswith("api/"):
            return JSONResponse(
                status_code=404, content={"detail": {"code": "not_found", "message": "Not found."}}
            )
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return JSONResponse(
            status_code=404, content={"detail": {"code": "not_found", "message": "Not found."}}
        )


def app_factory() -> FastAPI:
    """Entry point for `uvicorn --factory wap.main:app_factory`."""
    return create_app()
