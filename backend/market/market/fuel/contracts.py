r"""Fuel contracts: a yearly quantity at a contract price, and a quantity that is paid for whether it is used or not (take-or-pay).

The contracts are the model sheet ``RAGNAROK_FuelContracts``, saved with the project. One row is one contract over the years it states:

=================  =====================================================================================================
``name``           the contract. A second row of the same name continues it in other years (a new price or quantity)
``carrier``        the fuel. It needs a market price (``RAGNAROK_FuelPrices`` or ``carriers.fuel_cost_thermal``)
``from_year``      first calendar year it holds in; blank = always before ``to_year``
``to_year``        last calendar year it holds in; blank = no end
``price``          currency per MWh of fuel; below 0 = the buyer is paid for taking it
``transport``      currency per MWh of fuel taken, on top of ``price``; blank = none
``quantity``       the most it delivers, MWh of fuel per year; blank = no maximum
``take_or_pay``    paid for even when it is not used, MWh of fuel per year; blank = no such duty
``unused_price``   currency per MWh of fuel for what stays below ``take_or_pay``; blank = ``price``
``beyond``         where more of the fuel comes from: ``spot`` (default, at the market price) or ``none`` (there is no more). One answer per
                   fuel and year
=================  =====================================================================================================

Several contracts of one fuel are the way to state a price by quantity: the run uses the cheapest first. A contract cannot get cheaper with
quantity, because that has no linear form.

Quantities are per calendar year; a run that covers part of a year gets hours / 8760 of them, as every yearly limit. Unused fuel is not
carried into the next year. How a run keeps them is in :mod:`.contract_solve`.

A row that cannot be read, or contradicts another, raises ``ValueError`` naming every problem.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .plan import ROLE_GENERATOR, ROLE_LINK_DIRECT, ROLE_SUPPLIER, FuelPlan

annual_to_run = use("limits.annual_to_run")

SHEET = "RAGNAROK_FuelContracts"
#: What identifies a row, and its number columns.
KEY = ("name", "from_year")
_NUMBERS = ("price", "transport", "quantity", "take_or_pay", "unused_price")
_SIGNED = ("price", "transport", "unused_price")  # an amount of money may be below 0, a quantity of fuel not
COLUMNS = (*KEY, "to_year", "carrier", *_NUMBERS, "beyond")
SPOT, NONE = "spot", "none"
_BURNS = (ROLE_GENERATOR, ROLE_SUPPLIER, ROLE_LINK_DIRECT)  # a supplied Link burns what its supply generator already counts


@dataclass(frozen=True)
class Contract:
    """One row. Prices in currency per MWh of fuel, quantities in MWh of fuel per year; ``None`` = none stated."""

    name: str
    carrier: str
    price: float
    transport: float
    quantity: float | None
    take_or_pay: float
    unused_price: float
    beyond: str
    first: int | None
    last: int | None

    def holds_in(self, year: int | None) -> bool:
        return year is None or ((self.first is None or self.first <= year) and (self.last is None or year <= self.last))


@dataclass(frozen=True)
class Term:
    """One contract in one year of a run. ``quantity`` / ``take`` are MWh of fuel for the hours of the run in that year."""

    contract: Contract
    year: int | None
    rows: np.ndarray  # bool per snapshot of the run
    quantity: float | None
    take: float

    def label(self, what: str) -> str:
        """Name of its maximum (``maximum``) or its duty (``take``) in plans and notes."""
        return limit_name(self.contract.name, what, self.year)


def limit_name(contract: str, what: str, year: int | None) -> str:
    return f"{contract} {what}" + ("" if year is None else f" {year}")


# ── reading ──────────────────────────────────────────────────────────────────


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def _rows(model: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    return [(f"{SHEET} row {i + 1}", r) for i, r in enumerate((model or {}).get(SHEET) or []) if isinstance(r, dict) and any(not _blank(v) for v in r.values())]


def has_rows(model: dict[str, Any] | None) -> bool:
    return bool(_rows(model))


def read(model: dict[str, Any] | None) -> list[Contract]:
    """The contracts of the sheet. Raises ``ValueError`` with every row that cannot be read or contradicts another."""
    problems: list[str] = []
    out: list[Contract] = []

    def number(where: str, row: dict[str, Any], column: str) -> float | None:
        if _blank(row.get(column)):
            return None
        try:
            value = math.nan if isinstance(row[column], bool) else float(row[column])
        except (TypeError, ValueError):
            value = math.nan
        if math.isfinite(value) and (value >= 0 or column in _SIGNED):
            return value
        problems.append(f"{where}: {column} {row[column]!r} is not a number{'' if column in _SIGNED else ' 0 or more'}")
        return None

    def year(where: str, row: dict[str, Any], column: str) -> int | None:
        if _blank(row.get(column)):
            return None
        try:
            value = float(row[column])
            if value == int(value) and 1000 <= value <= 9999:
                return int(value)
        except (TypeError, ValueError, OverflowError):
            pass
        problems.append(f"{where}: {column} {row[column]!r} is not a year such as 2030")
        return None

    for where, row in _rows(model):
        before = len(problems)
        name, carrier = ("" if _blank(row.get(c)) else str(row[c]).strip() for c in ("name", "carrier"))
        if not name:
            problems.append(f"{where}: no name")
        if not carrier:
            problems.append(f"{where}: no carrier")
        values = {c: number(where, row, c) for c in _NUMBERS}
        first, last = year(where, row, "from_year"), year(where, row, "to_year")
        if _blank(row.get("price")):
            problems.append(f"{where}: no price")
        if first is not None and last is not None and last < first:
            problems.append(f"{where}: to_year {last} is before from_year {first}")
        most, duty = values["quantity"], values["take_or_pay"] or 0.0
        if most is not None and duty > most:
            problems.append(f"{where}: take_or_pay {duty:g} is above quantity {most:g}")
        if values["unused_price"] is not None and not duty:
            problems.append(f"{where}: unused_price needs a take_or_pay quantity")
        paid = values["price"] if values["unused_price"] is None else values["unused_price"]
        if duty and paid is not None and paid < 0:
            problems.append(f"{where}: {'price' if values['unused_price'] is None else 'unused_price'} {paid:g} would pay for fuel that is not taken, and a payment "
                            "for the part below take_or_pay has no linear form when it is below 0. State unused_price 0 or more, or leave take_or_pay blank")
        beyond = SPOT if _blank(row.get("beyond")) else str(row["beyond"]).strip().lower()
        if beyond not in (SPOT, NONE):
            problems.append(f"{where}: beyond must be {SPOT} or {NONE}, got {row.get('beyond')!r}")
        if len(problems) > before:
            continue
        price = float(values["price"] or 0.0)
        new = Contract(name, carrier, price, values["transport"] or 0.0, most, duty,
                       price if values["unused_price"] is None else values["unused_price"], beyond, first, last)
        for old in out:
            if not _overlap(old, new):
                if old.name == name and old.carrier != carrier:
                    problems.append(f"{where}: '{name}' is a contract for {old.carrier} in another row")
                continue
            if old.name == name:
                problems.append(f"{where}: '{name}' already has a row for these years")
            elif old.carrier == carrier and old.beyond != beyond:
                problems.append(f"{where}: beyond is {beyond}, but contract '{old.name}' of the same fuel says {old.beyond}")
        out.append(new)
    if problems:
        raise ValueError("; ".join(problems))
    return out


def _overlap(a: Contract, b: Contract) -> bool:
    low = max(a.first or 0, b.first or 0)
    return low <= min(a.last or 9999, b.last or 9999)


def of_year(model: dict[str, Any], year: int) -> list[dict[str, Any]]:
    """The rows that hold in ``year``, without their years: what the single year of a pathway gets (its dates may be of another year)."""
    read(model)  # an unreadable row stops the run; it is not left out
    kept = []
    for _, row in _rows(model):
        first, last = (None if _blank(row.get(c)) else int(float(row[c])) for c in ("from_year", "to_year"))
        if (first is None or first <= year) and (last is None or year <= last):
            kept.append({k: v for k, v in row.items() if k not in ("from_year", "to_year")})
    return kept


def plan_limits(model: dict[str, Any], years: list[int | None]) -> list[tuple[str, float]]:
    """``(name, MWh of fuel per year)`` of every quantity a chain plan can name; empty when the sheet cannot be read."""
    try:
        found = read(model)
    except ValueError:  # the run names the wrong row
        return []
    return [
        (limit_name(c.name, what, y), value) for c in found for y in years if c.holds_in(y)
        for what, value in (("maximum", c.quantity), ("take", c.take_or_pay or None)) if value is not None
    ]


# ── on a network ─────────────────────────────────────────────────────────────


def years_of(snapshots: pd.Index) -> np.ndarray | None:
    """Year of each snapshot (the investment period in a pathway); ``None`` when the labels are not dates."""
    if isinstance(snapshots, pd.MultiIndex):
        return np.asarray(snapshots.get_level_values(0), dtype=int)
    return np.asarray(snapshots.year) if isinstance(snapshots, pd.DatetimeIndex) else None


def fuel_use(plan: FuelPlan, carrier: str) -> dict[tuple[str, str], pd.Series]:
    """``(component, unit)`` -> MWh of fuel per MWh of its own flow, for every unit that buys ``carrier``: 1 / efficiency for a generator, 1 for
    a Link (its input is the fuel)."""
    return {
        (u.spec.component, u.spec.name): pd.Series(1.0, index=u.eta.index) if u.spec.role == ROLE_LINK_DIRECT else 1.0 / u.eta
        for u in plan.units if u.spec.fuel_carrier == carrier and u.spec.role in _BURNS
    }


def terms(network: Any, plan: FuelPlan, contracts: list[Contract]) -> list[Term]:
    """Every contract in every year of the run. Raises ``ValueError`` when the fuel of a contract cannot be told from the other costs."""
    years = years_of(network.snapshots)
    if years is None and any(c.first is not None or c.last is not None for c in contracts):
        raise ValueError(f"{SHEET}: a contract states years, but the snapshots are not dates")
    hours = network.snapshot_weightings["generators"].to_numpy(dtype=float)
    out = []
    for year in [None] if years is None else sorted(set(years.tolist())):
        rows = np.ones(len(hours), dtype=bool) if year is None else years == year
        part = annual_to_run(1.0, float(hours[rows].sum()))
        out += [Term(c, year, rows, None if c.quantity is None else c.quantity * part, c.take_or_pay * part) for c in contracts if c.holds_in(year)]
    problems = []
    for carrier in dict.fromkeys(t.contract.carrier for t in out):
        if carrier not in plan.prices.frame.columns:
            problems.append(f"'{carrier}' has no market price. A contract replaces that price for the fuel it delivers, so the price must be known: "
                            "state it in RAGNAROK_FuelPrices or carriers.fuel_cost_thermal")
        for u in plan.units:
            if u.spec.fuel_carrier != carrier or u.spec.role not in _BURNS:
                continue
            if u.status != "applied":
                problems.append(f"{u.spec.component} {u.spec.name} burns {carrier}, but its fuel cost is not known apart ({u.reason})")
            elif u.unpriced_snapshots:
                problems.append(f"{u.spec.component} {u.spec.name} burns {carrier}, which has no market price in {u.unpriced_snapshots} snapshot(s)")
    if problems:
        raise ValueError(f"{SHEET}: " + "; ".join(problems))
    return out


def notes_of(found: list[Term], plan: FuelPlan, currency: str) -> list[str]:
    """What a build says about the contracts."""
    out = []
    for t in found:
        c = t.contract
        said = [f"{c.price:g} {currency}/MWh of fuel" + (f" + {c.transport:g} transport" if c.transport else "")]
        if t.quantity is not None:
            said.append(f"at most {t.quantity:.6g} MWh")
        if t.take:
            said.append(f"take-or-pay {t.take:.6g} MWh, {c.unused_price:g} per unused MWh")
        said.append("more at the market price" if c.beyond == SPOT else "no fuel beyond the contracts")
        out.append(f"Fuel contract {c.name} ({c.carrier}{'' if t.year is None else f', {t.year}'}): {'; '.join(said)}."
                   + ("" if fuel_use(plan, c.carrier) else f" Nothing in the model burns {c.carrier}."))
    if found:
        out.append("Fuel contracts: quantities are those of a year x hours of the run / 8760, and hold for each year as a whole.")
    return out
