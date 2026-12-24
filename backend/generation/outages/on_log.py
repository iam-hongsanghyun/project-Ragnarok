"""Relax maintenance on the log (:mod:`backend.app.log`): ``maintainable`` false, with the units that had it kept as originals.

Which units it concerns is decided by :func:`backend.run.engine.network.force_lp.relax_maintenance`.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

kinds = use("log_app.kinds")
store = use("log_app.store")
owner_of = use("log_app.owner_of")
relax_maintenance = use("network_engine.relax_maintenance")

KIND, COLUMN, SHEETS = "switch_off", "maintainable", ("generators", "links", "processes")

kinds.register(KIND, lambda v, a, _p: np.full_like(v, a), lambda _p: "= false", switch=True)


def write(book: Book) -> dict[str, Any]:
    """Set ``maintainable`` to false on every unit that has it, as entries of the parts that own the units; those of one part belong together.

    Returns ``{changed: [{sheet, name}], sheetsWritten}``: the units that were maintainable just before.
    """
    changed = relax_maintenance({s: book.rows(s) or [] for s in SHEETS})[1]
    owner = owner_of(book.rows)
    first: dict[str, int] = {}
    for sheet in SHEETS:
        rows, places = book.rows(sheet) or [], book.names(sheet)
        # The flags as they are without an earlier entry of this step, which the new one replaces.
        before = [{"name": n, COLUMN: v[0]} for n, v in book.before(KIND, sheet, COLUMN, places).items()]
        cells: dict[str, dict[str, float]] = {}
        for c in relax_maintenance({sheet: before})[1]:
            cells.setdefault(owner(sheet, rows[places[c["name"]]]), {})[c["name"]] = 0.0
        for function, amounts in cells.items():
            entry, _changed = book.apply(function, KIND, sheet, COLUMN, amounts, parameters={"with": first[function]} if function in first else {}, target=sheet,
                                         source="Relax maintenance", **store.now())
            if entry is not None:
                first.setdefault(function, entry)
    return {"changed": changed, "sheetsWritten": sorted({c["sheet"] for c in changed})}
