"""The clock with the real power pack on the two-region example: its answers for the second day, the maintenance, the building and the offers.

Skipped where the installed pack is older than the market simulation needs.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.app.project_settings import mago_gate
from backend.market.market.companies import market_ledger
from backend.market.structure.stages.market_clock import pack
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts, resolve
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.tests._market_dispatch_case import say
from backend.tests._market_example import EXAMPLE, dispatch, sheets

_installed, _install_reason = mago_gate.mago_installed()
if not _installed:
    pytest.skip(str(_install_reason), allow_module_level=True)

SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "mago"}
MONEY = "currency/MWh"


@pytest.fixture(autouse=True)
def _stand_in_for_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    monkeypatch.setenv("RAGNAROK_MARKET_PARTS", "dispatch=backend.tests._market_example:dispatch")


def finance(tables: Tables, step: Row) -> Tables:
    """Stand-in: the needed prices of the example, the prices of its first day as expected ones, and plants that wait."""
    prices = EXAMPLE["answers"][next(r["value"] for r in tables["RAGNAROK_SimMarket"] if r["name"] == "price_rule")]["price"]["day1"]
    seen = [{"actor": "Entrant", "name": "needed_price", "item": p, "time": None, "value": v, "unit": MONEY} for p, v in EXAMPLE["answers"]["needed_price"].items()]
    seen += [{"actor": "Entrant", "name": "expected_price", "item": f"wind_{b.lower()}", "time": 2032, "value": (prices["night"][b] + prices["day"][b]) / 2, "unit": MONEY}
             for b in "NS"]
    built = [{"asset": d["subject"], "component": "generators", "actor": d["actor"], "status": "waiting", "mw": d["quantity"], "decided_year": 2030, "project": d["subject"]}
             for d in tables.get("decisions", []) if d["kind"] == "build"]
    return {"state_assets": tables["state_assets"] + built, "seen": seen}


def _go(tables: Tables, state: dict[str, Any] | None = None, steps: int | None = None) -> tuple[Simulation, list[Done]]:
    parts = Parts(resolve(tables, "mago").actors, dispatch, market_ledger.run, finance)
    sim, done = Simulation(tables, SETTINGS, parts, "t", state), []
    while not sim.finished and (steps is None or len(done) < steps):
        done.append(sim.advance())
    return sim, done


def _decided(done: Done, *columns: str) -> set[tuple[Any, ...]]:
    return {tuple(r[c] for c in columns) for r in done.results["decisions"]}


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_the_example_with_the_pack(rule: str) -> None:
    want = EXAMPLE["answers"][rule]
    _, done = _go(sheets(rule))
    year, month, first, second = done[:4]
    assert _decided(year, "actor", "kind", "subject", "quantity") == {("Entrant", "build", want["build"], 50)}
    assert _decided(month, "subject") == set()  # nothing is out in January; the months are April and July
    assert not first.results["decisions"] and any("no price of an earlier day" in n for n in first.notes)
    site = want["training_site"]["day2"]
    assert _decided(second, "subject", "place", "quantity") == {("service", "dc_s", 20), ("training", site, 40)}
    net: dict[str, float] = {}
    for r in second.results["ledger"]:
        net[r["receiver"]] = net.get(r["receiver"], 0) + r["amount"]
        net[r["payer"]] = net.get(r["payer"], 0) - r["amount"]
    if "result_day2" in want:  # stated for zonal prices only
        assert net == pytest.approx({a: 0.0 for a in net} | want["result_day2"], abs=1e-6)
    assert sum(net.values()) == pytest.approx(0, abs=1e-6)


def _offers(rule: str, published: str | None, **values: Any) -> Tables:
    tables = say(sheets("zonal"), offer_rule="offer", payment_rule="as_offered")
    tables["RAGNAROK_SimMarket"] += [] if published is None else [{"name": "offers_published", "value": published}, {"name": "offers_published_after_days", "value": 1}]
    tables["RAGNAROK_SimRules"].append({"applies_to": "generator", "stage": "ST", "decision": "offer", "rule": rule})
    units = {"trying": "0-1", "forgetting": "0-1", "looking": "0-1"}
    tables["RAGNAROK_SimRuleValues"] += [{"applies_to": "generator", "decision": "offer", "name": n.replace("_", "/") if n.startswith("markup") else n, "value": v,
                                          "unit": units.get(n, MONEY)} for n, v in values.items()]
    return tables


MARKUPS = {"markup_1": 0, "markup_2": 10, "price_cap": 200}


@pytest.mark.parametrize(("tables", "first"), [
    (_offers("offer_at_cost", None), {"coal": 40, "gas1": 80, "gas2": 100}),
    (_offers("offer_for_profit", None, **MARKUPS, trying=0, forgetting=0.5), {"coal": 40, "gas1": 80, "gas2": 100}),
    (_offers("offer_against_rivals", "yes", **MARKUPS, looking=1), {"coal": 40, "gas1": 80, "gas2": 100}),
    (_offers("offer_against_rivals", None, **MARKUPS, looking=1), {"coal": 40, "gas1": 80, "gas2": 100}),
])
def test_the_offer_rules_run_on_both_days_and_after_a_stop(tables: Tables, first: dict[str, float]) -> None:
    assert check_inputs(tables, SETTINGS)["problems"] == []
    whole, done = _go(tables)
    offers = [{(r["subject"], r["price"]) for r in d.results["decisions"] if r["kind"] == "offer"} for d in done[2:4]]
    assert offers[0] == set(first.items()) and {g for g, _ in offers[1]} == set(first)
    sim, begun = _go(tables, steps=3)
    again, rest = _go(tables, json.loads(json.dumps(sim.state)))
    assert [d.results for d in begun + rest] == [d.results for d in done] and again.state == whole.state


def test_the_check_names_what_the_rules_miss() -> None:
    tables = _offers("offer_for_profit", None, **MARKUPS, trying=0)
    tables["RAGNAROK_SimRuleValues"][0]["unit"] = "MW"
    problems = check_inputs(tables, SETTINGS)["problems"]
    assert any(p.startswith("RAGNAROK_SimRuleValues, row 1, column unit: 'MW' is not currency/MWh") for p in problems)
    assert any(p.startswith("RAGNAROK_SimRuleValues, column value: there is no row for applies_to GenA or generator") and "forgetting" in p for p in problems)


def test_the_check_names_a_wait_that_is_too_long_for_a_rule() -> None:
    tables = _offers("offer_against_rivals", "yes", **MARKUPS, looking=1)
    next(r for r in tables["RAGNAROK_SimMarket"] if r["name"] == "offers_published_after_days")["value"] = 2
    assert any("offer_against_rivals of GenA" in p and "needs the offers of the day before" in p for p in check_inputs(tables, SETTINGS)["problems"])


#: Units of what the rules that learn by situation and by search ask for; a list has a row for each number.
LEARNED = {"trying": "0-1", "forgetting": "0-1", "narrowing": "0-1", "results_each": "-", "markup_by": "-", "by_hours": "-", "by_season": "-", "by_tightness": "-",
           "hours_from": "h", "tight_share": "-"}
BY_CARRIER_AND_HOURS = {"markup_by": 1, "by_hours": 1, "hours_from/1": 0, "hours_from/2": 12, "by_season": 0, "by_tightness": 0, "price_cap": 200}
SITUATIONS = BY_CARRIER_AND_HOURS | {"markup/1": 5, "markup/2": 10, "trying": 1, "forgetting": 0.5}
SEARCH = BY_CARRIER_AND_HOURS | {"least_markup": 5, "greatest_markup": 25, "first_step": 10, "smallest_step": 5, "narrowing": 0.5, "results_each": 1, "trying": 1}


def _learns(rule: str, values: dict[str, float]) -> Tables:
    """Four days of the example, with a plant of GenA that was built from a project."""
    if rule not in {r["rule"] for r in pack.market_rules({})["rules"]}:
        pytest.skip(f"the installed power pack has no rule {rule}")
    tables = _offers(rule, None)
    tables["RAGNAROK_SimRuleValues"] += [{"applies_to": "generator", "decision": "offer", "name": n, "value": v, "unit": LEARNED.get(n.split("/")[0], MONEY)}
                                         for n, v in values.items()]
    for sheet in ("snapshots", "RAGNAROK_SimShapes"):
        tables[sheet] += [r | {"snapshot": r["snapshot"].replace("-01-0", "-01-1")} for r in tables[sheet]]
    tables["RAGNAROK_SimRules"] = [r for r in tables["RAGNAROK_SimRules"] if r["decision"] != "outage"]
    built = {"asset": "wind_n", "component": "generators", "actor": "GenA", "status": "running", "mw": 50, "decided_year": 2027, "project": "wind_n"}
    tables["RAGNAROK_Sim_state_assets"] = [*EXAMPLE["state"]["state_assets"], built]
    return tables


@pytest.mark.parametrize(("rule", "values"), [("offer_by_situation", SITUATIONS), ("offer_by_search", SEARCH)])
def test_a_company_learns_by_carrier_and_by_hours(rule: str, values: dict[str, float]) -> None:
    tables = _learns(rule, values)
    assert check_inputs(tables, SETTINGS)["problems"] == []
    sim, done = _go(tables)
    cost = {"coal": 40, "gas1": 80, "gas2": 100, "wind_n": 0}
    days = [{(r["time"][11:], r["subject"]): r["price"] - cost[r["subject"]] for r in d.results["decisions"] if r["kind"] == "offer"} for d in done if d.entry.stage == "ST"]
    assert len(days) == 4 and set(days[0].values()) == {5}  # nothing is known on the first day: the first markup, or the least
    for day in days:
        assert {g for _, g in day} == set(cost) and set(day.values()) <= {5, 10, 15, 25}
        for hour in ("00:00", "12:00"):  # GenA has three carriers and tries another markup for one of them at a time
            assert sum(day[hour, g] != 5 for g in ("coal", "gas2", "wind_n")) <= 1
    assert any(set(day.values()) != {5} for day in days)
    known = {(r["actor"], *r["item"].split(": ")[:2]) for r in sim.state["tables"]["state_memory"] if r["decision"] == "offer" and str(r["item"]).count(": ")}
    assert known == {(a, h, c) for h in ("hours 0 to 12", "hours 12 to 0") for a, c in (("GenA", "coal"), ("GenA", "gas"), ("GenA", "wind"), ("GenB", "gas"))}


def test_the_check_names_the_forecast_a_rule_needs() -> None:
    tables = _learns("offer_by_situation", SITUATIONS | {"by_tightness": 1, "tight_share/1": 0.5})
    if not any("needs" in p for p in check_inputs(tables, SETTINGS)["problems"]):
        pytest.skip("the installed power pack does not say what a value needs of other tables")
    tables["RAGNAROK_SimMarket"] += [{"name": "offers_published", "value": "yes"}, {"name": "offers_published_after_days", "value": 1}]
    problems = check_inputs(tables, SETTINGS)["problems"]
    assert len(problems) == 1 and problems[0].startswith("RAGNAROK_ForecastLoad, column ") and "(GenA, GenB)" in problems[0]
    # The rules are listed from the sheets without the series, where a forecast can stand that is not seen.
    assert pack.market_rules(tables)["missing"] == []
    tables["RAGNAROK_ForecastLoad"] = [{"snapshot": r["snapshot"], "N": 100, "S": 200} for r in tables["snapshots"]]
    assert check_inputs(tables, SETTINGS)["problems"] == []


def test_a_rule_of_the_user_runs() -> None:
    document = {"name": "always_10_over_cost", "inputs": ["cost:*", "available:*"], "outputs": ["mw:*", "offer_price:*"],
                "let": {"mw:*": "available", "offer_price:*": "cost + 10"},
                "asks": {"decision": "offer", "seen": {"cost": {"name": "cost", "item": "asset", "time": "any", "unit": MONEY}}}}
    tables = _offers("always_10_over_cost", None)
    tables["RAGNAROK_SimRuleDocuments"] = [{"rule": "always_10_over_cost", "document": json.dumps(document)}]
    assert check_inputs(tables, SETTINGS)["problems"] == []
    _, done = _go(tables, steps=3)
    assert _decided(done[2], "subject", "price") == {("coal", 50), ("gas1", 90), ("gas2", 110)}


def test_what_the_pack_refuses_is_said_with_the_step() -> None:
    tables = sheets()
    tables["RAGNAROK_Sim_seen"] = [r for r in tables["RAGNAROK_Sim_seen"] if r["item"] != "gas1"]
    with pytest.raises(ExchangeError, match=r"MT 2030-01-01 \(step 2\): power pack: (.|\n)*margin, item gas1"):
        _go(tables)
