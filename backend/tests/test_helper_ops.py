"""Helper request dispatch (allowlist, input checks) and the LinuxBackend client on top of it.

The "loopback" transport passes requests through JSON exactly like the Unix socket does, so
the complete chain API -> LinuxBackend -> helper ops -> HelperCore -> (fake) system is tested
on every OS. The real socket is tested in test_helper_server.py (Linux only).
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import API, SECRET_PASSPHRASE, login
from tests.helper_fakes import Behaviour
from tests.test_helper_core import RADIO_0, Env, bss, radio, state
from wap.backends.base import ApplyError, BackendError, WifiBackend
from wap.backends.linux import LinuxBackend
from wap.core.wire import encode
from wap.helper.ops import MAX_REQUEST_BYTES, OPERATIONS, dispatch
from wap.main import create_app
from wap.settings import Settings


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def call(env: Env, payload: Any) -> dict[str, Any]:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return dispatch(env.core, raw)


def loopback(env: Env):  # type: ignore[no-untyped-def]
    def send(request: dict[str, Any], timeout: float) -> dict[str, Any]:
        return json.loads(json.dumps(dispatch(env.core, json.dumps(request).encode())))

    return send


def test_operations_match_backend_interface() -> None:
    members = {
        name
        for name, _ in inspect.getmembers(WifiBackend, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    assert set(OPERATIONS) == members | {"ping"}


@pytest.mark.parametrize(
    "payload, code",
    [
        (b"not json", "bad_request"),
        ([1, 2], "bad_request"),
        ({"op": "ping", "extra": 1}, "bad_request"),
        ({"op": "run_command", "args": {"argv": ["sh"]}}, "unknown_operation"),
        ({"op": "__init__"}, "unknown_operation"),
        ({"op": 5}, "unknown_operation"),
        ({"op": "runtime", "args": {"x": 1}}, "bad_request"),
        ({"op": "runtime", "args": "x"}, "bad_request"),
        ({"op": "apply", "args": {}}, "bad_request"),
        ({"op": "apply", "args": {"desired": {"radios": [], "evil": 1}}}, "bad_request"),
        ({"op": "apply", "args": {"desired": {"radios": [{"radio_id": 1}]}}}, "bad_request"),
    ],
)
def test_rejects_bad_requests(env: Env, payload: Any, code: str) -> None:
    res = call(env, payload)
    assert res["ok"] is False and res["error"]["code"] == code
    assert env.system.changes() == []


def test_rejects_oversized_requests_and_huge_states(env: Env) -> None:
    assert call(env, b" " * (MAX_REQUEST_BYTES + 1))["error"]["code"] == "bad_request"
    many = state(*[radio(bss("x"), ifname=f"wap{i}") for i in range(17)])
    res = call(env, {"op": "apply", "args": {"desired": encode(many)}})
    assert res["error"]["message"] == "too many radios or networks"


def test_internal_errors_do_not_leak_details(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: object) -> None:
        raise RuntimeError(f"secret detail {SECRET_PASSPHRASE}")

    monkeypatch.setitem(OPERATIONS, "runtime", lambda core, args: boom(core))
    res = call(env, {"op": "runtime"})
    assert res == {
        "ok": False,
        "error": {"code": "internal", "message": "internal helper error (see the helper log)"},
    }


def test_apply_via_dispatch(env: Env) -> None:
    res = call(env, {"op": "apply", "args": {"desired": encode(state(radio(bss("Home"))))}})
    assert res == {"ok": True, "result": None}
    res = call(env, {"op": "runtime"})
    assert res["result"][0]["state"] == "active"
    assert call(env, {"op": "ping"}) == {"ok": True, "result": "pong"}


# --------------------------------------------------------------------------- LinuxBackend


def test_linux_backend_decodes_typed_results(env: Env, settings: Settings) -> None:
    backend = LinuxBackend(settings, transport=loopback(env))
    assert backend.mode == "linux" and backend.ping()
    assert [c.id for c in backend.capabilities()] == [RADIO_0, "02:00:00:00:01:00"]
    assert {u.name for u in backend.uplinks()} == {"eth0", "eth1"}
    assert backend.regulatory().country == "DE"
    assert backend.system_info().hostapd_version == "2.11"
    backend.apply(state(radio(bss("Home"))))
    assert backend.runtime()[0].state == "active"
    assert backend.services()[0].name == "wap-helper"
    assert any(i.name == "br-eth1" for i in backend.interfaces())
    assert backend.stations() == [] and len(backend.neighbors()) == 1


def test_linux_backend_maps_errors(env: Env, settings: Settings) -> None:
    backend = LinuxBackend(settings, transport=loopback(env))
    with pytest.raises(ApplyError, match="Channel 14 is not available"):
        backend.apply(state(radio(bss("Home"), channel=14)))
    backend.apply(state(radio(bss("Home"))))
    env.launcher.behaviours.append(Behaviour(exit_code=1))
    with pytest.raises(ApplyError, match="hostapd exited"):
        backend.apply(state(radio(bss("Office"))))
    backend.rollback()
    assert backend.runtime()[0].state == "active"

    def unreachable(request: dict[str, Any], timeout: float) -> dict[str, Any]:
        raise BackendError("The WiFi helper is not running.")

    with pytest.raises(BackendError, match="not running"):
        LinuxBackend(settings, transport=unreachable).capabilities()
    with pytest.raises(BackendError, match="Unexpected data"):
        LinuxBackend(settings, transport=lambda r, t: {"ok": True, "result": [{"bogus": 1}]}).capabilities()
    with pytest.raises(BackendError, match="WiFi helper: not allowed"):
        LinuxBackend(
            settings,
            transport=lambda r, t: {"ok": False, "error": {"code": "forbidden", "message": "not allowed"}},
        ).runtime()


def test_unix_transport_reports_missing_helper(settings: Settings, tmp_path: Path) -> None:
    settings.helper_socket = tmp_path / "missing.sock"
    with pytest.raises(BackendError):
        LinuxBackend(settings).capabilities()


# --------------------------------------------------------------------------- whole web app on the helper


def test_web_app_on_top_of_helper(env: Env, settings: Settings) -> None:
    app = create_app(settings, backend=LinuxBackend(settings, transport=loopback(env)))
    try:
        client = TestClient(app, base_url="https://testserver")
        login(client)
        radios = client.get(f"{API}/radios").json()
        assert [r["id"] for r in radios] == [RADIO_0, "02:00:00:00:01:00"]
        r = client.post(
            f"{API}/networks",
            json={
                "ssid": "Home",
                "passphrase": SECRET_PASSPHRASE,
                "security": "wpa2",
                "radio_id": RADIO_0,
                "uplink_id": "eth1",
            },
        )
        assert r.status_code == 201, r.text
        r = client.post(f"{API}/config/apply")
        assert r.status_code == 202, r.text
        st = client.get(f"{API}/config/state").json()
        assert st["phase"] == "idle" and st["last_result"] == "success", st
        assert "ssid2=" + b"Home".hex() in env.launcher.configs[-1]
        status = client.get(f"{API}/status").json()
        assert status["wifi"]["state"] == "active", status

        env.launcher.behaviours.append(Behaviour(exit_code=1, output=["could not configure driver"]))
        r = client.patch(f"{API}/radios/{RADIO_0}", json={"band": "2g", "channel": 11})
        assert r.status_code == 200, r.text
        client.post(f"{API}/config/apply")
        st = client.get(f"{API}/config/state").json()
        assert st["last_result"] == "rolled_back", st
        assert env.launcher.configs[-1] == env.launcher.configs[0]  # previous configuration running again
        assert SECRET_PASSPHRASE not in json.dumps(st)
    finally:
        app.state.ctx.db.dispose()
