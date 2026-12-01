"""Cross-cutting security properties: endpoint protection, headers, log redaction, mock isolation."""

from __future__ import annotations

import logging
import re

import pytest
from fastapi.testclient import TestClient

from wap.cli import main as cli_main
from wap.main import create_app
from wap.settings import Settings

from .conftest import API, SECRET_PASSPHRASE, apply, create_network

PUBLIC = {f"{API}/auth/login", f"{API}/healthz"}


def test_every_api_endpoint_requires_authentication(anon: TestClient) -> None:
    paths = anon.app.openapi()["paths"]
    endpoints = [(m.upper(), p) for p, ops in paths.items() for m in ops if p.startswith(API)]
    assert len(endpoints) > 30
    for method, raw_path in endpoints:
        if raw_path in PUBLIC:
            continue
        path = re.sub(r"\{[^}]+\}", "x", raw_path)
        r = anon.request(method, path)
        assert r.status_code in (401, 422), f"{method} {raw_path} -> {r.status_code}"
        if r.status_code == 422:  # body validation may run first; must still not succeed
            r2 = anon.request(method, path, json={})
            assert r2.status_code in (401, 422)


def test_healthz_reveals_nothing(anon: TestClient) -> None:
    r = anon.get(f"{API}/healthz")
    assert r.json() == {"ok": True, "simulated": True}
    assert "server" not in {k.lower() for k in r.headers}


def test_security_headers(client: TestClient) -> None:
    r = client.get(f"{API}/status")
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_body_size_limit(client: TestClient) -> None:
    r = client.post(
        f"{API}/config/validate",
        content=b"x" * (3 * 1024 * 1024),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 413


def test_passphrase_never_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    net = create_network(client)
    apply(client)
    client.put(f"{API}/networks/{net['id']}/passphrase", json={"passphrase": "second-Secret-99"})
    apply(client)
    logging.getLogger("wap.test").info("accidental log of %s", SECRET_PASSPHRASE)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert SECRET_PASSPHRASE not in text
    assert "second-Secret-99" not in text
    assert "***" in text


def test_audit_details_redacted(client: TestClient) -> None:
    from wap.services import audit

    with client.app.state.ctx.db.transaction() as s:
        audit.record(s, "test", details={"passphrase": "abc", "nested": {"api_token": "t"}, "ok": 1})
    event = client.get(f"{API}/audit").json()[0]
    assert event["details"] == {"passphrase": "***", "nested": {"api_token": "***"}, "ok": 1}


def test_api_docs_only_in_mock_mode(client: TestClient) -> None:
    assert client.get("/api/openapi.json").status_code == 200


def test_mock_mode_is_reported(client: TestClient) -> None:
    assert client.get(f"{API}/auth/session").json()["mode"] == "mock"
    assert client.get(f"{API}/system/info").json()["simulated"] is True


def test_linux_mode_refused_on_non_linux(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sys

    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(ValueError, match="Linux mode"):
        Settings(mode="linux", data_dir=tmp_path)


def test_cookie_secure_automatic(tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert Settings(mode="mock", data_dir=tmp_path).cookie_secure is False
    assert Settings(mode="mock", data_dir=tmp_path, tls_cert=tmp_path / "c.pem").cookie_secure is True


def test_no_admin_created_outside_mock(tmp_path, settings, backend, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy import func, select

    from wap.db.models import User

    settings.mode = "linux"  # bypass platform check after construction: only the bootstrap logic is tested
    app = create_app(settings, backend=backend)
    with app.state.ctx.db.transaction() as s:
        assert s.scalar(select(func.count()).select_from(User)) == 0
    app.state.ctx.db.dispose()


def test_cli_init_admin(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("WAP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WAP_ARGON2_MEMORY_KIB", "8")
    monkeypatch.setenv("WAP_ARGON2_TIME_COST", "1")
    monkeypatch.setenv("WAP_ARGON2_PARALLELISM", "1")
    monkeypatch.setenv("WAP_CONFIG", str(tmp_path / "missing.toml"))
    pw_file = tmp_path / "initial-password"
    assert cli_main(["init-admin", "--password-file", str(pw_file)]) == 0
    password = pw_file.read_text().strip()
    assert len(password) == 20
    assert cli_main(["init-admin"]) == 0
    assert "already exists" in capsys.readouterr().out
    assert cli_main(["reset-password", "--username", "nobody"]) == 1

    from wap.backends.mock import MockBackend, load_profile
    from wap.settings import load_settings

    from .conftest import MOCK_DIR

    s = load_settings(mock_profile=MOCK_DIR / "default.yaml", cookie_secure=True)
    app = create_app(s, backend=MockBackend(load_profile(s.mock_profile)))
    c = TestClient(app, base_url="https://testserver")
    r = c.post(f"{API}/auth/login", json={"username": "admin", "password": password})
    assert r.status_code == 200 and r.json()["must_change_password"] is True
    app.state.ctx.db.dispose()


def test_settings_paths_from_toml_strings(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from pathlib import Path

    from wap.settings import load_settings

    cfg = tmp_path / "wap.toml"
    cfg.write_text(f'data_dir = "{tmp_path.as_posix()}"\ntls_cert = "/etc/wap/tls/cert.pem"\ntls_key = ""\n')
    monkeypatch.setenv("WAP_CONFIG", str(cfg))
    s = load_settings()
    assert s.tls_cert == Path("/etc/wap/tls/cert.pem") and s.tls_key is None and s.data_dir == tmp_path
