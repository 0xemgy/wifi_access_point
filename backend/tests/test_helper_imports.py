"""The root helper may only use the standard library and `wap.core` (small attack surface)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

import wap

PACKAGE = Path(wap.__file__).parent
ALLOWED_WAP = ("wap.core", "wap.helper")


def imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append(node.module)
    return out


@pytest.mark.parametrize(
    "path",
    sorted([*PACKAGE.joinpath("helper").glob("*.py"), *PACKAGE.joinpath("core").glob("*.py")]),
    ids=lambda p: f"{p.parent.name}/{p.name}",
)
def test_only_stdlib_and_core(path: Path) -> None:
    for name in imports(path):
        top = name.split(".")[0]
        if top == "wap":
            assert name.startswith(ALLOWED_WAP), f"{path.name} imports {name}"
        else:
            assert top in sys.stdlib_module_names or top == "__future__", f"{path.name} imports {name}"


def test_no_shell_usage() -> None:
    for path in PACKAGE.joinpath("helper").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "shell=True" not in text and "os.system" not in text and "os.popen" not in text, path.name
