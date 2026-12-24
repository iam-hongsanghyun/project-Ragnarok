"""What goes past the table of the backend (``backend/app/hook_registry/table.py``), its list, and the names of the table: ``docs/hook-tree.md``.

``python -m backend.tests._hook_tree shrink`` deletes from the list what is gone. A new case is never added.
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import NamedTuple

from backend.app.hook_registry.table import TABLE
from backend.paths import BACKEND_DIR
from backend.tests import _import_graph as graph
from backend.tests._layout import LAYOUT, Layout

#: Every direct import from one unit to another, sorted by the file that imports.
LIST = BACKEND_DIR / 'tests' / 'fixtures' / 'direct_imports.txt'


class Use(NamedTuple):
    """One name that a file takes from a unit that is not its own."""

    user: str
    used: str
    path: str
    line: int
    place: str
    how: str
    alias: str
    type_only: bool

    def __str__(self) -> str:
        """The line of the list. It has no line number, so an edit elsewhere in the file does not change it."""
        return f'{self.path}: {self.place}'


def unit_of(module: tuple[str, ...], layout: Layout = LAYOUT) -> str | None:
    """The unit of a module, a root file of ``backend/`` by its own name; ``None`` for what is no code of a unit."""
    if module in graph.ROOT_FILES:
        return module[-1]
    return None if layout.below_top(module) is None else layout.unit_of(module)


def uses(found: Iterable[graph.Import], layout: Layout = LAYOUT) -> list[Use]:
    """Every use of another unit, through the table or past it. The import of the table itself is none."""
    out = []
    for i in found:
        user, used = unit_of(i.source, layout), unit_of(i.target, layout)
        if user and used and used != user and i.target != graph.TABLE_MODULE:
            out.append(Use(user, used, i.path, i.line, i.place, i.how, i.alias, i.type_only))
    return out


@lru_cache
def present() -> list[Use]:
    """:func:`uses` of this repository, read once."""
    return uses(graph.repository()[0])


def direct(found: Iterable[Use]) -> dict[str, Use]:
    """The uses past the table, by their line of the list."""
    return {str(use): use for use in found if use.how != 'table'}


def listed() -> set[str]:
    return set(LIST.read_text(encoding='utf-8').splitlines())


def write_list(lines: Iterable[str]) -> None:
    LIST.write_text(''.join(f'{line}\n' for line in sorted(lines)), encoding='utf-8', newline='\n')


def shrink() -> tuple[int, int]:
    """Delete from the list what is gone. Returns its lines before and after."""
    before = listed()
    after = before & direct(present()).keys()
    write_list(after)
    return len(before), len(after)


# ── the names ────────────────────────────────────────────────────────────────


def _split(place: str, packages: set[tuple[str, ...]]) -> tuple[tuple[str, ...], str, str]:
    """``(folder, module, what)``: ``what`` is empty for a whole module, ``module`` is empty for the folder's own ``__init__``."""
    module, _, what = place.partition(':')
    parts = tuple(module.split('.'))
    if parts in graph.ROOT_FILES:
        return parts, '', what
    return (parts, '', what) if parts in packages else (parts[:-1], parts[-1], what)


def names_for(places: Iterable[str], table: Mapping[str, str] | None = None) -> dict[str, str]:
    """``{place: name}`` by the scheme ``<unit>.<what>``; a place that has a name in ``table`` keeps it.

    The first half is the folder that holds the code, with the folder above it when two folders have that name. The second half is the object or
    the module (``package`` for a whole folder). When a folder has it twice, the folder's own object comes first, then the module, and an
    object of a module takes the name of its module too."""
    table = TABLE if table is None else table
    files = graph.module_files()
    packages = {module for module, file in files.items() if file.name == '__init__.py'}
    folders = packages | {module[:-1] for module in files} | graph.ROOT_FILES
    ends = Counter(f[-1] for f in folders)
    two = Counter('_'.join(f[:-3:-1]) for f in folders)

    def first(folder: tuple[str, ...]) -> str:
        if ends[folder[-1]] == 1 or len(folder) < 3:
            return folder[-1]
        name = '_'.join(folder[:-3:-1])
        return name if two[name] == 1 else '_'.join(folder[:-4:-1])

    out = {place: name for name, place in table.items() if place in set(places)}
    taken = set(table)
    groups: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
    for place in sorted(set(places) - out.keys()):
        folder, module, what = _split(place, packages)
        half = first(folder)
        rank = 0 if not module else 1 if not what else 2
        long = f'{half}.{module}_{what}' if rank == 2 else f'{half}.{folder[-1]}_{module or what or "package"}'
        groups[f'{half}.{what or module or "package"}'].append((rank, place, long))
    for short, found in sorted(groups.items()):
        best = min(rank for rank, *_ in found)
        winner = short not in taken and sum(rank == best for rank, *_ in found) == 1
        for rank, place, long in found:
            name = short if winner and rank == best else long
            if name in taken:
                raise ValueError(f'{place}: the name {name} is taken; write a name for it in the table by hand')
            taken.add(name)
            out[place] = name
    return out


if __name__ == '__main__':
    if sys.argv[1:] != ['shrink']:
        sys.exit(__doc__)
    print('{} -> {}'.format(*shrink()))
