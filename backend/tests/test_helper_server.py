"""Real Unix socket between LinuxBackend and the helper server (Linux only; no root needed)."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.test_helper_core import Env, bss, radio, state
from wap.backends.base import BackendError
from wap.backends.linux import LinuxBackend
from wap.settings import Settings

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Unix sockets + SO_PEERCRED")


@pytest.fixture
def short_dir() -> Iterator[Path]:
    # Unix socket paths are limited to ~107 bytes; pytest's tmp_path can be longer.
    import tempfile

    with tempfile.TemporaryDirectory(prefix="wap-") as d:
        yield Path(d)


def serve(env: Env, path: Path, allowed: set[int]):  # type: ignore[no-untyped-def]
    from wap.helper.server import create_server

    server = create_server(path, env.core, allowed)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_round_trip_over_socket(tmp_path: Path, short_dir: Path, settings: Settings) -> None:
    env = Env(tmp_path)
    sock_path = short_dir / "helper.sock"
    server = serve(env, sock_path, {os.getuid()})
    try:
        assert sock_path.stat().st_mode & 0o777 == 0o660
        settings.helper_socket = sock_path
        backend = LinuxBackend(settings)
        assert backend.ping()
        assert len(backend.capabilities()) == 2
        backend.apply(state(radio(bss("Home"))))
        assert backend.runtime()[0].state == "active"
    finally:
        server.shutdown()
        server.server_close()


def test_rejects_other_users(tmp_path: Path, short_dir: Path, settings: Settings) -> None:
    env = Env(tmp_path)
    sock_path = short_dir / "helper.sock"
    server = serve(env, sock_path, {os.getuid() + 4242})
    try:
        settings.helper_socket = sock_path
        with pytest.raises(BackendError, match="not allowed"):
            LinuxBackend(settings).capabilities()
        assert env.system.calls == []
    finally:
        server.shutdown()
        server.server_close()


def test_garbage_does_not_kill_the_server(tmp_path: Path, short_dir: Path, settings: Settings) -> None:
    env = Env(tmp_path)
    sock_path = short_dir / "helper.sock"
    server = serve(env, sock_path, {os.getuid()})
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(sock_path))
        s.sendall(b"\x00\xff garbage")
        s.shutdown(socket.SHUT_WR)
        reply = json.loads(s.recv(65536))
        s.close()
        assert reply["error"]["code"] == "bad_request"
        settings.helper_socket = sock_path
        assert LinuxBackend(settings).ping()
    finally:
        server.shutdown()
        server.server_close()
