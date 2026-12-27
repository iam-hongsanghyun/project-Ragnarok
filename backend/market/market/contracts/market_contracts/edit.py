"""A row of the contract sheets as edits of its sheet. Nothing is written here, and cells that are not named stay as they are."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .view import cell, named, sheets, wrong_in

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
SheetPlan = use("exchange.SheetPlan")
only = use("exchange.only")


@dataclass(frozen=True)
class Forms:
    """The sheets an edit is for: their fields, the names a cell can hold, and what is wrong in a row."""

    sheets: Callable[[], dict[str, dict[str, Any]]]
    named: Callable[[Tables], dict[str, list[str]]]
    wrong_in: Callable[[dict[str, Any], int, Row, Tables, dict[str, list[str]]], list[str]]


CONTRACTS = Forms(sheets, named, wrong_in)


def _sheet(given: dict[str, Any], forms: Forms = CONTRACTS) -> dict[str, Any]:
    found = forms.sheets().get(str(given.get("sheet")))
    if found is None:
        raise ExchangeError(f"sheet: {given.get('sheet')!r} is not one of {', '.join(forms.sheets())}")
    return found


def _place(sheet: dict[str, Any], rows: list[Row], given: Any) -> int:
    if isinstance(given, bool) or not isinstance(given, int) or not 1 <= given <= len(rows):
        raise ExchangeError(f"{sheet['sheet']}: there is no row {given!r}; it has {len(rows)}")
    return given


def _key(sheet: dict[str, Any], row: Row) -> tuple[str, ...]:
    """What tells the rows of a sheet apart; a number reads the same as ``5`` and as ``5.0``."""
    def one(value: Any) -> str:
        return "" if is_blank(value) else f"{value:g}" if isinstance(value, (int, float)) else str(value).strip()

    return tuple(one(row.get(k)) for k in sheet["key"])


def state(tables: Tables, given: dict[str, Any], forms: Forms = CONTRACTS) -> dict[str, Any]:
    """State cells of a row: of ``row``, else of the one with the same key, else of a new one. A blank value clears its cell."""
    only(given, "sheet", "row", "values")
    sheet, values = _sheet(given, forms), given.get("values") or {}
    rows, fields, known = tables.get(sheet["sheet"]) or [], {f["name"]: f for f in sheet["fields"]}, forms.named(tables)
    if not values:
        raise ExchangeError("values: name at least one column")
    if odd := [c for c in values if c not in fields]:
        raise ExchangeError(f"{sheet['sheet']} has no column {', '.join(odd)}; there are {', '.join(fields)}")
    cells = {c: cell(fields[c], v, known) for c, v in values.items()}
    plan = SheetPlan(sheet["sheet"], rows)
    at = None if given.get("row") is None else _place(sheet, rows, given["row"])
    if at is None:
        at = next((i for i, r in enumerate(rows, start=1) if _key(sheet, r) == _key(sheet, cells)), None)
    before = {} if at is None else rows[at - 1]
    after = before | cells
    first = sheet["key"][0]
    if is_blank(after.get(first)):
        raise ExchangeError(f"{sheet['sheet']}: {first} is blank; it names the row")
    if twin := next((i for i, r in enumerate(rows, start=1) if i != at and _key(sheet, r) == _key(sheet, after)), None):
        raise ExchangeError(f"{sheet['sheet']}: row {twin} has the same {', '.join(sheet['key'])}")
    if at is None:
        plan.add(**cells)
    else:
        plan.change(at, **cells)
    if at is not None and sheet["id"] == "contracts" and str(before.get(first)) != str(after[first]):
        plan.notes += _users(tables, str(before.get(first)))
    plan.notes += [f"Row {at or len(rows) + 1}: {w}" for w in forms.wrong_in(sheet, at or len(rows) + 1, after, tables, known)]
    return plan.said()


def _users(tables: Tables, contract: str) -> list[str]:
    """Rows of other sheets that name a contract."""
    places = [("RAGNAROK_SimTariffs", i) for i, r in enumerate(tables.get("RAGNAROK_SimTariffs") or [], start=1) if str(r.get("contract")) == contract]
    places += [("RAGNAROK_SimPolicies", i) for i, r in enumerate(tables.get("RAGNAROK_SimPolicies") or [], start=1)
               if r.get("instrument") == "long_contract" and str(r.get("value")) == contract]
    return [f"{sheet}, row {i} still names the contract {contract}" for sheet, i in places]


def remove(tables: Tables, given: dict[str, Any], forms: Forms = CONTRACTS) -> dict[str, Any]:
    """Take a row away."""
    only(given, "sheet", "row")
    sheet = _sheet(given, forms)
    rows = tables.get(sheet["sheet"]) or []
    plan, at = SheetPlan(sheet["sheet"], rows), _place(sheet, rows, given.get("row"))
    plan.remove(at)
    if sheet["id"] == "contracts":
        plan.notes += _users(tables, str(rows[at - 1].get("contract")))
    return plan.said()


def sign(tables: Tables, given: dict[str, Any]) -> dict[str, Any]:
    """Add contracts that were found (:func:`backend.market.market.matching.match`) to ``RAGNAROK_SimContracts``."""
    only(given, "contracts")
    sheet, known = sheets()["contracts"], named(tables)
    rows, fields = tables.get(sheet["sheet"]) or [], {f["name"]: f for f in sheet["fields"]}
    plan, there = SheetPlan(sheet["sheet"], rows), {_key(sheet, r) for r in rows}
    for row in given.get("contracts") or []:
        if odd := [c for c in row if c not in fields]:
            raise ExchangeError(f"{sheet['sheet']} has no column {', '.join(odd)}")
        cells = {c: cell(fields[c], v, known) for c, v in row.items()}
        if _key(sheet, cells) in there:
            raise ExchangeError(f"{sheet['sheet']} has a contract {cells.get('contract')!r} already")
        if wrong := wrong_in(sheet, len(rows) + 1, cells, tables, known):
            raise ExchangeError(f"{cells.get('contract')}: {'; '.join(wrong)}")
        there.add(_key(sheet, cells))
        plan.add(**cells)
    return plan.said()


KIND: dict[str, Callable[[Tables, dict[str, Any]], dict[str, Any]]] = {"state": state, "remove": remove, "sign": sign}
