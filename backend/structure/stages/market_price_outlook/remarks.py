"""What a user must know of a price made from costs: what the market rules make of it, and what it leaves out."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from itertools import pairwise

import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_dispatch.settings import read
from .ahead import OutlookFound

is_blank = use("exchange.is_blank")
CONTRACTS = use("project_finance.CONTRACTS")
GRID = use("project_finance.GRID")
MARKET = use("project_finance.MARKET")


def remarks(tables: Tables, found: OutlookFound) -> list[str]:
    """Sentences on an outlook that was worked out from ``tables``; none when no year was looked at."""
    if not found.fleets:
        return []
    out = [f"price outlook: for the projects of which no simulated or stated year gives a price, prices are those of {', '.join(map(str, found.fleets))} with every plant offering its variable cost"]
    out += _rules(tables, found) + _days(tables, found) + _later(found)
    missed = sum(float(r["market"]) > 0 or float(r["actual"]) > 0 for r in found.shortage if r["what"] == "load")
    if missed:
        out.append(f"price outlook: load is not met in {missed} snapshot(s) and place(s); the value of lost load (shortage_value) is in the costs there")
    return out


def _rules(tables: Tables, found: OutlookFound) -> list[str]:
    rules = {y: read(tables.get(MARKET) or [], pd.Timestamp(f"{y:04d}-01-01")) for y in found.fleets}
    out = []
    if paid := [str(y) for y, m in rules.items() if m.payment_rule == "as_offered"]:
        out.append(f"price outlook: payment_rule is as_offered in {', '.join(paid)}. With offers at cost each plant would be paid only its variable cost, while a "
                   "project is judged at the price of the dearest accepted offer; the offers a company would really make are not known without the daily market")
    if any(m.offer_rule == "offer" for m in rules.values()):
        out.append("price outlook: offer_rule is offer, so nobody asks above cost here; strategic offers are only in a daily market")
    pays = "a shortage price is stated" if any(m.shortage_value is not None and m.shortage_sets_price for m in rules.values()) else ""
    capacity = "a capacity contract is stated" if any(str(r.get("kind")) == "capacity" for r in tables.get(CONTRACTS) or []) else ""
    said = " and ".join(filter(None, (capacity, pays)))
    out.append("price outlook: a price made of variable costs does not repay the fixed cost of the plant that sets it"
               + (f"; {said}" if said else "; neither a capacity contract nor a shortage price (shortage_value) is stated"))
    return out


def _days(tables: Tables, found: OutlookFound) -> list[str]:
    out = []
    year = next(iter(found.fleets))
    mine = [r for r in found.tables["step"] if str(r["start"])[:4] == f"{year:04d}"]
    stand, whole = sum(float(r["weight"]) for r in mine), 366 if calendar.isleap(year) else 365
    if abs(stand - whole) > 1e-9:
        out.append(f"price outlook: the {len(mine)} chosen days stand for {stand:g} of the {whole} days of {year}; the mean price is of those days")
    dates = [date.fromisoformat(str(r["start"])[:10]) for r in mine]
    gaps = sum(b - a > timedelta(days=1) for a, b in pairwise(dates))
    carries = any(tables.get(s) for s in ("storage_units", "stores")) or any(_truthy(r.get("committable")) for r in tables.get("generators") or [])
    if gaps and carries:
        out.append(f"price outlook: the chosen days have {gaps} gap(s). Storage levels and what is on go from one chosen day to the next as if they followed each other, "
                   "so storage over seasons is not in the price")
    if any(y > found.decided for y in found.fleets):
        out.append(f"price outlook: demand, weather and fuel series of later years are those of {found.decided}")
    return out


def _truthy(value: object) -> bool:
    return not is_blank(value) and str(value).strip().lower() not in ("false", "no", "0", "0.0")


def _later(found: OutlookFound) -> list[str]:
    """Known changes of the fleet after the last year looked at, which no project's price has in it."""
    last = max(found.fleets)

    def after(rows: list[Row], column: str, word: str) -> list[str]:
        return [f"{r['asset']} {word} {int(r[column])}" for r in rows
                if r["component"] not in GRID and r["status"] != "retired" and not is_blank(r.get(column)) and int(r[column]) > last]

    rows = found.fleets[last]
    known = after(rows, "retire_year", "retires in") + after([r for r in rows if r["status"] == "building"], "online_year", "comes in")
    return [f"price outlook: each project is judged at the price of its first year, held for its life. Known later and not in it: {', '.join(known)}"] if known else []
