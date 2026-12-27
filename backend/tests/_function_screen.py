"""The screen side of :mod:`backend.tests._function_check`, read as text: the tabs, the sections and the routes they call.

The menu bar is the ``menu`` of every function folder, in the order of the one list that collects them. Nothing here names a file: a menu and the list
are found by what stands in them, and a component by the import of the file that shows it. Only what an old project may name, the 18 tabs and 46
sections of before, is read from the tables of the map.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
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
                if p not in seen and "export const FUNCTIONS" not in text(p):  # the list of all menus is not part of one view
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
    if out or (begins == address and address.count("/") > 2):
        return out
    return [r for r in routes if re.sub(r"\{[^}]*\}", "x", r.split(" ", 1)[1]).startswith(begins)]


@dataclass(frozen=True)
class Item:
    """What a function of the menu shows: a whole view (``tab``) or a section."""

    id: str
    label: str
    tab: str | None
    shows: str  # the source that draws a section: its component is the first one in it


@dataclass(frozen=True)
class Menu:
    id: str
    label: str
    file: Path
    items: tuple[Item, ...]
    action: str | None


def _entries(array: str) -> list[str]:
    """The source of each entry of an array, cut at the commas that are not inside of brackets or a text."""
    out, depth, start, quote = [], 0, 0, ""
    for i, c in enumerate(array):
        if quote:
            quote = "" if c == quote else quote
        elif c in "'`\"":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            out.append(array[start:i])
            start = i + 1
    return [e for e in map(str.strip, [*out, array[start:]]) if e]


def _stated(source: str, key: str) -> str | None:
    found = re.search(rf"\b{key}: '([^']*)'", source)
    return found.group(1) if found else None


def _item(source: str) -> Item:
    """An entry of ``items``: an object, or a call of one of the three helpers that make one."""
    if source.startswith("{"):
        return Item(_stated(source, "id") or "", _stated(source, "label") or "", _stated(source, "tab"), source)
    helper, _, given = source.partition("(")
    words = re.findall(r"'([^']*)'", given)
    if helper == "compositesItem":
        return Item(words[0], "Composites", words[0], "")
    if helper == "forgeTool":
        return Item(f"forge:{words[0]}", words[0], None, "forgeTool")
    if helper == "outagesItem":
        return Item(words[0], words[1], None, f"<{given.rstrip(') ').rsplit(',', 1)[1].strip()} />")
    raise AssertionError(f"an entry of a menu that this check cannot read: {source}")


def menus() -> list[Menu]:
    """Every function of the menu bar, in its order: the files that state a menu, by the list that collects them."""
    of: dict[Path, Menu] = {}
    for path in sources():
        if "export const menu: FunctionMenu = {" in text(path):
            body = text(path).split("export const menu: FunctionMenu = {", 1)[1]
            array = re.search(r"\n  items: \[(.*?)\],?\n", body, flags=re.DOTALL)
            assert array, f"{path}: its items were not found"
            of[path] = Menu(_stated(body, "id") or "", _stated(body, "label") or "", path, tuple(map(_item, _entries(array.group(1)))), _stated(body, "action"))
    registry = next(p for p in sources() if "export const FUNCTIONS" in text(p))
    named = {name: resolve(place, registry) for name, place in re.findall(r"import \{ menu as (\w+) \} from '([^']+)'", text(registry))}
    listed = [named.get(name) for name in re.findall(r"\w+", text(registry).split("export const FUNCTIONS", 1)[1].split("= [", 1)[1].split("]", 1)[0])]
    assert len(set(listed)) == len(listed) and set(listed) == set(of), f"the menus and their list differ: {sorted(map(str, set(listed) ^ set(of)))}"
    return [of[p] for p in listed if p]


def _imported(name: str, path: Path) -> Path | None:
    """The file of a component a file uses; the file itself when it is defined there."""
    named = re.search(rf"""import\s+(?:\w+\s*,\s*)?(?:\{{[^}}]*\b{name}\b[^}}]*\}}|{name})\s+from\s+['"]([^'"]+)['"]""", text(path))
    if named:
        return resolve(named.group(1), path)
    return path if re.search(rf"\b(?:function|const|class) {name}\b", text(path)) else None


def component_of_view(tab: str) -> Path | None:
    """The file of the component drawn while ``tab`` is open: by a condition in the app, or by a table of tabs and components."""
    for path in sources():
        after = text(path).split(f"tab === '{tab}' &&", 1)
        if len(after) > 1 and (shown := re.search(r"<([A-Z]\w+)", after[1])):
            return _imported(shown.group(1), path)
    for path in sources():
        table = re.search(r"const VIEWS: Record<\w+, [^=]*?> = \{(.*?)\n\};", text(path), flags=re.DOTALL)
        if table and (shown := re.search(rf"^\s*'?{re.escape(tab)}'?: (\w+),", table.group(1), flags=re.MULTILINE)):
            return _imported(shown.group(1), path)
    return None


def component_of_section(menu: Menu, item: Item) -> Path | None:
    if item.shows == "forgeTool":
        helper = _imported("forgeTool", menu.file)
        tools = next(text(p) for p in sources() if "export const OPERATIONS" in text(p))
        return helper if f"id: '{item.label}'" in tools.split("export const OPERATIONS", 1)[1].split("];", 1)[0] else None
    shown = re.search(r"<([A-Z]\w+)", item.shows)
    return _imported(shown.group(1), menu.file) if shown else None


def old_places() -> tuple[list[str], dict[str, str], dict[str, tuple[str, str]]]:
    """What projects of before the menu followed the parts may name: ``(tabs, {section: its function in the map}, {tab that ended: (key of its open section, first section)})``."""
    tabs = [name for cells in _table_rows("### Views") for name in re.findall(r"`(\w+)`", cells[0])]
    sections = {cells[0].strip("`"): cells[3] for cells in _table_rows("### Sections of the old Settings")}
    saved = next(text(p) for p in sources() if "export function savedPlace" in text(p))
    ended = {tab: (key, first) for tab, key, first in re.findall(r"^  (\w+): \['([^']+)', '(\w+)'\],", saved.split("OLD_SECTION", 1)[1].split("};", 1)[0], flags=re.MULTILINE)}
    return tabs, sections, ended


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
    seen: dict[str, Item] = {}
    at: dict[str, list[str]] = {}
    for menu in menus():
        right = f"folder: '{menu.file.parent.relative_to(SCREEN).as_posix()}'" in text(menu.file) and bool(menu.label) and bool(menu.items or menu.action)
        part.add(menu.id, "on", "menu", menu.id, "ok" if right else "bug", f"{menu.label}: {len(menu.items)} items" if right else "it does not state its folder, or it has no name or nothing to open")
        for item in menu.items:
            kind = "section" if item.tab is None else "tab"
            name = f"{item.id} in {menu.id}" if item.id in seen else item.id  # one that several parts show, each with its own component
            seen.setdefault(item.id, item)
            at.setdefault(item.id, []).append(menu.id)
            right = bool(item.id and item.label)
            part.add(menu.id, "on", kind, name, "ok" if right else "bug", item.label if right else "it has no id or no name")
            _look(part, menu.id, kind, name, component_of_view(item.tab) if item.tab else component_of_section(menu, item), routes)
    tabs, sections, ended = old_places()
    for tab in tabs:
        if tab.lower() in ended:  # the view ended: it opens the section that was open
            key, first = ended[tab.lower()]
            where = at.get(first, [""])[0]
            part.add(where or "app/shell", "on", "old tab", tab, "ok" if where else "bug", f"opens the section kept in {key}, else {first}" if where else f"its first section {first} is in no menu")
        else:  # the tab of a view, or of the sections of a function
            found = [m.id for m in menus() if any(i.tab == tab for i in m.items) or m.id == tab.lower()]
            part.add(found[0] if found else "app/shell", "on", "old tab", tab, "ok" if found else "bug", "still a tab" if found else "no function has it")
    for section, place in sections.items():
        found, stated = at.get(section, []), functions.of_place(place)
        right = bool(found) and found[0] == stated
        part.add(stated, "on", "old section", section, "ok" if right else "bug", "in " + ", ".join(found) if right else f"the map says {stated}, the menu has it in {found or 'no function'}")
    for address in sorted(addresses(sources())):
        found = served(address, routes)
        part.add(functions.of_code(part.routes()[found[0]].endpoint) if found else "app/shell", "connected", "address", address, "ok" if found else "bug",
                 "the screen calls it; " + (", ".join(found) if len(found) < 4 else f"{len(found)} routes") if found else "the screen calls it and no route answers")
