r"""The capacities LT chose on the log (:mod:`backend.app.log`): the capacity of before and which assets were extendable are kept.

Algorithm:
    $$ P_i = \hat P_i, \qquad x_i = 0 \quad \text{where } x_i = 1 $$
    ASCII: nom[i] = nom_opt[i] of the LT run; extendable[i] = false where it was true.

    P: capacity of asset i in the project and \hat P its capacity in LT (MW; MWh for stores, MVA for lines and transformers); x: whether it is extendable (1).
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

from . import capacities

NOMINAL = use("engine.NOMINAL")
kinds = use("log_app.kinds")
store = use("log_app.store")
text = use("log_app.text")
owner_of = use("log_app.owner_of")
is_on = use("utils.is_on")

SOURCE = "Chain"
CAPACITY, EXTENDABLE = "lt_capacity", "lt_extendable"

kinds.register(CAPACITY, lambda v, a, _p: np.full_like(v, a), lambda p: f"= capacity chosen by LT in {p['run']}")
kinds.register(EXTENDABLE, lambda v, a, _p: np.full_like(v, a), lambda p: f"off, as LT chose the capacity in {p['run']}", switch=True)


def write(book: Book, run: str, rows: list[dict[str, Any]]) -> list[int]:
    """Fix the capacities of ``rows`` (:func:`.capacities.read`), one entry per sheet and owner, with a second one for the assets that were extendable.

    Returns:
        The numbers of the entries. A row without an asset is a 400, and nothing is written.
    """
    owner = owner_of(book.rows)
    cells: dict[tuple[str, str], dict[str, float]] = {}
    gone: list[tuple[str, str]] = []
    places: dict[str, dict[str, str]] = {}
    for r in rows:
        sheet, name = r["component"], text(r["name"])
        if sheet not in places:
            found = book.rows(sheet) or []
            places[sheet] = {text(found[at].get("name")): cell for cell, at in reversed(book.names(sheet).items())}  # the first of a name that stands twice
        cell = places[sheet].get(name)
        if cell is None:
            gone.append((sheet, name))
            continue
        cells.setdefault((sheet, owner(sheet, (book.rows(sheet) or [])[book.names(sheet)[cell]])), {})[cell] = float(r["value"])
    capacities.refuse_missing(gone)
    ids: list[int] = []
    for (sheet, function), chosen in cells.items():
        column = NOMINAL[sheet]
        about: dict[str, Any] = {"target": sheet, "source": SOURCE, **store.now()}
        free = [n for n, v in book.before(EXTENDABLE, sheet, f"{column}_extendable", chosen).items() if is_on(v[0])]
        first, _changed = book.apply(function, CAPACITY, sheet, column, chosen, parameters={"run": run}, always=bool(free), **about)
        ids += [] if first is None else [first]
        if free:
            second, _changed = book.apply(function, EXTENDABLE, sheet, f"{column}_extendable", dict.fromkeys(free, 0.0), parameters={"run": run, "with": first}, **about)
            ids += [] if second is None else [second]
    return ids
