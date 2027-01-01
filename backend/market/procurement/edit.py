"""Changes of the tables and series of a buyer. Rows in, rows out; nothing here touches a store.

A row that lacks a value is stored, and the answer names what it lacks: a table is filled one value at a time. A value that cannot be right (a word that is no
choice, a text for a number, a column of a later step) is refused, and nothing is written.
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

from . import site, terms
from .resolve import PERIOD
from .tables import (
    COLUMNS,
    INDEX,
    KEY,
    LATER,
    NAMES,
    SERIES,
    TARIFFS,
    Problem,
    as_number,
    blank,
    line_names,
    read,
    rows_of,
    text,
)

merge_rows = use("session.merge_rows")
refuse_unknown = use("session.refuse_unknown")
snapshot_labels = use("session.snapshot_labels")

TABLES = {"sites": "RAGNAROK_BuySites", "offers": "RAGNAROK_BuyOffers", "tariffs": "RAGNAROK_BuyTariffs", "targets": "RAGNAROK_BuyTargets", "programs": "RAGNAROK_BuyPrograms", "risk": "RAGNAROK_BuyRisk", "scenarios": "RAGNAROK_BuyScenarios"}


def sheet_of(table: str) -> str:
    """The sheet of a table of :data:`TABLES`."""
    if table not in TABLES:
        raise ValueError(f"table is {table!r}, which is not one of {', '.join(TABLES)}.")
    return TABLES[table]


def _clean(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if not blank(v)}


def _told(model: dict[str, Any], sheet: str) -> list[dict[str, Any]]:
    """The rows as they are stored, each tariff line with its name."""
    rows = [_clean(r) for r in rows_of(model, sheet)]
    return [{**r, "line": name} for r, name in zip(rows, line_names(rows), strict=True)] if sheet == TARIFFS else rows


def set_rows(model: dict[str, Any], table: str, changes: list[dict[str, Any]], replace: bool = False) -> tuple[str, list[dict[str, Any]], list[Problem]]:
    """``(sheet, its new rows, what is still missing)``.

    Args:
        changes: rows of the table. One with the name of a row that is there changes the columns it states (a blank value clears one); ``remove: true`` deletes it.
        replace: the changes are the whole table.

    Raises:
        ValueError: a value is wrong, or there is no such row to remove.
    """
    sheet = sheet_of(table)
    refuse_unknown(changes, (*COLUMNS[sheet], *LATER[sheet]), sheet)
    if sheet == TARIFFS:
        changes = [{**c, "line": name} for c, name in zip(changes, _new_line_names(model, changes, replace), strict=True)]
    for change in changes:
        if blank(change.get(NAMES[sheet])):
            raise ValueError(f"{sheet}: a row needs a name ({NAMES[sheet]}).")
    rows = [_clean(c) for c in changes] if replace else [_clean(r) for r in merge_rows(_told(model, sheet), changes, KEY[sheet], sheet)]
    before = {p.text for p in read(model).problems}
    found = read({**model, sheet: rows}).problems
    if wrong := [p.text for p in found if not p.missing and p.text not in before]:
        raise ValueError(" ".join(wrong))
    return sheet, rows, found


def _new_line_names(model: dict[str, Any], changes: list[dict[str, Any]], replace: bool) -> list[str]:
    """A name for each change of a tariff line that states none: its part and the next free number."""
    taken = {(text(r.get("tariff")), r["line"]) for r in ([] if replace else _told(model, TARIFFS))} | {(text(c.get("tariff")), text(c.get("line"))) for c in changes}
    out = []
    for c in changes:
        name, i = text(c.get("line")), 0
        while not name:
            i += 1
            free = f"{text(c.get('part')).lower() or 'line'} {i}"
            name = "" if (text(c.get("tariff")), free) in taken else free
        taken.add((text(c.get("tariff")), name))
        out.append(name)
    return out


def set_series(model: dict[str, Any], name: str, values: list[Any] | None, points: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The rows of ``RAGNAROK_BuySeries`` with the series ``name``: one number for each snapshot (``values``), or ``points`` as ``{snapshot, value}``.

    Raises:
        ValueError: names the value that is not there or not a number.
    """
    name, labels = text(name), snapshot_labels(model)
    if not name or name in (INDEX, PERIOD) or as_number(name) is not None:
        raise ValueError("Give the series a name that is no number, for a cell may hold a number or the name of a series.")
    if not labels:
        raise ValueError("The model has no snapshots. Set them in Model > Time first.")
    if (values is None) == (points is None):
        raise ValueError("Give values (one for each snapshot, in their order) or points ({snapshot, value}), one of them.")
    if values is None:
        at = site.at_snapshots(model, points or [], INDEX)
        if (at < 0).any():
            raise ValueError(f"series {name!r}: no value at {labels[int((at < 0).argmax())]} ({int((at < 0).sum())} of {len(labels)} snapshots have none).")
        values = [(points or [])[i].get("value") for i in at]
    if len(values) != len(labels):
        raise ValueError(f"series {name!r} has {len(values)} values, and the model has {len(labels)} snapshots. Give one for each.")
    numbers = [as_number(v) for v in values]
    if None in numbers:
        i = numbers.index(None)
        raise ValueError(f"series {name!r}: {values[i]!r} at {labels[i]} is not a number.")
    return site.set_series(model, name, [float(v) for v in numbers if v is not None])


def remove_series(model: dict[str, Any], name: str) -> list[dict[str, Any]]:
    rows = rows_of(model, SERIES)
    if not any(name in r for r in rows):
        raise ValueError(f"There is no series {name!r}.")
    left = [{k: v for k, v in r.items() if k != name} for r in rows]
    return left if any(k not in (INDEX, PERIOD) for r in left for k in r) else []


def series_summary(model: dict[str, Any]) -> list[dict[str, Any]]:
    rows = rows_of(model, SERIES)
    out = []
    for name in dict.fromkeys(k for r in rows for k in r if k not in (INDEX, PERIOD)):
        values = [v for r in rows if (v := as_number(r.get(name))) is not None]
        out.append({"name": name, "count": len(values), "min": min(values, default=None), "max": max(values, default=None), "mean": sum(values) / len(values) if values else None})
    return out


def summary(model: dict[str, Any]) -> dict[str, Any]:
    """The tables, what is wrong in them, and the price of each tariff by hour."""
    tables = read(model)
    tariffs = list(dict.fromkeys(x.tariff for x in tables.lines))
    return {
        **{table: _told(model, sheet) for table, sheet in TABLES.items()},
        "series": series_summary(model),
        "tariffByHour": {t: terms.by_hour([x for x in tables.lines if x.tariff == t]) for t in tariffs},
        "problems": [p.text for p in tables.problems],
    }
