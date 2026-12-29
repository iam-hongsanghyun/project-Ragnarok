"""The two-region example (docs/market-exchange/two_regions.json) as tables, with a stand-in for the actors and one for dispatch.

The stand-ins follow the example only; no product code uses them. ``RAGNAROK_MARKET_PARTS`` can name them for a run in a server.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.demands import decided_demand
from backend.app.exchange.lookups import Plants, market_value, window
from backend.paths import REPO_ROOT
from backend.tests._market_dispatch_case import with_words

EXAMPLE = json.loads((REPO_ROOT / "docs/market-exchange/two_regions.json").read_text(encoding="utf-8"))
BLOCKS = {"night": "00:00", "day": "12:00"}


def sheets(rule: str = "uniform", **more: list[Row]) -> Tables:
    """The project sheets of the example under a price rule, with its opening states; ``more`` replaces or adds sheets."""
    out = copy.deepcopy(EXAMPLE["sheets"])
    out["RAGNAROK_SimMarket"][0]["value"] = rule
    with_words(out)  # the example leaves them open; a run asks for them
    accounts = copy.deepcopy(EXAMPLE["state"]["state_accounts"])
    accounts[1]["rate"] = 0.1
    out["RAGNAROK_Sim_state_accounts"] = accounts
    out["RAGNAROK_Sim_seen"] = copy.deepcopy(EXAMPLE["seen_months"])
    day = EXAMPLE["answers"][rule]["price"]["day1"]  # the year before the run had the prices of the first day
    out["RAGNAROK_SimOutlookValues"] = [{"applies_to": f"wind_{b.lower()}", "year": 2029, "price": (day["night"][b] + day["day"][b]) / 2} for b in "NS"]
    return out | copy.deepcopy(more)


def day_step(day: int, number: int = 3, **more: Any) -> Row:
    return {"step": number, "stage": "ST", "start": f"2030-01-0{day} 00:00", "end": f"2030-01-0{day} 12:00", "run": "t", "seed": 1} | more


def day_tables(rule: str, day: int, **more: list[Row]) -> Tables:
    """The tables of one day with the ``dispatch`` and ``prices`` the example gives as its answers."""
    want, tables = EXAMPLE["answers"][rule], sheets(rule) | copy.deepcopy(EXAMPLE["state"])
    tables["state_accounts"] = copy.deepcopy(tables["RAGNAROK_Sim_state_accounts"])
    dispatch, prices = [], []
    for block, clock in BLOCKS.items():
        t = f"2030-01-0{day} {clock}"
        mw = want["mw"][f"day{day}"][block]
        market = want.get("market_mw", {}).get(f"day{day}", {}).get(block, mw)
        dispatch += [{"asset": g, "snapshot": t, "market_mw": market[g], "mw": mw[g], "available_mw": 300 if g == "coal" else 200 if g == "gas1" else 100} for g in mw]
        by_bus = want["price"][f"day{day}"][block]
        prices += [{"name": "smp", "place": None, "snapshot": t, "value": by_bus["N"]}] if rule == "uniform" else [
            {"name": "zone", "place": b, "snapshot": t, "value": p} for b, p in by_bus.items()]
    decisions = [{"step": 3, "actor": "Compute", "kind": "demand", "subject": "training", "place": want["training_site"][f"day{day}"], "time": None,
                  "quantity": 40, "unit": "MW"}]
    return tables | {"dispatch": dispatch, "prices": prices, "decisions": decisions} | copy.deepcopy(more)


def dispatch(tables: Tables, step: Row) -> Tables:
    """Stand-in: cheapest first in two regions joined by one line, by hand arithmetic instead of a solver."""
    plants, sites = Plants(tables), {s["site"]: s["bus"] for s in tables["RAGNAROK_SimSites"]}
    limit = tables["lines"][0]["s_nom"]
    uniform = market_value(tables, "price_rule", step) == "uniform"
    rows, prices = [], []
    demand = tables.get("demand") or decided_demand(tables, step)
    units = [plants.get(n, "dispatch") for n in plants.names()]
    units = [u for u in units if u.status == "running"]
    asked = {(r["subject"], r.get("time")): r["price"] for r in tables["decisions"] if r["kind"] == "offer"}
    out_now = {r["subject"] for r in tables["decisions"] if r["kind"] == "outage" and r["time"] == str(step["start"])[:7]}

    def fill(need: float, group: list[Any], t: str) -> dict[str, float]:
        used = {}
        for u in sorted(group, key=lambda u: plants.running_cost(u, t)):
            used[u.name] = min(need, 0 if u.name in out_now else u.mw)
            need -= used[u.name]
        assert need < 1e-6, f"load not served at {t}"
        return used

    for t, _ in window(tables, step):
        load = {"N": 0.0, "S": 0.0}
        for r in demand:
            if r["snapshot"] == t:
                load[sites[r["site"]]] += r["mw"]
        cost = {u.name: plants.running_cost(u, t) for u in units}
        real: dict[str, float] = {}
        north, south = [u for u in units if u.bus == "N"], [u for u in units if u.bus == "S"]
        flow = min(limit, load["S"], sum(0 if u.name in out_now else u.mw for u in north) - load["N"])
        real = fill(load["N"] + flow, north, t) | fill(load["S"] - flow, south, t)
        market = fill(load["N"] + load["S"], units, t) if uniform else real
        price = max(cost[n] for n, p in market.items() if p > 1e-6)
        rows += [{"asset": u.name, "snapshot": t, "market_mw": market[u.name], "mw": real[u.name], "available_mw": 0 if u.name in out_now else u.mw,
                  "offer_price": asked.get((u.name, t), asked.get((u.name, None), cost[u.name]))} for u in units]
        prices += [{"name": "smp", "place": None, "snapshot": t, "value": price}] if uniform else [
            {"name": "zone", "place": b, "snapshot": t, "value": max(cost[u.name] for u in g if real[u.name] > 1e-6)} for b, g in (("N", north), ("S", south))]
    return {"dispatch": rows, "prices": prices, "state_operation": [{"asset": u.name, "mw": real[u.name]} for u in units]}


def actors(tables: Tables, step: Row) -> Tables:
    """Stand-in: the example's rules. Training goes where it was cheaper yesterday by more than the move costs; coal goes out in its month of
    lowest margin; nothing is built (no finance part here)."""
    seen = tables["seen"]
    decisions: list[Row] = []
    memory: list[Row] = []
    if step["stage"] == "ST":
        move = tables["RAGNAROK_SimMoves"][0]
        buses = {s["site"]: s["bus"] for s in tables["RAGNAROK_SimSites"]}
        price: dict[Any, list[float]] = {}
        for r in seen:
            if r["name"] == "price":
                price.setdefault(r["item"], []).append(r["value"])
        mean = {k: sum(v) / len(v) for k, v in price.items()}
        home = next(d["site"] for d in tables["RAGNAROK_SimDemands"] if d["demand"] == "training")
        saving = mean[buses[home]] - mean[buses[move["to_site"]]] if buses[home] in mean else 0
        site = move["to_site"] if saving > move["cost"] else home
        decisions.append({"step": step["step"], "actor": "Compute", "kind": "demand", "subject": "training", "place": site, "time": None, "quantity": 40,
                          "unit": "MW", "reason": f"saving {saving:g}"})
        before = next((r["value"] for r in tables.get("state_memory", []) if r["name"] == "days"), 0)
        memory.append({"actor": "Compute", "decision": "demand", "name": "days", "item": None, "value": before + 1})
    return {"decisions": decisions, "state_memory": memory}
