"""Running the few external programs the helper needs: `ip`, `iw`, `hostapd`.

No shell is ever involved: argv lists only, programs resolved to absolute paths from a fixed
list of system directories (never from $PATH, which a caller could influence).
"""

from __future__ import annotations

import logging
import os
import subprocess  # argv lists only, shell=False, absolute paths  # nosec B404
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

log = logging.getLogger("wap.helper")

Tool = Literal["ip", "iw", "hostapd"]
TOOLS: tuple[Tool, ...] = ("ip", "iw", "hostapd")
SEARCH_DIRS = ("/usr/sbin", "/sbin", "/usr/bin", "/bin", "/usr/local/sbin")
DEFAULT_TIMEOUT = 15.0


class CommandError(RuntimeError):
    def __init__(self, argv: Sequence[str], returncode: int, output: str) -> None:
        self.argv = list(argv)
        self.returncode = returncode
        self.output = output.strip()
        detail = self.output.splitlines()[-1] if self.output else f"exit code {returncode}"
        super().__init__(f"'{' '.join(self.argv[:4])}' failed: {detail}")


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


class Runner(Protocol):
    def path(self, tool: Tool) -> str: ...

    def run(
        self, tool: Tool, args: Sequence[str], *, check: bool = True, timeout: float = DEFAULT_TIMEOUT
    ) -> Result: ...


def find_tool(name: str, dirs: Sequence[str] = SEARCH_DIRS) -> str | None:
    for d in dirs:
        path = os.path.join(d, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


class SubprocessRunner:
    """Runs a tool from the allowlist. Arguments are passed as a list; nothing is interpreted by a shell."""

    def __init__(self, paths: dict[str, str] | None = None) -> None:
        self._paths = dict(paths or {})

    def path(self, tool: Tool) -> str:
        if tool not in TOOLS:
            raise ValueError(f"tool {tool!r} is not allowed")
        if tool not in self._paths:
            found = find_tool(tool)
            if found is None:
                raise CommandError([tool], 127, f"'{tool}' is not installed")
            self._paths[tool] = found
        return self._paths[tool]

    def run(
        self, tool: Tool, args: Sequence[str], *, check: bool = True, timeout: float = DEFAULT_TIMEOUT
    ) -> Result:
        argv = [self.path(tool), *(str(a) for a in args)]
        log.debug("run %s", " ".join(argv))
        try:
            proc = subprocess.run(  # noqa: S603  # fixed argv, absolute path, no shell  # nosec B603
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandError(argv, -1, f"timed out after {timeout:g} s") from exc
        except OSError as exc:
            raise CommandError(argv, 126, str(exc)) from exc
        result = Result(proc.returncode, proc.stdout, proc.stderr)
        if check and proc.returncode != 0:
            raise CommandError(argv, proc.returncode, proc.stderr or proc.stdout)
        return result
