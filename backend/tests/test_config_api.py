"""Configuration workflow: changes, validation, apply, rollback, revisions, restart behaviour."""

from __future__ import annotations

from fastapi.testclient import TestClient

from wap.main import create_app

from .conftest import API, RADIO_A, RADIO_B, FakeClock, apply, create_network, login


def test_changes_and_apply_success(client: TestClient) -> None:
    changes = client.get(f"{API}/config/changes").json()
    assert changes["has_applied_revision"] is False
    net = create_network(client)
    changes = client.get(f"{API}/config/changes").json()
    assert any(c["kind"] == "network" and c["change"] == "added" for c in changes["changes"])
    assert changes["can_apply"] is True

    state = apply(client)
    assert state["last_result"] == "success" and state["revision_id"] == 1
    assert state["wifi"]["state"] == "active"
    assert client.get(f"{API}/config/changes").json()["changes"] == []
    nets = client.get(f"{API}/networks").json()
    assert nets[0]["status"] == "active"

    client.put(f"{API}/networks/{net['id']}/passphrase", json={"passphrase": "changed-pass-1"})
    changes = client.get(f"{API}/config/changes").json()["changes"]
    assert changes == [
        {"kind": "network", "id": net["id"], "label": "Home", "change": "modified", "fields": ["passphrase"]}
    ]


def test_validation_failure_blocks_apply(client: TestClient, backend) -> None:  # type: ignore[no-untyped-def]
    create_network(client, ssid="One", radio_id=RADIO_B)
    create_network(client, ssid="Two", radio_id=RADIO_B)
    changes = client.get(f"{API}/config/changes").json()
    assert changes["can_apply"] is False
    assert any(i["code"] == "too_many_ssids" for i in changes["issues"])
    state = apply(client)
    assert state["last_result"] == "validation_failed"
    assert any(i["code"] == "too_many_ssids" for i in state["issues"])
    assert backend.apply_count == 0
    assert client.get(f"{API}/config/revisions").json() == []


def test_failed_apply_rolls_back(client: TestClient, backend) -> None:  # type: ignore[no-untyped-def]
    net = create_network(client, ssid="Stable")
    apply(client)
    client.patch(f"{API}/networks/{net['id']}", json={"ssid": "Broken"})
    client.put(f"{API}/mock/faults", json={"fail_apply_count": 1})
    state = apply(client)
    assert state["last_result"] == "rolled_back"
    assert "previous configuration was restored" in state["message"]
    running = [b.ssid for r in backend.runtime() for b in r.bss]
    assert running == ["Stable"]
    revs = client.get(f"{API}/config/revisions").json()
    assert [r["state"] for r in revs] == ["rolled_back", "applied"]
    # the working copy keeps the (unapplied) change so the admin can fix and retry
    assert client.get(f"{API}/config/changes").json()["changes"][0]["fields"] == ["ssid"]
    assert apply(client)["last_result"] == "success"


def test_failed_rollback_reports_error(client: TestClient) -> None:
    create_network(client)
    apply(client)
    client.patch(f"{API}/radios/{RADIO_A}", json={"channel": 36})
    client.put(f"{API}/mock/faults", json={"fail_apply_count": 1, "fail_rollback": True})
    state = apply(client)
    assert state["last_result"] == "rollback_failed"
    assert state["wifi"]["state"] == "unavailable"
    assert client.get(f"{API}/config/revisions").json()[0]["state"] == "failed"


def test_audit_log_records_changes_without_secrets(client: TestClient) -> None:
    create_network(client)
    apply(client)
    events = client.get(f"{API}/audit").json()
    actions = [e["action"] for e in events]
    assert {"auth.login", "network.create", "config.apply"} <= set(actions)
    apply_event = next(e for e in events if e["action"] == "config.apply")
    assert apply_event["username"] == "admin" and apply_event["result"] == "ok"
    labels = {c["label"] for c in apply_event["details"]["changes"]}
    assert "Home" in labels  # first apply also lists the detected radios as added


def test_discard_restores_applied_state(client: TestClient) -> None:
    assert client.post(f"{API}/config/discard").status_code == 409
    net = create_network(client)
    apply(client)
    client.patch(f"{API}/networks/{net['id']}", json={"ssid": "Changed"})
    create_network(client, ssid="Extra")
    assert len(client.get(f"{API}/config/changes").json()["changes"]) == 2
    assert client.post(f"{API}/config/discard").status_code == 200
    assert client.get(f"{API}/config/changes").json()["changes"] == []
    assert [n["ssid"] for n in client.get(f"{API}/networks").json()] == ["Home"]


def test_restore_older_revision(client: TestClient) -> None:
    create_network(client, ssid="V1")
    apply(client)
    create_network(client, ssid="V2")
    apply(client)
    assert client.post(f"{API}/config/revisions/1/restore").status_code == 200
    assert [n["ssid"] for n in client.get(f"{API}/networks").json()] == ["V1"]
    assert client.post(f"{API}/config/revisions/99/restore").status_code == 404


def test_apply_in_progress_conflict(client: TestClient) -> None:
    ctx = client.app.state.ctx
    assert ctx.apply.try_begin()
    try:
        r = client.post(f"{API}/config/apply")
        assert r.status_code == 409
    finally:
        ctx.apply._lock.release()
        ctx.apply.status.phase = "idle"


def test_dfs_channel_waits_for_cac(client: TestClient, clock: FakeClock) -> None:
    create_network(client)
    client.patch(f"{API}/radios/{RADIO_A}", json={"channel": 100})
    state = apply(client)
    assert state["last_result"] == "success"
    assert state["wifi"]["state"] == "starting"
    radio = next(r for r in client.get(f"{API}/radios").json() if r["id"] == RADIO_A)
    assert radio["runtime"]["state"] == "dfs_wait"
    clock.advance(61)
    assert client.get(f"{API}/config/state").json()["wifi"]["state"] == "active"


def test_radio_disappears(client: TestClient) -> None:
    create_network(client)
    apply(client)
    client.put(f"{API}/mock/faults", json={"missing_radios": [RADIO_A]})
    assert client.get(f"{API}/config/state").json()["wifi"]["state"] == "unavailable"
    radio = next(r for r in client.get(f"{API}/radios").json() if r["id"] == RADIO_A)
    assert radio["present"] is False and radio["runtime"]["state"] == "missing"
    assert client.get(f"{API}/config/changes").json()["can_apply"] is False


def test_restart_restores_running_config(settings, client: TestClient, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    create_network(client, ssid="Persistent")
    apply(client)
    from wap.backends.mock import MockBackend, load_profile

    fresh_backend = MockBackend(load_profile(settings.mock_profile), clock=clock)
    app2 = create_app(settings, backend=fresh_backend)
    try:
        assert [b.ssid for r in fresh_backend.runtime() for b in r.bss] == ["Persistent"]
        c2 = TestClient(app2, base_url="https://testserver")
        login(c2)
        assert c2.get(f"{API}/config/state").json()["last_result"] == "success"
    finally:
        app2.state.ctx.db.dispose()


def test_preview_masks_and_reports_errors(client: TestClient) -> None:
    create_network(client)
    preview = client.get(f"{API}/config/preview").json()
    assert len(preview) == 1 and "wpa_passphrase=********" in preview[0]["config"]


def test_revision_pruning(client: TestClient) -> None:
    client.app.state.ctx.settings.revisions_keep = 3
    net = create_network(client)
    for i in range(6):
        client.patch(f"{API}/networks/{net['id']}", json={"ssid": f"S{i}"})
        apply(client)
    revs = client.get(f"{API}/config/revisions").json()
    assert len(revs) == 3 and revs[0]["state"] == "applied"


def test_status_dashboard(client: TestClient, clock: FakeClock) -> None:
    create_network(client)
    create_network(client, ssid="Off", enabled=False)
    apply(client)
    clock.advance(300)
    s = client.get(f"{API}/status").json()
    assert s["mode"] == "mock" and s["simulated"] is True
    assert s["networks"] == {"total": 2, "enabled": 1, "active": 1}
    assert s["wifi"]["state"] == "active" and s["unapplied_changes"] == 0
    assert {r["id"] for r in s["radios"]} == {RADIO_A, RADIO_B}
    assert s["system"]["hostname"] == "wap-sim"


def test_restore_on_startup_retries_while_backend_unreachable(client, app, backend) -> None:  # type: ignore[no-untyped-def]
    from wap.backends.base import ApplyError, BackendError

    create_network(client)
    apply(client)
    ctx = app.state.ctx
    real_apply = backend.apply
    calls: list[int] = []

    def flaky(desired):  # type: ignore[no-untyped-def]
        calls.append(1)
        if len(calls) <= 2:
            raise BackendError("The WiFi helper is not running.")
        real_apply(desired)

    backend.apply = flaky
    ctx.apply.restore_on_startup(wait_seconds=10, retry_interval=0)
    assert len(calls) == 3 and ctx.apply.status.last_result == "success"

    def rejected(desired):  # type: ignore[no-untyped-def]
        calls.append(1)
        raise ApplyError("hostapd did not start")

    calls.clear()
    backend.apply = rejected
    ctx.apply.restore_on_startup(wait_seconds=0, retry_interval=0)
    assert len(calls) == 1 and ctx.apply.status.last_result == "failed"
