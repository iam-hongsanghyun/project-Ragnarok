"""The two repairs on the log of :mod:`backend.app.log`: each stands in the log of the part that owns the rows, and is computed from the original values."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

from . import repairs

kinds = use("log_app.kinds")
store = use("log_app.store")
tidy = use("log_app.tidy")
owner_of = use("log_app.owner_of")
is_placeholder = use("network_engine.is_placeholder")

FILL, BLANK = "fill_rate", "blank"
RATE = "discount_rate"

kinds.register(FILL, lambda v, a, _p: np.full_like(v, a), lambda p: f"filled in = {p['rate']:.10g}")
kinds.register(BLANK, lambda v, _a, _p: np.full_like(v, np.nan), lambda _p: "blank in place of a placeholder for no limit", blanks=True)


def _file(book: Book, kind: str, sheet: str, column: str, amounts: Mapping[str, float], parameters: dict[str, Any], source: str) -> None:
    """One entry for each part that owns some of the rows."""
    owner, rows, places = owner_of(book.rows), book.rows(sheet) or [], book.names(sheet)
    by_part: dict[str, dict[str, float]] = {}
    for name, amount in amounts.items():
        by_part.setdefault(owner(sheet, rows[places[name]]), {})[name] = amount
    for part, cells in by_part.items():
        book.apply(part, kind, sheet, column, cells, parameters=parameters, target=sheet, source=source, **store.now())


def _answer(book: Book, result: dict[str, Any], applied: bool) -> dict[str, Any]:
    return {**result, "applied": applied and bool(result["sheets"]), "sheets": {s: len(book.rows(s) or []) for s in result["sheets"]}}


def fill_rate(book: Book, rate: float, *, overwrite: bool, apply: bool) -> dict[str, Any]:
    """:func:`.repairs.fill_discount_rate`, from the rates without an earlier fill, so a fill with another rate takes its place. Only counts without ``apply``."""
    model = {s: rows for s in repairs.COST_SHEETS if (rows := book.rows(s))}
    start: dict[str, list[Any]] = {}
    for sheet in model:
        before = book.before(FILL, sheet, RATE, book.names(sheet))
        start[sheet] = [before[name][0] for name in book.names(sheet)]
    result = repairs.fill_discount_rate(model, rate, overwrite=overwrite, start=start)
    written = result.pop("written")
    if apply:
        for sheet, places in written.items():
            names = list(book.names(sheet))
            _file(book, FILL, sheet, RATE, {names[i]: float(rate) for i in places}, {"rate": tidy(float(rate)), "overwrite": overwrite}, "Discount rate")
    return _answer(book, result, apply)


def clean_bounds(book: Book, sheets: list[str], *, apply: bool) -> dict[str, Any]:
    """:func:`.repairs.clean_placeholder_bounds` of the static ``sheets``. Only counts without ``apply``."""
    result = repairs.clean_placeholder_bounds({s: rows for s in sheets if (rows := book.rows(s))})
    if apply:
        for sheet, column in dict.fromkeys((c["sheet"], c["column"]) for c in result["cells"]):
            rows = book.rows(sheet) or []
            amounts = {name: 0.0 for name, i in book.names(sheet).items() if is_placeholder(column, rows[i].get(column))}
            _file(book, BLANK, sheet, column, amounts, {}, "Placeholder bounds")
    return _answer(book, result, apply)
