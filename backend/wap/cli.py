"""`wap-admin`: administrative command line (run as root or the `wap` user on the device)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select

from wap.db.database import Database
from wap.db.models import User
from wap.security.passwords import PasswordService
from wap.services.auth import AuthService, generate_password
from wap.settings import load_settings


def _write_secret(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wap-admin", description="WiFi access point administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="create/upgrade the database schema")
    diag = sub.add_parser(
        "diagnose", help="write a diagnostics report (JSON, no secrets) for troubleshooting"
    )
    diag.add_argument("--output", type=Path, help="write to this file instead of standard output")
    for name, text in (
        ("init-admin", "create the admin user if none exists"),
        ("reset-password", "set a new random password for a user"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--username", default="admin")
        p.add_argument(
            "--password-file",
            type=Path,
            help="write the generated password to this file (mode 0600) instead of printing it",
        )
    args = parser.parse_args(argv)

    settings = load_settings()
    db = Database(settings.database_url)
    db.migrate()
    if args.command == "migrate":
        print("Database is up to date.")
        return 0
    if args.command == "diagnose":
        from wap.main import build_backend
        from wap.services.diagnostics import collect

        text = json.dumps(collect(settings, db, build_backend(settings)), indent=2, default=str)
        if args.output:
            args.output.write_text(text + "\n")
            print(f"Diagnostics written to {args.output}")
        else:
            print(text)
        return 0

    auth = AuthService(
        settings,
        PasswordService(settings.argon2_time_cost, settings.argon2_memory_kib, settings.argon2_parallelism),
    )
    with db.transaction() as s:
        exists = s.scalar(select(User).where(User.username == args.username)) is not None
        if args.command == "init-admin" and s.scalar(select(User).limit(1)) is not None:
            print("An admin user already exists; nothing to do.")
            return 0
        if args.command == "reset-password" and not exists:
            print(f"User {args.username!r} does not exist.", file=sys.stderr)
            return 1
        password = generate_password()
        auth.set_password(s, args.username, password, must_change=True)
    if args.password_file:
        _write_secret(args.password_file, password)
        print(f"Password for {args.username!r} written to {args.password_file} (change it at first login).")
    else:
        print(f"Username: {args.username}\nPassword: {password}\n(You must change it at first login.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
