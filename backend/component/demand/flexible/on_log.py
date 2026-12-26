"""Demand response on the log of demand (:mod:`backend.app.log`): its rows as one entry, and their sizes that follow the demand.

The rows (:mod:`.rows`) are the module's own; taking the entry out removes them and puts the loads back on their bus. Their sizes are shares of the peak of
their load. After every change of the demand made through the log an automatic entry brings them to the new peak, and it goes when the demand is back.

Algorithm:
    $$ x' = r \\, x, \\qquad r \\leftarrow r \\, \\hat d' / \\hat d $$
    ASCII: size = ratio * original size; ratio = ratio * peak_after / peak_before.

    x: ``p_nom`` of the link and of the elastic blocks (MW), ``e_nom`` of the store (MWh); d-hat: largest demand of the load (MW).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from backend.app.hook_registry.table import use
from backend.app.log.book import Book, Entry

from . import rows

kinds = use("log_app.kinds")
store = use("log_app.store")
number = use("log_app.number")

FUNCTION, SOURCE = "demand", "Flexible demand"
RESPONSE, SIZES = "demand_response", "with_peak"


def _words(p: dict[str, Any]) -> str:
    said = [f"{p['shift_fraction']:.0%} of the peak moved by up to {p['max_shift_hours']:g} h"] if p["shift"] else []
    said += [f"{p['elastic_fraction']:.0%} of the peak reduced by price up to {p['wtp_max']:g}"] if p["elastic"] else []
    return ", ".join(said)


def _undo(book: Book, entry: Entry) -> None:
    after, removed = rows.remove_rows(book.model())
    if entry.parameters.get("carrier"):
        after["carriers"] = [r for r in after.get("carriers") or [] if str(r.get("name")) != rows.ELASTIC_CARRIER]
        removed = {**removed, "carriers": []}
    for sheet in dict.fromkeys([*removed, *(["loads"] if removed.get("links") else [])]):
        book.put(sheet, after.get(sheet))


kinds.register(RESPONSE, lambda v, _a, _p: v, _words, undo=_undo)
kinds.register(SIZES, lambda v, a, _p: v * a, lambda _p: "with the peak of their load", automatic=True)


def write(book: Book, config: dict[str, Any] | None, options: dict[str, Any] | None) -> dict[str, Any]:
    """Write the demand response of ``config`` in place of the one that is there."""
    out = rows.compute_rows(book.model(), config, options)
    shift, elastic = rows.shift_kwargs(config or {}), rows.elastic_kwargs(config or {})
    parameters = {"shift": shift["enabled"], "shift_fraction": shift["shift_fraction"], "max_shift_hours": shift["max_shift_hours"], "elastic": elastic["enabled"],
                  "elastic_fraction": elastic["fraction"], "wtp_max": elastic["wtp_max"]}
    return {**out, "ids": book.own_rows(FUNCTION, RESPONSE, out, parameters, target="Demand response", source=SOURCE, **store.now())}


def _sizes(book: Book) -> dict[tuple[str, str], dict[str, str]]:
    """The cells with a size, by sheet and column: ``{name of the row: its load}``."""
    loads = {str(r.get("name")) for r in book.rows("loads") or []}
    found: dict[tuple[str, str], dict[str, str]] = {}
    for sheet, column, prefix in (("links", "p_nom", rows.LINK_PREFIX), ("stores", "e_nom", rows.STORE_PREFIX), ("generators", "p_nom", rows.ELASTIC_PREFIX)):
        for row in book.rows(sheet) or []:
            name = str(row.get("name"))
            if not name.startswith(prefix) or math.isnan(number(row.get(column))):
                continue
            load, _, step = name[len(prefix):].rpartition("_") if prefix == rows.ELASTIC_PREFIX else (name[len(prefix):], "", "0")
            if load in loads and step.isdigit():
                found.setdefault((sheet, column), {})[name] = load
    return found


def follow(book: Book) -> Callable[[], None] | None:
    """Around a change of the log: bring the sizes to the peaks of after."""
    if not _sizes(book):
        return None
    before = _peaks(book)

    def after() -> None:
        if not book.changed & {"loads", "loads-p_set"}:
            return
        now = _peaks(book)
        ratio = {load: now[load] / old for load, old in before.items() if old > 0 and now.get(load, 0.0) > 0 and now[load] != old}
        for (sheet, column), cells in _sizes(book).items():
            wanted = {name: ratio[load] for name, load in cells.items() if load in ratio}
            present = [i for i in book.on(sheet, column, wanted) if book.entries[i].kind == SIZES]
            for i in present:
                mine = {n: book.entries[i].names[n] * r for n, r in wanted.items() if n in book.entries[i].names and i == _last(book, present, sheet, column, n)}
                wanted = {n: r for n, r in wanted.items() if n not in mine}
                book.amounts(i, {n: None if math.isclose(a, 1.0, rel_tol=1e-12) else a for n, a in mine.items()})
            if wanted:
                book.apply(FUNCTION, SIZES, sheet, column, wanted, parameters={}, target=sheet, source=SOURCE, mode="add", **store.now())

    return after


def _last(book: Book, entries: list[int], sheet: str, column: str, name: str) -> int | None:
    """The last of these entries that acts on a cell."""
    return max(set(entries) & set(book.on(sheet, column, [name])), default=None)


def _peaks(book: Book) -> dict[str, float]:
    return rows.load_peaks({s: book.rows(s) or [] for s in ("loads", "loads-p_set")})


kinds.follow(follow)
