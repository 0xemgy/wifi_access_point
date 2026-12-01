"""Encryption helpers.

- `SecretBox`: encrypts WiFi passphrases at rest with a local key file (Fernet, AES-128-CBC + HMAC).
  Protects database copies and revision snapshots; it does not protect against root on the box,
  which must be able to hand the plain passphrase to hostapd anyway.
- `encrypt_with_password` / `decrypt_with_password`: for configuration export files
  (scrypt key derivation + AES-256-GCM).
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

EXPORT_FORMAT = "wap-backup"
EXPORT_VERSION = 1
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**15, 8, 1


class DecryptionError(ValueError):
    pass


class SecretBox:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)

    @classmethod
    def from_file(cls, path: Path) -> SecretBox:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(Fernet.generate_key())
        return cls(path.read_bytes().strip())

    def encrypt(self, plaintext: str) -> bytes:
        return self._fernet.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, token: bytes) -> str:
        try:
            return self._fernet.decrypt(token).decode("utf-8")
        except InvalidToken as exc:
            raise DecryptionError("stored secret cannot be decrypted (wrong key file?)") from exc


def _derive(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P).derive(
        password.encode("utf-8")
    )


def encrypt_with_password(payload: dict[str, Any], password: str) -> dict[str, Any]:
    salt, nonce = os.urandom(16), os.urandom(12)
    header = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "kdf": {
            "name": "scrypt",
            "n": _SCRYPT_N,
            "r": _SCRYPT_R,
            "p": _SCRYPT_P,
            "salt": base64.b64encode(salt).decode(),
        },
    }
    aad = json.dumps(header, sort_keys=True).encode()
    ct = AESGCM(_derive(password, salt)).encrypt(nonce, json.dumps(payload).encode("utf-8"), aad)
    return {**header, "nonce": base64.b64encode(nonce).decode(), "ciphertext": base64.b64encode(ct).decode()}


def decrypt_with_password(document: dict[str, Any], password: str) -> dict[str, Any]:
    try:
        if document.get("format") != EXPORT_FORMAT or document.get("version") != EXPORT_VERSION:
            raise DecryptionError("Not a supported backup file.")
        kdf = document["kdf"]
        if kdf.get("name") != "scrypt" or (kdf["n"], kdf["r"], kdf["p"]) != (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P):
            raise DecryptionError("Unsupported key derivation parameters.")
        header = {"format": document["format"], "version": document["version"], "kdf": kdf}
        aad = json.dumps(header, sort_keys=True).encode()
        key = _derive(password, base64.b64decode(kdf["salt"]))
        plain = AESGCM(key).decrypt(
            base64.b64decode(document["nonce"]), base64.b64decode(document["ciphertext"]), aad
        )
        result = json.loads(plain)
        if not isinstance(result, dict):
            raise DecryptionError("Backup content is invalid.")
        return result
    except InvalidTag as exc:
        raise DecryptionError("Wrong password or the backup file was modified.") from exc
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, DecryptionError):
            raise
        raise DecryptionError("Not a valid backup file.") from exc
