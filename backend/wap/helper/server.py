"""Unix-socket server of `wap-helper` (runs as root).

Protocol: the client connects, sends one JSON object `{"op": "<name>", "args": {...}}`, shuts down
its sending side and reads one JSON response `{"ok": true, "result": ...}` or
`{"ok": false, "error": {"code": "...", "message": "..."}}`. One request per connection.

Linux only (Unix sockets, SO_PEERCRED); the OS-independent part is wap.helper.ops.

Only processes running as root or as one of the allowed users (default: `wap`) may connect;
this is checked with SO_PEERCRED in addition to the socket's file permissions (0660, group wap).
"""

from __future__ import annotations

import argparse
import contextlib
import grp
import json
import logging
import os
import pwd
import signal
import socket
import socketserver
import struct
import sys
import threading
from pathlib import Path
from typing import Any

from .core import HelperCore, SysFS
from .hostapd import HostapdCtrl, PopenLauncher
from .ops import MAX_REQUEST_BYTES, dispatch, error
from .tools import SubprocessRunner

log = logging.getLogger("wap.helper")

WATCHDOG_INTERVAL = 5.0


def peer_uid(sock: socket.socket) -> int | None:
    so_peercred = getattr(socket, "SO_PEERCRED", None)
    if so_peercred is None:
        return None
    creds = sock.getsockopt(socket.SOL_SOCKET, so_peercred, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)
    return int(uid)


class _Handler(socketserver.BaseRequestHandler):
    server: HelperServer

    def handle(self) -> None:
        sock: socket.socket = self.request
        sock.settimeout(30)
        uid = peer_uid(sock)
        # Read the (size-limited) request before answering, also from rejected peers: closing a socket
        # with unread data resets the connection and the client would never see the error reply.
        chunks: list[bytes] = []
        size = 0
        try:
            while size <= MAX_REQUEST_BYTES:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
        except OSError:
            return
        if uid is None or uid not in self.server.allowed_uids:
            log.warning("rejected connection from uid %s", uid)
            self._send(error("forbidden", "not allowed"))  # the request is never parsed
            return
        self._send(dispatch(self.server.core, b"".join(chunks)))

    def _send(self, response: dict[str, Any]) -> None:
        with contextlib.suppress(OSError):
            self.request.sendall(json.dumps(response).encode())


class HelperServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, core: HelperCore, allowed_uids: set[int]) -> None:
        self.core = core
        self.allowed_uids = allowed_uids
        super().__init__(path, _Handler)


def create_server(
    path: Path, core: HelperCore, allowed_uids: set[int], group: str | None = None
) -> HelperServer:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()
    old = os.umask(0o117)
    try:
        server = HelperServer(str(path), core, allowed_uids)
    finally:
        os.umask(old)
    if group is not None:
        os.chown(path, 0, grp.getgrnam(group).gr_gid)
    os.chmod(path, 0o660)  # group 'wap' = the web app; SO_PEERCRED is checked as well  # nosec B103
    return server


def _watchdog(core: HelperCore, stop: threading.Event) -> None:
    while not stop.wait(WATCHDOG_INTERVAL):
        try:
            core.watchdog()
        except Exception:
            log.exception("watchdog error")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="wap-helper", description="Privileged WiFi helper for wap (runs as root)."
    )
    p.add_argument("--socket", default=os.environ.get("WAP_HELPER_SOCKET", "/run/wap/helper.sock"))
    p.add_argument("--run-dir", default=os.environ.get("WAP_HELPER_RUN_DIR", "/run/wap"))
    p.add_argument(
        "--allow-user", action="append", default=None, help="user allowed to connect (default: wap)"
    )
    p.add_argument("--group", default="wap", help="group owning the socket (default: wap)")
    p.add_argument("--log-level", default=os.environ.get("WAP_HELPER_LOG_LEVEL", "INFO"))
    args = p.parse_args(argv)

    # Below WARNING to stdout, the rest to stderr: OpenRC logs stdout as daemon.info, stderr as daemon.err.
    out = logging.StreamHandler(sys.stdout)
    out.addFilter(lambda record: record.levelno < logging.WARNING)
    err = logging.StreamHandler(sys.stderr)
    err.setLevel(logging.WARNING)
    logging.basicConfig(
        level=args.log_level.upper(), format="%(levelname)s %(name)s: %(message)s", handlers=[out, err]
    )
    if not sys.platform.startswith("linux"):
        log.error("wap-helper only runs on Linux")
        return 2
    if os.geteuid() != 0:
        log.error("wap-helper must run as root")
        return 2

    allowed = {0}
    for user in args.allow_user or ["wap"]:
        try:
            allowed.add(pwd.getpwnam(user).pw_uid)
        except KeyError:
            log.warning("user %r does not exist; only root can connect", user)
    group: str | None = args.group
    try:
        grp.getgrnam(args.group)
    except KeyError:
        log.warning("group %r does not exist; socket is root-only", args.group)
        group = None

    run_dir = Path(args.run_dir)
    core = HelperCore(
        SubprocessRunner(),
        PopenLauncher(),
        HostapdCtrl(run_dir / "hostapd"),
        run_dir,
        SysFS(),
    )
    core.prepare_dirs()
    server = create_server(Path(args.socket), core, allowed, group)

    stop = threading.Event()

    def on_signal(signum: int, _frame: Any) -> None:
        log.info("received signal %d, shutting down", signum)
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    threading.Thread(target=_watchdog, args=(core, stop), daemon=True).start()
    threading.Thread(target=core.restore, daemon=True).start()
    log.info("wap-helper listening on %s", args.socket)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        core.shutdown()
        Path(args.socket).unlink(missing_ok=True)
        log.info("wap-helper stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
