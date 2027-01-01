"""ST optimised: next to simulated days, its prices, its settlement and what does not exist in it."""

from __future__ import annotations

import pytest

from backend.app.exchange import ExchangeError, Tables, check
from backend.market.market.companies import market_ledger
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.chain import stages
from backend.market.structure.stages.market_optimise import mt, settle, st
from backend.tests._market_dispatch_case import by, case, smp, step_of

PATHS = "RAGNAROK_ChainPaths"
LOAD = [60.0, 60, 90, 130, 130, 90, 60, 40] * 9
UNITS = [
    {"name": "base", "carrier": "coal", "p_nom": 80, "marginal_cost": 10, "committable": True, "p_min_pu": 0.5, "start_up_cost": 500, "min_up_time": 6, "min_down_time": 5, "up_time_before": 1},
    {"name": "mid", "p_nom": 60, "marginal_cost": 30}, {"name": "peak", "p_nom": 60, "marginal_cost": 90},
]


def pypsa_network_of_mt(tables: Tables, step: dict):
    """The network that MT solves."""
    seen = {}
    with pytest.MonkeyPatch.context() as patch:
        made = stages.make_plan
        patch.setattr(stages, "make_plan", lambda ctx: seen.setdefault("n", ctx.network) is None or made(ctx))
        mt(tables, step, 0, {"stepHours": 1})
    return seen["n"]


def cost(rows: list[dict]) -> float:
    return sum(r["mw"] * r.get("cost", 0) + r.get("commitment_cost", 0) for r in rows)


def simulated(tables: Tables, days: int) -> tuple[Tables, list[dict]]:
    rows = []
    for d in range(days):
        out = market_dispatch.run(tables, step_of(d))
        tables = {**tables, "state_operation": out["state_operation"]}
        rows += out["dispatch"]
    return tables, rows


@pytest.mark.parametrize("rule", ["zonal", "uniform"])
def test_windows_of_one_day_cost_what_simulated_days_cost(rule):
    tables = case({"A": LOAD}, UNITS, {"price_rule": rule, "commitment_in_price": "none"})
    end, days = simulated(tables, 3)
    out = st(tables, step_of(hours=72), 24, 0)
    assert cost(out["dispatch"]) == pytest.approx(cost(days), rel=1e-6)
    assert by(out["dispatch"], "mw")["base"] == pytest.approx(by(days, "mw")["base"], abs=1e-3)
    assert out["state_operation"] == end["state_operation"]


def test_a_longer_window_is_never_dearer_and_keeps_minimum_times_over_windows():
    tables = case({"A": LOAD}, UNITS, {"price_rule": "zonal"})
    whole = st(tables, step_of(hours=72), None, 0)
    assert cost(whole["dispatch"]) <= cost(st(tables, step_of(hours=72), 24, 0)["dispatch"]) + 1e-6
    on = [m > 1e-6 for m in by(st(tables, step_of(hours=72), 4, 2)["dispatch"], "mw")["base"]]
    runs = "".join("1" if x else "0" for x in on).strip("0").split("1")
    assert all(len(gap) >= 5 for gap in runs if gap)  # min_down_time is longer than a window


def test_a_window_looks_back_exactly_as_far_as_the_unit_ran():
    """On for 3 h before the second day, it must stay on for 2 h more; two windows of 1 h see that too."""
    unit = {"name": "u", "p_nom": 50, "marginal_cost": 100, "committable": True, "p_min_pu": 0.2, "min_up_time": 5}
    tables = case({"A": [40.0] * 48}, [unit, {"name": "cheap", "p_nom": 50, "marginal_cost": 1}], {"price_rule": "zonal"})
    tables["state_operation"] = [{"asset": "u", "on": 1, "hours": 3, "mw": 10}]
    assert [round(m) for m in by(st(tables, step_of(1), 1, 0)["dispatch"], "mw")["u"]][:4] == [10, 10, 0, 0]


def test_what_does_not_exist_is_absent():
    tables = case({"A": [50.0] * 48}, [{"name": "g", "p_nom": 40, "marginal_cost": 10}], {"price_rule": "zonal", "shortage_value": 500})
    out = st(tables, step_of(hours=48), 24, 0)
    for r in out["dispatch"]:
        assert not {"market_mw", "offer_price", "offer_mw", "refused_price_mw", "refused_grid_mw"} & set(r)
    assert out["shortage"] and all("market" not in r and r["actual"] == pytest.approx(10) for r in out["shortage"])
    assert {r["value"] for r in out["prices"]} == {500.0}
    for name in ("dispatch", "prices", "shortage", "state_operation", "state_memory"):
        check(name, out[name])


def test_the_one_price_is_the_cost_of_a_little_more_of_every_load():
    tables = case({"A": [100.0] * 24, "B": [50.0] * 24}, [{"name": "cheap", "p_nom": 500, "marginal_cost": 10}, {"name": "dear", "bus": "B", "p_nom": 500, "marginal_cost": 40}],
                  {"price_rule": "uniform"}, lines=[{"name": "AB", "bus0": "A", "bus1": "B", "x": 0.1, "s_nom": 20}])
    out = st(tables, step_of(), 24, 0)
    assert smp(out) == pytest.approx([(100 * 10 + 50 * 40) / 150] * 24)
    assert {(r["place"], r["value"]) for r in out["prices"] if r["name"] == "zone"} == {("A", 10.0), ("B", 40.0)}


def _with_actors(tables: Tables) -> Tables:
    return {
        **tables, "RAGNAROK_SimActors": [{"actor": "Gen", "type": "generation"}, {"actor": "Pool", "type": "utility"}, {"actor": "Mill", "type": "consumer"}],
        "RAGNAROK_SimSites": [{"site": "S", "actor": "Mill", "bus": "A"}], "RAGNAROK_SimDemands": [{"demand": "D", "site": "S", "use": "steel", "annual_mwh": 1000, "shape": "flat"}],
        "RAGNAROK_SimShapes": [{"snapshot": r["snapshot"], "flat": 1} for r in tables["snapshots"]], "loads": [], "loads-p_set": [],
        "RAGNAROK_SimMarket": [*tables["RAGNAROK_SimMarket"], {"name": "buyer", "value": "Pool"}],
        "state_accounts": [{"actor": a, "account": "cash", "value": 1e6} for a in ("Gen", "Pool", "Mill")],
        "demand": [{"demand": "D", "site": "S", "snapshot": r["snapshot"], "base_mw": r["use A"], "mw": r["use A"]} for r in tables["loads-p_set"]],
    }


def test_the_books_of_a_period_are_those_of_its_days():
    tables = _with_actors(case({"A": LOAD}, [*UNITS[1:], {"name": "base", "p_nom": 80, "marginal_cost": 10}], {"price_rule": "zonal"}))
    step = step_of(hours=72, weight=2)
    out = st(tables, step, 24, 0)
    books = settle({**tables, **out}, step)
    assert sorted({r["time"] for r in books["ledger"]}) == ["2030-01-01", "2030-01-02", "2030-01-03"]
    price = {r["snapshot"]: r["value"] for r in out["prices"]}
    sold = 2 * sum(r["mw"] * price[r["snapshot"]] for r in out["dispatch"])
    assert sum(r["amount"] for r in books["ledger"] if r["receiver"] == "Gen") == pytest.approx(sold)
    assert not [r for r in books["ledger"] if "constrained" in r["reason"]]
    check("ledger", books["ledger"])
    now, rows = tables, []
    for d in range(3):
        one = step_of(d, weight=2)
        in_day = {k: [r for r in tables[k] if r["snapshot"][:10] == one["start"][:10]] for k in ("demand",)}
        done = market_dispatch.run({**now, **in_day}, one)
        found = market_ledger.run({**now, **in_day, **done}, one)
        rows += found["ledger"]
        now = {**now, "state_operation": done["state_operation"], "state_accounts": found["state_accounts"]}
    assert {(r["time"], r["payer"], r["receiver"], r["reason"], r["subject"]): pytest.approx(r["amount"]) for r in rows} == {
        (r["time"], r["payer"], r["receiver"], r["reason"], r["subject"]): r["amount"] for r in books["ledger"]}
    assert now["state_accounts"] == [{**r, "value": pytest.approx(r["value"])} for r in books["state_accounts"]]


def test_it_follows_the_plan_of_mt_and_without_one_uses_its_part_of_a_limit():
    units = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "gas", "p_nom": 100, "marginal_cost": 50}]
    cap = {"RAGNAROK_PeriodBudgets": [{"name": "coal cap", "measure": "energy", "carrier": "coal", "sense": "<=", "value": 2400, "period": "2030"}]}
    tables = case({"A": [50.0] * 96}, units, {"price_rule": "zonal"}, **cap)
    half = st(tables, step_of(hours=48), 24, 0)
    assert sum(by(half["dispatch"], "mw")["coal"]) == pytest.approx(1200, abs=1e-3)
    assert next(r["used"] for r in half["state_operation"] if r["asset"] == "limit: coal cap") == pytest.approx(1200, abs=1e-3)
    plan = mt(tables, step_of(hours=96), 0, {"method": "hard", "stepHours": 1})
    out = st({**tables, PATHS: plan[PATHS]}, step_of(hours=96), 24, 0)
    assert sum(by(out["dispatch"], "mw")["coal"]) == pytest.approx(2400, abs=1e-3)


def test_what_it_cannot_do_is_refused():
    tables = case({"A": [50.0] * 48}, [{"name": "g", "p_nom": 80, "marginal_cost": 10}], {"price_rule": "zonal"})
    offers = [{"name": "offer_rule", "value": "offer"}, {"name": "payment_rule", "value": "as_offered"}]
    with pytest.raises(ExchangeError, match="as_offered pays offers"):
        st({**tables, "RAGNAROK_SimMarket": [*(r for r in tables["RAGNAROK_SimMarket"] if r["name"] not in ("offer_rule", "payment_rule")), *offers]}, step_of(hours=48), 24, 0)
    late = [{"name": "price_rule", "value": "uniform", "from_date": "2030-01-02"}]
    with pytest.raises(ExchangeError, match="changes on 2030-01-02"):
        st({**tables, "RAGNAROK_SimMarket": [*tables["RAGNAROK_SimMarket"], *late]}, step_of(hours=48), 24, 0)


def test_a_carbon_price_of_the_policy_changes_the_order_and_the_price():
    units = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "gas", "p_nom": 100, "marginal_cost": 50}]
    tables = case({"A": [50.0] * 24}, units, {"price_rule": "zonal"}, carriers=[{"name": "coal", "co2_emissions": 1.0}, {"name": "gas"}])
    tables["RAGNAROK_SimPolicies"] = [{"policy": "P", "instrument": "carbon_price", "applies_to": "all", "value": 30, "unit": "KRW/t"}]
    assert {r["value"] for r in st(tables, step_of(policy="P"), 24, 0)["prices"]} == {40.0}
    tables["RAGNAROK_SimPolicies"][0]["value"] = 100
    out = st(tables, step_of(policy="P"), 24, 0)
    assert sum(by(out["dispatch"], "mw")["coal"]) == 0
    assert {r["value"] for r in out["prices"]} == {50.0}


def test_rules_and_the_reserve_hold_in_every_window():
    tables = case({"A": [50.0] * 48}, [{"name": "a", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "b", "p_nom": 100, "marginal_cost": 50}],
                  {"price_rule": "zonal", "reserve.requirementType": "fraction", "reserve.fraction": 0.1})
    tables["RAGNAROK_SimMustRun"] = [{"rule": "keep b", "owner": "SO", "reason": "voltage", "kind": "min_mw", "units": "gas", "value": 20}]
    out = st(tables, step_of(hours=48), 24, 0)
    assert by(out["dispatch"], "mw")["b"] == pytest.approx([20.0] * 48)
    assert set(by(out["dispatch"], "rule")["b"]) == {"keep b"}
    assert len([r for r in out["prices"] if r["name"] == "reserve"]) == 48


def test_every_stage_charges_the_same_plants_the_same_carbon_price():
    """A price for the region of A, another for one plant, one plant left out, and a row that is off."""
    units = [{"name": n, "bus": b, "carrier": "coal", "p_nom": 100, "marginal_cost": 10} for n, b in (("a", "A"), ("own", "A"), ("free", "A"), ("b", "B"))]
    tables = case({"A": [50.0] * 24, "B": [50.0] * 24}, units, {"price_rule": "zonal", "pasa_region_column": "region"}, carriers=[{"name": "coal", "co2_emissions": 1.0}])
    tables["buses"] = [{**r, "region": f"R{r['name']}"} for r in tables["buses"]]
    price = {"policy": "P", "instrument": "carbon_price", "unit": "KRW/t"}
    tables["RAGNAROK_SimPolicies"] = [
        {**price, "applies_to": "coal", "region": "RA", "leave_out": "free", "value": 30}, {**price, "applies_to": "own", "value": 70}, {**price, "applies_to": "all", "value": 99, "active": "no"},
    ]
    want = {"a": 40.0, "own": 80.0, "free": 10.0, "b": 10.0}
    step = step_of(policy="P")
    for out in (market_dispatch.run(tables, step), st(tables, step, 24, 0)):
        assert {n: c[0] for n, c in by(out["dispatch"], "cost").items()} == want
    tables["RAGNAROK_PeriodBudgets"] = [{"name": "coal cap", "measure": "energy", "carrier": "coal", "sense": "<=", "value": 1e9, "period": "2030"}]
    n = pypsa_network_of_mt(tables, step)
    assert n.get_switchable_as_dense("Generator", "marginal_cost").iloc[0][list(want)].to_dict() == want
