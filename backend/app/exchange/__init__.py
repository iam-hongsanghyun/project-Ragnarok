"""The tables the parts of the market simulation and the power pack exchange (``docs/market-exchange.md``).

Every part is one function ``run(tables, step) -> tables``: it reads the tables it needs and returns only the ones in
:data:`WRITES` that are its own. No table has two writers, so the parts can be built and tested apart.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

Row = dict[str, Any]
Tables = dict[str, list[Row]]

#: Outside the model: fuel suppliers, builders. The other side of a payment that leaves the model.
OUTSIDE = "outside"
#: Which part writes which table. ``seen`` is put together by the clock; project_finance gives its rows of it.
WRITES: dict[str, tuple[str, ...]] = {
    "market_clock": ("step", "seen", "demand", "fleet", "loans"),
    "market_dispatch": ("dispatch", "prices", "shortage", "state_operation"),
    "project_finance": ("seen", "project_finance", "state_assets", "state_loans", "state_loan_payments", "state_grid"),
    "market_ledger": ("ledger", "retirements", "state_accounts", "state_balances", "state_contract_periods", "state_obligations", "state_certificates", "state_certificate_years",
                      "state_carbon", "state_grid_years", "state_tariff_years", "state_tariff_prices", "state_year_money", "state_year_use",
                      "state_refunds", "state_refund_shares"),
    "actors": ("decisions", "state_memory"),
    "market_pasa": ("pasa",),
    "policy_choice": ("policy_options", "policy_bid_points", "policy_requests", "policy_years", "state_awards", "state_award_costs", "state_policy_left"),
}


class ExchangeError(ValueError):
    """A table breaks its definition. The message names the table, the row and the column."""


class Part(Protocol):
    """One part of the simulation, the actors in mago included."""

    def __call__(self, tables: Tables, step: Row) -> Tables: ...


@lru_cache(maxsize=1)
def definitions() -> dict[str, dict[str, Any]]:
    """Every table by name: ``part``, ``row``, ``key`` and ``columns`` (``name``, ``unit``, ``need``, ``meaning``)."""
    rows = json.loads(Path(__file__).with_name("tables.json").read_text(encoding="utf-8"))
    return {t["name"]: t for t in rows}


def is_blank(value: Any) -> bool:
    """Whether a cell holds nothing. A blank is never read as 0."""
    return value is None or value == "" or (isinstance(value, float) and math.isnan(value))


def check(name: str, rows: list[Row]) -> None:
    """Raise :class:`ExchangeError` where rows break the table: unknown or missing column, or a key used twice."""
    table = definitions().get(name)
    if table is None:
        raise ExchangeError(f"{name}: no such table")
    open_columns = any(c["name"].startswith("<") for c in table["columns"])
    known = {c["name"] for c in table["columns"]}
    needed = [c["name"] for c in table["columns"] if c["need"] == "yes" and not c["name"].startswith("<")]
    seen: dict[tuple[Any, ...], int] = {}
    for i, row in enumerate(rows, start=1):
        extra = sorted(set(row) - known)
        if extra and not open_columns:
            raise ExchangeError(f"{name}, row {i}: unknown column {', '.join(extra)}")
        for column in needed:
            if is_blank(row.get(column)):
                raise ExchangeError(f"{name}, row {i}: {column} is blank")
        key = tuple(None if is_blank(row.get(k)) else row[k] for k in table["key"])
        if key in seen:
            raise ExchangeError(f"{name}, row {i}: same {', '.join(table['key'])} as row {seen[key]}")
        seen[key] = i


def run_part(part: str, run: Part, tables: Tables, step: Row) -> Tables:
    """Run one part and check what it returns: only its own tables, each as defined."""
    given = run(tables, step)
    foreign = sorted(set(given) - set(WRITES[part]))
    if foreign:
        raise ExchangeError(f"{part} does not write {', '.join(foreign)}")
    for name, rows in given.items():
        check(name, rows)
    return given
