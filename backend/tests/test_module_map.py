"""Every file sits where ``docs/module-map.md`` says (stage M5).

The map is the one source: the groups, the features, the files that are allowed to stand outside a feature and the imports
between groups are read from its section 1. To add a feature, add it there first; this file needs no edit. The folders that hold the
groups are read from :data:`backend.tests._layout.LAYOUT`.

Checked, for the server, the MCP tools and the screen:

* each file on disk is in ``<group>/<feature>`` of the map, so a feature has the same name on the three sides;
* the map names nothing that is gone (features, exceptions, allowed imports);
* one group imports another only by a row of the map, and ``backend/mcp`` never imports ``backend.app``;
* ``main.py`` defines no route, and ``App.tsx`` calls no server and runs no effect: both belong to a feature.
"""
from __future__ import annotations

import ast
import re
from functools import lru_cache
from typing import Iterator, NamedTuple

import pytest

from backend.paths import REPO_ROOT
from backend.tests._layout import LAYOUT

MAP_NAME = "docs/module-map.md"
MAIN = "backend/app/main.py"
APP = LAYOUT.top
TOOLS = LAYOUT.tools
SCREEN = LAYOUT.screen
#: The folders that are read for each of the three; the groups are named from APP, TOOLS and SCREEN on.
FOLDERS = {APP: LAYOUT.folders, TOOLS: (TOOLS,), SCREEN: LAYOUT.screen_folders}
APP_TSX = "frontend/Ragnarok_default/src/App.tsx"

#: Methods of a FastAPI app or router that add an address.
ROUTE_CALLS = {
    "get", "post", "put", "patch", "delete", "head", "options", "trace", "route", "api_route", "websocket",
    "websocket_route", "add_api_route", "add_route", "add_api_websocket_route", "add_websocket_route",
}


class ModuleMap(NamedTuple):
    """Section 1 of the map, as data."""

    top_files: frozenset[str]  # files allowed directly in APP
    features: dict[str, tuple[str, ...]]  # group -> its features
    screen_groups: dict[str, tuple[str, ...]]  # screen group without feature folders -> its inner folders
    exceptions: dict[str, str]  # path from the repository root -> the feature (or group) it belongs to
    imports: tuple[tuple[str, str], ...]  # (from, to): a group or a group/feature on each side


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


@lru_cache(maxsize=1)
def module_map() -> ModuleMap:
    text = (REPO_ROOT / MAP_NAME).read_text(encoding="utf-8")
    tree = re.search(rf"```\n{APP}/\n(.*?)```", _section(text, "Backend"), re.S)
    assert tree, f"{MAP_NAME}: the tree under '### Backend' is gone"
    top_files: set[str] = set()
    features: dict[str, list[str]] = {}
    group = ""
    for line in filter(str.strip, tree[1].splitlines()):
        name, indent = line.split()[0], len(line) - len(line.lstrip())
        if indent == 2 and name.endswith("/"):
            group = name.strip("/")
            features[group] = []
        elif indent == 2:
            top_files.add(name)
        else:
            assert indent == 4 and name.endswith("/"), f"{MAP_NAME}: cannot read the tree line {line!r}"
            features[group].append(name.strip("/"))
    return ModuleMap(
        top_files=frozenset(top_files),
        features={g: tuple(f) for g, f in features.items()},
        screen_groups={_names(r[0])[0]: _names(r[1]) for r in _rows(_section(text, "Screen groups without feature folders"))},
        exceptions={_names(r[0])[0]: _names(r[1])[0] for r in _rows(_section(text, "Files with a name of their own"))},
        imports=tuple((a, b) for r in _rows(_section(text, "Imports between groups")) for a in _names(r[0]) for b in _names(r[1])),
    )


def _files(*folders: str) -> Iterator[str]:
    """Files on disk in the folders as paths from the repository root, new and not yet committed ones included."""
    for path in sorted(p for folder in folders for p in (REPO_ROOT / folder).rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store":
            yield path.relative_to(REPO_ROOT).as_posix()


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _place(root: str, group: str, feature: str) -> str:
    if root == TOOLS:
        return f"{root}/{group}/{feature}.py"
    return f"{root}/{group}/" if root == SCREEN and group in module_map().screen_groups else f"{root}/{group}/{feature}/"


def _advice(root: str, parts: tuple[str, ...]) -> str:
    """Where the file belongs: the feature whose name appears in its path, else how to choose one."""
    known = {_plain(f): (g, f) for g, fs in module_map().features.items() for f in fs}
    for part in reversed(parts):
        words = [part.split(".")[0], *re.split(r"[_.\-]", part.split(".")[0])]
        for word in words:
            if _plain(word) in known:
                return f"It belongs in {_place(root, *known[_plain(word)])}"
    if parts[0] in module_map().features and len(parts) > 1:
        names = ", ".join(module_map().features[parts[0]])
        return f"The features of '{parts[0]}' are: {names}. Put it in one of them"
    return f"Put it in {_place(root, '<group>', '<feature>')}; the groups are: {', '.join(module_map().features)}"


def misplaced(path: str) -> str | None:
    """Why ``path`` (from the repository root) is outside the map and where it belongs, or ``None`` when it is in its place."""
    the_map = module_map()
    if path in the_map.exceptions:
        return None
    root = next(r for r in (TOOLS, APP, SCREEN) if path.startswith(f"{r}/"))
    parts = tuple(path[len(root) + 1:].split("/"))
    group, rest = parts[0], parts[1:]
    if root == APP and not rest and group in the_map.top_files:
        return None
    if root == TOOLS and parts == ("__init__.py",):
        return None
    if root == SCREEN and rest and group in the_map.screen_groups:
        if len(rest) == 1 or rest[0] in the_map.screen_groups[group]:
            return None
        folders = ", ".join(the_map.screen_groups[group])
        return f"{path}: '{group}' on the screen has the folders {folders}. Put it in one of them"
    if rest and group in the_map.features:
        if root != SCREEN and rest == ("__init__.py",):
            return None
        if root == TOOLS:
            ok = len(rest) == 1 and rest[0].endswith(".py") and rest[0][:-3] in the_map.features[group]
        else:
            ok = len(rest) > 1 and rest[0] in the_map.features[group]
        if ok:
            return None
    return f"{path} is not in the module map. {_advice(root, parts)}, or add its feature to {MAP_NAME} (section 1) first."


# ── files ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("root", [APP, TOOLS, SCREEN])
def test_every_file_is_in_the_map(root: str) -> None:
    files = list(_files(*FOLDERS[root]))
    assert files, f"{root} is empty: the guard would check nothing"
    wrong = [message for message in map(misplaced, files) if message]
    assert not wrong, "\n" + "\n".join(wrong)


def test_the_map_names_nothing_that_is_gone() -> None:
    the_map = module_map()
    names = [f for fs in the_map.features.values() for f in fs]
    assert len(names) == len(set(names)), "a feature name stands in two groups: one name must find one feature"
    gone = [f"{APP}/{g}/{f}/" for g, fs in the_map.features.items() for f in fs if not (REPO_ROOT / APP / g / f / "__init__.py").is_file()]
    gone += [f"{APP}/{f}" for f in the_map.top_files if not (REPO_ROOT / APP / f).is_file()]
    gone += [p for p in the_map.exceptions if not (REPO_ROOT / p).is_file()]
    gone += [f"{SCREEN}/{g}/{d}/" for g, ds in the_map.screen_groups.items() for d in ds if not (REPO_ROOT / SCREEN / g / d).is_dir()]
    assert not gone, f"{MAP_NAME} section 1 names what does not exist: {gone}"
    owners = {f"{g}/{f}" for g, fs in the_map.features.items() for f in fs} | set(the_map.features) | {"catalogue"}
    assert set(the_map.exceptions.values()) <= owners, f"an exception belongs to an unknown feature: {the_map.exceptions}"


@pytest.mark.parametrize(("path", "belongs"), [
    (f"{APP}/carbon_pricing/term.py", f"{APP}/modules/carbon_pricing/"),
    (f"{APP}/routers/ev_fleet.py", f"{APP}/modules/ev_fleet/"),
    (f"{APP}/run_queue.py", f"{APP}/run/queue/"),
    (f"{APP}/model/helpers.py", "The features of 'model' are: workbook"),
    (f"{APP}/something_new.py", f"{APP}/<group>/<feature>/"),
    (f"{TOOLS}/tools_plants.py", f"{TOOLS}/model/plants.py"),
    (f"{TOOLS}/run/plants.py", f"{TOOLS}/model/plants.py"),
    (f"{SCREEN}/fuelCosts/Panel.tsx", f"{SCREEN}/modules/fuel_costs/"),
    (f"{SCREEN}/modules/fuel-costs/Panel.tsx", f"{SCREEN}/modules/fuel_costs/"),
    (f"{SCREEN}/modules/Panel.tsx", "The features of 'modules' are: carbon_pricing"),
    (f"{SCREEN}/results/extra/Card.tsx", "cards"),
])
def test_a_wrong_place_is_refused_with_the_right_one(path: str, belongs: str) -> None:
    message = misplaced(path)
    assert message and belongs in message, message


# ── imports ──────────────────────────────────────────────────────────────────


def _imports(path: str) -> Iterator[str]:
    """Absolute dotted names a Python file imports, also inside functions."""
    package = path.split("/")[:-1]
    for node in ast.walk(ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            stem = ".".join([*base, *([node.module] if node.module else [])])
            yield from (f"{stem}.{alias.name}" for alias in node.names)


def test_one_group_imports_another_only_by_a_row_of_the_map() -> None:
    allowed, used, wrong = module_map().imports, set(), set()
    for path in _files(*FOLDERS[APP]):
        names = tuple(path.split("/"))
        parts = LAYOUT.below_top(names) or ()
        if not path.endswith(".py") or len(parts) < 3 or LAYOUT.in_engine(names):
            continue
        for name in _imports(path):
            module = tuple(name.split("."))
            target = LAYOUT.below_top(module) or ()
            if LAYOUT.in_engine(module) or len(target) < 2 or target[0] in (parts[0], LAYOUT.shared):
                continue
            source, goal = "/".join(parts[:2]), "/".join(target[:2])
            rows = {(a, b) for a, b in allowed if a in (source, parts[0]) and b in (goal, target[0])}
            used |= rows
            if not rows:
                wrong.add(f"{path} imports {goal}: move the shared code, or add the row {source} -> {goal} with its reason")
    assert not wrong, f"\n(allowed list: {MAP_NAME}, 'Imports between groups')\n" + "\n".join(sorted(wrong))
    assert not set(allowed) - used, f"{MAP_NAME}, 'Imports between groups': nothing uses {sorted(set(allowed) - used)}"


def test_mcp_never_imports_the_server() -> None:
    wrong = [f"{path} imports {name}" for path in _files("backend/mcp") if path.endswith(".py")
             for name in _imports(path) if LAYOUT.below_top(tuple(name.split("."))) is not None]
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
    assert not found, f"{MAIN} only lists routers. Put the route in {APP}/<group>/<feature>/routes.py: {found}"
    assert _route_definitions("@app.get('/api/x')\ndef x(): ...\n") and _route_definitions("router = APIRouter()")


def _feature_code(source: str) -> list[str]:
    """Server calls, API clients and effects in the text of ``App.tsx``."""
    code = re.sub(r"/\*.*?\*/|^\s*//.*?$", "", source, flags=re.S | re.M)
    found = [f"imports the API client '{m}'" for m in re.findall(r"""from ['"]([^'"]*/api(?:/[^'"]*)?)['"]""", code)]
    found += [f"calls {m}" for m in re.findall(r"\b(fetch|EventSource|WebSocket|XMLHttpRequest)\s*\(", code)]
    return found + sorted({f"uses {m}" for m in re.findall(r"\b(API_BASE|useEffect|useLayoutEffect)\b", code)})


def test_app_tsx_holds_no_feature_code() -> None:
    found = _feature_code((REPO_ROOT / APP_TSX).read_text(encoding="utf-8"))
    assert not found, f"App.tsx only joins the features. Put this in a use*.ts hook of the feature's folder: {found}"
    assert len(_feature_code("import { a } from 'features/run/store/api';\nuseEffect(() => { fetch('/api/x'); });")) == 3
