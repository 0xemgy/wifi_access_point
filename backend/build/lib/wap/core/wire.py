"""JSON wire format between `wap-web` and the privileged `wap-helper`.

Stdlib only. `encode` turns dataclasses into JSON-compatible values; `decode` rebuilds them
*strictly*: unknown keys, missing required keys, wrong types and values outside a `Literal`
are rejected. The helper relies on this as the first layer of input validation.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from typing import Any, Union, get_args, get_origin, get_type_hints

_HINTS: dict[type, dict[str, Any]] = {}


class WireError(ValueError):
    """Data received over the wire does not match the expected structure."""


def encode(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: encode(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, (list, tuple)):
        return [encode(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): encode(v) for k, v in obj.items()}
    return obj


def decode(tp: Any, data: Any, path: str = "$") -> Any:
    """Decode `data` into type `tp` (a dataclass or a typing expression)."""
    origin = get_origin(tp)
    if tp is Any:
        return data
    if origin in (Union, types.UnionType):
        args = get_args(tp)
        if data is None:
            if type(None) in args:
                return None
            raise WireError(f"{path}: value required")
        errors = []
        for arg in args:
            if arg is type(None):
                continue
            try:
                return decode(arg, data, path)
            except WireError as exc:
                errors.append(str(exc))
        raise WireError(errors[0] if len(errors) == 1 else f"{path}: no matching type")
    if origin is typing.Literal:
        if not any(type(data) is type(a) and data == a for a in get_args(tp)):
            raise WireError(f"{path}: unexpected value")
        return data
    if origin is tuple:
        args = get_args(tp)
        if not isinstance(data, list | tuple):
            raise WireError(f"{path}: list expected")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(decode(args[0], x, f"{path}[{i}]") for i, x in enumerate(data))
        if len(args) != len(data):
            raise WireError(f"{path}: {len(args)} items expected")
        return tuple(decode(a, x, f"{path}[{i}]") for i, (a, x) in enumerate(zip(args, data, strict=True)))
    if origin is list:
        (arg,) = get_args(tp)
        if not isinstance(data, list):
            raise WireError(f"{path}: list expected")
        return [decode(arg, x, f"{path}[{i}]") for i, x in enumerate(data)]
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return _decode_dataclass(tp, data, path)
    if tp is bool:
        if not isinstance(data, bool):
            raise WireError(f"{path}: boolean expected")
        return data
    if tp is int:
        if not isinstance(data, int) or isinstance(data, bool):
            raise WireError(f"{path}: integer expected")
        return data
    if tp is float:
        if not isinstance(data, int | float) or isinstance(data, bool):
            raise WireError(f"{path}: number expected")
        return float(data)
    if tp is str:
        if not isinstance(data, str):
            raise WireError(f"{path}: string expected")
        return data
    raise WireError(f"{path}: unsupported type {tp!r}")


def _decode_dataclass[T](cls: type[T], data: Any, path: str) -> T:
    if not isinstance(data, dict):
        raise WireError(f"{path}: object expected")
    hints = _HINTS.get(cls)
    if hints is None:
        hints = _HINTS[cls] = get_type_hints(cls)
    fields = {f.name: f for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
    unknown = set(data) - set(fields)
    if unknown:
        raise WireError(f"{path}: unknown field(s) {', '.join(sorted(map(str, unknown)))}")
    kwargs = {}
    for name, f in fields.items():
        if name in data:
            kwargs[name] = decode(hints[name], data[name], f"{path}.{name}")
        elif f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
            raise WireError(f"{path}.{name}: value required")
    return cls(**kwargs)
