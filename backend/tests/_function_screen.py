"""The screen side of :mod:`backend.tests._function_check`, read as text: the tabs, the sections and the routes they call.

The tab registry imports icons and the section list is inside one component, so neither can be read in Jest without rendering that component.
Nothing here names a file: a registry is found by what stands in it, and a component by the import of the file that shows it.
"""
from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from backend.tests._function_check import SCREEN, _table_rows

if TYPE_CHECKING:
    from backend.tests._function_check import Part

_IMPORT = re.compile(r"""(?m)^\s*(?:import|export)\s+(?!type\b)(?:[^'";]*?\sfrom\s+)?['"]([^'"]+)['"]|\bimport\(\s*['"]([^'"]+)['"]\s*\)""")
_ADDRESS = re.compile(r"""['"`](?:\$\{[^}]*\})?(/api/(?:\$\{[^}]*\}|[^'"`?\s])*)""")


def sources() -> list[Path]:
    return sorted(p for p in SCREEN.rglob("*.ts*") if p.suffix in (".ts", ".tsx") and ".test." not in p.name and not p.name.endswith(".d.ts"))


@cache
def text(path: Path) -> str:
    """The source without comments, so that an address in a comment is not a call."""
    return re.sub(r"/\*.*?\*/|(?m:^\s*//[^\n]*$)", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)


def resolve(name: str, at: Path) -> Path | None:
    """The file an import names; ``None`` for a package."""
    base = (at.parent / name).resolve() if name.startswith(".") else SCREEN / name
    for p in (base, *(base.with_name(base.name + e) for e in (".ts", ".tsx", ".json", ".css")), base / "index.ts", base / "index.tsx"):
        if p.is_file():
            return p
    return None


@cache
def imports(path: Path) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    """``(files, names of ours that lead nowhere)`` of a source file."""
    files, lost = [], []
    for found in _IMPORT.finditer(text(path)):
        name = found.group(1) or found.group(2)
        target = resolve(name, path)
        if target:
            files.append(target)
        elif name.startswith(".") or (SCREEN / name.split("/")[0]).is_dir():
            lost.append(name)
    return tuple(files), tuple(lost)


def closure(start: Path) -> list[Path]:
    seen, todo = {start}, [start]
    while todo:
        path = todo.pop()
        if path.suffix in (".ts", ".tsx"):
            for p in imports(path)[0]:
                if p not in seen:
                    seen.add(p)
                    todo.append(p)
    return sorted(seen)


def addresses(files: list[Path]) -> set[str]:
    """The ``/api`` addresses written in these files, with ``{}`` for what is filled in."""
    out = set()
    for path in files:
        if path.suffix in (".ts", ".tsx"):
            out |= {re.sub(r"\$?\{[^}]*\}?", "{}", a).rstrip("/") for a in _ADDRESS.findall(text(path))}
    return out


def served(address: str, routes: list[str]) -> list[str]:
    """The routes of the app an address of the screen can be. A filled-in part may be the end of a word or a query."""
    pattern = re.compile("".join("[^/]*" if part == "{}" else re.escape(part) for part in re.split(r"(\{\})", address)) + "$")
    out = [r for r in routes if pattern.match(re.sub(r"\{[^}]*\}", "x", r.split(" ", 1)[1]))]
    begins = re.sub(r"(\{\})+$", "", address)
    if out or begins == address and address.count("/") > 2:
        return out
    return [r for r in routes if re.sub(r"\{[^}]*\}", "x", r.split(" ", 1)[1]).startswith(begins)]


def tabs() -> dict[str, Path]:
    """``{tab id: the file that registers it}``: the core views and the manifest of each tab-module."""
    out: dict[str, Path] = {}
    listed = set()
    for path in sources():
        body = text(path)
        for name in re.findall(r"export const (\w+): TabModuleDefinition = \{", body):
            out[re.search(r"id: '(\w+)'", body.split(name, 1)[1]).group(1)] = path  # type: ignore[union-attr]
            listed.add(name)
        if "export const CORE_VIEWS" in body:
            for tab in re.findall(r"\bid: '(\w+)', label:", body.split("export const CORE_VIEWS", 1)[1]):
                out[tab] = path
    registry = next(text(p) for p in sources() if "export const TAB_MODULES" in text(p)).split("export const TAB_MODULES", 1)[1].split("]", 2)
    named = set(re.findall(r"\w+Module\b", "".join(registry[:2])))
    assert named == listed, f"tab-modules and their list differ: {sorted(named ^ listed)}"
    return out


def component_of(path: Path, condition: str) -> Path | None:
    """The file of the component ``path`` shows when ``condition`` holds."""
    after = text(path).split(condition, 1)
    shown = re.search(r"<([A-Z]\w+)", after[1]) if len(after) > 1 else None
    if not shown:
        return None
    named = re.search(rf"""import\s+(?:\w+\s*,\s*)?(?:\{{[^}}]*\b{shown.group(1)}\b[^}}]*\}}|{shown.group(1)})\s+from\s+['"]([^'"]+)['"]""", text(path))
    return resolve(named.group(1), path) if named else path


def sections() -> tuple[dict[str, str], Path]:
    """``({section id: label}, the file that shows them)``."""
    for path in sources():
        rows = re.findall(r"\{ id: '(\w+)',\s*label: '([^']+)',\s*group: '\w+' \}", text(path))
        if rows and "section === '" in text(path):
            return dict(rows), path
    raise AssertionError("the list of sections was not found")


def _look(part: Part, function: str, kind: str, item: str, start: Path | None, routes: list[str]) -> None:
    if start is None:
        part.add(function, "connected", kind, item, "bug", "no component is shown for it")
        return
    files = closure(start)
    lost = sorted({f"{name} in {p.relative_to(SCREEN).name}" for p in files if p.suffix in (".ts", ".tsx") for name in imports(p)[1]})
    called = {a: served(a, routes) for a in addresses(files)}
    nowhere = sorted(a for a, found in called.items() if not found)
    problem = "; ".join([f"import leads nowhere: {n}" for n in lost] + [f"no such route: {a}" for a in nowhere])
    part.add(function, "connected", kind, item, "bug" if problem else "ok", problem or f"its component is there; {len(called)} addresses, each a route of the app",
             "" if not problem else str(start.relative_to(SCREEN)))
    part.answer(f"{kind} {item}", sorted(called))


def check(part: Part) -> None:
    routes = list(part.routes())
    functions = part.functions
    place = {re.findall(r"`(\w+)`", cells[0])[i]: cells[2] for cells in _table_rows("### Views") for i in range(len(re.findall(r"`(\w+)`", cells[0])))}
    app = next(p for p in sources() if p.parent == SCREEN and p.name == "App.tsx")
    for tab, file in tabs().items():
        stated = place.get(tab, "")
        where = {"Market": "market", "PostAnalysis": "analysis"}.get(tab) or (tab.lower() if stated == "the same" else functions.of_place(stated)) or functions.of_file(file)
        part.add(where, "on", "tab", tab, "ok" if tab in place else "bug", "registered" if tab in place else "not in the table of the map")
        _look(part, where, "tab", tab, component_of(app, f"tab === '{tab}'"), routes)
    listed, shows = sections()
    place = {cells[0].strip("`"): cells[3] for cells in _table_rows("### Sections of `SettingsView.tsx`")}
    for section in listed:
        where = functions.of_place(place.get(section, "")) or "settings"
        part.add(where, "on", "section", section, "ok" if section in place else "bug", listed[section] if section in place else "not in the table of the map")
        _look(part, where, "section", section, component_of(shows, f"section === '{section}'"), routes)
    for address in sorted(addresses(sources())):
        found = served(address, routes)
        part.add(functions.of_code(part.routes()[found[0]].endpoint) if found else "app/shell", "connected", "address", address, "ok" if found else "bug",
                 "the screen calls it; " + (", ".join(found) if len(found) < 4 else f"{len(found)} routes") if found else "the screen calls it and no route answers")
