"""The weightings from the timestamp spacing and the rolling-horizon step (storage not cyclic) on the log (:mod:`backend.app.log`).

Which values are written is decided where it always was: :func:`backend.app.utils.weightings.set_weightings_from_spacing` and
:func:`backend.run.engine.rolling.make_noncyclic`. Here they become entries, so the original weightings and cyclic flags are kept.

Algorithm (cell of a snapshot or a storage asset):
    $$ w_i = (t_{i+1} - t_i) / 1\\,\\mathrm{h} \\qquad c = 0 $$
    ASCII: weighting = hours to the next snapshot; cyclic flag = false.

    w_i: weighting of snapshot i (h); t_i: its time; c: a cyclic flag that was true (1).
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

kinds = use("log_app.kinds")
store = use("log_app.store")
nth = use("log_app.nth")
text = use("log_app.text")
owner_of = use("log_app.owner_of")
WEIGHT_COLUMNS = use("utils.WEIGHT_COLUMNS")
set_weightings_from_spacing = use("utils.set_weightings_from_spacing")
CYCLIC_FLAGS = use("engine.CYCLIC_FLAGS")
make_noncyclic = use("engine.make_noncyclic")

SPACING, NOT_CYCLIC = "spacing_weight", "not_cyclic"

kinds.register(SPACING, lambda v, a, _p: np.full_like(v, a), lambda _p: "= hours to the next snapshot")
kinds.register(NOT_CYCLIC, lambda v, a, _p: np.full_like(v, a), lambda _p: "= false, for rolling horizon", switch=True)


def write_weightings(book: Book) -> dict[str, Any]:
    """Fill the weightings of the snapshots from their spacing, one entry per column that belong together. Returns the report of the function."""
    rows = book.rows("snapshots") or []
    out, report = set_weightings_from_spacing({"snapshots": rows})
    places = [i for i, r in enumerate(rows) if text(r.get("snapshot"))]
    first: int | None = None
    for column in WEIGHT_COLUMNS:
        entry, _changed = book.apply("model", SPACING, "snapshots", column, {nth(i): out["snapshots"][i][column] for i in places},
                                     parameters={} if first is None else {"with": first}, target="snapshots", source="Weightings from the spacing", **store.now())
        first = entry if first is None else first
    return report


def write_not_cyclic(book: Book) -> dict[str, Any]:
    """Set every cyclic storage flag to false, as entries of the parts that own the assets; those of one part belong together.

    Returns ``{changed: [{sheet, name, attribute}], sheetsWritten}``: the flags that were true just before.
    """
    changed = make_noncyclic({s: book.rows(s) or [] for s, _flag in CYCLIC_FLAGS})[1]
    owner = owner_of(book.rows)
    first: dict[str, int] = {}
    for sheet, flag in CYCLIC_FLAGS:
        rows, places = book.rows(sheet) or [], book.names(sheet)
        # The flags as they are without an earlier entry of this step, which the new one replaces.
        before = [{"name": n, flag: v[0]} for n, v in book.before(NOT_CYCLIC, sheet, flag, places).items()]
        cells: dict[str, dict[str, float]] = {}
        for c in make_noncyclic({sheet: before})[1]:
            cells.setdefault(owner(sheet, rows[places[c["name"]]]), {})[c["name"]] = 0.0
        for function, amounts in cells.items():
            entry, _changed = book.apply(function, NOT_CYCLIC, sheet, flag, amounts, parameters={"with": first[function]} if function in first else {}, target=sheet,
                                         source="Storage not cyclic, for rolling", **store.now())
            if entry is not None:
                first.setdefault(function, entry)
    return {"changed": changed, "sheetsWritten": sorted({c["sheet"] for c in changed})}
