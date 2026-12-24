r"""Annual budgets on the log (:mod:`backend.app.log`): the value a unit or a limit had before its yearly budget was written is kept.

Algorithm:
    $$ v_i = A_i\,Y_i $$
    ASCII: v[i] = annual[i] * years[i], see the module (:mod:`backend.market.policy.limits.annual_budgets`).

    v: total of the run in ``e_sum_min``, ``e_sum_max`` (MWh) or ``constant`` (unit of the limit); A: budget per year (the same unit per year); Y: length of the run (years).
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

kinds = use("log_app.kinds")
store = use("log_app.store")
text = use("log_app.text")
owner_of = use("log_app.owner_of")

SOURCE = "Annual budgets"
BUDGET = "annual_budget"


def _words(p: dict[str, Any]) -> str:
    years = p["years"]
    return f"= yearly budget x {years[0]:.6g} years" if len(years) == 1 else "= yearly budget x the years of each row"


kinds.register(BUDGET, lambda v, a, _p: np.full_like(v, a), _words)


def write(book: Book, table: list[dict[str, Any]]) -> list[int]:
    """Write the values of ``table`` (:func:`.compute_table`), one entry per column and owner; their numbers."""
    owner = owner_of(book.rows)
    found: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = {}
    for t in table:
        sheet = t["component"]
        rows = book.rows(sheet) or []
        for cell, at in book.names(sheet).items():
            if text(rows[at].get("name")) == t["name"]:
                found.setdefault((sheet, t["attribute"], owner(sheet, rows[at])), {})[cell] = t
    ids = []
    for (sheet, column, function), cells in found.items():
        parameters = {"annual": {n: t["annual"] for n, t in cells.items()}, "years": sorted({t["horizonYears"] for t in cells.values()})}
        entry, _changed = book.apply(function, BUDGET, sheet, column, {n: t["value"] for n, t in cells.items()}, parameters=parameters, target=sheet, source=SOURCE, **store.now())
        ids += [] if entry is None else [entry]
    return ids
