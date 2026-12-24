"""What still goes past the table of the backend (``backend/app/hook_registry/table.py``), and its lists. How to work with it: ``docs/hook-tree.md``.

``python -m backend.tests._hook_tree left``    what is left, by the function that is used and by the one that uses it
``python -m backend.tests._hook_tree names``   the name and the line of the table for every place that is left (add a function to see only its own)
``python -m backend.tests._hook_tree shrink``  delete from the lists what is gone; a new case is never added
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from backend.app.hook_registry.table import TABLE
from backend.paths import BACKEND_DIR, REPO_ROOT
from backend.tests import _import_graph as graph
from backend.tests._layout import LAYOUT, Layout

FIXTURES = BACKEND_DIR / 'tests' / 'fixtures'
#: A function takes from another; the core or the engine takes from a function.
FUNCTIONS, CORE = 'direct_imports.txt', 'core_direct_imports.txt'


class Use(NamedTuple):
    """One name that a file takes from a function that is not its own."""

    user: str | None  # the function of the file; ``None``: the core or the engine
    used: str
    path: str
    line: int
    place: str
    how: str

    def __str__(self) -> str:
        """The line of the list. It has no line number, so an edit elsewhere in the file does not change it."""
        return f'{self.used} <- {self.path}: {self.place}'


def uses(found: Iterable[graph.Import], root: Path = REPO_ROOT, layout: Layout = LAYOUT) -> list[Use]:
    """Every use of another function, through the table or past it."""
    files = graph.module_files(root, layout)
    out = []
    for i in found:
        user, used = (graph.function_of(m, files, layout) for m in (i.source, i.target))
        if used and used != user:
            out.append(Use(user, used, i.path, i.line, i.place, i.how))
    return out


@lru_cache
def present() -> list[Use]:
    """:func:`uses` of this repository, read once."""
    return uses(graph.repository()[0])


def direct(found: Iterable[Use]) -> dict[str, dict[str, Use]]:
    """The uses past the table, by list and line of the list."""
    out: dict[str, dict[str, Use]] = {FUNCTIONS: {}, CORE: {}}
    for use in found:
        if use.how != 'table':
            out[FUNCTIONS if use.user else CORE][str(use)] = use
    return out


def listed(name: str) -> set[str]:
    return set((FIXTURES / name).read_text(encoding='utf-8').splitlines())


@lru_cache
def _shared_names() -> frozenset[str]:
    """Names of a function or sub-function folder that stand in more than one part."""
    files = graph.module_files()
    parts: dict[str, set[str]] = defaultdict(set)
    for module, file in files.items():
        if file.name == '__init__.py' and len(module) > 2 and graph.function_of(module, files):
            parts[module[-1]].add(module[1])
    return frozenset(name for name, found in parts.items() if len(found) > 1)


def _folder(place: str) -> tuple[str, ...]:
    module = tuple(place.partition(':')[0].split('.'))
    return module if graph.module_files()[module].name == '__init__.py' else module[:-1]


def first_name(place: str) -> str:
    """The first half of a name: the folder of the place, with its part when several parts have a folder of that name."""
    folder = _folder(place)
    return f'{folder[-1]}_{folder[1]}' if folder[-1] in _shared_names() else folder[-1]


def names_for(places: Iterable[str]) -> dict[str, str]:
    """``{place: name}`` by the scheme. Two objects of one name in one folder take the name of their module too."""
    def short(place: str) -> str:
        module, _, what = place.partition(':')
        return f'{first_name(place)}.{what or module.rpartition(".")[2]}'

    places = set(places)
    count = Counter(short(p) for p in places)
    return {p: short(p) if count[short(p)] == 1 or ':' not in p else
            f'{first_name(p)}.{p.partition(":")[0].rpartition(".")[2]}_{p.partition(":")[2]}' for p in places}


@lru_cache
def suggested() -> dict[str, str]:
    """``{place: name}`` for every place that is left or in the table; a place in the table keeps the name it has."""
    left = {line.rpartition(': ')[2] for name in (FUNCTIONS, CORE) for line in listed(name)}
    left |= {str(use).rpartition(': ')[2] for cases in direct(present()).values() for use in cases.values()}
    known = {tuple(p.partition(':')[0].split('.')) for p in left} & set(graph.module_files())
    left = {p for p in left if tuple(p.partition(':')[0].split('.')) in known}
    return names_for({*left, *TABLE.values()}) | {place: name for name, place in TABLE.items()}


def shrink() -> dict[str, tuple[int, int]]:
    """Delete from the lists what is gone, those of ``test_import_cycles.py`` too. Returns the lines of each before and after."""
    edges, private = graph.read()
    now = {**{k: set(v) for k, v in direct(present()).items()}, 'import_cycles.txt': graph.cycle_edges(edges), 'private_imports.txt': private}
    out = {}
    for name, cases in now.items():
        before = listed(name)
        out[name] = (len(before), len(before & cases))
        (FIXTURES / name).write_text(''.join(f'{line}\n' for line in sorted(before & cases)), encoding='utf-8')
    return out


def _left() -> None:
    cases = [u for found in direct(present()).values() for u in found.values()]
    for title, key in (('used', lambda u: u.used), ('used by', lambda u: u.user or 'core')):
        rows: dict[str, list[Use]] = defaultdict(list)
        for use in cases:
            rows[key(use)].append(use)
        print(f'| {title} | import lines | names | files |\n|---|---:|---:|---:|')
        total = [0, 0, 0]
        for function, found in sorted(rows.items(), key=lambda row: (-len({(u.path, u.line) for u in row[1]}), row[0])):
            counts = [len({(u.path, u.line) for u in found}), len(found), len({u.path for u in found})]
            total = [a + b for a, b in zip(total, counts)]
            print(f'| `{function}` | {counts[0]} | {counts[1]} | {counts[2]} |')
        print(f'| **Total** | **{total[0]}** | **{total[1]}** | |\n')


def _names(only: str | None) -> None:
    places = {u.place for found in direct(present()).values() for u in found.values() if only in (None, u.used, u.user)}
    for name, place in sorted((suggested()[p], p) for p in places):
        print(f'    "{name}": "{place}",')


if __name__ == '__main__':
    match sys.argv[1:]:
        case ['left']:
            _left()
        case ['names', *rest] if len(rest) < 2:
            _names(rest[0] if rest else None)
        case ['shrink']:
            for file, (before, after) in shrink().items():
                print(f'{file}: {before} -> {after}')
        case _:
            sys.exit(__doc__)
