"""Radios, networks (SSID management), uplinks (bridge assignment), clients."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from .conftest import API, RADIO_A, RADIO_B, SECRET_PASSPHRASE, FakeClock, apply, create_network

# --------------------------------------------------------------------------- radios


def test_radios_detected_with_capabilities(client: TestClient) -> None:
    radios = client.get(f"{API}/radios").json()
    assert [r["id"] for r in radios] == [RADIO_A, RADIO_B]
    a, b = radios
    assert a["ifname"] == "wap0" and b["ifname"] == "wap1"
    assert a["capabilities"]["max_ap_interfaces"] == 8 and a["capabilities"]["wpa3_supported"]
    assert b["capabilities"]["max_ap_interfaces"] == 1
    assert any("Only one SSID" in x for x in b["limitations"])
    assert a["band"] == "5g" and a["channel"] == 0  # default: 5 GHz, ACS
    assert b["band"] == "2g" and b["channel"] == 6  # 5 GHz AP not usable, no ACS
    assert a["runtime"]["state"] == "off"


def test_channel_list_marks_unusable(client: TestClient) -> None:
    chans = {c["number"]: c for c in client.get(f"{API}/radios/{RADIO_B}/channels?band=5g").json()}
    assert not chans[36]["usable"] and "no-IR" in chans[36]["reason"]
    chans_a = {c["number"]: c for c in client.get(f"{API}/radios/{RADIO_A}/channels?band=5g").json()}
    assert chans_a[36]["usable"] and chans_a[36]["widths"] == [20, 40, 80]
    assert chans_a[100]["dfs"] and chans_a[100]["usable"]
    assert not chans_a[149]["usable"]
    assert client.get(f"{API}/radios/{RADIO_A}/channels?band=6g").status_code == 422


def test_radio_update_rejects_unsupported_settings(client: TestClient) -> None:
    r = client.patch(f"{API}/radios/{RADIO_B}", json={"band": "5g", "channel": 36})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "unsupported_setting"
    r = client.patch(f"{API}/radios/{RADIO_B}", json={"tx_power_dbm": 10})
    assert r.status_code == 422
    r = client.patch(f"{API}/radios/{RADIO_A}", json={"band": "2g"})
    assert r.status_code == 200
    assert r.json()["band"] == "2g" and r.json()["channel"] == 0 and r.json()["width"] == 20
    r = client.patch(
        f"{API}/radios/{RADIO_A}", json={"channel": 11, "tx_power_dbm": 15, "name": "Main radio"}
    )
    assert r.status_code == 200 and r.json()["channel"] == 11 and r.json()["name"] == "Main radio"
    r = client.patch(f"{API}/radios/{RADIO_A}", json={"tx_power_dbm": None})
    assert r.status_code == 200 and r.json()["tx_power_dbm"] is None
    assert client.patch(f"{API}/radios/{RADIO_A}", json={"bogus": 1}).status_code == 422
    assert client.patch(f"{API}/radios/00:00:00:00:00:00", json={"enabled": False}).status_code == 404


# --------------------------------------------------------------------------- networks


def test_network_crud_and_passphrase_never_returned(client: TestClient) -> None:
    net = create_network(client)
    assert net["ssid"] == "Home" and net["passphrase_set"] is True
    assert SECRET_PASSPHRASE not in json.dumps(net)
    nid = net["id"]

    for url in (
        f"{API}/networks",
        f"{API}/networks/{nid}",
        f"{API}/config/changes",
        f"{API}/config/preview",
        f"{API}/audit",
        f"{API}/status",
    ):
        assert SECRET_PASSPHRASE not in client.get(url).text, url

    r = client.patch(f"{API}/networks/{nid}", json={"ssid": "Home2", "enabled": False, "uplink_id": "eth2"})
    assert r.status_code == 200
    assert r.json()["ssid"] == "Home2" and r.json()["enabled"] is False and r.json()["uplink_id"] == "eth2"

    assert client.put(f"{API}/networks/{nid}/passphrase", json={"passphrase": "short"}).status_code == 422
    assert (
        client.put(f"{API}/networks/{nid}/passphrase", json={"passphrase": "another-secret"}).status_code
        == 204
    )

    assert client.delete(f"{API}/networks/{nid}").status_code == 204
    assert client.get(f"{API}/networks/{nid}").status_code == 404
    assert client.get(f"{API}/networks").json() == []


def test_network_input_validation(client: TestClient) -> None:
    base = {"ssid": "X", "passphrase": SECRET_PASSPHRASE, "radio_id": RADIO_A, "uplink_id": "eth1"}
    cases = [
        ({"ssid": ""}, 422),
        ({"ssid": "x" * 33}, 422),
        ({"ssid": "a\nb"}, 422),
        ({"passphrase": "1234567"}, 422),
        ({"passphrase": "ümlaut-pass"}, 422),
        ({"security": "wep"}, 422),
        ({"radio_id": "nonsense"}, 422),
        ({"radio_id": "02:00:00:00:00:99"}, 422),
        ({"uplink_id": "eth9"}, 422),
        ({"extra": True}, 422),
    ]
    for override, status in cases:
        r = client.post(f"{API}/networks", json={**base, **override})
        assert r.status_code == status, (override, r.text)
        assert SECRET_PASSPHRASE not in r.text


def test_validation_error_does_not_echo_input(client: TestClient) -> None:
    r = client.post(
        f"{API}/networks",
        json={"ssid": "", "passphrase": "my-secret-pw-ü", "radio_id": RADIO_A, "uplink_id": "eth1"},
    )
    assert r.status_code == 422
    assert "my-secret-pw" not in r.text
    detail = r.json()["detail"]
    assert detail["code"] == "invalid_input" and {f["path"] for f in detail["fields"]} >= {
        "ssid",
        "passphrase",
    }


def test_moving_network_to_other_radio_appends(client: TestClient) -> None:
    create_network(client, ssid="A1", radio_id=RADIO_B)
    n2 = create_network(client, ssid="A2")
    r = client.patch(f"{API}/networks/{n2['id']}", json={"radio_id": RADIO_B})
    assert r.json()["position"] == 1


# --------------------------------------------------------------------------- uplinks / bridge assignment


def test_uplinks_detected_and_labelled(client: TestClient) -> None:
    ups = {u["id"]: u for u in client.get(f"{API}/uplinks").json()}
    assert set(ups) == {"eth0", "eth1", "eth2"}
    assert ups["eth0"]["is_management"] and ups["eth0"]["addresses"] == ["192.168.1.50/24"]
    assert ups["eth1"]["bridge"] == "br-eth1"
    r = client.patch(f"{API}/uplinks/eth1", json={"label": "IoT (vmbr1)"})
    assert r.status_code == 200 and r.json()["label"] == "IoT (vmbr1)"
    assert client.patch(f"{API}/uplinks/eth9", json={"label": "x"}).status_code == 404


def test_multiple_ssids_on_one_bridge(client: TestClient, clock: FakeClock) -> None:
    create_network(client, ssid="IoT", uplink_id="eth1")
    create_network(client, ssid="SmartHome", uplink_id="eth1")
    create_network(client, ssid="Private", uplink_id="eth0")
    assert apply(client)["last_result"] == "success"
    ups = {u["id"]: u for u in client.get(f"{API}/uplinks").json()}
    assert ups["eth1"]["network_count"] == 2
    ifaces = {i["name"]: i for i in client.get(f"{API}/system/interfaces").json()}
    assert ifaces["br-eth1"]["kind"] == "bridge"
    members = [i["name"] for i in ifaces.values() if i["master"] == "br-eth1"]
    assert sorted(members) == ["eth1", "wap0", "wap0_1"]
    preview = client.get(f"{API}/config/preview").json()
    assert preview[0]["config"].count("bridge=br-eth1") == 2


def test_new_uplink_detected_automatically(client: TestClient, backend) -> None:  # type: ignore[no-untyped-def]
    from dataclasses import replace

    backend.profile.uplinks.append(replace(backend.profile.uplinks[1], name="eth7", mac="bc:24:11:00:00:07"))
    ids = [u["id"] for u in client.get(f"{API}/uplinks").json()]
    assert "eth7" in ids


# --------------------------------------------------------------------------- clients


def test_clients_after_apply(client: TestClient, clock: FakeClock) -> None:
    create_network(client, ssid="Private", uplink_id="eth0")
    create_network(client, ssid="Guest", uplink_id="eth2")
    create_network(client, ssid="Lab", radio_id=RADIO_B, uplink_id="eth1")
    client.patch(f"{API}/radios/{RADIO_A}", json={"band": "2g", "channel": 1})
    apply(client)
    clock.advance(600)
    clients = client.get(f"{API}/clients").json()
    assert clients, "simulation should produce clients"
    for c in clients:
        assert c["ssid"] in {"Private", "Guest", "Lab"}
        assert -95 <= c["signal_dbm"] <= -20 and c["connected_seconds"] >= 0
        if c["ssid"] != "Private":
            assert c["ip"] is None  # only the management network has neighbor information
    lab = client.get(f"{API}/clients", params={"radio": RADIO_B}).json()
    assert all(c["radio_id"] == RADIO_B for c in lab)
    guest_id = next(n["id"] for n in client.get(f"{API}/networks").json() if n["ssid"] == "Guest")
    guest = client.get(f"{API}/clients", params={"network": guest_id}).json()
    assert all(c["ssid"] == "Guest" for c in guest)
    total = sum(n["client_count"] for n in client.get(f"{API}/networks").json())
    assert total == len(client.get(f"{API}/clients").json())
