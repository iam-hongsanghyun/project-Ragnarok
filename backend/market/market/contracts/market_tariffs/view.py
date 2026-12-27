"""The sheets of grid finance, tariffs that follow cost and refunds with what each column is for, and what is wrong or missing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .. import refund_rules, tariff_rules
from ..market_contracts.edit import Forms
from ..market_contracts.view import fields_of, unfit

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
is_blank = use("exchange.is_blank")
GRID_FINANCE = use("project_finance.SHEET")
grid_lacks = use("project_finance.grid_lacking")

FORMULAS = ("grid_recovery", "supply_tariff", "tariff_deficit", "refund")


def sheets() -> dict[str, dict[str, Any]]:
    """The sheets by their short name, with a field per column."""
    return fields_of(Path(__file__).parent / "sheets.json")


def named(tables: Tables) -> dict[str, list[str]]:
    """What the names in a cell can be, by the ``from`` of its field."""
    def column(table: str, name: str) -> list[str]:
        return [str(r[name]) for r in tables.get(table) or [] if not is_blank(r.get(name))]

    actors, widened = column("RAGNAROK_SimActors", "actor"), column("RAGNAROK_SimLines", "line")
    found = {
        "actors": actors, "receivers": [*actors, OUTSIDE], "policies": column("RAGNAROK_SimPolicies", "policy"), "grid_lines": [*column("lines", "name"), *column("links", "name")], "widened": widened,
        "financed": ["all", *widened, *column("RAGNAROK_SimGridAssets", "asset")],
    }
    return {k: list(dict.fromkeys(v)) for k, v in found.items()}


def wrong_in(sheet: dict[str, Any], i: int, row: Row, tables: Tables, known: dict[str, list[str]]) -> list[str]:
    """What does not fit in a row, and what it still needs."""
    if out := unfit(sheet, row, known):
        return out
    try:
        if sheet["id"] == "refunds":
            refund_rules.check(tables, i, row)
        elif sheet["id"] == "tariff_groups":
            tariff_rules.check_group(sheet["sheet"], i, row)
        elif sheet["id"] == "grid_finance" and row["kind"] == "loan":
            out += [f"{c} is blank (it is a loan)" for c in ("years", "provider") if is_blank(row.get(c))]
        elif sheet["id"] == "tariff_rules" and "grid" in tariff_rules.words(row["costs"]) and not tariff_rules.words(row.get("line_owners")):
            out.append("line_owners is blank (costs names grid)")
    except ExchangeError as why:
        out.append(str(why).removeprefix(f"{sheet['sheet']}, row {i}: "))
    return out


#: What an edit of these sheets is planned with.
FORMS = Forms(sheets, named, wrong_in)


def tariffs(tables: Tables, year: int | None = None, policy: str = "") -> dict[str, Any]:
    """Every sheet with its fields and rows, the names a cell can hold, what is wrong in a year with a policy set, remarks, and the formulas behind it."""
    known = named(tables)
    out = [s | {"rows": [{"row": i, "values": {f["name"]: r.get(f["name"]) for f in s["fields"] if not is_blank(r.get(f["name"]))}, "wrong": wrong_in(s, i, r, tables, known)}
                         for i, r in enumerate(tables.get(s["sheet"]) or [], start=1)]} for s in sheets().values()]
    problems: list[str] = []
    notes: list[str] = []
    if not any(r["wrong"] for s in out for r in s["rows"]):  # a row that is not complete says so itself
        for s in out:
            try:
                check(s["sheet"], tables.get(s["sheet"]) or [])
            except ExchangeError as why:
                problems.append(str(why))
        if year is not None and not problems and tables.get(GRID_FINANCE):
            problems += grid_lacks(tables, policy, [year])
        elif not tables.get(GRID_FINANCE):
            problems += grid_lacks(tables, policy, [])
        lost, notes = tariff_rules.lacking(tables, policy)
        problems += lost + refund_rules.lacking(tables, policy)
    return {"year": year, "policy": policy, "names": known, "problems": problems, "notes": notes, "sheets": out, "formulas": list(FORMULAS)}
