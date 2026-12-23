"""The tables of docs/market-exchange.md and their worked example: the example follows the tables, and its answers are right."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pypsa
import pytest

DOCS = Path(__file__).resolve().parents[2] / "docs"
TABLES = {t["name"]: t for t in json.loads((DOCS / "market-exchange/tables.json").read_text(encoding="utf-8"))}
EXAMPLE = json.loads((DOCS / "market-exchange/two_regions.json").read_text(encoding="utf-8"))
SHEETS, ANSWERS = EXAMPLE["sheets"], EXAMPLE["answers"]
HOURS, BLOCKS, DAYS = 12, ("night", "day"), ("day1", "day2")


def _by(sheet: str, key: str) -> dict[str, dict[str, Any]]:
    return {r[key]: r for r in SHEETS[sheet]}


GENS, SITES, DEMANDS = _by("generators", "name"), _by("RAGNAROK_SimSites", "site"), _by("RAGNAROK_SimDemands", "demand")
MOVE = SHEETS["RAGNAROK_SimMoves"][0]


def test_every_row_follows_its_table() -> None:
    given = {**{k: v for k, v in SHEETS.items() if k in TABLES}, **EXAMPLE["state"], "seen": EXAMPLE["seen_months"]}
    for name, rows in given.items():
        columns = {c["name"]: c for c in TABLES[name]["columns"]}
        for row in rows:
            if name != "RAGNAROK_SimShapes":
                assert set(row) <= set(columns), name
                assert {c for c, d in columns.items() if d["need"] == "yes"} <= set(row), (name, row)
        keys = [tuple(r.get(k) for k in TABLES[name]["key"]) for r in rows]
        assert len(set(keys)) == len(keys), name


def test_names_point_to_something_and_demand_stays_in_its_company() -> None:
    actors, buses = _by("RAGNAROK_SimActors", "actor"), _by("buses", "name")
    assert all(g["owner"] in actors for g in GENS.values())
    assert all(s["actor"] in actors and s["bus"] in buses for s in SITES.values())
    assert all(d["site"] in SITES for d in DEMANDS.values())
    assert SITES[MOVE["to_site"]]["actor"] == SITES[DEMANDS[MOVE["demand"]]["site"]]["actor"]


def test_the_doc_has_every_table_and_column() -> None:
    text = (DOCS / "market-exchange.md").read_text(encoding="utf-8")
    for table in TABLES.values():
        part = text.split(f"#### `{table['name']}`")[1].split("#### ")[0]
        assert all(f"| `{c['name']}` |" in part for c in table["columns"]), table["name"]


def _load(block: str, training_at: str) -> dict[str, float]:
    row = SHEETS["RAGNAROK_SimShapes"][BLOCKS.index(block)]
    load = {"N": 0.0, "S": 0.0}
    for d in DEMANDS.values():
        site = training_at if d["demand"] == MOVE["demand"] else d["site"]
        load[SITES[site]["bus"]] += d["annual_mwh"] / 8760 * row[d["shape"]]
    return load


def _dispatch(load: dict[str, float], limit: float) -> tuple[dict[str, float], dict[str, float]]:
    n = pypsa.Network()
    n.add("Bus", ["N", "S"])
    n.add("Line", "ns", bus0="N", bus1="S", s_nom=limit, x=0.1)
    for g in GENS.values():
        n.add("Generator", g["name"], bus=g["bus"], p_nom=g["p_nom"], marginal_cost=g["marginal_cost"])
    n.add("Load", ["N", "S"], bus=["N", "S"], p_set=[load["N"], load["S"]])
    assert n.optimize(solver_name="highs", output_flag=False)[0] == "ok"
    return n.generators_t.p.iloc[0].to_dict(), n.buses_t.marginal_price.iloc[0].to_dict()


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_two_days(rule: str) -> None:
    want = ANSWERS[rule]
    at, limit = DEMANDS["training"]["site"], SHEETS["lines"][0]["s_nom"]
    for day in DAYS:
        assert want["training_site"][day] == at
        paid = {"N": 0.0, "S": 0.0}
        for block in BLOCKS:
            load = _load(block, at)
            assert load == pytest.approx(want["load_mw"][day][block])
            real, zone = _dispatch(load, limit)
            assert real == pytest.approx(want["mw"][day][block], abs=1e-4)
            price = zone
            if rule == "uniform":
                market, _ = _dispatch(load, 1e4)
                price = dict.fromkeys(zone, max(GENS[g]["marginal_cost"] for g, p in market.items() if p > 1e-4))
                if day in want["market_mw"]:
                    assert market == pytest.approx(want["market_mw"][day][block], abs=1e-4)
            assert price == pytest.approx(want["price"][day][block], abs=1e-4)
            paid = {b: paid[b] + price[b] / 2 for b in paid}
        # Compute's rule: next day's training goes where today was cheaper by more than the move costs.
        here, there = paid["S"], paid["N"]
        at = MOVE["to_site"] if here - there > MOVE["cost"] else DEMANDS["training"]["site"]


def _money(rule: str, day: str) -> list[tuple[str, str, float]]:
    want, rows = ANSWERS[rule], []
    for block in BLOCKS:
        price, real = want["price"][day][block], want["mw"][day][block]
        market = want["market_mw"][day][block] if rule == "uniform" else real
        for g, mw in real.items():
            unit = GENS[g]
            p, c = price[unit["bus"]], unit["marginal_cost"]
            rows += [("Kepco", unit["owner"], min(mw, market[g]) * p * HOURS),
                     ("Kepco", unit["owner"], max(mw - market[g], 0) * c * HOURS),
                     ("Kepco", unit["owner"], max(market[g] - mw, 0) * (p - c) * HOURS),
                     (unit["owner"], "outside", mw * c * HOURS)]
        shape = SHEETS["RAGNAROK_SimShapes"][BLOCKS.index(block)]
        for d in DEMANDS.values():
            moved = d["demand"] == "training" and want["training_site"][day] != d["site"]
            site = SITES[MOVE["to_site"] if moved else d["site"]]
            mwh = d["annual_mwh"] / 8760 * shape[d["shape"]] * HOURS
            fixed = SHEETS["RAGNAROK_SimContracts"][0]["price"] if site["actor"] == "Homes" else price[site["bus"]]
            rows.append((site["actor"], "Kepco", mwh * fixed))
            if moved:
                rows.append((site["actor"], "outside", mwh * MOVE["cost"]))
    return rows


@pytest.mark.parametrize(("rule", "day"), [("uniform", "day1"), ("zonal", "day2")])
def test_the_ledger(rule: str, day: str) -> None:
    net: dict[str, float] = {}
    for payer, receiver, amount in _money(rule, day):
        assert amount >= 0
        net[payer] = net.get(payer, 0) - amount
        net[receiver] = net.get(receiver, 0) + amount
    want = ANSWERS[rule][f"result_{day}"]
    assert net == pytest.approx(want, abs=1e-3)
    assert sum(want.values()) == 0
    if rule == "uniform":
        given: dict[str, float] = {}
        for r in ANSWERS[rule]["ledger_day1"]:
            given[r["payer"]] = given.get(r["payer"], 0) - r["amount"]
            given[r["receiver"]] = given.get(r["receiver"], 0) + r["amount"]
        assert given == want
        debt = next(r["value"] for r in EXAMPLE["state"]["state_accounts"] if r["account"] == "debt")
        assert ANSWERS[rule]["kepco_debt_after_day1"] == debt - want["Kepco"]


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_the_price_rule_decides_where_the_entrant_builds(rule: str) -> None:
    margin = {}
    for p in SHEETS["RAGNAROK_SimProjects"]:
        r, life = SHEETS["RAGNAROK_SimFinance"][0]["equity_return"], p["life_years"]
        annuity = r / (1 - (1 + r) ** -life)
        needed = (p["capex"] * annuity + p["fixed_cost"]) / (p["availability"] * 8760) + p["variable_cost"]
        assert needed == pytest.approx(ANSWERS["needed_price"][p["project"]], abs=1e-3)
        prices = ANSWERS[rule]["price"]["day1"]
        margin[p["project"]] = sum(prices[b][p["bus"]] for b in BLOCKS) / 2 - needed
    assert max(margin, key=lambda k: margin[k]) == ANSWERS[rule]["build"]
    assert margin[ANSWERS[rule]["build"]] > 0


def test_the_outage_goes_to_the_month_of_the_lowest_margin() -> None:
    low = min(EXAMPLE["seen_months"], key=lambda r: r["value"])
    assert ANSWERS["outage_month"] == {low["item"]: int(low["time"][-2:])}
