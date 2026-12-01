"""Linux backend: a thin client for the privileged `wap-helper` (see wap.helper).

Every method sends one request over the helper's Unix socket and decodes the typed result.
The web app itself never runs `ip`/`iw`/`hostapd` and needs no privileges.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from wap.backends.base import ApplyError, BackendError
from wap.core.models import (
    DesiredState,
    InterfaceInfo,
    Neighbor,
    RadioCapabilities,
    RadioRuntime,
    Regulatory,
    ServiceStatus,
    Station,
    SystemInfo,
    UplinkInfo,
)
from wap.core.wire import WireError, decode, encode
from wap.settings import Settings

MAX_RESPONSE_BYTES = 16 * 1024 * 1024
QUERY_TIMEOUT = 15.0
APPLY_TIMEOUT = 300.0  # several radios, each up to 30 s (90 s with automatic channel selection)

Transport = Callable[[dict[str, Any], float], dict[str, Any]]


class HelperError(BackendError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class HelperApplyError(ApplyError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def unix_transport(path: Path) -> Transport:
    def send(request: dict[str, Any], timeout: float) -> dict[str, Any]:
        af_unix = getattr(socket, "AF_UNIX", None)
        if af_unix is None:
            raise BackendError("Unix sockets are not available on this platform.")
        sock = socket.socket(af_unix, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            try:
                sock.connect(str(path))
            except FileNotFoundError as exc:
                raise BackendError(f"The WiFi helper is not running (socket {path} not found).") from exc
            except PermissionError as exc:
                raise BackendError(f"No permission to connect to the WiFi helper ({path}).") from exc
            sock.sendall(json.dumps(request).encode())
            sock.shutdown(socket.SHUT_WR)
            chunks: list[bytes] = []
            size = 0
            while chunk := sock.recv(65536):
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise BackendError("Response from the WiFi helper is too large.")
        except TimeoutError as exc:
            raise BackendError("The WiFi helper did not answer in time.") from exc
        except OSError as exc:
            raise BackendError(f"Communication with the WiFi helper failed: {exc}") from exc
        finally:
            sock.close()
        try:
            response = json.loads(b"".join(chunks))
        except ValueError as exc:
            raise BackendError("Invalid response from the WiFi helper.") from exc
        if not isinstance(response, dict):
            raise BackendError("Invalid response from the WiFi helper.")
        return response

    return send


class LinuxBackend:
    def __init__(self, settings: Settings, transport: Transport | None = None) -> None:
        self._transport = transport or unix_transport(settings.helper_socket)

    @property
    def mode(self) -> Literal["linux"]:
        return "linux"

    def _call(self, op: str, args: dict[str, Any] | None = None, timeout: float = QUERY_TIMEOUT) -> Any:
        request: dict[str, Any] = {"op": op}
        if args:
            request["args"] = args
        response = self._transport(request, timeout)
        if response.get("ok") is True:
            return response.get("result")
        err = response.get("error") or {}
        code = str(err.get("code", "unknown"))
        message = str(err.get("message", "unknown error"))
        if code in ("apply_failed", "validation_failed", "rollback_failed"):
            raise HelperApplyError(code, message)
        raise HelperError(code, f"WiFi helper: {message}")

    def _get(self, op: str, tp: Any) -> Any:
        data = self._call(op)
        try:
            return decode(tp, data, op)
        except WireError as exc:
            raise BackendError(f"Unexpected data from the WiFi helper: {exc}") from exc

    def ping(self) -> bool:
        return bool(self._call("ping") == "pong")

    def capabilities(self) -> list[RadioCapabilities]:
        result: list[RadioCapabilities] = self._get("capabilities", list[RadioCapabilities])
        return result

    def uplinks(self) -> list[UplinkInfo]:
        result: list[UplinkInfo] = self._get("uplinks", list[UplinkInfo])
        return result

    def runtime(self) -> list[RadioRuntime]:
        result: list[RadioRuntime] = self._get("runtime", list[RadioRuntime])
        return result

    def stations(self) -> list[Station]:
        result: list[Station] = self._get("stations", list[Station])
        return result

    def neighbors(self) -> list[Neighbor]:
        result: list[Neighbor] = self._get("neighbors", list[Neighbor])
        return result

    def apply(self, desired: DesiredState) -> None:
        self._call("apply", {"desired": encode(desired)}, timeout=APPLY_TIMEOUT)

    def rollback(self) -> None:
        self._call("rollback", timeout=APPLY_TIMEOUT)

    def interfaces(self) -> list[InterfaceInfo]:
        result: list[InterfaceInfo] = self._get("interfaces", list[InterfaceInfo])
        return result

    def services(self) -> list[ServiceStatus]:
        result: list[ServiceStatus] = self._get("services", list[ServiceStatus])
        return result

    def system_info(self) -> SystemInfo:
        result: SystemInfo = self._get("system_info", SystemInfo)
        return result

    def regulatory(self) -> Regulatory:
        result: Regulatory = self._get("regulatory", Regulatory)
        return result
