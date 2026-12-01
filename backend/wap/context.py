"""Application context: the long-lived objects shared by all requests."""

from __future__ import annotations

from dataclasses import dataclass, field

from wap.backends.base import WifiBackend
from wap.db.database import Database
from wap.security.crypto import SecretBox
from wap.security.passwords import PasswordService
from wap.settings import Settings


@dataclass
class AppContext:
    settings: Settings
    db: Database
    backend: WifiBackend
    secrets: SecretBox
    passwords: PasswordService
    apply: ApplyManager = field(init=False)
    auth: AuthService = field(init=False)

    def __post_init__(self) -> None:
        self.apply = ApplyManager(self)
        self.auth = AuthService(self.settings, self.passwords)


from wap.services.auth import AuthService  # noqa: E402
from wap.services.config import ApplyManager  # noqa: E402  (circular import: ApplyManager needs AppContext)
