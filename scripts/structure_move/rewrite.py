"""New text of every file. Every rule reads the OLD text and gives edits; they are applied together, so nothing is rewritten twice.

Rules for the form of an import (the same everywhere):

* Python: relative with one or two dots inside a part (``backend/<part>/``), absolute (``backend.x.y``) otherwise. An import with three
  dots or more becomes absolute even if it is still right.
* Screen: an import by the alias stays one. A relative import stays relative for the own folder, below it, or one folder up;
  anything further becomes the alias (path from ``src/``).
"""
from __future__ import annotations

import ast
import posixpath
import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field

from own_tests import OWN_TESTS
from plan import PUBLISHED, SRC, Plan, module_of

SCREEN = posixpath.dirname(SRC)
TS = (".ts", ".tsx", ".js", ".jsx", ".mjs")
#: These name old places on purpose or are written again by hand: the plan itself, the record of the last move, built files.
SKIP = ("docs/structure-map.md", "docs/structure-map.tsv", "docs/module-map.md", "build/", "scripts/structure_move/",
        "frontend/Ragnarok_default/package-lock.json")
#: Here the published addresses stay as they are.
KEEP_PUBLISHED = ("docs/plugin.md", "example_plugins/", "example_modules/")


@dataclass
class Left:
    path: str  # new path of the file
    line: int
    text: str
    why: str
    code: bool  # used when the program or a test runs, as far as can be told; else a comment or a document


@dataclass
class Result:
    counts: Counter = field(default_factory=Counter)
    left: list[Left] = field(default_factory=list)


class File:
    """One file being rewritten: its old text, its two places and the edits so far."""

    def __init__(self, plan: Plan, path: str, text: str, result: Result) -> None:
        self.plan, self.path, self.text, self.result = plan, path, text, result
        self.new_path = plan.files.get(path, path)
        self.edits: list[tuple[int, int, str]] = []
        self.taken: list[tuple[int, int]] = []  # spans other rules must not touch
        self.given: list[tuple[int, int]] = []  # spans whose new text is stated (SET, CIRCLES, OWN_TESTS): no rule changes or reports them
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.code: list[tuple[int, int]] | None = None  # spans of strings in code (Python only)

    def line(self, at: int) -> int:
        return bisect_right(self.starts, at)

    def free(self, start: int, end: int) -> bool:
        return all(end <= a or start >= b for a, b in self.taken)

    def edit(self, start: int, end: int, new: str, kind: str) -> None:
        if any(start < b and a < end for a, b in self.given):
            return
        self.taken.append((start, end))
        if self.text[start:end] != new:
            self.edits.append((start, end, new))
            self.result.counts[kind] += 1

    def is_code(self, at: int) -> bool:
        if self.code is not None:
            return any(a <= at < b for a, b in self.code)
        if self.path.endswith(TS):
            start = self.starts[self.line(at) - 1]
            before = self.text[start:at].lstrip()
            return not before.startswith(("*", "//", "/*", "{/*")) and "//" not in before
        return self.path.endswith((".json", ".ps1", ".sh", ".command", ".bat", ".css", ".yml", ".html"))

    def leave(self, at: int, text: str, why: str, code: bool | None = None) -> None:
        if not any(a <= at < b for a, b in self.given):
            self.result.left.append(Left(self.new_path, self.line(at), text, why, self.is_code(at) if code is None else code))

    def done(self) -> str:
        out, last = [], 0
        for start, end, new in sorted(self.edits):
            out += [self.text[last:start], new]
            last = end
        return "".join([*out, self.text[last:]])


# ── Python ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def import_name(target: str, package: str) -> str:
    """How code in ``package`` names the module ``target``."""
    t, p = target.split("."), package.split(".")
    if len(p) >= 2 and t[: len(p)] == p:
        return "." + ".".join(t[len(p):])
    if len(p) >= 3 and t[: len(p) - 1] == p[:-1]:
        return ".." + ".".join(t[len(p) - 1:])
    return target


def _package(path: str) -> str:
    name = module_of(path) or ""
    return name if path.endswith("/__init__.py") else name.rpartition(".")[0]


def _absolute(package: str, level: int, module: str | None) -> str:
    if not level:
        return module or ""
    base = package.split(".")
    base = base[: len(base) - level + 1]
    return ".".join([*base, *([module] if module else [])])


def python(f: File) -> None:
    """Imports, places counted from ``__file__``, joined path pieces, names built from ``__package__``."""
    tree = ast.parse(f.text)
    lines = f.text.split("\n")

    def at(line: int, col: int) -> int:
        return f.starts[line - 1] + len(lines[line - 1].encode()[:col].decode())

    def span(node: ast.AST) -> tuple[int, int]:
        return at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset)

    nodes = list(ast.walk(tree))  # once: walking is the slow part
    docs = {id(n.value) for n in nodes if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    f.code = [span(n) for n in nodes if isinstance(n, (ast.Constant, ast.JoinedStr)) and id(n) not in docs
              and (isinstance(n, ast.JoinedStr) or isinstance(n.value, str))]
    parents = {id(c): n for n in nodes for c in ast.iter_child_nodes(n)} if "__file__" in f.text or " / " in f.text else {}
    old_pkg, new_pkg = _package(f.path), _package(f.new_path)
    in_backend = f.path.startswith("backend/")
    for node in nodes:
        if f.given and hasattr(node, "lineno"):
            start, end = span(node)
            if any(start < b and a < end for a, b in f.given):
                continue
        if isinstance(node, ast.ImportFrom) and (in_backend or not node.level):
            _import_from(f, node, span(node), old_pkg, new_pkg)
        elif isinstance(node, ast.JoinedStr):
            _from_package(f, node, span(node), old_pkg, new_pkg)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and not isinstance(parents.get(id(node)), ast.BinOp):
            _joined_path(f, node, span)
        elif isinstance(node, (ast.Tuple, ast.List)) and "glob(" in f.text:
            words = [e.value for e in node.elts if isinstance(e, ast.Constant)]
            if len(words) == len(node.elts) and {"app", "pypsa"} & set(words):
                f.leave(span(node)[0], f.text[slice(*span(node))], "a list of folders to search: the parts stand beside app now, so it would search less without a word", code=True)
        elif isinstance(node, ast.Name) and node.id == "__file__":
            _own_place(f, node, parents, span)


def submodule(plan: Plan, base: str, name: str) -> str | None:
    """The old name of the module that ``from base import name`` gives, or ``None`` when it gives a value."""
    full = f"{base}.{name}"
    return full if full in plan.modules and name not in plan.bound.get(base, ()) else None


def _import_from(f: File, node: ast.ImportFrom, where: tuple[int, int], old_pkg: str, new_pkg: str) -> None:
    plan, (start, end) = f.plan, where
    base = _absolute(old_pkg, node.level, node.module)
    if base.split(".")[0] != "backend":
        return
    f.taken.append(where)
    if f.path.startswith(KEEP_PUBLISHED) and base in PUBLISHED:
        return
    groups: list[tuple[str, list[str]]] = []  # in the order of the import: some modules register things when they are imported
    changed = False
    for alias in node.names:
        sub = submodule(plan, base, alias.name)
        new = plan.modules.get(sub or base)
        if new is None:
            f.leave(start, ast.unparse(node), f"imports from {base}, which is not in the table or is a group that ends", code=True)
            return
        module, name = (new.rpartition(".")[0], new.rpartition(".")[2]) if sub else (new, alias.name)
        kept = alias.asname or alias.name
        changed |= name != alias.name
        if not groups or groups[-1][0] != module:
            groups.append((module, []))
        groups[-1][1].append(name if kept == name else f"{name} as {kept}")
    text = f.text[start:end]
    if len(groups) == 1 and not changed:
        [(module, _)] = groups
        said = re.match(r"from(\s+)(\.*\s*[\w.]*)(\s+)import\b", text)
        still = _absolute(new_pkg, node.level, node.module) if f.new_path.startswith("backend/") else base
        if still == module and node.level <= 2:
            return
        name = import_name(module, new_pkg) if node.level else module
        f.edits.append((start + said.start(2), start + said.end(2), name))
    else:
        note = re.search(r"#.*", text)
        noqa = f"  {note.group()}" if note and "noqa" in note.group() else ""
        if note and not noqa:
            f.leave(start, note.group(), "a comment inside an import that was cut in several; put it back", code=True)
        line = f.starts[f.line(start) - 1]
        before = f.text[line:start]
        joint = "\n" + before if not before.strip() else "; "
        parts = [f"from {import_name(m, new_pkg) if node.level else m} import {', '.join(names)}" for m, names in groups]
        tail = re.match(r"[ \t]*#[^\n]*", f.text[end:])
        if joint != "; ":  # each line needs its noqa
            if tail and "noqa" in tail.group():
                parts = [p + tail.group() for p in parts[:-1]] + parts[-1:]
            else:
                parts = [p + noqa for p in parts]
        f.edits.append((start, end, joint.join(parts)))
        f.result.counts["Python imports cut in several"] += 1
    f.result.counts["Python imports"] += 1


def _from_package(f: File, node: ast.JoinedStr, where: tuple[int, int], old_pkg: str, new_pkg: str) -> None:
    """``f"{__package__}.worker"``: right as long as the module stays beside this file."""
    first = node.values[0] if node.values else None
    if not (isinstance(first, ast.FormattedValue) and isinstance(first.value, ast.Name) and first.value.id == "__package__"):
        return
    rest = node.values[1:]
    if len(rest) == 1 and isinstance(rest[0], ast.Constant):
        old = old_pkg + re.match(r"[\w.]*", rest[0].value).group()
        new = f.plan.modules.get(old)
        if new and new != new_pkg + old[len(old_pkg):]:
            f.edit(*where, '"' + new + rest[0].value[len(old) - len(old_pkg):] + '"', "names built from __package__")
        return
    # f"{__package__}.{name}": which modules it means can only be the strings of this file that name one beside it.
    words = {f.text[a + 1:b - 1] for a, b in f.code or ()}
    away = {w: f.plan.modules[f"{old_pkg}.{w}"] for w in sorted(words) if f.plan.modules.get(f"{old_pkg}.{w}", f"{new_pkg}.{w}") != f"{new_pkg}.{w}"}
    if not away:
        return
    said = f.text[slice(*where)]
    if len(rest) == 2 and isinstance(rest[0], ast.Constant) and rest[0].value == "." and isinstance(rest[1], ast.FormattedValue):
        table = ", ".join(f'"{w}": "{m}"' for w, m in away.items())
        f.edit(*where, f"{{{table}}}.get({ast.unparse(rest[1].value)}, {said})", "names built from __package__")
    else:
        f.leave(where[0], said, f"not beside this file any more: {', '.join(away.values())}", code=True)


def _joined_path(f: File, node: ast.BinOp, span) -> None:
    """``ROOT / "backend" / "app" / "run"``."""
    pieces = []
    while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        pieces.insert(0, node.right)
        node = node.left
    words = []
    for p in pieces:
        if not (isinstance(p, ast.Constant) and isinstance(p.value, str)):
            break
        words.append(p)
    if not words or words[0].value.split("/")[0] not in ("backend", "frontend", "app", "pypsa", "src", "features"):
        return
    old = "/".join(w.value for w in words)
    if len(words) == 1 and "/" in old:
        return  # one piece of text: the rule for paths in text
    new, why = Paths(f.plan).place(old, f.path)
    start, end = span(words[0])[0], span(words[-1])[1]
    if new and new != old:
        f.edit(start, end, " / ".join(f'"{w}"' for w in new.split("/")), "joined path pieces")
    elif old not in ("backend", "frontend") and (why or old in ("app", "pypsa", "features")):
        f.leave(start, f.text[start:end], why or "a folder whose content goes to several places", code=True)


def _own_place(f: File, node: ast.Name, parents: dict, span) -> None:
    """``Path(__file__).resolve().parents[2] / "docs"``: count again from the new place."""
    call = parents.get(id(node))
    if not (isinstance(call, ast.Call) and ast.unparse(call.func).endswith("Path")):
        return
    here, up, base_start = call, 0, None
    while True:
        attr = parents.get(id(here))
        if not isinstance(attr, ast.Attribute):
            break
        after = parents.get(id(attr))
        if attr.attr in ("resolve", "absolute") and isinstance(after, ast.Call) and base_start is None:
            here = after
        elif attr.attr == "parent":
            base_start = base_start or span(here)[1]
            here, up = attr, up + 1
        elif attr.attr == "parents" and isinstance(after, ast.Subscript) and isinstance(after.slice, ast.Constant):
            base_start = base_start or span(here)[1]
            here, up = after, up + after.slice.value + 1
        elif attr.attr == "with_name" and isinstance(after, ast.Call) and isinstance(after.args[0], ast.Constant):
            old = posixpath.join(posixpath.dirname(f.path), after.args[0].value)
            if f.plan.new(old) not in (None, posixpath.join(posixpath.dirname(f.new_path), after.args[0].value)):
                f.leave(span(node)[0], ast.unparse(after), f"the file is in {f.plan.new(old)} now", code=True)
            return
        else:
            break
    if not up or not f.path.startswith(("backend/", "scripts/")):
        return
    end = span(here)[1]
    folder = f.path
    for _ in range(up):
        folder = posixpath.dirname(folder)
    tail, outer = "", parents.get(id(here))
    if isinstance(outer, ast.BinOp) and isinstance(outer.op, ast.Div) and outer.left is here and isinstance(outer.right, ast.Constant):
        tail = str(outer.right.value)
        follow = parents.get(id(outer))
        while isinstance(follow, ast.BinOp) and isinstance(follow.op, ast.Div) and isinstance(follow.right, ast.Constant):
            tail, follow = f"{tail}/{follow.right.value}", parents.get(id(follow))
    whole = posixpath.join(folder, tail).rstrip("/")
    # Where the thing meant is now, and which folder above the new file leads to it by the same tail.
    goal = f.plan.new(whole) or f.plan.folders.get(whole) or (whole if tail and folder in ("", "backend") else None)
    if goal is None and tail:
        goal = posixpath.join(f.plan.folders.get(folder) or folder, tail)
    if tail and folder in ("", "backend") and goal != whole:
        goal = whole  # the tail is text of its own and rewritten by the other rules
    if not tail and folder in ("", "backend", "backend/tests"):
        goal = folder
    probe, ups = f.new_path, 0
    while probe:
        probe, ups = posixpath.dirname(probe), ups + 1
        if posixpath.join(probe, tail).rstrip("/") == goal:
            if ups != up:
                f.edits.append((base_start, end, ".parent" if ups == 1 else f".parents[{ups - 1}]"))
                f.result.counts["places counted from __file__"] += 1
            return
    f.leave(span(node)[0], f.text[span(call)[0]:end], f"meant {whole or 'the repository root'}, now {goal}", code=True)


# ── screen ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

SPEC = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(\s*(?:/\*.*?\*/\s*)?|\bimport\s+|\brequire\s*\(\s*|\bjest\.\w+(?:<[^\n]*>)?\(\s*)(['"])([^'"\n]+)\1""")
ENDINGS = ("", ".ts", ".tsx", ".js", ".jsx", ".json", ".css", "/index.ts", "/index.tsx", "/index.js")


def _screen_file(files, base: str) -> tuple[str, str] | None:
    return next(((base + e, e) for e in ENDINGS if base + e in files), None)


def screen(f: File) -> None:
    """Imports, ``import()``, ``require()``, ``jest.mock()`` and files read from ``__dirname``."""
    if not f.path.startswith(SCREEN + "/"):
        return
    old_dir, new_dir = posixpath.dirname(f.path), posixpath.dirname(f.new_path)
    for m in SPEC.finditer(f.text):
        spec, relative = m.group(2), m.group(2).startswith(".")
        found = _screen_file(f.plan.files, posixpath.normpath(posixpath.join(old_dir if relative else SRC, spec)))
        if not found:
            if relative:
                f.leave(m.start(2), spec, "an import that leads to no file")
            continue
        old, ending = found
        new = f.plan.files[old]
        new = new[: len(new) - len(ending)] if ending else new
        kind = "jest.mock paths" if "jest." in m.group(0) else "import() and require()" if "(" in m.group(0) else "screen imports"
        if relative:
            if posixpath.normpath(posixpath.join(new_dir, spec)) == new:
                f.taken.append(m.span(2))
                continue
            way = posixpath.relpath(new, new_dir)
            text = way if way.startswith("../") else f"./{way}"
            if way.startswith("../../"):
                text = posixpath.relpath(new, SRC)
        else:
            text = posixpath.relpath(new, SRC)
        f.edit(*m.span(2), text, kind)
    for m in re.finditer(r"""__dirname\s*,\s*(['"])([^'"]+)\1((?:\s*,\s*(['"])[^'"]+\4)*)""", f.text):
        old = posixpath.normpath(posixpath.join(old_dir, m.group(2)))
        new = f.plan.new(old) or f.plan.folders.get(old)
        if old.split("/")[0] in ("backend", "frontend") and not new:
            new = old  # not a tracked thing: it does not move
        if new:
            f.edit(*m.span(2), posixpath.relpath(new, new_dir), "paths from __dirname")


def styles(f: File) -> None:
    old_dir, new_dir = posixpath.dirname(f.path), posixpath.dirname(f.new_path)
    for m in re.finditer(r"""(?:@import\s+(?:url\()?|url\()(['"])(\.[^'"]+)\1""", f.text):
        new = f.plan.new(posixpath.normpath(posixpath.join(old_dir, m.group(2))))
        if new:
            way = posixpath.relpath(new, new_dir)
            f.edit(*m.span(2), way if way.startswith("../") else f"./{way}", "style imports")
        else:
            f.leave(m.start(2), m.group(2), "a style file that is not there")


# ── names and paths in text ─────────────────────────────────────────────────────────────────────────────────────────────

DOTTED = re.compile(r"(?<![\w./\\-])backend\.(?:app|pypsa|mcp|tests)\b(?:\.[A-Za-z_]\w*)*")
ROLE = re.compile(r"(?<=:)(mod|func|class|data|meth|attr|exc|obj|const):`(~?)(\.+[A-Za-z_][\w.]*)`")
#: Also after a shell variable for the root and after an ellipsis (``frontend/.../features/a.ts``).
PATH = re.compile(r"(?:(?<![$\w/\\*.@:~-])|(?<=\$ROOT/)|(?<=\$\{ROOT\}/)|(?<=/\.\.\./)|(?<=\u2026/))(?:\.{1,2}[/\\])*[\w@*-][\w@.*-]*(?:[/\\](?!\.\.\./)[\w@.*-]+)+/?")
#: First words of a path that is ours; anything else in a text is no path of the repository.
OLD_STARTS = ("backend/app/", "backend/pypsa", "backend/mcp/tools/", "backend/tests/", "features/", "src/features", "src/lib", "src/shared", "src/shell",
              "src/config", "src/styles")


class Paths:
    """Finds the file or folder that a piece of text names, and writes its new place in the same style."""

    #: A text may start at any of these folders; the second is the start of the new text.
    BASES = (("", ""), ("backend/", "backend/"), (SCREEN + "/", SCREEN + "/"), (SRC + "/", SRC + "/"), (SRC + "/features/", SRC + "/"),
             ("backend/app/", "backend/"), ("backend/pypsa/", "backend/"), ("backend/mcp/", "backend/mcp/"), ("backend/mcp/tools/", "backend/mcp/tools/"))

    def __init__(self, plan: Plan) -> None:
        self.plan = plan

    def _at(self, path: str, short: bool) -> str | None:
        """New place of a file or folder; ``""`` when it is there but goes to several places."""
        plan = self.plan
        if new := plan.new(path):
            return new
        if not short and path in plan.folders:
            return plan.folders[path] or ""
        if path.startswith(SRC + "/") and "." not in posixpath.basename(path) and (found := _screen_file(plan.files, path)):
            return plan.files[found[0]].removesuffix(found[1])
        return None

    def place(self, text: str, holder: str) -> tuple[str | None, str]:
        """``(new text, "")``, or ``(None, why)`` when it is ours but not clear, or ``(None, "")`` when it is not ours."""
        path = text.rstrip("/")
        end = text[len(path):]
        attr = re.fullmatch(r"(.*/\w+)(\.[A-Za-z_]\w*)", path)
        if attr and path.startswith("backend/") and self.plan.new(path) is None and self.plan.new(attr.group(1) + ".py"):
            return self.plan.new(attr.group(1) + ".py").removesuffix(".py") + attr.group(2), ""  # a/b/module.NAME
        if path.startswith("."):
            for start in (posixpath.dirname(holder), SCREEN):
                old = posixpath.normpath(posixpath.join(start, path))
                new = self._at(old, short=False)
                if new:
                    begin = posixpath.dirname(self.plan.files.get(holder, holder)) if start != SCREEN else SCREEN
                    way = posixpath.relpath(new, begin)
                    return ("./" if path.startswith("./") and not way.startswith(".") else "") + way + end, ""
            return None, ""
        hits: dict[str, str] = {}
        for base, new_base in self.BASES:
            first = path.split("/")[0]
            whole = base == "" or (base == "backend/" and first in ("app", "pypsa")) or (base == SCREEN + "/" and first == "src") or (
                base == SRC + "/" and first in ("features", "lib", "shared", "shell"))
            if whole is False and "." not in posixpath.basename(path):
                continue
            new = self._at(base + path, short=not whole)
            if new == "":
                return None, "a folder whose content goes to several places"
            if new:
                said = new[len(new_base):] if new.startswith(new_base) else new
                if base in ("backend/app/", "backend/pypsa/", SRC + "/features/") and new == base + path:
                    said = path
                hits[new] = said
                if whole:
                    break
        if len(hits) == 1:
            return next(iter(hits.values())) + end, ""
        if hits:
            return None, "may be " + " or ".join(sorted(hits))
        if path.startswith(OLD_STARTS):
            return None, "looks like a path of a moved folder, but leads to nothing"
        return None, ""


def text(f: File) -> None:
    """Module names and paths in strings, comments, documents, scripts and settings."""
    plan = f.plan
    for m in DOTTED.finditer(f.text):
        if not f.free(*m.span()):
            continue
        parts = m.group().split(".")
        size = next(n for n in range(len(parts), 0, -1) if ".".join(parts[:n]) in plan.modules)
        old, rest = ".".join(parts[:size]), parts[size:]
        if not rest and f.text[m.end():m.end() + 1] == "/":
            continue
        new = plan.modules[old]
        if f.path.startswith(KEEP_PUBLISHED) and old in PUBLISHED:
            f.taken.append(m.span())
        elif rest and old in ("backend", "backend.app", "backend.tests") and rest[0] not in plan.bound.get(old, ()):
            f.leave(m.start(), m.group(), "looks like a module, but there is none of this name")
        elif new is None:
            f.leave(m.start(), m.group(), "a group that ends; its features go to several places")
        elif rest and rest[0] not in plan.bound.get(old, {rest[0]}):
            f.leave(m.start(), m.group(), f"{old} has no {rest[0]}")
        else:
            f.edit(*m.span(), ".".join([new, *rest]), "module names in strings" if f.is_code(m.start()) else "module names in comments and documents")
    if f.path.startswith("backend/") and f.path.endswith(".py"):
        old_pkg, new_pkg = _package(f.path), _package(f.new_path)
        for m in ROLE.finditer(f.text):
            dots = len(m.group(3)) - len(m.group(3).lstrip("."))
            full = _absolute(old_pkg, dots, m.group(3)[dots:]).split(".")
            size = next((n for n in range(len(full), 0, -1) if ".".join(full[:n]) in plan.modules), 0)
            new = plan.modules.get(".".join(full[:size]))
            if size < 2 or new is None:
                f.leave(m.start(), m.group(3), "a reference in a docstring that leads to nothing")
                continue
            name = import_name(new, new_pkg)
            rest = ".".join(full[size:])
            f.edit(*m.span(3), name + ("." if rest and not name.endswith(".") else "") + rest, "module names in comments and documents")
    paths = Paths(plan)
    windows = f.path.endswith((".ps1", ".bat", ".md"))
    for m in PATH.finditer(f.text):
        said = m.group().rstrip(".")
        if ("\\" in said and not windows) or not f.free(m.start(), m.start() + len(said)):
            continue
        slash = "\\" if "\\" in said else "/"
        path = said.replace("\\", "/")
        if "*" in path:
            stem = path[: path.index("*")].rstrip("/")
            if stem.startswith(OLD_STARTS) or stem in ("features", "shell", "shared", "lib"):
                f.leave(m.start(), said, "a pattern over an old folder")
            continue
        new, why = paths.place(path, f.path)
        if f.path.endswith(".py") and "glob(" in f.text and f.is_code(m.start()) and (away := plan.elsewhere(path.rstrip("/"))):
            f.leave(m.start(), said, f"a folder that is searched; files of it are now in {', '.join(away)} too")
        if new:
            f.edit(m.start(), m.start() + len(said), new.replace("/", slash), "paths in strings and scripts" if f.is_code(m.start()) else "paths in comments and documents")
        elif why:
            f.leave(m.start(), said, why)
    if f.code is not None and f.path.startswith(("backend/", "scripts/")):
        _short_names(f)


def _short_names(f: File) -> None:
    """Strings in code such as ``"core/settings"``: a unit of the old tree, not a path that can be found."""
    units = {p.removeprefix(b) for p in f.plan.folders for b in ("backend/app/", "backend/") if p.startswith(("backend/app/", "backend/pypsa/"))}
    for start, end in f.code or ():
        word = f.text[start:end].strip("'\"")
        if "/" in word and word in units and f.free(start + 1, end - 1):
            f.leave(start, word, "names a folder of the old tree")


#: Settings that name the tree and that no rule can work out: file, old text, new text. Where the old text is not there, nothing happens.
PARTS = ("app", "model", "network", "generation", "renewables", "storage", "demand", "market", "policy", "structure", "run", "results", "analysis",
         "tools", "settings", "plugins")
_screen = ", ".join(f'"{p}"' for p in PARTS if p != "storage")
#: Two tests search the code of the market. Its files go to these folders; one folder alone would find less without a word.
_MARKET = ("app/exchange", "app/expansion", "app/finance", "market", "policy/carbon", "policy/support", "structure/stages")
_market = "MARKET = [REPO_ROOT / \"backend\" / name for name in (\n    " + ", ".join(f'"{p}"' for p in _MARKET) + ")]"
SET = (
    ("backend/tests/_layout.py", 'top="backend/app"', 'top="backend"'),
    ("backend/tests/_layout.py", 'engine="backend/pypsa"', 'engine="backend/run/engine"'),
    ("backend/tests/_layout.py", 'shared="core"', 'shared="app"'),
    ("backend/tests/_layout.py", 'screen="frontend/Ragnarok_default/src/features"', 'screen="frontend/Ragnarok_default/src"'),
    ("backend/tests/_layout.py", 'screen_folders=("frontend/Ragnarok_default/src/features",)',
     f'screen_folders=tuple(f"frontend/Ragnarok_default/src/{{name}}" for name in (\n        {_screen}, "training"))'),
    ("backend/tests/_import_graph.py", "SET_ASIDE = ('pypsa/utils', 'core/settings')", "SET_ASIDE = ('app/utils', 'app/project_settings')"),
    *((f"backend/tests/{name}.py", 'MARKET = REPO_ROOT / "backend/app/market"', _market) for name in ("test_market_rules", "test_market_policies")),
    *((f"backend/tests/{name}.py", 'MARKET.rglob("*.py")', '(p for folder in MARKET for p in folder.rglob("*.py"))') for name in ("test_market_rules", "test_market_policies")),
    (".claude/launch.json", '"--reload-dir",\n        "backend/app"', '"--reload-dir",\n        "backend"'),
)

#: Two pairs of files import each other. In one folder the package always came first and hid it; in two folders it fails when the other one is first.
_LIMITS = "from backend.app.expansion import total_limits  # the module, not its names: it may be half loaded here"
_FINANCE = "backend/app/market/project_finance"
CIRCLES = (
    (f"{_FINANCE}/assets.py", "from .total_limits import YEARLY, Totals, yearly_rows", _LIMITS),
    (f"{_FINANCE}/assets.py", "in yearly_rows(tables)", "in total_limits.yearly_rows(tables)"),
    (f"{_FINANCE}/assets.py", 'c.text("kind", YEARLY)', 'c.text("kind", total_limits.YEARLY)'),
    (f"{_FINANCE}/assets.py", "totals = Totals(tables)", "totals = total_limits.Totals(tables)"),
    (f"{_FINANCE}/__init__.py", "from .total_limits import Held, Totals", _LIMITS),
    (f"{_FINANCE}/__init__.py", "totals = Totals(now)", "totals = total_limits.Totals(now)"),
    (f"{_FINANCE}/__init__.py", "totals: Totals, assets: list[Row], held: list[Held]", "totals: total_limits.Totals, assets: list[Row], held: list[total_limits.Held]"),
    (f"{_FINANCE}/formulas.py", "from typing import Any\n\nfrom .inputs import Setup\n",
     "from typing import TYPE_CHECKING, Any\n\nif TYPE_CHECKING:  # project_finance imports this file\n    from backend.market.companies.project_finance.inputs import Setup\n"),
)


def _part_folders(f: File) -> None:
    """The folders that exist after the move: a part whose code is still to be cut out of another file (``storage``) comes with that cut."""
    old = 'PART_FOLDERS: tuple[str, ...] = ("app",)'
    if f.path == "backend/paths.py" and (at := f.text.find(old)) >= 0:
        there = {new.split("/")[1] for new in f.plan.files.values() if new.startswith("backend/")}
        parts = ", ".join(f'"{p}"' for p in PARTS if p in there)
        f.edit(at, at + len(old), f"PART_FOLDERS: tuple[str, ...] = (\n    {parts},\n)", "settings that name the tree")


def fixed(f: File) -> None:
    _part_folders(f)
    for rows, kind in ((SET, "settings that name the tree"), (CIRCLES, "import circles opened"), (OWN_TESTS, "tests that describe the folders")):
        for path, old, new in rows:
            if f.path != path:
                continue
            if (at := f.text.find(old)) >= 0:
                f.edit(at, at + len(old), new, kind)
            elif rows is not SET:
                f.leave(0, old.strip().splitlines()[0], "the script knows an edit for this text and does not find it any more: see CIRCLES in rewrite.py or own_tests.py", code=True)
    f.given = list(f.taken)


def rewrite(plan: Plan, path: str, source: str, result: Result) -> str:
    """The new text of one file."""
    if path.startswith(SKIP) or path in plan.merged:
        return source
    f = File(plan, path, source, result)
    fixed(f)
    if path.endswith(".py"):
        python(f)
    elif path.endswith(TS):
        screen(f)
    elif path.endswith(".css"):
        styles(f)
    text(f)
    return f.done()
