"""The helper's operation allowlist and request dispatch (OS independent, unit-tested everywhere).

Request: `{"op": "<name>", "args": {...}}`. Response: `{"ok": true, "result": ...}` or
`{"ok": false, "error": {"code": "...", "message": "..."}}`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from wap.core.models import DesiredState
from wap.core.wire import WireError, decode, encode

from .core import HelperCore, HelperError

log = logging.getLogger("wap.helper")

MAX_REQUEST_BYTES = 256 * 1024
MAX_RADIOS = 16
MAX_NETWORKS_PER_RADIO = 32

Operation = Callable[[HelperCore, dict[str, Any]], Any]


def _no_args(fn: Callable[[HelperCore], Any]) -> Operation:
    def call(core: HelperCore, args: dict[str, Any]) -> Any:
        if args:
            raise HelperError("bad_request", "this operation takes no arguments")
        return fn(core)

    return call


def _apply(core: HelperCore, args: dict[str, Any]) -> None:
    if set(args) != {"desired"}:
        raise HelperError("bad_request", "expected exactly one argument: desired")
    try:
        desired = decode(DesiredState, args["desired"], "desired")
    except WireError as exc:
        raise HelperError("bad_request", str(exc)) from exc
    if len(desired.radios) > MAX_RADIOS or any(
        len(r.networks) > MAX_NETWORKS_PER_RADIO for r in desired.radios
    ):
        raise HelperError("bad_request", "too many radios or networks")
    core.apply(desired)


# The complete list of operations. There is deliberately no generic "run command" operation.
OPERATIONS: dict[str, Operation] = {
    "ping": _no_args(lambda core: "pong"),
    "capabilities": _no_args(HelperCore.capabilities),
    "uplinks": _no_args(HelperCore.uplinks),
    "runtime": _no_args(HelperCore.runtime),
    "stations": _no_args(HelperCore.stations),
    "neighbors": _no_args(HelperCore.neighbors),
    "interfaces": _no_args(HelperCore.interfaces),
    "services": _no_args(HelperCore.services),
    "system_info": _no_args(HelperCore.system_info),
    "regulatory": _no_args(HelperCore.regulatory),
    "apply": _apply,
    "rollback": _no_args(HelperCore.rollback),
}


def error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def dispatch(core: HelperCore, raw: bytes) -> dict[str, Any]:
    """Handle one request (already read from the socket). Never raises."""
    try:
        if len(raw) > MAX_REQUEST_BYTES:
            raise HelperError("bad_request", "request too large")
        try:
            req = json.loads(raw)
        except ValueError as exc:
            raise HelperError("bad_request", "invalid JSON") from exc
        if not isinstance(req, dict) or set(req) - {"op", "args"}:
            raise HelperError("bad_request", "invalid request")
        op = req.get("op")
        args = req.get("args", {})
        if not isinstance(op, str) or op not in OPERATIONS:
            raise HelperError("unknown_operation", "unknown operation")
        if not isinstance(args, dict):
            raise HelperError("bad_request", "args must be an object")
        return {"ok": True, "result": encode(OPERATIONS[op](core, args))}
    except HelperError as exc:
        return error(exc.code, exc.message)
    except Exception:
        # Never send details back (they could echo input); the admin finds them in the helper log.
        log.exception("internal error while handling a request")
        return error("internal", "internal helper error (see the helper log)")
