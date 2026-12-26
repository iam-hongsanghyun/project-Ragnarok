"""One plant, one factory and one market, small enough to settle by hand: four snapshots of 6 h a day.

``pv`` of Sun stands at bus N and gives 0, 60, 100 and 0 MW. The works of Factory at N uses 50 MW all day, its office at S 10 MW. The market price is
40, 50, 30 and 80 currency/MWh. In a day: 960 MWh made, 600 of them within the use of the works, 660 within that of both sites.
"""

from __future__ import annotations

from typing import Any

from backend.market.market.companies import market_ledger
from backend.app.exchange import Row, Tables, run_part

CLOCK = ("00:00", "06:00", "12:00", "18:00")
SUN, PRICE = (0.0, 60.0, 100.0, 0.0), (40.0, 50.0, 30.0, 80.0)
ACTORS = [{"actor": "Sun", "type": "entrant"}, {"actor": "Factory", "type": "company"}, {"actor": "Pool", "type": "operator"}, {"actor": "Retail", "type": "retail"},
          {"actor": "Grid", "type": "grid"}, {"actor": "Coal", "type": "generator"}]


def ppa(**more: Any) -> Row:
    return {"contract": "c", "kind": "ppa", "seller": "Sun", "buyer": "Factory", "subject": "pv", "price": 70, "price_unit": "currency/MWh"} | more


def day(date: str, contracts: list[Row], *, mw: tuple[float, ...] = SUN, market: tuple[float, ...] | None = None, use: float = 50.0, office: float = 0.0,
        state: Tables | None = None, **sheets: list[Row]) -> Tables:
    """The tables of a day with its dispatch and prices given."""
    times = [f"{date} {c}" for c in CLOCK]
    demand = [{"demand": d, "site": s, "snapshot": t, "mw": q, "base_mw": q} for d, s, q in (("work", "works", use), ("desk", "office", office)) for t in times]
    return {
        "snapshots": [{"snapshot": t, "generators": 6} for t in times], "buses": [{"name": "N"}, {"name": "S"}],
        "RAGNAROK_SimActors": ACTORS, "RAGNAROK_SimContracts": contracts, "generators": [{"name": "pv", "bus": "N", "carrier": "solar", "owner": "Sun", "marginal_cost": 0, "p_nom": 100}],
        "RAGNAROK_SimMarket": [{"name": "buyer", "value": "Pool"}, {"name": "price_rule", "value": "uniform"}, {"name": "constrained_on", "value": "cost"},
                               {"name": "constrained_off", "value": "none"}],
        "RAGNAROK_SimSites": [{"site": "works", "actor": "Factory", "bus": "N"}, {"site": "office", "actor": "Factory", "bus": "S"}],
        "RAGNAROK_SimDemands": [{"demand": "work", "site": "works", "use": "base", "annual_mwh": use * 8760, "shape": "flat"},
                                {"demand": "desk", "site": "office", "use": "base", "annual_mwh": office * 8760, "shape": "flat"}],
        "demand": demand, "state_assets": [{"asset": "pv", "component": "generators", "actor": "Sun", "status": "running", "mw": 100}],
        "dispatch": [{"asset": "pv", "snapshot": t, "market_mw": m, "mw": p, "available_mw": 100} for t, p, m in zip(times, mw, market or mw, strict=True)],
        "prices": [{"name": "smp", "snapshot": t, "value": p} for t, p in zip(times, PRICE, strict=True)],
        "state_accounts": [], "state_balances": [],
    } | sheets | (state or {})


def step(date: str, stage: str = "ST", weight: float = 1.0) -> Row:
    return {"step": 1, "stage": stage, "start": f"{date} 00:00", "end": f"{date} 18:00", "run": "t", "seed": 1, "weight": weight}


STATES = ("state_balances", "state_contract_periods", "state_obligations", "state_certificates", "state_certificate_years")


def settle(days: list[tuple[str, dict[str, Any]]], contracts: list[Row], *, close: bool = True, weight: float = 1.0, **common: Any) -> tuple[list[Row], Tables]:
    """The ledger of several days and of the end of the year, and the states after it."""
    state: Tables = {}
    ledger: list[Row] = []
    for date, more in days:
        tables = day(date, contracts, state=state, **(common | more))
        out = run_part("market_ledger", market_ledger.run, tables, step(date, weight=weight))
        ledger += out["ledger"]
        state |= {k: out[k] for k in STATES if k in out}
    if close:
        year = days[-1][0][:4]
        out = run_part("market_ledger", market_ledger.run, day(days[-1][0], contracts, state=state, **(common | days[-1][1])), step(f"{year}-01-01", "LT"))
        ledger += out["ledger"]
        state |= {k: out[k] for k in STATES if k in out}
    return ledger, state


def paid(ledger: list[Row], reason: str, payer: str | None = None, time: str | None = None, subject: str | None = None) -> float:
    return sum(r["amount"] for r in ledger if r["reason"] == reason and payer in (None, r["payer"]) and time in (None, r["time"]) and subject in (None, r["subject"]))


def finance_tables(contracts: list[Row], *, capex: float = 500_000, use: float = 50.0, market: float = 50.0, **more: list[Row]) -> Tables:
    """The same plant as a project of 100 MW in 2030, all equity, 10% over 20 years, with one day that stands for the year."""
    tables = day("2030-01-10", contracts, use=use)
    for name in ("generators", "state_assets", "dispatch", "prices", "demand"):
        tables[name] = []
    times = [r["snapshot"] for r in tables["snapshots"]]
    return tables | {
        "generators": [{"name": "sun", "bus": "N", "carrier": "solar", "p_nom": 0}],
        "generators-p_max_pu": [{"snapshot": t, "sun": p / 100} for t, p in zip(times, SUN, strict=True)],
        "RAGNAROK_SimShapes": [{"snapshot": t, "flat": 1} for t in times],
        "RAGNAROK_SimProjects": [{"project": "pv", "actor": "Sun", "carrier": "solar", "bus": "N", "max_mw": 100, "capex": capex, "fixed_cost": 0, "variable_cost": 0,
                                  "availability_like": "sun", "lead_years": 0, "life_years": 20, "finance": "own"}],
        "RAGNAROK_SimFinance": [{"finance": "own", "base_rate": 0.03, "spread": 0, "max_debt_share": 0, "dscr": 1.2, "tenor_years": 10, "equity_return": 0.1, "tax_rate": 0, "terms": "real"}],
        "RAGNAROK_SimOutlooks": [{"applies_to": "all", "price": "stated", "sells": "available", "curtailment": "ignored", "building": "ignored"}],
        "RAGNAROK_SimOutlookValues": [{"applies_to": "all", "year": y, "price": market} for y in range(2030, 2037)],
    } | more


def offer(**more: Any) -> Row:
    return {"offer": "o", "seller": "Sun", "buyer": "Factory", "years": 20} | more


def match_tables(offers: list[Row], *, tariff: float | None = 100.0, rule: str = "middle", contracts: list[Row] | None = None, **more: Any) -> Tables:
    """The project, the factory with a supply tariff, and offers. The project's year is one day: 6 MWh per MW and day fit the use, 3.6 do not."""
    rows = [*(contracts or [])]
    if tariff is not None:
        rows.append({"contract": "t", "kind": "tariff", "seller": "Retail", "buyer": "company", "price": tariff, "price_unit": "currency/MWh"})
    tables = finance_tables(rows, **more)
    tables["RAGNAROK_SimMarket"] = [*tables["RAGNAROK_SimMarket"], {"name": "ppa_price_rule", "value": rule}]
    return tables | {"RAGNAROK_SimPpaOffers": offers}


def standing(tables: Tables) -> Tables:
    """The same plant when it stands already."""
    return tables | {"state_assets": [{"asset": "pv", "component": "generators", "actor": "Sun", "status": "running", "mw": 100, "project": "pv", "online_year": 2025}]}
