"""Every file sits where ``docs/module-map.md`` says.

The map is the one source: the parts, their functions and sub-functions, the files with a name of their own, the files that still wait in an
old folder and the imports between parts are read from its section 1. To add a function, add it there first; this file needs no edit.

Checked, for the server, the MCP tools, the screen and the tests:

* each file is in ``<part>/<function>`` of the map, and a folder below it is a sub-function of the map, so a function has the same name on every side;
* the map names nothing that is gone, and a file waiting in an old folder names an open item of the checklist in ``docs/structure-map.md``;
* one part imports another only by a row of the map, ``app/`` imports no part, and ``backend/mcp`` never imports the server;
* ``main.py`` defines no route, and ``App.tsx`` calls no server and runs no effect: both belong to a function.
"""
from __future__ import annotations

import ast
import posixpath
import re
import subprocess
from collections.abc import Iterator
from functools import lru_cache
from typing import NamedTuple

import pytest

from backend.paths import PART_FOLDERS, REPO_ROOT, without_menu_folder
from backend.tests import _import_graph as graph
from backend.tests._layout import LAYOUT

MAP_NAME = "docs/module-map.md"
PLAN_NAME = "docs/structure-map.md"
MAIN = "backend/app/main.py"
APP = LAYOUT.top
TOOLS = LAYOUT.tools
SCREEN = LAYOUT.screen
TESTS = "backend/tests"
APP_TSX = f"{SCREEN}/App.tsx"

#: Part -> its folder below ``backend/``, with the folder of the menu when it has one.
FOLDER = {folder.rsplit("/", 1)[-1]: folder for folder in PART_FOLDERS}
MENU_FOLDERS = {folder.split("/")[0] for folder in PART_FOLDERS if "/" in folder}

#: Folders of a function of the screen that say what kind of code they hold; they are no sub-functions.
KINDS = ("api", "cards", "sections", "logic", "__fixtures__")

#: Methods of a FastAPI app or router that add an address.
ROUTE_CALLS = {
    "get", "post", "put", "patch", "delete", "head", "options", "trace", "route", "api_route", "websocket",
    "websocket_route", "add_api_route", "add_route", "add_api_websocket_route", "add_websocket_route",
}

#: Part -> function -> its sub-functions. A part that is one function has no function below it.
Tree = dict[str, dict[str, tuple[str, ...]]]


class ModuleMap(NamedTuple):
    """Section 1 of the map, as data."""

    server: Tree
    screen: Tree  # what only the screen has
    single: tuple[str, ...]  # parts that are one function: files directly in the folder
    others: tuple[str, ...]  # folders in backend/ that are no part
    named: dict[str, str]  # file with a name of its own -> the part or function it belongs to
    tools: dict[str, str]  # tool file below TOOLS with another name -> its function
    waiting: dict[str, tuple[str, tuple[int, ...]]]  # file in an old folder -> (the function it counts as, items that remove it)
    imports: tuple[tuple[str, str], ...]  # (from, to): a part or a part/function on each side

    def subs(self, root: str, part: str) -> dict[str, tuple[str, ...]]:
        """Functions of a part that a file of ``root`` may be in, with their sub-functions. The names of the server hold everywhere."""
        found = dict(self.server.get(part, {}))
        if root in (SCREEN, TOOLS):
            for name, subs in self.screen.get(part, {}).items():
                found[name] = (*found.get(name, ()), *subs)
        return found

    def parts(self, root: str) -> tuple[str, ...]:
        return tuple(self.server) if root == APP else tuple(dict.fromkeys((*self.server, *self.screen)))


def _section(text: str, title: str) -> str:
    match = re.search(rf"^### {re.escape(title)}\n(.*?)(?=^##+ |\Z)", text, re.M | re.S)
    assert match, f"{MAP_NAME} has no section '### {title}'"
    return match[1]


def _rows(section: str) -> list[list[str]]:
    """Body rows of the tables in a section, as lists of cells."""
    lines = [line for line in section.splitlines() if line.startswith("|")]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    return [r for i, r in enumerate(rows)
            if not set("".join(r)) <= set("-: ") and not (i + 1 < len(rows) and set("".join(rows[i + 1])) <= set("-: "))]


def _names(cell: str) -> tuple[str, ...]:
    return tuple(name.strip("/") for name in re.findall(r"`([^`]+)`", cell))


def _tree(section: str, top: str) -> Tree:
    """The tree of a section: two spaces for a part, four for a function, six for a sub-function. A part is named without the folder of its menu."""
    block = re.search(rf"```\n{top}/\n(.*?)```", section, re.S)
    assert block, f"{MAP_NAME}: the tree that starts with '{top}/' is gone"
    tree: Tree = {}
    part = function = ""
    for line in filter(str.strip, block[1].splitlines()):
        name, indent = line.split()[0], len(line) - len(line.lstrip())
        assert name.endswith("/") and indent in (2, 4, 6) and (indent == 2 or part) and (indent < 6 or function), \
            f"{MAP_NAME}: cannot read the tree line {line!r}"
        name = name.strip("/")
        if indent == 2:
            part, function = name.rsplit("/", 1)[-1], ""
            assert name == FOLDER.get(part, part), f"{MAP_NAME}: '{name}' of {top}/ is not the folder of PART_FOLDERS"
            assert part not in tree, f"{MAP_NAME}: '{part}' stands twice in the tree of {top}/"
            tree[part] = {}
        elif indent == 4:
            function = name
            assert function not in tree[part], f"{MAP_NAME}: '{part}/{function}' stands twice in the tree of {top}/"
            tree[part][function] = ()
        else:
            tree[part][function] += (name,)
    return tree


@lru_cache(maxsize=1)
def module_map() -> ModuleMap:
    text = (REPO_ROOT / MAP_NAME).read_text(encoding="utf-8")
    return ModuleMap(
        server=_tree(_section(text, "Backend"), "backend"),
        screen=_tree(_section(text, "Screen"), "src"),
        single=tuple(_names(r[0])[0] for r in _rows(_section(text, "Parts that are one function"))),
        others=tuple(_names(r[0])[0].split("/")[1] for r in _rows(_section(text, "The other places"))),
        named={_names(r[0])[0]: _names(r[1])[0] for r in _rows(_section(text, "Files with a name of their own"))},
        tools={_names(r[0])[0]: _names(r[1])[0] for r in _rows(_section(text, "MCP tool files with another name"))},
        waiting={_names(r[0])[0]: (_names(r[1])[0], tuple(map(int, re.findall(r"\d+", r[2]))))
                 for r in _rows(_section(text, "Files still in an old folder"))},
        imports=tuple((a, b) for r in _rows(_section(text, "Imports between parts")) for a in _names(r[0]) for b in _names(r[1])),
    )


@lru_cache(maxsize=1)
def _all_files() -> tuple[str, ...]:
    """Files of the repository as paths from its root, new and not yet committed ones included, without what Git ignores."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", APP, SCREEN],
                            cwd=REPO_ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return tuple(sorted(path for path in set(filter(None, listed.split("\0"))) if (REPO_ROOT / path).is_file()))


def _files(root: str) -> list[str]:
    """The files the guard reads for one side. Data, scripts and the tests are no code of a part; ``backend/pypsa`` is read, so nothing new hides there."""
    found = [path for path in _all_files() if path.startswith(f"{root}/")]
    if root != APP:
        return found
    skipped = tuple(f"{APP}/{name}/" for name in module_map().others if name != "pypsa")
    return [path for path in found if not path.startswith(skipped) and (path.count("/") > 1 or path.endswith(".py"))]


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _words(name: str) -> list[str]:
    """``fuelCosts`` -> the whole name first, then ``fuel`` and ``Costs``."""
    stem = name.split(".")[0]
    return [stem, *re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+", stem)]


def _place(root: str, *names: str) -> str:
    if root == TOOLS:
        return f"{root}/{names[0]}/{names[-1]}.py"
    return f"{root}/{'/'.join((FOLDER.get(names[0], names[0]), *names[1:]))}/"


def _advice(root: str, parts: tuple[str, ...]) -> str:
    """Where the file belongs: the function or sub-function whose name appears in its path, else how to choose one."""
    the_map = module_map()
    known: dict[str, list[tuple[str, ...]]] = {}
    for part in the_map.parts(root):
        for function, subs in the_map.subs(root, part).items():
            if f"{APP}/{part}/{function}" == LAYOUT.engine:
                continue
            for names in ((part, function), *((part, function, sub) for sub in subs)):
                known.setdefault(_plain(names[-1]), []).append(names)
    in_part = parts[0] in the_map.parts(root)
    for name in reversed(parts[1:] if in_part else parts):
        for word in _words(name):
            places = known.get(_plain(word), [])
            places = [p for p in places if p[0] == parts[0]] or places
            if places:
                return f"It belongs in {' or '.join(_place(root, *p) for p in places)}"
    if in_part and len(parts) > 1:
        return f"The functions of '{parts[0]}' are: {', '.join(the_map.subs(root, parts[0]))}. Put it in one of them"
    return f"Put it in {_place(root, '<part>', '<function>')}; the parts are: {', '.join(the_map.parts(root))}"


def misplaced(path: str) -> str | None:
    """Why ``path`` (from the repository root) is outside the map and where it belongs, or ``None`` when it is in its place."""
    the_map = module_map()
    if path in the_map.named or path in the_map.waiting:
        return None
    root = next(r for r in (TOOLS, APP, SCREEN) if path.startswith(f"{r}/"))
    parts = tuple(path[len(root) + 1:].split("/"))
    if root != TOOLS:
        if len(parts) == 2 and parts[0] in MENU_FOLDERS and parts[1] == "__init__.py":
            return None
        inside = without_menu_folder(parts)
        if inside == parts and parts[0] in FOLDER and FOLDER[parts[0]] != parts[0]:  # the part, without the folder of its menu
            return f"{path} is not in the module map. Put it in {root}/{FOLDER[parts[0]]}/, the folder of the part '{parts[0]}'."
        parts = inside
    part, rest = parts[0], parts[1:]
    if root != SCREEN and parts[-1] == "__init__.py" and len(parts) < 3 and (not rest or part in the_map.parts(SCREEN)):
        return None
    if rest and part in the_map.parts(root):
        functions = the_map.subs(root, part)
        if root == TOOLS:
            known = {part} if part in the_map.single else {name for function, subs in functions.items() for name in (function, *subs)}
            ok = len(rest) == 1 and rest[0].endswith(".py") and (rest[0][:-3] in known or "/".join(parts) in the_map.tools)
        elif part in the_map.single:
            ok = len(rest) == 1 or rest[0] in functions or (root == SCREEN and rest[0] in KINDS)
        else:
            ok = len(rest) > 1 and rest[0] in functions
            if ok and len(rest) > 2 and rest[1] not in functions[rest[0]] and not (root == SCREEN and rest[1] in KINDS):
                names = ", ".join((*functions[rest[0]], *(KINDS if root == SCREEN else ()))) or "none"
                return (f"{path}: '{rest[1]}' is no sub-function of {part}/{rest[0]} (known: {names}). "
                        f"Put it in one of them, or add '{rest[1]}/' below '{rest[0]}/' in {MAP_NAME} (section 1) first.")
        if ok:
            return None
    return f"{path} is not in the module map. {_advice(root, parts)}, or add its function to {MAP_NAME} (section 1) first."


# ── files ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("root", [APP, TOOLS, SCREEN])
def test_every_file_is_in_the_map(root: str) -> None:
    files = _files(root)
    assert files, f"{root} is empty: the guard would check nothing"
    wrong = [message for message in map(misplaced, files) if message]
    assert not wrong, "\n" + "\n".join(wrong)


def test_the_tests_are_in_the_folder_of_their_part() -> None:
    known = {*(FOLDER.get(part, part) for part in module_map().parts(SCREEN)), "mcp", "interaction"}
    data = (f"{TESTS}/fixtures/", f"{TESTS}/interaction/handovers/")
    wrong = []
    for path in (p for p in _all_files() if p.startswith(f"{TESTS}/") and not p.startswith(data)):
        *folders, name = path[len(TESTS) + 1:].split("/")
        if not (name == "__init__.py" or name == "conftest.py" or name.startswith("_") if not folders
                else "/".join(folders) in known or (name == "__init__.py" and "/".join(folders) in MENU_FOLDERS)):
            wrong.append(path)
    assert not wrong, f"a test is in {TESTS}/<part>/, with the folder of the menu above it as in {APP}/; helpers (_*.py) are directly in {TESTS}: {wrong}"


def test_the_parts_are_those_the_program_reads() -> None:
    assert tuple(FOLDER[part] for part in module_map().server) == PART_FOLDERS, f"the parts of {MAP_NAME} and PART_FOLDERS of backend/paths.py differ, or stand in another order"


def test_the_map_names_nothing_that_is_gone() -> None:
    the_map = module_map()
    gone = [f"{APP}/{FOLDER[p]}/{f}/" for p, fs in the_map.server.items() for f in fs if not (REPO_ROOT / APP / FOLDER[p] / f / "__init__.py").is_file()]
    code = _all_files()
    folders = [f"{APP}/{FOLDER[p]}/{f}/{s}/" for p, fs in the_map.server.items() for f, subs in fs.items() for s in subs]
    folders += [f"{SCREEN}/{'/'.join((FOLDER.get(p, p), *n[1:]))}/" for p, fs in the_map.screen.items() for f, subs in fs.items() for n in ((p, f), *((p, f, s) for s in subs))]
    folders += [f"{APP}/{name}/" for name in the_map.others]
    gone += [folder for folder in folders if not any(path.startswith(folder) for path in code)]
    gone += [path for path in the_map.named if path not in code]
    gone += [f"{TOOLS}/{path}" for path in the_map.tools if f"{TOOLS}/{path}" not in code]
    assert not gone, f"{MAP_NAME} section 1 names what does not exist: {gone}"
    units = {f"{p}/{f}" for p in the_map.parts(SCREEN) for f in the_map.subs(SCREEN, p)} | set(the_map.parts(SCREEN))
    owners = {*the_map.named.values(), *the_map.tools.values(), *(unit for unit, _ in the_map.waiting.values()), *the_map.single}
    assert owners <= units, f"{MAP_NAME} section 1: a file belongs to a function that is not in the trees: {sorted(owners - units)}"


def test_a_file_in_an_old_folder_waits_for_an_open_item() -> None:
    """The list cannot go stale: a file that was cut takes its row with it, and an item cannot be ticked while its file is still here."""
    waiting = module_map().waiting
    gone = [path for path in waiting if not (REPO_ROOT / path).is_file()]
    assert not gone, f"{MAP_NAME}, 'Files still in an old folder': these are gone, delete their rows: {gone}"
    plan = (REPO_ROOT / PLAN_NAME).read_text(encoding="utf-8")
    is_open = {int(number): mark == " " for mark, number in re.findall(r"^- \[([ x])\] \*\*(\d+)\.", plan, re.M)}
    wrong = [f"{path}: item {item}" for path, (_, items) in waiting.items() for item in items or (0,) if not is_open.get(item)]
    assert not wrong, f"{MAP_NAME}, 'Files still in an old folder': not an open item of the checklist in {PLAN_NAME}: {wrong}"


@pytest.mark.parametrize(("path", "belongs"), [
    (f"{APP}/carbon_pricing/term.py", f"{APP}/market/policy/carbon/carbon_pricing/"),
    (f"{APP}/app/modules/ev_fleet/fleet.py", f"{APP}/component/demand/ev/"),
    (f"{APP}/app/run_queue.py", f"{APP}/run/queue/"),
    (f"{APP}/app/model/plants/bess.py", f"{APP}/component/generation/plants/"),  # beside files that wait: only the listed ones may stay
    (f"{APP}/pypsa/something.py", f"{APP}/<part>/<function>/"),
    (f"{APP}/model/helpers.py", "The functions of 'model' are: editor"),
    (f"{APP}/something_new.py", f"{APP}/<part>/<function>/"),
    (f"{APP}/market/structure/stages/market_auction/clear.py", "'market_auction' is no sub-function of structure/stages (known: chain"),
    (f"{TOOLS}/tools_siting.py", f"{TOOLS}/renewables/siting.py"),
    (f"{TOOLS}/run/reserves.py", f"{TOOLS}/market/reserves.py"),
    (f"{TOOLS}/market/ledgers.py", "The functions of 'market' are: fuel"),
    (f"{SCREEN}/features/market/fuelCosts/Panel.tsx", f"{SCREEN}/market/market/fuel/"),
    (f"{SCREEN}/market/policy/carbonPricing/Panel.tsx", f"{SCREEN}/market/policy/carbon/carbon_pricing/"),
    (f"{SCREEN}/policy/Panel.tsx", f"{SCREEN}/market/policy/, the folder of the part"),
    (f"{SCREEN}/market/policy/Panel.tsx", "The functions of 'policy' are: carbon"),
    (f"{SCREEN}/results/results/analytics/extra/Card.tsx", "cards"),
    (f"{SCREEN}/features/core/settings/Other.tsx", f"{SCREEN}/<part>/<function>/"),
])
def test_a_wrong_place_is_refused_with_the_right_one(path: str, belongs: str) -> None:
    message = misplaced(path)
    assert message and belongs in message, message


@pytest.mark.parametrize("path", [
    f"{APP}/market/policy/carbon/carbon_pricing/new.py", f"{APP}/settings/new.py", f"{TOOLS}/market/reserves.py", f"{TOOLS}/settings/settings.py",
    f"{SCREEN}/market/market/fuel/cards/New.tsx", f"{SCREEN}/app/shell/tabs/new.ts", f"{SCREEN}/training/tour/new.ts",
])
def test_a_right_place_is_accepted(path: str) -> None:
    assert misplaced(path) is None


# ── imports ──────────────────────────────────────────────────────────────────


def _imports(path: str) -> Iterator[str]:
    """Absolute dotted names a Python file imports, also inside functions, and the places of what it takes by name from the table."""
    package = path.split("/")[:-1]
    tree = ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))
    yield from graph.table_places(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            stem = ".".join([*base, *([node.module] if node.module else [])])
            yield from (f"{stem}.{alias.name}" for alias in node.names)


def _unit(names: tuple[str, ...]) -> str | None:
    """``<part>/<function>`` of a file or a dotted name; the part alone when it is one function; ``None`` when it is no code of a part."""
    the_map = module_map()
    for end in range(len(names), 1, -1):  # a file that waits in an old folder counts as the function it goes to
        for path in ("/".join(names[:end]), "/".join(names[:end]) + ".py", "/".join(names[:end]) + "/__init__.py"):
            if path in the_map.waiting:
                return the_map.waiting[path][0]
    below = LAYOUT.below_top(names) or ()
    if not below or below[0] not in the_map.server:
        return None
    return below[0] if below[0] in the_map.single or len(below) < 2 else "/".join(below[:2])


def test_one_part_imports_another_only_by_a_row_of_the_map() -> None:
    allowed, used, wrong = module_map().imports, set(), set()
    free = LAYOUT.engine[len(APP) + 1:]
    for path in _files(APP):
        source = _unit(tuple(path.split("/")))
        if not path.endswith(".py") or source is None or source == free or path in module_map().named:
            continue  # the engine has a test of its own (test_engine_imports_no_part.py); main.py and the forwarding files join parts
        for name in _imports(path):
            goal = _unit(tuple(name.split(".")))
            if goal is None or goal == free or goal.split("/")[0] in (source.split("/")[0], LAYOUT.shared):
                continue
            rows = {(a, b) for a, b in allowed if a in (source, source.split("/")[0]) and b in (goal, goal.split("/")[0])}
            used |= rows
            if not rows:
                wrong.add(f"{path} imports {goal}: move the shared code, or add the row {source} -> {goal} with its reason")
    assert not wrong, f"\n(allowed list: {MAP_NAME}, 'Imports between parts')\n" + "\n".join(sorted(wrong))
    assert not set(allowed) - used, f"{MAP_NAME}, 'Imports between parts': nothing uses {sorted(set(allowed) - used)}"


#: Files of ``app/`` that name parts because they join them. No other file may: the part registers, or its parent hands it over.
JOINS_PARTS = (MAIN, f"{APP}/app/run_store.py", f"{SCREEN}/app/shell/tabs/registry.ts", f"{SCREEN}/app/shell/tabs/sectionProps.ts")


def _screen_imports(path: str) -> Iterator[tuple[str, ...]]:
    """Paths below ``src`` that a file of the screen imports, as names: ``import``, ``export ... from``, ``import()`` and ``require()``."""
    for name in re.findall(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\(\s*)['"]([^'"]+)['"]""", (REPO_ROOT / path).read_text(encoding="utf-8")):
        base = posixpath.dirname(path) if name.startswith(".") else SCREEN
        yield tuple(posixpath.relpath(posixpath.join(base, name), SCREEN).split("/"))


def test_app_imports_no_part() -> None:
    the_map, engine = module_map(), tuple(LAYOUT.engine.split("/"))
    wrong = set()
    for path in _all_files():
        if path in JOINS_PARTS or re.search(r"\.test\.tsx?$", path):
            continue
        if path.startswith(f"{APP}/app/") and path.endswith(".py"):
            names = [n for n in (tuple(name.split(".")) for name in _imports(path)) if n[0] == APP and n[:len(engine)] != engine]
            wrong |= {f"{path} imports {'.'.join(n)}" for n in names if (below := without_menu_folder(n[1:])) and below[0] != "app" and below[0] in the_map.server}
        elif path.startswith(f"{SCREEN}/app/") and path.endswith((".ts", ".tsx")):
            wrong |= {f"{path} imports {'/'.join(n)}" for n in _screen_imports(path) if n[0] != "app" and n[0] in the_map.parts(SCREEN)}
    assert not wrong, "app/ holds what several parts share: let the part register, or hand it over as an argument\n" + "\n".join(sorted(wrong))


def test_mcp_never_imports_the_server() -> None:
    wrong = [f"{path} imports {name}" for path in _all_files() if path.startswith("backend/mcp/") and path.endswith(".py")
             for name in _imports(path) if LAYOUT.below_top(tuple(name.split("."))) is not None or name.startswith("backend.pypsa")]
    assert not wrong, f"the MCP server is installed without the backend and talks to it over HTTP: {wrong}"


# ── the two entry files ──────────────────────────────────────────────────────


def _route_definitions(source: str) -> list[str]:
    """Calls that define an address: ``@app.get(...)``, ``app.add_api_route(...)``, ``APIRouter()``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in ROUTE_CALLS and isinstance(func.value, ast.Name) \
                and (func.value.id == "app" or func.value.id.endswith("router")):
            found.append(f"line {node.lineno}: {func.value.id}.{func.attr}(...)")
        elif getattr(func, "id", getattr(func, "attr", "")) == "APIRouter":
            found.append(f"line {node.lineno}: APIRouter()")
    return found


def test_main_defines_no_route() -> None:
    found = _route_definitions((REPO_ROOT / MAIN).read_text(encoding="utf-8"))
    assert not found, f"{MAIN} only lists routers. Put the route in {APP}/<part>/<function>/routes.py: {found}"
    assert _route_definitions("@app.get('/api/x')\ndef x(): ...\n") and _route_definitions("router = APIRouter()")


def _feature_code(source: str) -> list[str]:
    """Server calls, API clients and effects in the text of ``App.tsx``."""
    code = re.sub(r"/\*.*?\*/|^\s*//.*?$", "", source, flags=re.S | re.M)
    found = [f"imports the API client '{m}'" for m in re.findall(r"""from ['"]([^'"]*/api(?:/[^'"]*)?)['"]""", code)]
    found += [f"calls {m}" for m in re.findall(r"\b(fetch|EventSource|WebSocket|XMLHttpRequest)\s*\(", code)]
    return found + sorted({f"uses {m}" for m in re.findall(r"\b(API_BASE|useEffect|useLayoutEffect)\b", code)})


def test_app_tsx_holds_no_feature_code() -> None:
    found = _feature_code((REPO_ROOT / APP_TSX).read_text(encoding="utf-8"))
    assert not found, f"App.tsx only joins the functions. Put this in a use*.ts hook in the folder of the function: {found}"
    assert len(_feature_code("import { a } from 'results/results/history/api';\nuseEffect(() => { fetch('/api/x'); });")) == 3
