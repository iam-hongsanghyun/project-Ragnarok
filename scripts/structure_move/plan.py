"""The plan of the move: the table, the refusals, and where every old path and module name goes.

Nothing here writes. Paths are text from the repository root with ``/``.
"""
from __future__ import annotations

import ast
import os
import posixpath
from collections import Counter, defaultdict
from dataclasses import dataclass, field

SRC = "frontend/Ragnarok_default/src"
ROOTS = ("backend/app", "backend/pypsa", "backend/mcp", "backend/tests", SRC)
#: The group folders end here; they are no prefix of what was in them (``backend.app.modules.reserves`` is not ``backend.app.reserves``).
GONE_INTO = "backend/app/__init__.py"
#: Addresses that plugins import. The script writes a forwarding file for each.
PUBLISHED = ("backend.pypsa", "backend.pypsa.network", "backend.pypsa.network.serialize", "backend.pypsa.results")


class Refused(Exception):
    """The move cannot start. ``args[0]`` is the list of reasons."""


@dataclass(frozen=True)
class Row:
    present: str
    targets: tuple[str, ...]
    action: str


def read_table(text: str) -> list[Row]:
    rows = []
    for number, line in enumerate(text.splitlines()[1:], 2):
        if not line.strip():
            continue
        cells = line.split("\t")
        if len(cells) < 3 or cells[2] not in ("move", "split", "merge", "stay"):
            raise Refused([f"line {number} of the table cannot be read: {line[:120]}"])
        rows.append(Row(cells[0], tuple(cells[1].split(" | ")), cells[2]))
    return rows


def module_of(path: str) -> str | None:
    """``backend/app/x/__init__.py`` -> ``backend.app.x``."""
    if not path.endswith(".py"):
        return None
    dotted = path[:-3].replace("/", ".")
    return dotted.removesuffix(".__init__")


def _bound_names(source: str, package: str) -> set[str]:
    """Names an ``__init__.py`` binds itself. ``from . import x`` binds the submodule, so it does not count."""
    found: set[str] = set()

    def body(nodes) -> None:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.add(node.name)
                continue
            if isinstance(node, ast.ImportFrom):
                own = (node.level == 1 and not node.module) or (not node.level and node.module == package)
                if not own:
                    found.update(a.asname or a.name for a in node.names)
            elif isinstance(node, ast.Import):
                found.update((a.asname or a.name).split(".")[0] for a in node.names)
            else:
                found.update(n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
                for part in ("body", "orelse", "finalbody"):
                    body(getattr(node, part, []))
                for handler in getattr(node, "handlers", []):
                    body(handler.body)

    body(ast.parse(source).body)
    return found


def whole(rows: list[Row]) -> list[Row]:
    """The table with each ``split`` file going whole to its first target, to be cut there later."""
    return [Row(r.present, r.targets[:1], "stay" if r.targets[0] == r.present else "move") if r.action == "split" else r for r in rows]


@dataclass
class Plan:
    """Where things go. ``files`` holds every tracked file, old path -> new path; a merged file is in ``merged`` instead."""

    files: dict[str, str]
    merged: dict[str, str]
    left: tuple[str, ...]  # split files that stay where they are
    modules: dict[str, str | None] = field(default_factory=dict)  # old name -> new name; None: the group is gone
    bound: dict[str, set[str]] = field(default_factory=dict)  # package -> names its __init__ binds
    folders: dict[str, str | None] = field(default_factory=dict)  # old folder -> new folder; None: it goes to several places
    init_files: tuple[str, ...] = ()
    first: dict[str, str] = field(default_factory=dict)  # __init__.py of a folder a split file stays in -> the package that ran before it

    def new(self, path: str) -> str | None:
        """New place of a file; that of the file it joins when it is merged; ``None`` when it is not tracked."""
        return self.files.get(path) or self.merged.get(path)

    def elsewhere(self, folder: str) -> list[str]:
        """Folders outside the new place of ``folder`` (two names deep) that got files of it."""
        goal = self.folders.get(folder)
        if not goal:
            return []
        out = {posixpath.dirname(new) for old, new in self.files.items() if old.startswith(folder + "/") and not new.startswith(goal + "/")}
        return sorted({"/".join(d.split("/")[:3]) for d in out})

    @property
    def moves(self) -> dict[str, str]:
        return {a: b for a, b in self.files.items() if a != b}


def make(rows: list[Row], tracked: list[str], sources: dict[str, str], leave_split: bool) -> Plan:
    """Check the table against the tracked files and build the plan.

    Args:
        rows: The table.
        tracked: Every tracked file of the repository.
        sources: Text of the Python files, by path.
        leave_split: Let ``split`` files stay where they are instead of refusing.

    Raises:
        Refused: with every reason found, not only the first.
    """
    reasons: list[str] = []
    known = set(tracked)
    count = Counter(r.present for r in rows)
    mapped = [f for f in tracked if f.startswith(tuple(r + "/" for r in ROOTS))]
    reasons += [f"no row: {f}" for f in mapped if not count[f]]
    reasons += [f"two rows: {f}" for f, n in count.items() if n > 1]
    reasons += [f"not tracked (moved already?): {f}" for f in count if f not in known]
    split = [r for r in rows if r.action == "split"]
    if split and not leave_split:
        reasons += [f"split row left: {r.present} -> {' | '.join(r.targets)}" for r in split]
    files = {f: f for f in tracked}
    merged: dict[str, str] = {}
    for r in rows:
        if r.action == "move":
            if len(r.targets) != 1:
                reasons.append(f"a move with {len(r.targets)} targets: {r.present}")
            files[r.present] = r.targets[0]
        elif r.action == "stay" and r.targets != (r.present,):
            reasons.append(f"stays, but has another target: {r.present}")
        elif r.action == "merge":
            files.pop(r.present, None)
            merged[r.present] = r.targets[0]
            if r.present in sources and not _only_docstring(sources[r.present]):
                reasons.append(f"merge row with code in it, join it by hand first: {r.present}")
    where: dict[str, list[str]] = defaultdict(list)
    for old, new in files.items():
        where[new.lower()].append(old)
    reasons += [f"same target {files[v[0]]}: {', '.join(v)}" for v in where.values() if len(v) > 1]
    names = {n for n in where if n.endswith(".py")}
    folders = {d for n in where for d in _parents(n)}
    reasons += [f"a module and a package of one name: {n}" for n in sorted(names) if n[:-3] in folders]
    if reasons:
        raise Refused(reasons)

    plan = Plan(files, merged, tuple(r.present for r in split))
    for old in [*files, *merged]:
        name = module_of(old)
        if name and old.startswith("backend/"):
            gone = merged.get(old) == GONE_INTO
            plan.modules[name] = None if gone else module_of(plan.new(old) or "")
            if old.endswith("/__init__.py"):
                plan.bound[name] = _bound_names(sources.get(old, ""), name)
    _map_folders(plan)
    have = set(files.values()) | {f"{p.replace('.', '/')}/__init__.py" for p in PUBLISHED if module_of(f"{p.replace('.', '/')}/x.py")
                                  and p in ("backend.pypsa", "backend.pypsa.network", "backend.pypsa.results")}
    need = {f"{d}/__init__.py" for new in have if new.endswith(".py") and new.startswith(("backend/",))
            and not new.startswith(("backend/scripts/",)) for d in _parents(new)}
    plan.init_files = tuple(sorted(need - have))
    plan.first = {p: module_of(files[p]) or "" for p in plan.init_files if files.get(p, p) != p and not _only_docstring(sources.get(p, ""))}
    return plan


def _only_docstring(source: str) -> bool:
    return all((isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)) or (isinstance(n, ast.ImportFrom) and n.module == "__future__")
               for n in ast.parse(source).body)


def _parents(path: str) -> list[str]:
    out = []
    while path := os.path.dirname(path):
        out.append(path)
    return out


def _map_folders(plan: Plan) -> None:
    inside: dict[str, list[str]] = defaultdict(list)
    for old in [*plan.files, *plan.merged]:
        for folder in _parents(old):
            inside[folder].append(old)
    for folder, olds in inside.items():
        init = f"{folder}/__init__.py"
        if any(plan.files.get(f) == f for f in olds if posixpath.dirname(f) == folder and f not in plan.left) and folder in (*ROOTS, "backend"):
            plan.folders[folder] = folder  # a root that goes on
        elif init in plan.files or init in plan.merged:
            plan.folders[folder] = None if plan.merged.get(init) == GONE_INTO else posixpath.dirname(plan.new(init) or "")
        else:
            whole = {(plan.new(f) or "")[: -len(f) + len(folder)] if (plan.new(f) or "").endswith(f[len(folder):]) else None for f in olds}
            direct = {posixpath.dirname(plan.new(f) or "") for f in olds if posixpath.dirname(f) == folder}
            found = whole if len(whole) == 1 else direct
            plan.folders[folder] = next(iter(found)) if len(found) == 1 else None
