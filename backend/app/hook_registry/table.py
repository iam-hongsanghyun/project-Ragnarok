"""The one table of the backend: a name -> the place of what it stands for. How to use it: ``docs/hook-tree.md``.

A function folder (``backend/<part>/<function>/``) and ``backend/app/main.py`` take what they need of another function by its name here, never by an
import. So when a folder moves, its lines below change and no file that uses it. Imports inside one function folder, and imports of the core
(``backend/app``) and of the engine (``backend/run/engine``), stay plain imports.

A place is text: ``module:object``, or ``module`` for a whole module. It is loaded when the name is asked for, so this file imports no function.
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

#: One line for each name, sorted. ``<function>.<what>``; a folder name that several parts have is ``<function>_<part>``.
TABLE: dict[str, str] = {
    "line_rating.routes": "backend.network.line_rating.routes",
    "reporting.routes": "backend.results.reporting.routes",
    "siting.routes": "backend.renewables.siting.routes",
    "stochastic.apply_scenarios": "backend.structure.horizon.stochastic.scenarios:apply_scenarios",
}


def use(name: str) -> Any:
    """What ``name`` stands for, read from its module at every call, so a test that replaces it there is seen.

    The result is ``Any``: a caller that wants its type checked states it, ``f: Callable[[int], str] = use("a.f")``.

    Raises:
        KeyError: ``name`` is not in :data:`TABLE`.
    """
    if name not in TABLE:
        raise KeyError(f"{name!r} is not in the table of backend/app/hook_registry/table.py")
    module, _, what = TABLE[name].partition(":")
    found = import_module(module)
    return getattr(found, what) if what else found
