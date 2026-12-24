"""Do the imports of every backend file lead somewhere? Read as text, nothing is run: part of :mod:`backend.tests._function_check`.

Many imports stand inside a function and are met only when that line runs, and a program that is started has its module as a text
(``python -m backend....``). Both break without a sign when a file moves, so each is looked up. A row per function of the tree.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from backend.paths import REPO_ROOT

if TYPE_CHECKING:
    from backend.tests._function_check import Functions

BACKEND = REPO_ROOT / "backend"
#: Files that belong to no function: the package files of the folders, the scripts, the paths.
OUTSIDE = "outside the tree"
MODULE = re.compile(r"backend(\.[a-z_]\w*)+(?<!\.log)(?<!\.json)")
FILE = re.compile(r"(backend|frontend|docs)(/[\w.-]+)+\.\w+")


def file_of(module: str) -> Path | None:
    """The file of a module of the backend; its folder where it has no ``__init__.py``."""
    path = REPO_ROOT.joinpath(*module.split("."))
    if path.with_suffix(".py").is_file():
        return path.with_suffix(".py")
    if (path / "__init__.py").is_file():
        return path / "__init__.py"
    return path if path.is_dir() else None


@cache
def names_of(path: Path) -> frozenset[str] | None:
    """The names a file has at its top level; ``None`` when they cannot be known from its text."""
    if path.is_dir():
        return frozenset()
    out: set[str] = {"__name__", "__file__", "__doc__"}

    def take(body: list[ast.stmt]) -> bool:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name == "__getattr__":
                    return False
                out.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                if any(a.name == "*" for a in node.names):
                    return False
                out.update((a.asname or a.name).split(".")[0] for a in node.names)
            else:
                out.update(n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
                for part in ("body", "orelse", "finalbody"):
                    if not take(getattr(node, part, None) or []):
                        return False
                if not all(take(h.body) for h in getattr(node, "handlers", [])):
                    return False
        return True

    return frozenset(out) if take(ast.parse(path.read_text(encoding="utf-8")).body) else None


def lost(path: Path) -> list[tuple[int, str]]:
    """``(line, what)`` of every import and named module or file of a file that leads nowhere."""
    package = path.parent.relative_to(REPO_ROOT).parts
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names if a.name.split(".")[0] == "backend" and file_of(a.name) is None]
        elif isinstance(node, ast.ImportFrom):
            base = ".".join((*package[:len(package) - node.level + 1], *filter(None, [node.module]))) if node.level else str(node.module)
            if base.split(".")[0] != "backend":
                continue
            found = file_of(base)
            if found is None:
                out.append((node.lineno, base))
            elif (names := names_of(found)) is not None:
                out += [(node.lineno, f"{base}.{a.name}") for a in node.names if a.name not in names and a.name != "*" and file_of(f"{base}.{a.name}") is None]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and (
            (MODULE.fullmatch(node.value) and not named(node.value)) or (FILE.fullmatch(node.value) and not (REPO_ROOT / node.value).exists())):
            out.append((node.lineno, node.value))
    return out


def named(text: str) -> bool:
    """Whether a dotted text is a module, or something in one."""
    if file_of(text) is not None:
        return True
    module, _, name = text.rpartition(".")
    found = file_of(module) if module else None
    return found is not None and (names := names_of(found)) is not None and name in names


def by_function(functions: Functions) -> dict[str, list[str]]:
    """``{function: what leads nowhere}`` for every backend file outside the tests."""
    out: dict[str, list[str]] = defaultdict(list)
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(REPO_ROOT)
        if "tests" in rel.parts or "__pycache__" in rel.parts:
            continue
        function = functions.of_file(path)
        out[function if function in functions.names else OUTSIDE] += [f"{rel.as_posix()}:{line} {what}" for line, what in lost(path)]
    return out
