"""The import graph between backend units, read from the source text (nothing is imported or run).

A unit is ``<part>/<function>`` or one part of the engine, as :mod:`backend.tests._layout` says; a file standing directly in a part
or in the engine is a unit of its own. Imports inside functions count; imports for type checking only do not, since they never run.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from collections.abc import Collection, Mapping
from functools import cache, lru_cache
from pathlib import Path
from typing import NamedTuple

from backend.app.hook_registry.table import TABLE
from backend.paths import REPO_ROOT, without_menu_folder
from backend.tests._layout import LAYOUT, Layout


def _parts(path: Path, root: Path) -> tuple[str, ...]:
    parts = path.relative_to(root).with_suffix('').parts
    return parts[:-1] if parts[-1] == '__init__' else parts


def _runtime_nodes(tree: ast.AST):
    """Every node except the body of ``if TYPE_CHECKING:``."""
    todo = [tree]
    while todo:
        node = todo.pop()
        yield node
        if isinstance(node, ast.If) and 'TYPE_CHECKING' in ast.unparse(node.test):
            todo.extend(node.orelse)
        else:
            todo.extend(ast.iter_child_nodes(node))


class Import(NamedTuple):
    """One name that a file takes from a module of the server."""

    source: tuple[str, ...]  # the module that imports
    path: str
    line: int
    target: tuple[str, ...]  # the module it comes from
    name: str | None  # the object; ``None``: the whole module
    alias: str  # the name it has in the file; empty when it has none
    how: str  # ``import``, ``importlib`` (a text given to it), ``text`` (a place written as text), ``table`` (by its name in the table)
    type_only: bool

    @property
    def place(self) -> str:
        """As the table writes it: ``module:object`` or ``module``."""
        return ".".join(self.target) + (f":{self.name}" if self.name else "")


#: A place as text. Only one that names a module below a part counts.
_PLACE = re.compile(r"backend(\.\w+)+(:\w+)?")
_TABLE_FILE = "backend/app/hook_registry/table.py"
#: The registry file: every file may import it, and only it.
TABLE_MODULE = ("backend", "app", "hook_registry", "table")
#: The files directly in ``backend/`` that the parts use.
ROOT_FILES = {("backend", "paths"), ("backend", "env_file")}


@lru_cache
def module_files(root: Path = REPO_ROOT, layout: Layout = LAYOUT) -> dict[tuple[str, ...], Path]:
    """Every module of the server and its file."""
    return {_parts(p, root): p for folder in layout.read for p in (root / folder).rglob('*.py')}


@cache
def _tree(file: Path, _written: int) -> ast.Module:
    return ast.parse(file.read_text(encoding='utf-8'))


def _called(node: ast.AST) -> str:
    return getattr(node.func, 'id', getattr(node.func, 'attr', '')) if isinstance(node, ast.Call) else ''


def table_calls(nodes: Collection[ast.AST]) -> list[tuple[int, str | None]]:
    """``(line, name)`` of every ``use("name")`` among the nodes of a file; the name is ``None`` when it is not written out."""
    names = {a.asname or a.name for n in nodes if isinstance(n, ast.ImportFrom) and (n.module or '').endswith('hook_registry.table')
             for a in n.names if a.name == 'use'}
    modules = {a.asname or a.name for n in nodes if isinstance(n, ast.ImportFrom) and (n.module or '').endswith('hook_registry')
               for a in n.names if a.name == 'table'}
    if not names and not modules:
        return []
    out = []
    for n in nodes:
        if isinstance(n, ast.Call) and (getattr(n.func, 'id', None) in names or (
                isinstance(n.func, ast.Attribute) and n.func.attr == 'use' and getattr(n.func.value, 'id', None) in modules)):
            arg = n.args[0] if len(n.args) == 1 else None
            out.append((n.lineno, arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None))
    return out


def _split(place: str, files) -> tuple[tuple[str, ...], str | None] | None:
    module, _, name = place.partition(':')
    target = tuple(module.split('.'))
    return (target, name or None) if target in files or target in ROOT_FILES else None


def table_places(tree: ast.AST) -> list[str]:
    """Dotted places of what a file takes by name from the table, for a test that reads the import lines of a file itself."""
    return [TABLE[name].replace(":", ".") for _, name in table_calls(list(ast.walk(tree))) if name in TABLE]


def imports(root: Path = REPO_ROOT, layout: Layout = LAYOUT, table: Mapping[str, str] | None = None) -> tuple[list[Import], set[str]]:
    """Every name a file of the server takes from a module of the server, however it is written, and the files that load a module whose name
    cannot be read from the text (a variable given to ``importlib``)."""
    files = module_files(root, layout)
    table = TABLE if table is None else table
    found: list[Import] = []
    unread: set[str] = set()
    for module, file in files.items():
        package = module if file.name == '__init__.py' else module[:-1]
        path = file.relative_to(root).as_posix()
        tree = _tree(file, file.stat().st_mtime_ns)
        nodes = list(ast.walk(tree))
        runs = {id(n) for n in _runtime_nodes(tree)}
        in_table = dict.fromkeys(name for _, name in table_calls(nodes) if name)
        aliases = {id(n.value): n.targets[0].id for n in nodes
                   if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)}
        aliases |= {id(n.value): n.target.id for n in nodes if isinstance(n, ast.AnnAssign) and n.value and isinstance(n.target, ast.Name)}
        given: set[int] = set()  # texts that are the argument of an importlib call

        def add(node: ast.AST, target: tuple[str, ...], name: str | None, alias: str, how: str, module=module, path=path, runs=runs) -> None:
            found.append(Import(module, path, node.lineno, target, name, alias, how, id(node) not in runs))

        for node in nodes:
            if isinstance(node, ast.Import):
                for a in node.names:
                    add(node, tuple(a.name.split('.')), None, a.asname or '', 'import')
            elif isinstance(node, ast.ImportFrom):
                base = package[:len(package) - node.level + 1] if node.level else ()
                base += tuple(node.module.split('.')) if node.module else ()
                for a in node.names:
                    full = (*base, a.name)
                    add(node, *((full, None) if full in files or full in ROOT_FILES else (base, a.name)), a.asname or a.name, 'import')
            elif _called(node) in ('import_module', '__import__') and node.args:
                arg = node.args[0]
                given.add(id(arg))
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    dots = len(arg.value) - len(arg.value.lstrip('.'))
                    base = package[:len(package) - dots + 1] if dots else ()
                    add(node, (*base, *filter(None, arg.value.lstrip('.').split('.'))), None, aliases.get(id(node), ''), 'importlib')
                elif not isinstance(arg, ast.JoinedStr) or not _own_or_foreign(arg):
                    unread.add(path)
            elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in in_table and (
                    place := _split(table.get(node.args[0].value, ''), files)):
                add(node, *place, aliases.get(id(node), ''), 'table')
        for node in nodes:
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in given and path != _TABLE_FILE
                    and _PLACE.fullmatch(node.value) and (place := _split(node.value, files)) and len(place[0]) > 2):
                add(node, *place, '', 'text')
    return found, unread


@lru_cache
def repository() -> tuple[list[Import], set[str]]:
    """:func:`imports` of this repository, read once."""
    return imports()


def _own_or_foreign(text: ast.JoinedStr) -> bool:
    """An f-string that starts with ``__package__`` and one dot (a module of the same folder), or with the name of another program."""
    first, second = (*text.values, None, None)[:2]
    if isinstance(first, ast.Constant):
        return '.' in first.value and first.value.split('.')[0] not in ('', 'backend')
    return (isinstance(first, ast.FormattedValue) and getattr(first.value, 'id', '') == '__package__'
            and isinstance(second, ast.Constant) and second.value.startswith('.') and not second.value.startswith('..'))


def function_of(module: tuple[str, ...], files, layout: Layout = LAYOUT) -> str | None:
    """``<part>/<function>``, or the part alone when the file stands directly in it; ``None`` for the core and the engine."""
    below = layout.below_top(module)
    if not below or below[0] == layout.shared or layout.in_engine(module):
        return None
    is_folder = len(below) > 2 or (len(below) == 2 and module in files and files[module].name == '__init__.py')
    return '/'.join(below[:2]) if is_folder else below[0]


def read(root: Path = REPO_ROOT, layout: Layout = LAYOUT) -> tuple[dict[tuple[str, str], set[str]], set[str]]:
    """Read the imports: ``{(importing unit, imported unit): places}`` and the private names one unit takes from another.

    What a file takes by its name in the table counts like an import: it is loaded at the same moment, so a cycle stays a cycle."""
    unit_of = layout.unit_of
    edges: dict[tuple[str, str], set[str]] = defaultdict(set)
    private: set[str] = set()
    modules: dict[tuple[str, ...], dict[str, tuple[str, ...]]] = defaultdict(dict)
    for i in imports(root, layout)[0]:
        if i.type_only or i.how == 'text' or i.target == TABLE_MODULE or layout.below_top(i.target) is None or unit_of(i.target) == unit_of(i.source):
            continue
        edges[(unit_of(i.source), unit_of(i.target))].add(f'{"/".join(i.source)}:{i.line}')
        if i.name is None and i.alias:
            modules[i.source][i.alias] = i.target
        last = i.name or i.target[-1]
        if last.startswith('_') and not last.startswith('__'):
            private.add(f'{unit_of(i.source)} <- {".".join((*without_menu_folder(i.target[1:]), *((i.name,) if i.name else ())))}')
    files = module_files(root, layout)
    for source, aliases in modules.items():
        for node in _runtime_nodes(_tree(files[source], files[source].stat().st_mtime_ns)):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases
                    and node.attr.startswith('_') and not node.attr.startswith('__')):
                private.add(f'{unit_of(source)} <- {".".join(without_menu_folder(aliases[node.value.id][1:]))}.{node.attr}')
    return dict(edges), private


def cycles(edges) -> list[set[str]]:
    """Groups of units that all reach each other (strongly connected components of more than one unit), largest first."""
    out: dict[str, set[str]] = defaultdict(set)
    for source, target in edges:
        out[source].add(target)

    def reach(start: str) -> set[str]:
        seen, todo = set(), [start]
        while todo:
            for nxt in out.get(todo.pop(), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    reached = {unit: reach(unit) for unit in list(out)}
    groups = {frozenset(b for b in reached[a] if a in reached.get(b, ())) for a in reached if a in reached[a]}
    return sorted((set(g) for g in groups), key=lambda g: (-len(g), sorted(g)))


#: ``shed_carrier`` reads the carrier of load shedding from the app settings. This one import alone holds ``app/utils``, the place of shared
#: helpers, in the large cycle. It is set aside, or every new use of a helper would count as a new import on a cycle.
SET_ASIDE = ('app/utils', 'app/project_settings')


def cycle_edges(edges) -> set[str]:
    """The imports that lie on a cycle without :data:`SET_ASIDE`: both units are in the same group."""
    edges = {e for e in edges if e != SET_ASIDE}
    groups = cycles(edges)
    return {f'{a} -> {b}' for a, b in edges if any(a in g and b in g for g in groups)}
