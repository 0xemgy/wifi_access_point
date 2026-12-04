"""Configuration export/import and the encryption primitives behind it."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from wap.security.crypto import DecryptionError, SecretBox, decrypt_with_password, encrypt_with_password

from .conftest import API, RADIO_B, SECRET_PASSPHRASE, apply, create_network

EXPORT_PW = "backup-password"


def _export(client: TestClient) -> dict:
    r = client.post(f"{API}/backup/export", json={"password": EXPORT_PW})
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    return r.json()


def _import(client: TestClient, doc: dict | bytes, password: str = EXPORT_PW):  # type: ignore[no-untyped-def]
    raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
    return client.post(
        f"{API}/backup/import",
        files={"file": ("backup.json", raw, "application/json")},
        data={"password": password},
    )


def test_roundtrip(client: TestClient) -> None:
    create_network(client, ssid="Home")
    create_network(client, ssid="Lab", radio_id=RADIO_B, uplink_id="eth2", hidden=True)
    client.patch(f"{API}/uplinks/eth2", json={"label": "Lab VLAN"})
    apply(client)
    doc = _export(client)
    assert SECRET_PASSPHRASE not in json.dumps(doc)  # encrypted
    for n in client.get(f"{API}/networks").json():
        client.delete(f"{API}/networks/{n['id']}")
    client.patch(f"{API}/uplinks/eth2", json={"label": "changed"})

    r = _import(client, doc)
    assert r.status_code == 200 and r.json()["networks"] == 2
    nets = {n["ssid"]: n for n in client.get(f"{API}/networks").json()}
    assert set(nets) == {"Home", "Lab"} and nets["Lab"]["hidden"] is True
    assert {u["id"]: u["label"] for u in client.get(f"{API}/uplinks").json()}["eth2"] == "Lab VLAN"
    # passphrases survived: the import equals the applied state -> no effective changes
    assert client.get(f"{API}/config/changes").json()["changes"] == []


def test_wrong_password_and_tampering(client: TestClient) -> None:
    create_network(client)
    doc = _export(client)
    r = _import(client, doc, password="wrong-password")
    assert r.status_code == 400 and "Wrong password" in r.json()["detail"]["message"]
    tampered = dict(doc)
    ct = bytearray(tampered["ciphertext"].encode())
    ct[10] = ord("A") if ct[10] != ord("A") else ord("B")
    tampered["ciphertext"] = ct.decode()
    assert _import(client, tampered).status_code == 400
    assert _import(client, b"not json").status_code == 400
    assert _import(client, {"format": "other"}).status_code == 400
    assert len(client.get(f"{API}/networks").json()) == 1  # nothing changed


def test_malicious_content_rejected(client: TestClient) -> None:
    payload = {
        "snapshot": {
            "version": 1,
            "radios": [],
            "uplinks": [],
            "networks": [
                {
                    "id": "x",
                    "ssid": "a\nctrl_interface=/tmp",
                    "enabled": True,
                    "security": "wpa2",
                    "passphrase": "password123",
                    "hidden": False,
                    "radio_id": "02:00:00:aa:00:00",
                    "uplink_id": "eth0",
                    "position": 0,
                }
            ],
        }
    }
    r = _import(client, encrypt_with_password(payload, EXPORT_PW))
    assert r.status_code == 400 and "invalid" in r.json()["detail"]["message"]


def test_export_password_policy(client: TestClient) -> None:
    assert client.post(f"{API}/backup/export", json={"password": "short"}).status_code == 422


def test_secret_box(tmp_path) -> None:  # type: ignore[no-untyped-def]
    box = SecretBox.from_file(tmp_path / "k" / "secret.key")
    token = box.encrypt("hello world")
    assert b"hello" not in token and box.decrypt(token) == "hello world"
    assert SecretBox.from_file(tmp_path / "k" / "secret.key").decrypt(token) == "hello world"
    other = SecretBox.from_file(tmp_path / "other.key")
    with pytest.raises(DecryptionError):
        other.decrypt(token)


def test_password_encryption_roundtrip() -> None:
    doc = encrypt_with_password({"a": 1}, "pw-123456")
    assert decrypt_with_password(doc, "pw-123456") == {"a": 1}
    doc["kdf"]["n"] = 2
    with pytest.raises(DecryptionError):
        decrypt_with_password(doc, "pw-123456")


def test_diagnose_report_has_no_secrets(client, app, tmp_path, capsys, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json

    from wap import cli

    create_network(client)
    apply(client)
    settings = app.state.ctx.settings
    toml = tmp_path / "wap.toml"
    toml.write_text(
        f'mode = "mock"\ndata_dir = "{settings.data_dir.as_posix()}"\n'
        f'mock_profile = "{settings.mock_profile.as_posix()}"\n'
    )
    monkeypatch.setenv("WAP_CONFIG", str(toml))
    out = tmp_path / "diag.json"
    assert cli.main(["diagnose", "--output", str(out)]) == 0
    text = out.read_text()
    report = json.loads(text)
    assert report["database"]["networks"][0]["ssid"] == "Home"
    assert report["backend"]["capabilities"][0]["id"]
    assert report["database"]["revisions"][0]["state"] == "applied"
    assert report["settings"]["port"] == 8443 and report["settings"]["country_code"] == "DE"
    assert SECRET_PASSPHRASE not in text and "passphrase_enc" not in text
