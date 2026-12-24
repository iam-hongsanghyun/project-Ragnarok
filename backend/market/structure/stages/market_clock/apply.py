"""What decisions change in the run's own copy of the demands, sites and contracts, and in the plans of the year."""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

is_blank = use("exchange.is_blank")

#: Decisions a finance part carries out.
FINANCE = ("build", "retire", "expand_line")
#: Monthly decisions that the days read.
STANDING = ("outage", "monthly_fuel")


def yearly(books: Tables, decisions: list[Row], year: int) -> Tables:
    """The books after the decisions of a year. A quantity of 0 opens nothing and signs nothing."""
    out = {name: [dict(r) for r in rows] for name, rows in books.items()}
    demands = {r["demand"]: r for r in out["RAGNAROK_SimDemands"]}
    sites = {r["site"]: r for r in out["RAGNAROK_SimSites"]}
    for d in decisions:
        since = year if is_blank(d.get("time")) else int(str(d["time"])[:4])
        if d["kind"] == "annual_demand":
            demands[d["subject"]]["annual_mwh"] = d["quantity"]
        elif d["kind"] == "open_site" and d["quantity"]:
            sites[d["subject"]] |= {"open_year": since, "capacity_mw": d["quantity"]}
        elif d["kind"] == "close_site":
            sites[d["subject"]]["close_year"] = since
        elif d["kind"] == "sign" and d["quantity"]:
            _sign(out["RAGNAROK_SimContracts"], d, since)
    return out


def _sign(contracts: list[Row], d: Row, since: int) -> None:
    """An offered contract comes into force. One offered to a type stays offered, and each buyer gets a contract of its own."""
    offer = next(r for r in contracts if r["contract"] == d["subject"])
    signed = {"status": None, "quantity": d["quantity"], "quantity_unit": d["unit"], "from_year": since}
    if d["actor"] in (offer["buyer"], offer["seller"]):
        offer |= signed
    else:
        contracts.append({**offer, **signed, "contract": f"{offer['contract']}:{d['actor']}", "buyer": d["actor"]})


def monthly(plans: dict[str, dict[str, float]], decisions: list[Row], months: list[str]) -> dict[str, dict[str, float]]:
    """demand -> month -> MWh with the ``monthly_demand`` decisions of a step. A blank time is the month of a step that has one."""
    out = {k: dict(v) for k, v in plans.items()}
    for d in decisions:
        if d["kind"] == "monthly_demand":
            out.setdefault(d["subject"], {})[months[0] if is_blank(d.get("time")) else str(d["time"])[:7]] = float(d["quantity"])
    return out


def standing(decisions: list[Row], months: list[str]) -> list[Row]:
    """The monthly decisions the days read. A blank time is the month of the step; an outage of 0 MW is none."""
    return [{**d, "time": months[0] if is_blank(d.get("time")) else d["time"]} for d in decisions if d["kind"] in STANDING and d["quantity"]]


def due(standing: list[Row], months: list[str]) -> list[Row]:
    """The outages of these months that an earlier step decided."""
    return [d for d in standing if d["kind"] == "outage" and str(d["time"])[:7] in months]


def with_operator(first: list[Row], second: list[Row], operator: str) -> tuple[list[Row], list[str]]:
    """The answer of a step after the operator was asked again, and what it changed.

    Its rows take the place of its first ones with the same key, and of every ``outage`` and ``retire`` on the same asset.
    """
    def key(r: Row) -> tuple[Any, ...]:
        return tuple(None if is_blank(r.get(k)) else str(r[k]) for k in ("actor", "kind", "subject", "place", "time", "rank"))

    mine = [r for r in second if r["actor"] == operator]
    keys = {key(r) for r in mine}
    same = {key(r): r for r in first}
    ruled = {(r["kind"], r["subject"]) for r in mine if r["kind"] in ("outage", "retire") and same.get(key(r)) != r}
    kept, notes = [], []
    for r in first:
        if key(r) in keys:
            continue
        if (r["kind"], r["subject"]) in ruled:
            notes.append(f"{operator} replaced {r['kind']} of {r['subject']} decided by {r['actor']}")
            continue
        kept.append(r)
    return kept + mine, notes
