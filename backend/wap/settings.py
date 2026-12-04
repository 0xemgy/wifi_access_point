"""Application settings: defaults < TOML config file (WAP_CONFIG) < environment variables."""

from __future__ import annotations

import logging
import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent.parent  # only meaningful in a source checkout
DEFAULT_CONFIG_FILE = Path("/etc/wap/wap.toml")
# Settings older versions accepted. Ignored (with a warning) so an existing wap.toml does not stop wap-web.
# enable_ax: 802.11ax is now used whenever the radio supports it, like 802.11ac (2026-12-04).
REMOVED_SETTINGS = frozenset({"enable_ax"})


@dataclass
class Settings:
    mode: Literal["mock", "linux"] = "mock"
    data_dir: Path = field(default_factory=lambda: Path.cwd() / "var")
    database_url: str = ""  # default: sqlite file in data_dir
    secret_key_file: Path | None = None  # default: data_dir/secret.key
    mock_profile: Path = field(default_factory=lambda: REPO_DIR / "mock" / "default.yaml")
    helper_socket: Path = Path("/run/wap/helper.sock")
    frontend_dist: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8443
    tls_cert: Path | None = None
    tls_key: Path | None = None
    cookie_secure: bool | None = None  # None = automatic: on, unless mock mode without TLS
    session_idle_minutes: int = 30
    session_absolute_hours: int = 12
    login_max_failures: int = 5
    login_window_minutes: int = 15
    country_code: str | None = "DE"
    revisions_keep: int = 50
    argon2_time_cost: int = 3
    argon2_memory_kib: int = 65536
    argon2_parallelism: int = 4
    mock_admin_password: str = "admin"  # noqa: S105 - only used to bootstrap the admin user in mock mode
    max_body_bytes: int = 2 * 1024 * 1024

    def __post_init__(self) -> None:
        for f in fields(self):  # values from the TOML file arrive as strings
            value = getattr(self, f.name)
            if "Path" in str(f.type) and isinstance(value, str):
                setattr(self, f.name, Path(value) if value else None)
        self.data_dir = Path(self.data_dir)
        if not self.database_url:
            self.database_url = f"sqlite:///{(self.data_dir / 'wap.sqlite3').as_posix()}"
        if self.secret_key_file is None:
            self.secret_key_file = self.data_dir / "secret.key"
        if self.frontend_dist is None:
            for candidate in (REPO_DIR / "frontend" / "dist", Path("/opt/wap/frontend")):
                if candidate.is_dir():
                    self.frontend_dist = candidate
                    break
        if self.mode not in ("mock", "linux"):
            raise ValueError(f"WAP_MODE must be 'mock' or 'linux', not {self.mode!r}")
        if self.mode == "linux" and not sys.platform.startswith("linux"):
            raise ValueError("Linux mode can only run on Linux. Use WAP_MODE=mock for development.")
        if self.cookie_secure is None:
            self.cookie_secure = not (self.mode == "mock" and self.tls_cert is None)
        if self.country_code == "":
            self.country_code = None

    @property
    def is_mock(self) -> bool:
        return self.mode == "mock"


def _coerce(value: str, annotation: Any) -> Any:
    text = str(annotation)
    if "bool" in text:
        return value.strip().lower() in ("1", "true", "yes", "on")
    if "int" in text and "Path" not in text:
        return int(value)
    if "Path" in text:
        return Path(value) if value else None
    return value


def load_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {}
    config_file = Path(os.environ.get("WAP_CONFIG", DEFAULT_CONFIG_FILE))
    if config_file.is_file():
        with open(config_file, "rb") as fh:
            values.update(tomllib.load(fh))
    for name in REMOVED_SETTINGS.intersection(values):
        logging.getLogger("wap").warning("Setting %r in %s is no longer used; ignored", name, config_file)
        del values[name]
    names = {f.name: f for f in fields(Settings)}
    for name, f in names.items():
        env = os.environ.get(f"WAP_{name.upper()}")
        if env is not None:
            values[name] = _coerce(env, f.type)
    unknown = set(values) - set(names)
    if unknown:
        raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
    values.update(overrides)
    return Settings(**values)
