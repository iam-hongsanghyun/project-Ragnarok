"""The adjustments of the Forge on the log of :mod:`backend.app.log`: each one is an entry of the function its rows belong to, computed from the original.

The capacity target of a carrier (:func:`capacity`) and rounding (:func:`round_values`) have operations of their own.

Algorithm (rounding to d decimals):
    $$ x' = \\lfloor x \\cdot 10^d + 1/2 \\rfloor / 10^d $$
    ASCII: new = floor(x * 10^d + 0.5) / 10^d; ceil and floor: ceil(x * 10^d) / 10^d, floor(x * 10^d) / 10^d.

    x: value of a cell, in the unit of its column; d: decimals (1).
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

from . import helpers as fh
from . import resolver as fr
from .carrier_capacity import nominal_of, scale_carrier_capacity

kinds = use("log_app.kinds")
store = use("log_app.store")
SHEETS = use("log_app.SHEETS")
SNAPSHOTS = use("log_app.SNAPSHOTS")
number = use("log_app.number")
numbers = use("log_app.numbers")
tidy = use("log_app.tidy")
component_of = use("log_app.component_of")
owner_of = use("log_app.owner_of")
is_series_sheet_name = use("session.is_series_sheet_name")
series_index_col = use("session.series_index_col")

SOURCE = "Forge"
TARGET, EXTENDABLE, ROUND = "capacity_target", "capacity_extendable", "round"
_SIGNS = {"eq": "=", "ne": "is not", "contains": "contains", "in": "in", "gt": ">", "lt": "<", "ge": ">=", "le": "<="}


def _file(book: Book, kind: str, sheet: str, column: str, amounts: Mapping[str, float], parameters: dict[str, Any], target: str, mode: str, keep: list[int], *,
          first: dict[str, int] | None = None, always: Collection[str] = ()) -> tuple[list[int], int]:
    """One entry per function that owns some of the rows; their numbers, and how many cells have another value.

    Args:
        first: function -> the first entry of the operation in its log, which the later ones go with (``with``). It is filled here.
        always: cells that are written even where the log would take the new value for the old one.
    """
    owner = owner_of(book.rows)
    component = component_of(sheet)
    rows, places = book.rows(component) or [], book.names(component)
    by_function: dict[str, dict[str, float]] = {}
    for name, amount in amounts.items():
        by_function.setdefault(owner(sheet, rows[places[name]] if name in places else {}), {})[name] = amount
    ids, changed = [], 0
    for function, cells in by_function.items():
        joined = {**parameters, "with": first[function]} if first and function in first else parameters
        entry, count = book.apply(function, kind, sheet, column, cells, parameters=joined, target=target, source=SOURCE, mode=mode, keep=keep, always=any(n in always for n in cells), **store.now())
        ids += [] if entry is None else [entry]
        if first is not None and entry is not None:
            first.setdefault(function, entry)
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


def _idle(book: Book, adj: dict[str, Any], line: int) -> str | None:
    """Why an adjustment can change nothing, or ``None``."""
    sheet, column = adj.get("sheet") or "", adj.get("attribute") or ""
    rows = book.rows(sheet)
    if not rows:
        return f"Line {line}: the model has no rows in the sheet {sheet!r}."
    matched = _matched(book, adj)
    if not matched:
        absent = [str(f["column"]) for f in adj.get("filters") or [] if f.get("column") and not any(f["column"] in r for r in rows)]
        return f"Line {line}: " + (f"the sheet {sheet} has no column {', '.join(absent)}." if absent else f"no row of {sheet} matches the filters.")
    if adj.get("action", "set") != "set" and not any(fh.has_number(r, column) for _, r in matched):
        return f"Line {line}: no matching row of {sheet} has a number in {column!r}."
    return None


def adjust(book: Book, adjustments: list[dict[str, Any]], baseline: dict[str, Any], mode: str) -> dict[str, Any]:
    """Apply adjustments in order. ``replace`` takes the place of what was applied before this call; the lines of one call all act.

    Returns ``{sheets, changed, perAdjustment, baseline, log}``, and ``notes`` with the lines that had nothing to act on. ``baseline``: the given one with the originals of the cells that changed, for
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
    idle = [said for i, adj in enumerate(adjustments, start=1) if (said := _idle(book, adj, i))]
    return {"sheets": {s: book.rows(s) for s in touched}, "changed": sum(per_adjustment), "perAdjustment": per_adjustment, "baseline": found, "log": book.view(ids=ids),
            **({"notes": idle} if idle else {})}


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
    now = {s: rows for s in [query.target, sheet, *(f.join.component for f in query.filters if f.join), *([SNAPSHOTS] if query.temporal else [])] if (rows := book.rows(s)) is not None}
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
        parameters: dict[str, Any] = {"series": True, "amount": tidy(float(edit.amount))}
        amounts = {c.column: float(edit.amount) for c in steps.columns}
        if edit.op == "add":
            parameters |= {"unit": edit.unit, "scope": edit.scope, "split": edit.split, "step_hours": steps.dt_hours}
            # The log counts every row as ``step_hours`` long, so an energy is written as the one that gives the same values there.
            amounts = {c.column: (c.e_after - c.e_before) * steps.even[c.column] if edit.unit == "mwh" else c.value for c in steps.columns if c.kind != "none"}
        answer = {"matched": len(plan.matched), "temporal": True, "seriesSheet": plan.sheet, "changed": len(steps.present), "warnings": steps.warnings}
    else:
        ops = fr.resolve_static_ops(plan.base, query.target, query.attribute, plan.matched, edit)
        at = {i: n for n, i in book.names(plan.sheet).items()}
        derived = edit.op == "derive"
        parameters = {"source_attr": edit.source_attr, "coefficient": edit.coefficient, "constant": edit.constant} if derived else {"amount": tidy(float(edit.amount))}
        amounts = {at[op["row"]]: float(op["value"] if derived else edit.amount) for op in ops}
        answer = {"matched": len(plan.matched), "temporal": False, "sheet": query.target, "changed": len(ops)}
    ids, _changed = _file(book, edit.op, plan.sheet, plan.column, amounts, parameters, _words(query), mode, [])
    return {**answer, "log": book.view(ids=ids)}


def summary(query: fr.Query) -> str:
    """What the journal calls it."""
    return f"{SOURCE}: {query.edit.op if query.edit else ''} {query.attribute} of {_words(query)}"


# ── /api/transform/scale-carrier-capacity ────────────────────────────────────

_SPLIT = {"proportional": "in proportion to the present capacity", "equal": "in equal parts", "custom": "by unit"}


def _target_words(p: dict[str, Any]) -> str:
    return "not above the new limit" if p.get("lowered") else f"= {p['target_mw']:,.10g} MW in all, {_SPLIT[p['method']]}"


kinds.register(TARGET, lambda v, a, p: np.minimum(v, a) if p.get("lowered") else np.full_like(v, a), _target_words)
kinds.register(EXTENDABLE, lambda v, a, _p: np.full_like(v, a), lambda p: "= yes" if p["mode"] == "cap" else "= no", switch=True)


def capacity(book: Book, *, carrier: str, target_mw: float, method: str, mode: str, shares: dict[str, float] | None, component: str) -> dict[str, Any]:
    """Set the capacity of a carrier in place of the target it has: the shares come from the values without that target, also when it was of the other ``mode``.

    Returns the answer of :func:`.carrier_capacity.scale_carrier_capacity` without ``model`` (``before``: the present values), and ``log``.
    """
    sheet, size = component, nominal_of(component)
    names = book.names(sheet)
    cells = {name: i for name, i in names.items() if str((book.rows(sheet) or [])[i].get("carrier", "")) == carrier}
    present = [value if np.isfinite(value := number((book.rows(sheet) or [])[i].get(size))) else 0.0 for i in cells.values()]
    for column in (size, f"{size}_max", f"{size}_extendable"):
        book.settle(sheet, column)
    for entry in [e for e in book.entries.values() if e.kind in (TARGET, EXTENDABLE) and e.sheet == sheet]:
        if mine := [n for n in cells if n in entry.names or n in entry.dropped]:
            book.amounts(entry.id, dict.fromkeys(mine))
    base = {n: dict((book.rows(sheet) or [])[i]) for n, i in cells.items()}
    new = {n: dict(row) for n, row in base.items()}
    result = scale_carrier_capacity({sheet: list(new.values())}, carrier=carrier, target_mw=target_mw, method=method, mode=mode, shares=shares, component=component)

    nominal = f"{size}_max" if mode == "cap" else size
    parameters = {"carrier": carrier, "target_mw": tidy(target_mw), "method": method, "mode": mode}
    lowered = {n: new[n][size] for n in cells if mode == "cap" and new[n].get(size) != base[n].get(size)}
    extendable = f"{size}_extendable"
    switched = {n: float(new[n][extendable]) for n in cells if base[n].get(extendable) is not new[n][extendable]}
    first: dict[str, int] = {}
    ids: list[int] = []
    for kind, column, amounts, more in ((TARGET, nominal, {n: new[n][nominal] for n in cells}, {}), (TARGET, size, lowered, {"lowered": True}), (EXTENDABLE, extendable, switched, {})):
        ids += _file(book, kind, sheet, column, amounts, {**parameters, **more}, f"{sheet} where carrier = {carrier}", "replace", [], first=first)[0]
    units = [{**unit, "before": before} for unit, before in zip(result["perUnit"], present, strict=True)]
    return {**{k: v for k, v in result.items() if k != "model"}, "before": sum(present), "perUnit": units, "log": book.view(ids=ids)}


# ── /api/forge/round ─────────────────────────────────────────────────────────

#: Columns that say which row it is: they are rounded only when they are named.
_ROW_KEYS = ("snapshot", "name", "datetime", "timestep", "index", "period")
_STEP = {"round": lambda v: np.floor(v + 0.5), "ceil": np.ceil, "floor": np.floor}
EXAMPLES = 5  # cells an answer shows


def rounded(values: np.ndarray, op: str, decimals: int) -> np.ndarray:
    """Values to a number of decimals, half up for ``round``. One without a digit there, as it is too large, stays."""
    with np.errstate(over="ignore", invalid="ignore"):
        factor = np.power(10.0, decimals)
        out = _STEP[op](values * factor) / factor
    return np.where(np.isfinite(out), out, values)


kinds.register(ROUND, lambda v, a, p: rounded(v, p["op"], int(a)), lambda p: f"{ {'round': 'rounded', 'ceil': 'rounded up', 'floor': 'rounded down'}[p['op']]} to {p['decimals']} decimals")


def _numbers(values: list[Any]) -> np.ndarray:
    """The numbers of cells; NaN for a blank, a text and a switch."""
    return numbers([None if isinstance(v, bool) else v for v in values])


def round_values(book: Book, sheet: str, decimals: int, op: str, columns: list[str] | None) -> dict[str, Any]:
    """Round columns of a sheet, static or series, from their values without an earlier rounding. Blank and text cells stay.

    Args:
        columns: ``None``: every column whose filled cells are all numbers.

    Returns:
        ``{sheet, op, decimals, columns, changed, examples, log}``; ``changed``: cells with another value than now.
    """
    if sheet in SHEETS:
        raise ValueError(f"{sheet!r} is a sheet of the log.")
    rows, series = book.rows(sheet), is_series_sheet_name(sheet)
    if rows is None:
        raise ValueError(f"The model has no sheet {sheet!r}.")
    there = list(dict.fromkeys(c for r in rows for c in r))
    if columns is None:
        filled = {c: _numbers([r[c] for r in rows if r.get(c) not in (None, "")]) for c in there if c not in _ROW_KEYS}
        columns = [c for c, x in filled.items() if x.size and not np.isnan(x).any()]
    columns = list(dict.fromkeys(columns))
    if unknown := [c for c in columns if c not in there]:
        raise ValueError(f"Sheet {sheet!r} has no column {', '.join(unknown)}.")
    key = series_index_col(there) if series else "snapshot" if sheet == SNAPSHOTS else "name"
    if key in columns:
        raise ValueError(f"{key} names the rows of {sheet!r} and cannot be rounded.")

    before = {c: _numbers([r.get(c) for r in rows]) for c in columns}
    at = book.names(sheet)
    if series:
        groups = {"": [c for c in columns if not np.isnan(before[c]).all()]}
    else:
        groups = {c: [n for n, i in at.items() if not np.isnan(before[c][i])] for c in columns}
    ids: list[int] = []
    for column, cells in groups.items():
        start = {n: numbers(values) for n, values in book.before(ROUND, sheet, column, cells).items()}
        # The log takes a difference of 1e-9 of the value for none; with large numbers that is a digit to round.
        digits = {n for n, x in start.items() if not np.array_equal(rounded(x, op, decimals), x, equal_nan=True)}
        ids += _file(book, ROUND, sheet, column, dict.fromkeys(cells, float(decimals)), {"decimals": decimals, "op": op}, sheet, "replace", [], always=digits)[0]
    after = book.rows(sheet) or []
    other = [(i, c) for c, x in before.items() for i in np.flatnonzero(~np.isnan(x) & (numbers([r.get(c) for r in after]) != x)).tolist()]
    examples = [{"row": after[i].get("name", after[i].get("snapshot")), "column": c, "before": tidy(before[c][i]), "after": after[i].get(c)} for i, c in other[:EXAMPLES]]
    return {"sheet": sheet, "op": op, "decimals": decimals, "columns": columns, "changed": len(other), "examples": examples, "log": book.view(ids=ids)}
