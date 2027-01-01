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
#: How a cell says yes or no.
YES, NO = ("true", "yes", "1", "1.0"), ("false", "no", "0", "0.0")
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
    """Every table by name: ``part``, ``row``, ``key`` and ``columns`` (``name``, ``unit``, ``need``, ``meaning``).

    A column may also say what a cell can hold: ``number``, with ``least`` and ``most`` (the limit itself is allowed), or ``choices``
    (``any_case``: in capitals too). ``choices`` of yes and no are every way a cell says so.
    """
    rows = json.loads(Path(__file__).with_name("tables.json").read_text(encoding="utf-8"))
    return {t["name"]: t for t in rows}


def keys_of(*names: str) -> dict[str, tuple[str, ...]]:
    """The columns that together name a row of these tables."""
    return {name: tuple(definitions()[name]["key"]) for name in names}


def is_blank(value: Any) -> bool:
    """Whether a cell holds nothing. A blank is never read as 0."""
    return value is None or value == "" or (isinstance(value, float) and math.isnan(value))


def _unfit(column: dict[str, Any], value: Any) -> str | None:
    """Why a cell that is not blank cannot hold this; ``None``: it can."""
    name = column["name"]
    if choices := column.get("choices"):
        said, yes_or_no = str(value).strip(), choices == ["yes", "no"]
        if (said.lower() if yes_or_no or column.get("any_case") else said) in ((*YES, *NO) if yes_or_no else choices):
            return None
        return f"{name} is {value!r}; it can be {(' or ' if yes_or_no else ', ').join(choices)}"
    try:
        number = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number):
        return f"{name} is {value!r}, not a number"
    least, most = column.get("least", -math.inf), column.get("most", math.inf)
    if least <= number <= most:
        return None
    return f"{name} is {number:g}; it must be " + " and ".join(
        t for t in (f"at least {least:g}" if least > -math.inf else "", f"at most {most:g}" if most < math.inf else "") if t)


def unfit_cells(name: str, rows: list[Row]) -> list[str]:
    """Every cell of a table that holds what its column cannot: no number, out of its limits, or an unknown word. Blank cells are left out."""
    ruled = [c for c in definitions()[name]["columns"] if c.get("number") or c.get("choices")]
    return [f"{name}, row {i}: {why}" for i, row in enumerate(rows, start=1) for c in ruled
            if not is_blank(value := row.get(c["name"])) and (why := _unfit(c, value))]


def check(name: str, rows: list[Row]) -> None:
    """Raise :class:`ExchangeError` where rows break the table: unknown or missing column, a key used twice, or a cell that holds what it cannot."""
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
    if wrong := unfit_cells(name, rows):
        raise ExchangeError(wrong[0])


@lru_cache(maxsize=1)
def _components() -> frozenset[str]:
    """The names of the PyPSA component sheets."""
    from pypsa.components import types  # a network lists only the components that have rows

    return frozenset(types.get(name).list_name for name in types.all_components)


def refuse_unknown_tables(given: Tables, model: Tables) -> None:
    """Refuse a table of a trial that is no sheet of this model nor one a part reads: it would stand for nothing.

    Raises:
        ExchangeError: A name is not known.
    """
    known = {*definitions(), *model, "network", "snapshots", *_components()}
    odd = [n for n in given if n.split("-", 1)[0] not in known and n.removeprefix("RAGNAROK_Sim_") not in known and ("_Sim" in n or not n.startswith("RAGNAROK_"))]
    if odd:
        raise ExchangeError(f"tables: there is no sheet {', '.join(map(repr, odd))}; give a sheet of the model or of the market by its name")


def run_part(part: str, run: Part, tables: Tables, step: Row) -> Tables:
    """Run one part and check what it returns: only its own tables, each as defined."""
    given = run(tables, step)
    foreign = sorted(set(given) - set(WRITES[part]))
    if foreign:
        raise ExchangeError(f"{part} does not write {', '.join(foreign)}")
    for name, rows in given.items():
        check(name, rows)
    return given
