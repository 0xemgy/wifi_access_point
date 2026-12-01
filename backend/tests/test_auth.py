"""Authentication, sessions, CSRF, brute-force protection."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from wap import timeutil

from .conftest import ADMIN_PASSWORD, API, login

NEW_PASSWORD = "A-much-better-password-42"


def test_login_sets_secure_cookie(anon: TestClient) -> None:
    r = anon.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "wap_session=" in cookie
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    body = r.json()
    assert body["username"] == "admin" and body["csrf_token"] and body["mode"] == "mock"


def test_wrong_password_generic_error(anon: TestClient) -> None:
    r = anon.post(f"{API}/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "invalid_credentials"
    r2 = anon.post(f"{API}/auth/login", json={"username": "nobody", "password": "wrong"})
    assert r2.json() == r.json()  # no user enumeration


def test_lockout_after_failures(anon: TestClient) -> None:
    for _ in range(5):
        assert anon.post(f"{API}/auth/login", json={"username": "admin", "password": "x"}).status_code == 401
    r = anon.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    timeutil.advance(timedelta(minutes=16))
    assert (
        anon.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}).status_code
        == 200
    )


def test_successful_login_resets_user_counter(anon: TestClient) -> None:
    for _ in range(4):
        anon.post(f"{API}/auth/login", json={"username": "admin", "password": "x"})
    login(anon)
    for _ in range(4):
        assert anon.post(f"{API}/auth/login", json={"username": "admin", "password": "x"}).status_code == 401
    assert (
        anon.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}).status_code
        == 200
    )


def test_ip_lockout_for_password_spraying(anon: TestClient) -> None:
    for i in range(15):
        anon.post(f"{API}/auth/login", json={"username": f"user{i}", "password": "x"})
    assert (
        anon.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}).status_code
        == 429
    )


def test_session_endpoint_requires_login(anon: TestClient) -> None:
    assert anon.get(f"{API}/auth/session").status_code == 401


def test_idle_timeout(client: TestClient) -> None:
    assert client.get(f"{API}/auth/session").status_code == 200
    timeutil.advance(timedelta(minutes=29))
    assert client.get(f"{API}/auth/session").status_code == 200  # refreshes idle timer
    timeutil.advance(timedelta(minutes=29))
    assert client.get(f"{API}/auth/session").status_code == 200
    timeutil.advance(timedelta(minutes=31))
    assert client.get(f"{API}/auth/session").status_code == 401


def test_absolute_timeout(client: TestClient) -> None:
    for _ in range(26):
        timeutil.advance(timedelta(minutes=29))
        client.get(f"{API}/auth/session")
    assert client.get(f"{API}/auth/session").status_code == 401  # > 12 h after login


def test_csrf_required_for_changes(client: TestClient) -> None:
    token = client.headers.pop("X-CSRF-Token")
    r = client.post(f"{API}/config/validate")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "csrf_failed"
    r = client.post(f"{API}/config/validate", headers={"X-CSRF-Token": "wrong"})
    assert r.status_code == 403
    r = client.post(f"{API}/config/validate", headers={"X-CSRF-Token": token})
    assert r.status_code == 200


def test_cross_origin_rejected(client: TestClient) -> None:
    r = client.post(f"{API}/config/validate", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "origin_rejected"
    r = client.post(f"{API}/config/validate", headers={"Origin": "https://testserver"})
    assert r.status_code == 200


def test_logout(client: TestClient) -> None:
    assert client.post(f"{API}/auth/logout").status_code == 204
    assert client.get(f"{API}/auth/session").status_code == 401


def test_password_change_flow(client: TestClient, anon: TestClient) -> None:
    r = client.post(f"{API}/auth/password", json={"current_password": "wrong", "new_password": NEW_PASSWORD})
    assert r.status_code == 400
    r = client.post(
        f"{API}/auth/password", json={"current_password": ADMIN_PASSWORD, "new_password": "short"}
    )
    assert r.status_code == 400 and "at least" in r.json()["detail"]["message"]
    r = client.post(
        f"{API}/auth/password", json={"current_password": ADMIN_PASSWORD, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 200
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert client.get(f"{API}/auth/session").status_code == 200  # new session cookie works
    fresh = TestClient(client.app, base_url="https://testserver")
    assert (
        fresh.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}).status_code
        == 401
    )
    login(fresh, password=NEW_PASSWORD)


def test_password_change_signs_out_other_sessions(client: TestClient) -> None:
    other = TestClient(client.app, base_url="https://testserver")
    login(other)
    r = client.post(
        f"{API}/auth/password", json={"current_password": ADMIN_PASSWORD, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 200
    assert other.get(f"{API}/auth/session").status_code == 401


def test_must_change_password_blocks_api(client: TestClient) -> None:
    ctx = client.app.state.ctx
    with ctx.db.transaction() as s:
        from wap.db.models import User

        s.query(User).update({User.must_change_password: True})
    r = client.get(f"{API}/networks")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "password_change_required"
    assert client.get(f"{API}/auth/session").json()["must_change_password"] is True
    r = client.post(
        f"{API}/auth/password", json={"current_password": ADMIN_PASSWORD, "new_password": NEW_PASSWORD}
    )
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    assert client.get(f"{API}/networks").status_code == 200


def test_session_list_and_revoke(client: TestClient) -> None:
    other = TestClient(client.app, base_url="https://testserver")
    login(other)
    sessions = client.get(f"{API}/auth/sessions").json()
    assert len(sessions) == 2
    assert sum(s["current"] for s in sessions) == 1
    victim = next(s for s in sessions if not s["current"])
    assert "token" not in str(victim).lower()
    assert client.delete(f"{API}/auth/sessions/{victim['id']}").status_code == 204
    assert other.get(f"{API}/auth/session").status_code == 401
    assert client.delete(f"{API}/auth/sessions/does-not-exist").status_code == 404
