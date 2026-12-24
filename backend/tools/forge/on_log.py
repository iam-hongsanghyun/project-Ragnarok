"""The adjustments of the Forge on the log of :mod:`backend.app.log`: each one is an entry of the function its rows belong to, computed from the original."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.app.log import store
from backend.app.log.book import Book, tidy
from backend.app.log.parts import component_of, owner_of
from backend.app.session.timeseries import is_series_sheet_name

from . import helpers as fh
from . import resolver as fr

SOURCE = "Forge"
_SIGNS = {"eq": "=", "ne": "is not", "contains": "contains", "in": "in", "gt": ">", "lt": "<", "ge": ">=", "le": "<="}


def _file(book: Book, kind: str, sheet: str, column: str, amounts: Mapping[str, float], parameters: dict[str, Any], target: str, mode: str, keep: list[int]) -> tuple[list[int], int]:
    """One entry per function that owns some of the rows; their numbers, and how many cells have another value."""
    owner = owner_of(book.rows)
    component = component_of(sheet)
    rows, places = book.rows(component) or [], book.names(component)
    by_function: dict[str, dict[str, float]] = {}
    for name, amount in amounts.items():
        by_function.setdefault(owner(sheet, rows[places[name]] if name in places else {}), {})[name] = amount
    ids, changed = [], 0
    for function, cells in by_function.items():
        entry, count = book.apply(function, kind, sheet, column, cells, parameters=parameters, target=target, source=SOURCE, mode=mode, keep=keep, **store.now())
        ids += [] if entry is None else [entry]
        changed += count
    return ids, changed


# ── /api/forge/adjust ────────────────────────────────────────────────────────

def _matched(book: Book, adj: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The rows of an adjustment as ``(cell name, row)``. A series sheet has no rows to adjust here."""
    sheet = adj.get("sheet") or ""
    if not sheet or not adj.get("attribute") or is_series_sheet_name(sheet):
        return []
    rows = book.rows(sheet) or []
    return [(name, rows[i]) for name, i in book.names(sheet).items() if fh.row_matches(rows[i], adj.get("filters") or [])]


def adjust(book: Book, adjustments: list[dict[str, Any]], baseline: dict[str, Any], mode: str) -> dict[str, Any]:
    """Apply adjustments in order. ``replace`` takes the place of what was applied before this call; the lines of one call all act.

    Returns ``{sheets, changed, perAdjustment, baseline, log}``. ``baseline``: the given one with the originals of the cells that changed, for
    :func:`revert`.
    """
    found, per_adjustment, ids = dict(baseline), [], []
    touched: list[str] = []
    for adj in adjustments:
        kind, sheet, column = adj.get("action", "set"), adj.get("sheet") or "", adj.get("attribute") or ""
        amount = float(adj.get("amount", 0)) / (100 if kind == "multiply" else 1)
        cells = [(name, row) for name, row in _matched(book, adj) if kind == "set" or fh.has_number(row, column)]
        before = {name: row.get(column) for name, row in cells}
        said = [f"{f['column']} = {f['value']}" for f in adj.get("filters") or [] if f.get("column") and f.get("value") not in (None, "")]
        new, changed = _file(book, kind, sheet, column, dict.fromkeys(before, amount), {"amount": amount}, " where ".join([sheet, " and ".join(said)] if said else [sheet]), mode, ids)
        for name, row in cells:
            if row.get(column) != before[name]:
                found.setdefault(fh.cell_key(sheet, fh.cell_text(row.get("name")), column), (book.original(sheet, column, name) or [None])[0])
        ids += new
        per_adjustment.append(changed)
        if changed and sheet not in touched:
            touched.append(sheet)
    return {"sheets": {s: book.rows(s) for s in touched}, "changed": sum(per_adjustment), "perAdjustment": per_adjustment, "baseline": found, "log": book.view(ids=ids)}


def revert(book: Book, adjustments: list[dict[str, Any]], baseline: dict[str, Any]) -> dict[str, Any]:
    """Put the ``baseline`` values back into the cells of the adjustments, and take these cells out of the log."""
    result = fh.revert_adjustments({s: book.rows(s) or [] for s in {str(a.get("sheet")) for a in adjustments}}, adjustments, baseline)
    for adj in adjustments:
        sheet, column = str(adj.get("sheet")), str(adj.get("attribute"))
        cells = {name: fh.cell_key(sheet, fh.cell_text(row.get("name")), column) for name, row in _matched(book, adj)}
        book.restore(sheet, column, {name: baseline[key] for name, key in cells.items() if key in baseline})
    return result


# ── /api/forge/query ─────────────────────────────────────────────────────────

@dataclass
class Plan:
    """A query worked out on the values it starts from."""

    sheet: str
    column: str
    matched: list[str]
    now: dict[str, Any]
    base: dict[str, Any]
    cells: list[str]


def _words(query: fr.Query) -> str:
    said = [f"{f.join.component + ' ' if f.join else ''}{f.column} {_SIGNS.get(f.op, f.op)} {', '.join(str(v) for v in f.values or []) if f.op == 'in' else f.value}" for f in query.filters]
    return " where ".join([query.target, " and ".join(said)] if said else [query.target])


def _plan(book: Book, query: fr.Query, mode: str) -> Plan:
    """The rows by their present values, and the sheet with the values that the operation starts from: without the entries it replaces."""
    sheet = fr.series_sheet_name(query.target, query.attribute) if query.temporal else query.target
    now = {s: rows for s in [query.target, sheet, *(f.join.component for f in query.filters if f.join)] if (rows := book.rows(s)) is not None}
    matched = fr.match_target_names(now, query.target, query.filters)
    kind = query.edit.op if query.edit else ""
    if query.temporal:
        cells = [n for n in matched if n in book.names(sheet)]
        before = book.before(kind, sheet, "", cells, mode)
        rows = [{**row, **{n: v[i] for n, v in before.items()}} for i, row in enumerate(now.get(sheet) or [])]
        return Plan(sheet, "", matched, now, {**now, sheet: rows} if sheet in now else now, cells)
    first, at = fr.name_to_index(now, query.target), {i: n for n, i in book.names(sheet).items()}
    cells = [at[first[n]] for n in dict.fromkeys(matched)]
    rows = [dict(r) for r in now.get(sheet) or []]
    for name, values in book.before(kind, sheet, query.attribute, cells, mode).items():
        rows[book.names(sheet)[name]][query.attribute] = values[0]
    return Plan(sheet, query.attribute, matched, now, {**now, sheet: rows}, cells)


def preview(book: Book, query: fr.Query, mode: str) -> dict[str, Any]:
    """The preview of the resolver, with the entries that act on these cells (``applied``) and those that would be replaced."""
    plan = _plan(book, query, mode)
    applied = book.on(plan.sheet, plan.column, plan.cells)
    kind = query.edit.op if query.edit else ""
    replaced = [i for i in applied if mode == "replace" and book.entries[i].kind == kind]
    return {**fr.preview(plan.base, query, names=plan.matched, now=plan.now), "applied": book.view(ids=applied), "replaces": replaced}


def apply(book: Book, query: fr.Query, mode: str) -> dict[str, Any]:
    """Apply a query as entries of the log."""
    edit = query.edit
    if edit is None:
        raise fr.ForgeQueryError("An edit is required.")
    plan = _plan(book, query, mode)
    amounts: dict[str, float]
    if query.temporal:
        steps = fr.plan_temporal(plan.base, query.target, query.attribute, plan.matched, edit)
        parameters: dict[str, Any] = {"series": True, "amount": tidy(float(edit.amount or 0.0))}
        amounts = {c.column: float(edit.amount or 0.0) for c in steps.columns}
        if edit.op == "add":
            parameters |= {"unit": edit.unit, "scope": edit.scope, "split": edit.split, "step_hours": steps.dt_hours}
            amounts = {c.column: c.e_after - c.e_before if edit.unit == "mwh" else c.value for c in steps.columns if c.kind != "none"}
        answer = {"matched": len(plan.matched), "temporal": True, "seriesSheet": plan.sheet, "changed": len(steps.present)}
    else:
        ops = fr.resolve_static_ops(plan.base, query.target, query.attribute, plan.matched, edit)
        at = {i: n for n, i in book.names(plan.sheet).items()}
        derived = edit.op == "derive"
        parameters = {"source_attr": edit.source_attr, "coefficient": edit.coefficient, "constant": edit.constant} if derived else {"amount": tidy(float(edit.amount or 0.0))}
        amounts = {at[op["row"]]: float(op["value"] if derived else edit.amount or 0.0) for op in ops}
        answer = {"matched": len(plan.matched), "temporal": False, "sheet": query.target, "changed": len(ops)}
    ids, _changed = _file(book, edit.op, plan.sheet, plan.column, amounts, parameters, _words(query), mode, [])
    return {**answer, "log": book.view(ids=ids)}


def summary(query: fr.Query) -> str:
    """What the journal calls it."""
    return f"{SOURCE}: {query.edit.op if query.edit else ''} {query.attribute} of {_words(query)}"

