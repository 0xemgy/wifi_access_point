"""hostapd process supervision and control-socket client.

One hostapd process per radio (all SSIDs of a radio are BSS of that process). The helper starts
hostapd in the foreground, watches it, restarts it a few times if it crashes and talks to it over
its control socket (the protocol `hostapd_cli` uses).
"""

from __future__ import annotations

import collections
import itertools
import logging
import os
import socket
import subprocess  # fixed argv, absolute path, no shell  # nosec B404
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .parsers import parse_kv, parse_sta

log = logging.getLogger("wap.helper.hostapd")

READY_STATES = {"ENABLED", "DFS"}
STARTING_STATES = {"UNINITIALIZED", "COUNTRY_UPDATE", "ACS", "HT_SCAN", "DFS"}
MAX_RESTARTS = 3
RESTART_WINDOW = 600.0
OUTPUT_LINES = 40


class CtrlError(RuntimeError):
    pass


class StartError(RuntimeError):
    def __init__(self, message: str, output: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.output = list(output)


# --------------------------------------------------------------------------- control socket


class Ctrl(Protocol):
    def request(self, ifname: str, command: str) -> str: ...


class HostapdCtrl:
    """Client for hostapd's control interface (UNIX datagram socket in `ctrl_dir/<ifname>`)."""

    _counter = itertools.count()

    def __init__(self, ctrl_dir: Path, timeout: float = 2.0) -> None:
        self.ctrl_dir = Path(ctrl_dir)
        self.timeout = timeout

    def request(self, ifname: str, command: str) -> str:
        path = self.ctrl_dir / ifname
        if not path.exists():
            raise CtrlError(f"no control socket for {ifname}")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            # Abstract address (leading NUL byte): nothing to clean up in the file system.
            sock.bind(f"\0wap-helper-{os.getpid()}-{next(self._counter)}")
            sock.settimeout(self.timeout)
            sock.connect(str(path))
            sock.send(command.encode())
            while True:
                data = sock.recv(65536).decode(errors="replace")
                if not data.startswith("<"):  # skip unsolicited event messages ("<3>AP-STA-...")
                    return data
        except OSError as exc:
            raise CtrlError(f"{ifname}: {exc}") from exc
        finally:
            sock.close()


def status(ctrl: Ctrl, ifname: str) -> dict[str, str]:
    return parse_kv(ctrl.request(ifname, "STATUS"))


def all_stations(ctrl: Ctrl, ifname: str, limit: int = 1024) -> list[tuple[str, dict[str, str]]]:
    out: list[tuple[str, dict[str, str]]] = []
    parsed = parse_sta(ctrl.request(ifname, "STA-FIRST"))
    while parsed is not None and len(out) < limit:
        out.append(parsed)
        parsed = parse_sta(ctrl.request(ifname, f"STA-NEXT {parsed[0]}"))
    return out


# --------------------------------------------------------------------------- processes


class Process(Protocol):
    pid: int
    output: collections.deque[str]

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float) -> int | None: ...


class Launcher(Protocol):
    def spawn(self, argv: Sequence[str], mask: Callable[[str], str]) -> Process: ...


class _PopenProcess:
    def __init__(self, argv: Sequence[str], mask: Callable[[str], str]) -> None:
        self._proc = subprocess.Popen(  # noqa: S603  # fixed argv, absolute path, no shell  # nosec B603
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
        )
        self.pid = self._proc.pid
        self.output: collections.deque[str] = collections.deque(maxlen=OUTPUT_LINES)
        self._mask = mask
        threading.Thread(target=self._read, name=f"hostapd-{self.pid}", daemon=True).start()

    def _read(self) -> None:
        if self._proc.stdout is None:
            return
        for line in self._proc.stdout:
            text = self._mask(line.rstrip())
            self.output.append(text)
            log.info("hostapd[%d]: %s", self.pid, text)

    def poll(self) -> int | None:
        return self._proc.poll()

    def terminate(self) -> None:
        self._proc.terminate()

    def kill(self) -> None:
        self._proc.kill()

    def wait(self, timeout: float) -> int | None:
        try:
            return self._proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return None


class PopenLauncher:
    def spawn(self, argv: Sequence[str], mask: Callable[[str], str]) -> Process:
        return _PopenProcess(argv, mask)


# --------------------------------------------------------------------------- supervisor


@dataclass
class Instance:
    radio_id: str
    key: str  # fingerprint of the configuration (to detect changes)
    argv: list[str]
    ifnames: list[str]
    secrets: list[str]
    proc: Process
    started_at: float
    restarts: list[float] = field(default_factory=list)
    failed: str = ""  # non-empty: gave up restarting, reason
    notice: str = ""  # informational message shown in the UI

    def mask(self, text: str) -> str:
        return masker(self.secrets)(text)


def masker(secrets: Sequence[str]) -> Callable[[str], str]:
    """Return a function that replaces every secret in a text (hostapd output) with asterisks."""
    values = sorted({s for s in secrets if s}, key=len, reverse=True)

    def mask(text: str) -> str:
        for s in values:
            text = text.replace(s, "********")
        return text

    return mask


class Supervisor:
    def __init__(
        self,
        launcher: Launcher,
        ctrl: Ctrl,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.launcher = launcher
        self.ctrl = ctrl
        self.clock = clock
        self.sleep = sleep
        self.instances: dict[str, Instance] = {}
        self._lock = threading.RLock()

    def start(
        self, radio_id: str, key: str, argv: list[str], ifnames: list[str], secrets: list[str]
    ) -> Instance:
        with self._lock:
            self.stop(radio_id)
            mask = masker(secrets)  # ready before the first output line is read
            proc = self.launcher.spawn(argv, mask)
            inst = Instance(radio_id, key, argv, ifnames, secrets, proc, self.clock())
            self.instances[radio_id] = inst
            log.info("started hostapd for radio %s (pid %d)", radio_id, proc.pid)
            return inst

    def stop(self, radio_id: str, timeout: float = 5.0) -> None:
        with self._lock:
            inst = self.instances.pop(radio_id, None)
        if inst is None:
            return
        if inst.proc.poll() is None:
            inst.proc.terminate()
            if inst.proc.wait(timeout) is None:
                inst.proc.kill()
                inst.proc.wait(timeout)
        log.info("stopped hostapd for radio %s", radio_id)

    def stop_all(self) -> None:
        for radio_id in list(self.instances):
            self.stop(radio_id)

    def get(self, radio_id: str) -> Instance | None:
        with self._lock:
            return self.instances.get(radio_id)

    def alive(self, radio_id: str) -> bool:
        inst = self.get(radio_id)
        return inst is not None and not inst.failed and inst.proc.poll() is None

    def wait_ready(self, radio_id: str, timeout: float) -> str:
        """Wait until hostapd reports ENABLED (or DFS: radar check running). Returns the state."""
        inst = self.get(radio_id)
        if inst is None:
            raise StartError("hostapd is not running")
        deadline = self.clock() + timeout
        state = "?"
        while True:
            code = inst.proc.poll()
            if code is not None:
                raise StartError(f"hostapd exited with code {code}", inst.proc.output)
            try:
                state = status(self.ctrl, inst.ifnames[0]).get("state", "?")
            except CtrlError:
                state = "starting"
            if state in READY_STATES:
                return state
            if state in ("DISABLED", "NO_IR"):
                raise StartError(f"hostapd reports state {state}", inst.proc.output)
            if self.clock() >= deadline:
                raise StartError(
                    f"hostapd did not become ready within {timeout:g} s (state {state})", inst.proc.output
                )
            self.sleep(0.25)

    def check(self, prepare: Callable[[Instance], None] | None = None) -> None:
        """Watchdog tick: restart hostapd processes that died unexpectedly (with a limit).

        `prepare` runs before each restart, without holding the lock (it may take several seconds).
        """
        with self._lock:
            instances = list(self.instances.values())
        for inst in instances:
            if inst.failed or inst.proc.poll() is None:
                continue
            now = self.clock()
            inst.restarts = [t for t in inst.restarts if now - t < RESTART_WINDOW]
            if len(inst.restarts) >= MAX_RESTARTS:
                inst.failed = f"hostapd crashed repeatedly (exit code {inst.proc.poll()})"
                log.error("radio %s: %s; giving up", inst.radio_id, inst.failed)
                continue
            log.warning("radio %s: hostapd exited with code %s, restarting", inst.radio_id, inst.proc.poll())
            inst.restarts.append(now)
            if prepare is not None:
                try:
                    prepare(inst)
                except (RuntimeError, OSError) as exc:  # CommandError and StartError are RuntimeErrors
                    log.error("radio %s: preparing the restart failed: %s", inst.radio_id, exc)
                    continue
            with self._lock:
                if self.instances.get(inst.radio_id) is inst and inst.proc.poll() is not None:
                    inst.proc = self.launcher.spawn(inst.argv, inst.mask)
                    inst.started_at = self.clock()
