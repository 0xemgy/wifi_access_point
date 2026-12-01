"""Configuration export/import (password-encrypted files that include WiFi passphrases)."""

from __future__ import annotations

import base64
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.orm import Session as OrmSession

from wap import __version__
from wap.core.validate import IFNAME_RE, passphrase_problem, ssid_problem
from wap.security.crypto import DecryptionError, SecretBox, decrypt_with_password, encrypt_with_password
from wap.services.config import SNAPSHOT_VERSION, build_snapshot, load_snapshot_into_working_copy
from wap.timeutil import utcnow

MAC_PATTERN = r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$"


class BackupError(ValueError):
    pass


class _Radio(BaseModel):
    id: str = Field(pattern=MAC_PATTERN)
    name: str = Field(max_length=64)
    position: int = Field(ge=0, le=99)
    enabled: bool
    band: Literal["2g", "5g"]
    channel: int = Field(ge=0, le=196)
    width: Literal[20, 40, 80]
    tx_power_dbm: int | None = Field(default=None, ge=-10, le=40)


class _Uplink(BaseModel):
    id: str
    label: str = Field(max_length=64)

    @field_validator("id")
    @classmethod
    def validate_ifname(cls, v: str) -> str:
        if not IFNAME_RE.match(v):
            raise ValueError("invalid interface name")
        return v


class _Network(BaseModel):
    id: str = Field(min_length=1, max_length=36)
    ssid: str
    enabled: bool
    security: Literal["wpa2", "wpa2_wpa3", "wpa3"]
    passphrase: str
    hidden: bool = False
    radio_id: str = Field(pattern=MAC_PATTERN)
    uplink_id: str
    position: int = Field(ge=0, le=99)

    @field_validator("ssid")
    @classmethod
    def validate_ssid(cls, v: str) -> str:
        if p := ssid_problem(v):
            raise ValueError(p)
        return v

    @field_validator("passphrase")
    @classmethod
    def validate_passphrase(cls, v: str) -> str:
        if passphrase_problem(v):
            raise ValueError("invalid passphrase")
        return v

    @field_validator("uplink_id")
    @classmethod
    def validate_uplink(cls, v: str) -> str:
        if not IFNAME_RE.match(v):
            raise ValueError("invalid interface name")
        return v


class _Snapshot(BaseModel):
    version: Literal[1]
    radios: list[_Radio] = Field(max_length=16)
    uplinks: list[_Uplink] = Field(max_length=64)
    networks: list[_Network] = Field(max_length=256)


def export_backup(db: OrmSession, secrets: SecretBox, password: str) -> dict[str, Any]:
    snapshot = build_snapshot(db)
    for n in snapshot["networks"]:
        n["passphrase"] = secrets.decrypt(base64.b64decode(n.pop("passphrase_enc")))
    payload = {
        "app": "wap",
        "app_version": __version__,
        "created_at": utcnow().isoformat() + "Z",
        "snapshot": snapshot,
    }
    return encrypt_with_password(payload, password)


def import_backup(db: OrmSession, secrets: SecretBox, document: Any, password: str) -> dict[str, int]:
    if not isinstance(document, dict):
        raise BackupError("Not a valid backup file.")
    try:
        payload = decrypt_with_password(document, password)
    except DecryptionError as exc:
        raise BackupError(str(exc)) from exc
    try:
        snap = _Snapshot.model_validate(payload.get("snapshot"))
    except ValidationError as exc:
        raise BackupError(f"Backup content is invalid ({exc.error_count()} problem(s)).") from exc
    radio_ids = {r.id for r in snap.radios}
    if any(n.radio_id not in radio_ids for n in snap.networks):
        raise BackupError("Backup content is invalid (network refers to unknown radio).")
    if len({r.position for r in snap.radios}) != len(snap.radios):
        raise BackupError("Backup content is invalid (duplicate radio positions).")
    data = snap.model_dump()
    data["version"] = SNAPSHOT_VERSION
    load_snapshot_into_working_copy(db, data, secrets, reencrypt=True)
    return {"radios": len(snap.radios), "networks": len(snap.networks)}
