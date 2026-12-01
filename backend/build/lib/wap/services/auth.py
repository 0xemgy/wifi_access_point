"""Login, sessions and brute-force protection."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as OrmSession

from wap.db.models import LoginAttempt, Session, User
from wap.security.passwords import PasswordService, password_policy_problem
from wap.settings import Settings
from wap.timeutil import utcnow

LAST_SEEN_RESOLUTION = timedelta(seconds=60)
IP_FAILURE_FACTOR = 3  # an IP may fail this many times more often than a single username


class LoginLocked(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("too many failed attempts")
        self.retry_after = retry_after


class LoginFailed(Exception):
    pass


class PasswordChangeError(ValueError):
    pass


@dataclass
class NewSession:
    session: Session
    token: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthService:
    def __init__(self, settings: Settings, passwords: PasswordService) -> None:
        self.settings = settings
        self.passwords = passwords

    # -- brute force protection -----------------------------------------------

    def _window_start(self) -> datetime:
        return utcnow() - timedelta(minutes=self.settings.login_window_minutes)

    def check_lock(self, db: OrmSession, username: str, client_ip: str) -> None:
        start = self._window_start()
        last_ok = db.scalar(
            select(func.max(LoginAttempt.ts)).where(
                LoginAttempt.username == username, LoginAttempt.success.is_(True)
            )
        )
        user_start = max(start, last_ok) if last_ok else start
        user_fail = db.scalars(
            select(LoginAttempt.ts)
            .where(
                LoginAttempt.username == username,
                LoginAttempt.success.is_(False),
                LoginAttempt.ts > user_start,
            )
            .order_by(LoginAttempt.ts)
        ).all()
        ip_fail = db.scalars(
            select(LoginAttempt.ts)
            .where(
                LoginAttempt.client_ip == client_ip, LoginAttempt.success.is_(False), LoginAttempt.ts > start
            )
            .order_by(LoginAttempt.ts)
        ).all()
        limit = self.settings.login_max_failures
        window = timedelta(minutes=self.settings.login_window_minutes)
        for fails, max_count in ((user_fail, limit), (ip_fail, limit * IP_FAILURE_FACTOR)):
            if len(fails) >= max_count:
                unlock_at = fails[-max_count] + window
                raise LoginLocked(max(1, int((unlock_at - utcnow()).total_seconds())))

    # -- login / sessions ------------------------------------------------------

    def login(
        self, db: OrmSession, username: str, password: str, client_ip: str, user_agent: str
    ) -> NewSession:
        username = username.strip()[:64]
        self.check_lock(db, username, client_ip)
        user = db.scalar(select(User).where(User.username == username))
        ok = self.passwords.verify(user.password_hash if user else None, password)
        db.add(LoginAttempt(username=username, client_ip=client_ip[:64], success=ok))
        db.execute(delete(LoginAttempt).where(LoginAttempt.ts < utcnow() - timedelta(days=7)))
        if not ok or user is None:
            db.flush()
            raise LoginFailed()
        if self.passwords.needs_rehash(user.password_hash):
            user.password_hash = self.passwords.hash(password)
        return self._create_session(db, user, client_ip, user_agent)

    def _create_session(self, db: OrmSession, user: User, client_ip: str, user_agent: str) -> NewSession:
        token = secrets.token_urlsafe(32)
        s = Session(
            token_hash=hash_token(token),
            public_id=secrets.token_urlsafe(12),
            user_id=user.id,
            csrf_token=secrets.token_urlsafe(32),
            client_ip=client_ip[:64],
            user_agent=user_agent[:256],
        )
        db.add(s)
        db.flush()
        return NewSession(s, token)

    def resolve(self, db: OrmSession, token: str | None) -> Session | None:
        if not token or len(token) > 128:
            return None
        s = db.get(Session, hash_token(token))
        if s is None:
            return None
        now = utcnow()
        idle = timedelta(minutes=self.settings.session_idle_minutes)
        absolute = timedelta(hours=self.settings.session_absolute_hours)
        if now - s.last_seen_at > idle or now - s.created_at > absolute:
            db.delete(s)
            db.flush()
            return None
        if now - s.last_seen_at > LAST_SEEN_RESOLUTION:
            s.last_seen_at = now
        return s

    def expires_at(self, s: Session) -> datetime:
        return min(
            s.last_seen_at + timedelta(minutes=self.settings.session_idle_minutes),
            s.created_at + timedelta(hours=self.settings.session_absolute_hours),
        )

    def change_password(
        self,
        db: OrmSession,
        current: Session,
        old_password: str,
        new_password: str,
        client_ip: str,
        user_agent: str,
    ) -> NewSession:
        user = db.get(User, current.user_id)
        if user is None:
            raise PasswordChangeError("User not found.")
        if not self.passwords.verify(user.password_hash, old_password):
            raise PasswordChangeError("The current password is wrong.")
        if problem := password_policy_problem(new_password, user.username):
            raise PasswordChangeError(problem)
        if self.passwords.verify(user.password_hash, new_password):
            raise PasswordChangeError("The new password must differ from the current one.")
        user.password_hash = self.passwords.hash(new_password)
        user.must_change_password = False
        user.password_changed_at = utcnow()
        # Invalidate all sessions (including the current one) and issue a fresh session.
        db.execute(delete(Session).where(Session.user_id == user.id))
        return self._create_session(db, user, client_ip, user_agent)

    # -- user management -------------------------------------------------------

    def create_user(self, db: OrmSession, username: str, password: str, must_change: bool) -> User:
        user = User(
            username=username, password_hash=self.passwords.hash(password), must_change_password=must_change
        )
        db.add(user)
        db.flush()
        return user

    def set_password(self, db: OrmSession, username: str, password: str, must_change: bool) -> User:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            return self.create_user(db, username, password, must_change)
        user.password_hash = self.passwords.hash(password)
        user.must_change_password = must_change
        user.password_changed_at = utcnow()
        db.execute(delete(Session).where(Session.user_id == user.id))
        return user


def generate_password(length: int = 20) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))
