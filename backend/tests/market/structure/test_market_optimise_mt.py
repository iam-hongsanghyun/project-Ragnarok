"""MT optimised and the days that follow it: storage levels and limits over a longer time."""

from __future__ import annotations

import pytest

from backend.app.exchange import ExchangeError, Tables
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.market_optimise import mt, notes
from backend.market.structure.stages.market_optimise.mt import _left_out
from backend.tests._market_dispatch_case import by, case, labels, smp, step_of

PATHS = "RAGNAROK_ChainPaths"
MODEL = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "gas", "p_nom": 100, "marginal_cost": 50}]
#: Four days of 50 MW are 4800 MWh; coal may give 2400 MWh of them.
CAP = {"RAGNAROK_PeriodBudgets": [{"name": "coal cap", "measure": "energy", "carrier": "coal", "sense": "<=", "value": 2400, "period": "2030"}]}


def play(tables: Tables, days: int, **more) -> tuple[Tables, list[Tables]]:
    """Simulated days one after the other; the last state stays in the tables."""
    out = []
    for d in range(days):
        found = market_dispatch.run(tables, step_of(d, **more))
        tables = {**tables, "state_operation": found["state_operation"]}
        out.append(found)
    return tables, out


def mwh(days: list[Tables], asset: str) -> list[float]:
    return [sum(by(d["dispatch"], "mw")[asset]) for d in days]


def four_days(price_rule: str = "zonal", method: str = "hard", load: list[float] | None = None, **sheets) -> Tables:
    tables = case({"A": load or [50.0] * 96}, MODEL, {"price_rule": price_rule, "shortage_value": 1000}, **{**CAP, **sheets})
    return {**tables, PATHS: mt(tables, step_of(hours=96), 0, {"method": method, "stepHours": 1})[PATHS]}


def test_the_plan_has_the_limit_with_its_price_and_ends_at_it():
    rows = four_days()[PATHS]
    assert {r["kind"] for r in rows} == {"yearly_limits"}
    assert (rows[0]["value"], rows[-1]["value"]) == (0, pytest.approx(2400))
    assert rows[-1]["price"] == pytest.approx(40)  # a MWh of coal less is one of gas more


@pytest.mark.parametrize("price_rule", ["zonal", "uniform"])
def test_days_that_follow_the_plan_keep_the_yearly_limit(price_rule):
    tables, days = play(four_days(price_rule), 4)
    assert sum(mwh(days, "coal")) == pytest.approx(2400, abs=1e-3)
    row = next(r for r in tables["state_operation"] if r["asset"] == "limit: coal cap")
    assert row["used"] == pytest.approx(2400, abs=1e-3)
    assert row["until"] == "2031-01-01T00:00:00"


def test_without_the_plan_a_day_does_not_hold_the_limit():
    tables = four_days()
    _, days = play({k: v for k, v in tables.items() if k != PATHS}, 4)
    assert sum(mwh(days, "coal")) == pytest.approx(4800)
    assert not [r for d in days for r in d["state_operation"] if r["asset"].startswith("limit")]


def test_a_day_that_used_more_than_planned_leaves_less_for_the_next():
    tables = four_days()
    tables["state_operation"] = [{"asset": "limit: coal cap", "used": 1000.0, "until": "2031-01-01 00:00"}]
    planned = max(r["value"] for r in tables[PATHS] if r["time"].startswith("2030-01-03T00"))
    out = market_dispatch.run(tables, step_of(1))
    assert sum(by(out["dispatch"], "mw")["coal"]) == pytest.approx(max(planned - 1000, 0), abs=1e-3)


def test_the_use_of_a_period_that_is_over_does_not_count():
    tables = four_days()
    tables["state_operation"] = [{"asset": "limit: coal cap", "used": 2400.0, "until": "2030-01-01 00:00"}]
    fresh = market_dispatch.run({**tables, "state_operation": []}, step_of(0))
    assert market_dispatch.run(tables, step_of(0))["dispatch"] == fresh["dispatch"]


def test_a_day_that_stands_for_several_uses_as_much_of_the_limit():
    tables = four_days()
    out = market_dispatch.run(tables, step_of(0, weight=2))
    used = next(r["used"] for r in out["state_operation"] if r["asset"] == "limit: coal cap")
    assert used == pytest.approx(2 * sum(by(out["dispatch"], "mw")["coal"]))


def test_a_binding_limit_is_in_the_price_of_a_bus_and_moves_the_one_price_only_through_the_unit_that_sets_it():
    load = [50.0] * 96
    cap = {"RAGNAROK_PeriodBudgets": [{**CAP["RAGNAROK_PeriodBudgets"][0], "value": 4799}]}  # it binds, and coal alone runs nearly always
    for rule in ("zonal", "uniform"):
        tables = four_days(rule, "price", load, **cap)
        out = market_dispatch.run(tables, step_of(0))
        found = [r["value"] for r in out["prices"]] if rule == "zonal" else smp(out)
        gas = by(out["dispatch"], "mw")["gas"]
        if rule == "zonal":
            assert found == pytest.approx([50.0] * 24)  # 10 + the 40 that a MWh under the limit is worth
        else:
            assert found == pytest.approx([50.0 if g > 1e-6 else 10.0 for g in gas])


def test_a_yearly_amount_counts_for_the_hours_of_the_project():
    sheets = {"RAGNAROK_PeriodBudgets": [], "RAGNAROK_AnnualBudgets": [{"component": "generators", "name": "coal", "attribute": "e_sum_max", "annual": 2400 * 8760 / 96}]}
    tables = four_days(**sheets)
    assert tables[PATHS][-1]["value"] == pytest.approx(2400)
    _, days = play(tables, 4)
    assert sum(mwh(days, "coal")) == pytest.approx(2400, abs=1e-3)


def test_a_limit_on_a_pollutant_is_planned_and_kept():
    pollutants = {"RAGNAROK_Pollutants": [{"name": "NOx", "limit": 24 * 8760 / 96}],
                  "RAGNAROK_EmissionFactors": [{"pollutant": "NOx", "carrier": "coal", "factor": 0.01, "unit": "t/MWh_electric"}], "RAGNAROK_PeriodBudgets": []}
    tables = four_days(**pollutants)
    end, days = play(tables, 4)
    assert sum(mwh(days, "coal")) == pytest.approx(2400, abs=1e-2)
    assert next(r["used"] for r in end["state_operation"] if r["asset"].startswith("limit")) == pytest.approx(24, abs=1e-4)
    out = market_dispatch.run({k: v for k, v in tables.items() if k != PATHS}, step_of(0))  # and without a plan the day runs, and does not hold it
    assert sum(by(out["dispatch"], "mw")["coal"]) == pytest.approx(1200)


def test_a_plan_over_two_years_starts_each_year_anew():
    tables = case({"A": [50.0] * 96}, MODEL, {"price_rule": "zonal"}, global_constraints=[
        {"name": "coal a year", "type": "operational_limit", "carrier_attribute": "coal", "sense": "<=", "constant": 1200}])
    times = labels(96, "2030-12-30")
    tables["snapshots"] = [{"snapshot": t} for t in times]
    tables["loads-p_set"] = [{**r, "snapshot": t} for r, t in zip(tables["loads-p_set"], times, strict=True)]
    out = mt(tables, step_of(start="2030-12-30", hours=96), 0, {"method": "hard", "stepHours": 1})
    assert {r["name"] for r in out[PATHS]} == {"coal a year"}
    assert out[PATHS][-1]["value"] == pytest.approx(2400)  # it counts on over the years
    state, days = play({**tables, PATHS: out[PATHS]}, 4, start="2030-12-30")
    assert sum(mwh(days[:2], "coal")) == pytest.approx(1200, abs=1e-3)
    assert sum(mwh(days[2:], "coal")) == pytest.approx(1200, abs=1e-3)
    assert next(r["used"] for r in state["state_operation"] if r["asset"].startswith("limit")) == pytest.approx(1200, abs=1e-3)


def test_a_storage_keeps_for_later_what_the_plan_says():
    """Water of 1200 MWh is worth 90 in the last two days, where only the dear unit is left, and 10 now."""
    load = [80.0] * 48 + [120.0] * 48
    units = [{"name": "coal", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}, {"name": "oil", "p_nom": 100, "marginal_cost": 100}]
    store = [{"name": "lake", "bus": "A", "carrier": "hydro", "p_nom": 50, "max_hours": 100, "state_of_charge_initial": 960, "cyclic_state_of_charge": False}]
    tables = case({"A": load}, units, {"price_rule": "zonal"}, storage_units=store)
    plan = mt(tables, step_of(hours=96), 0, {"stepHours": 1})[PATHS]
    level = {r["time"][:10]: r["value"] for r in plan if r["name"] == "lake"}
    assert level["2030-01-03"] == pytest.approx(960)
    _, alone = play(tables, 4)
    _, led = play({**tables, PATHS: plan}, 4)
    assert sum(mwh(alone, "oil")) > 100
    assert sum(mwh(led, "oil")) == pytest.approx(0, abs=1e-3)


def test_a_plan_that_ends_too_early_names_what_is_missing():
    tables = case({"A": [50.0] * 96}, MODEL, {"price_rule": "zonal"}, **CAP)
    short = mt(tables, step_of(hours=48), 0, {"stepHours": 1})[PATHS]
    with pytest.raises(ExchangeError, match=r"the plan of coal cap ends at 2030-01-03.*look as far ahead"):
        market_dispatch.run({**tables, PATHS: short}, step_of(2))


def test_a_plan_from_the_middle_goes_on_from_what_was_used():
    tables = case({"A": [50.0] * 96}, MODEL, {"price_rule": "zonal"}, **CAP)
    tables["state_operation"] = [{"asset": "limit: coal cap", "used": 1800.0, "until": "2031-01-01 00:00"}]
    out = mt(tables, {**step_of(2, hours=48)}, 0, {"method": "hard", "stepHours": 1})[PATHS]
    assert (out[0]["value"], out[-1]["value"]) == (pytest.approx(1800), pytest.approx(2400))
    day = market_dispatch.run({**tables, PATHS: out}, step_of(2))
    rest = market_dispatch.run({**tables, PATHS: out, "state_operation": day["state_operation"]}, step_of(3))
    assert sum(mwh([day, rest], "coal")) == pytest.approx(600, abs=1e-3)


def test_what_a_day_cannot_hold_is_said_and_the_carbon_price_of_the_policy_moves_the_plan():
    tables = case({"A": [50.0] * 48}, MODEL, {"price_rule": "zonal"}, carriers=[{"name": "coal", "co2_emissions": 1.0}, {"name": "gas"}], **CAP)
    tables["RAGNAROK_FuelContracts"] = [{"name": "take or pay"}]
    tables["RAGNAROK_SimPolicies"] = [{"policy": "P", "instrument": "carbon_price", "applies_to": "all", "value": 100, "unit": "KRW/t"},
                                      {"policy": "P", "instrument": "long_contract", "applies_to": "all", "value": 1, "unit": "KRW/MWh"}]
    out = mt(tables, step_of(hours=48, policy="P"), 0, {"stepHours": 1})
    assert max(r["price"] for r in out[PATHS]) == 0  # coal costs more than gas now, so the limit is worth nothing
    said = " ".join(notes.read(out["state_memory"], "MT"))
    assert "RAGNAROK_FuelContracts" in said
    assert "long_contract" in said


def test_a_plant_that_the_run_does_not_know_is_named():
    tables = case({"A": [50.0] * 48}, MODEL, {"price_rule": "zonal"}, **CAP)
    tables["state_assets"] = [r for r in tables["state_assets"] if r["asset"] != "gas"]
    with pytest.raises(ExchangeError, match=r"state_assets has no row for gas \(generators\)"):
        mt(tables, step_of(hours=48), 0, {"stepHours": 1})


def test_storages_without_a_plan_for_the_same_reason_share_a_line():
    said = _left_out(["a: holds 5 h", "b: no capacity", "c: holds 5 h", "d: holds 5 h"])
    assert said == ["No plan for a and 2 more: holds 5 h.", "No plan for b: no capacity."]
