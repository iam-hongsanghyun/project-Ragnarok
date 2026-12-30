"""A plant with operating configurations in whole runs: windows, day-ahead, outages, reserve, emissions, fuel contracts, relaxed commitment, refusals."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.component.generation.plants import configurations_solve as cs
from backend.run.engine import day_ahead
from backend.run.engine.results import run_pypsa
from backend.tests._configurations_enumeration import OFF, Case, best
from backend.tests._plants_fixtures import SCENARIO, series, stamps
from backend.tests.component.generation.test_plants_configurations import ALL_FREE, LARGE, SMALL, solve
from backend.tests.component.generation.test_plants_configurations import model_of as plain_model_of

LOAD = [50.0, 50.0, 180.0, 180.0, 50.0, 50.0, 180.0, 180.0]
GAS, BACKSTOP = 25.0, 100.0


def case_of(load: list[float] = LOAD, *, moves: dict[Any, Any] | None = None, start: str | None = "gt", **large: Any) -> Case:
    given = {**ALL_FREE, ("gt", "cc"): {"cost": 100.0}, ("cc", "gt"): {"cost": 50.0}} if moves is None else moves
    return Case({"gt": SMALL, "cc": {**LARGE, **large}}, given, load, GAS, BACKSTOP, start=start)


def model_of(case: Case, **more: Any) -> dict[str, Any]:
    """The same model with a gas supply of a stated size: windows refuse one whose size the run decides."""
    model = plain_model_of(case, **more)
    for g in model["generators"]:
        if g.pop("p_nom_extendable", None):
            g["p_nom"] = 1e4
    return model


def run(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    size = len(model["snapshots"])
    return run_pypsa(model, dict(SCENARIO), {"snapshotStart": 0, "snapshotCount": size, "snapshotWeight": 1.0, "enableLoadShedding": False, **options})


def windows(hours: int, overlap: int = 0) -> dict[str, Any]:
    return {"rollingConfig": {"enabled": True, "horizonHours": hours, "overlapHours": overlap, "terminalSoc": False}}


def on(res: dict[str, Any], i: int) -> list[int]:
    """Only series with a value other than 0 are stored."""
    sheet = res["outputs"]["series"].get(f"links-config_on_{i}") or [{}] * len(res["outputs"]["series"]["links-p0"])
    return [round(float(r.get("ccgt", 0.0))) for r in sheet]


def paid(case: Case, res: dict[str, Any]) -> float:
    """Cost of a run from its stored series alone: gas, backstop and transitions."""
    moves = [m.get("cost", 0.0) * sum(series(res, f"links-config_switch_{i}", "ccgt")) for i, m in enumerate(case.moves.values(), start=1)
             if "ccgt" in res["outputs"]["series"].get(f"links-config_switch_{i}", [{}])[0]]
    return GAS * sum(series(res, "links-p0", "ccgt")) + BACKSTOP * sum(series(res, "generators-p", "backstop")) + sum(moves)


def test_windows_that_see_enough_give_the_result_of_one_solve() -> None:
    case = case_of()
    model = model_of(case)
    whole, parts = run(model), run(model, **windows(4, 2))
    assert_allclose(paid(case, whole), best(case)[0], rtol=1e-6)
    assert_allclose(paid(case, parts), paid(case, whole), rtol=1e-6)
    assert on(parts, 1) == on(whole, 1) == [1, 1, 0, 0, 1, 1, 0, 0]
    assert_allclose(-np.array(series(parts, "links-p1", "ccgt")), LOAD, atol=1e-6)


def test_state_is_carried_over_the_edge_of_a_window() -> None:
    """Windows of 3 h. A 2 h transition at 10 MW begins in the last hour of the first window, because gt would have to dump 10 MW at 200/MWh. It ends in
    the second window, and the 4 h in cc run into the third although cc dumps 30 MW in every hour after the first."""
    moves = {("gt", "cc"): {"cost": 1.0, "hours": 2.0, "output": 10.0, "fuel": 60.0}, ("cc", "gt"): {"cost": 1.0}}
    case = case_of([50.0, 50.0, 10.0, 10.0, 150.0, 50.0, 50.0, 50.0, 50.0], moves=moves, up=4)
    model = model_of(case)
    model["generators"].append({"name": "dump", "bus": "grid", "carrier": "AC", "p_nom": 500.0, "p_min_pu": -1.0, "p_max_pu": 0.0, "marginal_cost": -200.0})
    res = run(model, **windows(3))
    assert series(res, "links-config_switch_1", "ccgt") == [0, 0, 1, 0, 0, 0, 0, 0, 0]
    assert on(res, 1) == [1, 1, 0, 0, 0, 0, 0, 0, 1] and on(res, 2) == [0, 0, 0, 0, 1, 1, 1, 1, 0]
    assert_allclose(-np.array(series(res, "links-p1", "ccgt")), [50.0, 50.0, 10.0, 10.0, 150.0, 80.0, 80.0, 80.0, 50.0], atol=1e-6)
    assert_allclose(np.array(series(res, "links-p0", "ccgt"))[2:4], 10.0 / 0.36 + 30.0, rtol=1e-6)


@pytest.mark.parametrize("edge", [2, 3])
def test_minimum_time_runs_on_into_the_next_window(edge: int) -> None:
    """cc is entered in hour 1 and must stay 4 h; the second window would rather be in gt at once."""
    load = [30.0, 180.0, 50.0, 50.0, 50.0, 50.0]
    case = case_of(load, min=50.0, eta_min=0.30, up=4)
    model = model_of(case)
    res = run(model, **windows(edge))
    assert on(res, 2) == [0, 1, 1, 1, 1, 0]
    assert_allclose(paid(case, res), best(case)[0], rtol=1e-6)


def test_ramp_reads_the_output_of_the_window_before() -> None:
    case = Case({"gt": {**SMALL, "ramp": 45.0}, "cc": {**LARGE, "ramp": 45.0}}, {("gt", "cc"): {}, ("cc", "gt"): {}}, [50.0, 180.0, 180.0, 180.0], GAS, BACKSTOP, start="gt")
    res = run(model_of(case), **windows(1))
    assert_allclose(-np.array(series(res, "links-p1", "ccgt")), [50.0, 95.0, 140.0, 180.0], atol=1e-6)


def test_day_ahead_holds_the_configuration_of_a_slow_plant() -> None:
    """Forecast 50 MW: the plan is gt. Real load 180 MW: a slow plant stays in gt (60 MW), a fast one switches to cc."""
    case = case_of([180.0] * 6, moves={("gt", "cc"): {"cost": 100.0}, ("cc", "gt"): {}, ("gt", OFF): {}, (OFF, "gt"): {}})
    for slow, output in ((True, 60.0), (False, 180.0)):
        model = model_of(case)
        model[day_ahead.LOAD_SHEET] = [{"snapshot": s, "demand": 50.0} for s in stamps(6)]
        model["links"][0][day_ahead.SLOW_COLUMN] = slow
        res = run(model, **windows(6), dayAheadConfig={"enabled": True, "knownHours": 5})
        assert_allclose(-np.array(series(res, "links-p1", "ccgt")), output, atol=1e-6)
        cost = res["dayAhead"]["cost"]
        assert_allclose(cost["realTime"], paid(case, res), rtol=1e-6)
        assert_allclose(cost["dayAhead"], 6 * 50.0 / 0.36 * GAS, rtol=1e-6)


def test_an_outage_that_nobody_saw_releases_the_plan() -> None:
    """The plan is cc at 180 MW, and the load turns out 30 MW, below the 80 MW of cc: the state is given up and gt serves it."""
    case = case_of([30.0] * 4, start=None)
    model = model_of(case)
    model[day_ahead.LOAD_SHEET] = [{"snapshot": s, "demand": 180.0} for s in stamps(4)]
    model["links"][0][day_ahead.SLOW_COLUMN] = True
    res = run(model, **windows(4), dayAheadConfig={"enabled": True})
    assert_allclose(np.array(series(res, "generators-p", "backstop")) - np.array(series(res, "links-p1", "ccgt")), 30.0, atol=1e-6)


def test_partial_outage_limits_the_plant_once() -> None:
    """Half of the plant is out in hours 1 and 2: at most 100 MW, and the minimum of every configuration halves. gt keeps its 60 MW."""
    case = case_of([180.0] * 4, start=None)
    model = model_of(case)
    row = model["links"][0]
    size, low = row["p_nom"], row["p_min_pu"]
    model["links-p_max_pu"] = [{"snapshot": s, "ccgt": 0.5 if i in (1, 2) else 1.0} for i, s in enumerate(stamps(4))]
    model["links-p_min_pu"] = [{"snapshot": s, "ccgt": low * (0.5 if i in (1, 2) else 1.0)} for i, s in enumerate(stamps(4))]
    n, _, _ = solve(model)
    assert_allclose(n.links_t["config_mw"]["ccgt"], [180.0, 100.0, 100.0, 180.0], atol=1e-6)
    slope = (200 / 0.55 - 80 / 0.48) / 120
    none = 200 / 0.55 - 200 * slope
    assert_allclose(n.links_t.p0["ccgt"], [none + 180 * slope, none / 2 + 100 * slope, none / 2 + 100 * slope, none + 180 * slope], rtol=1e-6)
    assert size == pytest.approx(200 / 0.55)
    by_mode = {**model_of(case, availabilityBasis="configuration"), "links-p_max_pu": model["links-p_max_pu"], "links-p_min_pu": model["links-p_min_pu"]}
    assert_allclose(solve(by_mode)[0].links_t["config_mw"]["ccgt"], [180.0, 100.0, 100.0, 180.0], atol=1e-6)


@pytest.mark.parametrize("load, need", [([50.0] * 3, 40.0), ([170.0] * 3, 40.0)])
def test_reserve_is_held_once_within_the_configuration(load: list[float], need: float) -> None:
    """gt at 50 MW has 10 MW of headroom, cc 150; at 170 MW cc has 30. The reserve costs nothing but the configuration and 20 per missing MW."""
    case = case_of(load, start=None)
    case.reserve, case.short = need, 20.0
    model = model_of(case, configurationReserve=True)
    options = {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": need, "providers": "all", "providerSelector": "name:nothing", "shortfallPrice": 20.0}}
    options["reserveConfig"].pop("providerSelector")
    model["generators"][0]["reserve_max_pu"] = 0.0                        # the backstop holds none
    for g in model["generators"][1:]:
        g["reserve_max_pu"] = 0.0
    res = run(model, **options)
    held = np.array(series(res, "links-r_plant", "ccgt"))
    output = -np.array(series(res, "links-p1", "ccgt"))
    top = 60.0 * np.array(on(res, 1)) + 200.0 * np.array(on(res, 2))
    assert (output + held <= top + 1e-6).all()
    cost = paid(case, res) + 20.0 * float((need - held).sum())
    assert_allclose(cost, best(case)[0], rtol=1e-6)
    assert_allclose([x["value"] for x in res["reserve"]["providedMwSeries"]], held, atol=1e-6)
    assert [x["name"] for x in res["reserve"]["byGenerator"]] == ["ccgt"] and res["reserve"]["byGenerator"][0]["carrier"] == "CCGT"


def test_emissions_are_those_of_the_fuel_burnt() -> None:
    case = case_of(moves={**ALL_FREE, ("gt", "cc"): {"fuel": 30.0}})
    res = run(model_of(case))
    burnt = sum(series(res, "links-p0", "ccgt"))
    assert_allclose(sum(series(res, "generators-p", "ccgt_gas_supply")), burnt, rtol=1e-6)
    factor = next(c["co2_emissions"] for c in model_of(case)["carriers"] if c["name"] == "gas")
    # stated to two decimals
    assert sum(x["emissions_tco2"] for x in res["emissionsBreakdown"]["byGenerator"]) == pytest.approx(burnt * factor, abs=0.02)


def test_relaxed_commitment_is_a_lower_bound_and_no_commitment_runs_plain() -> None:
    case = case_of()
    model = model_of(case)
    _, whole, _ = solve(model)
    _, relaxed, ctx = solve(model, {"forceLp": True})
    assert relaxed <= whole + 1e-6 and any("lower bound" in x for x in ctx.notes)
    model["links"][0]["committable"] = False
    n, _, ctx = solve(model)
    assert "config_mw" not in n.links_t and any("configurations are not used" in x for x in ctx.notes)
    assert_allclose(n.links_t.p1["ccgt"], -np.array(LOAD))


def test_state_handed_to_a_run_that_goes_on() -> None:
    case = case_of()
    model = model_of(case)
    n, _, _ = solve(model)
    plans = cs.resolve_plans(model)
    assert cs.state_at(n, plans, 2) == {"ccgt": "gt"} and cs.state_at(n, plans, 3) == {"ccgt": "cc"}
    assert cs.resolve_plans(model, {"ccgt": "cc"})[0].start == "cc"


@pytest.mark.parametrize("options, why", [
    ({"mgaConfig": {"enabled": True}}, "near-optimal"), ({"merchantConfig": {"enabled": True, "priceSource": "lmp"}}, "merchant"), ({"assetSwapConfig": {"enabled": True}}, "asset swap"),
    ({"marketSimConfig": {"enabled": True}}, "market simulation"), ({"bidStrategyConfig": {"enabled": True, "markup": 0.1}}, "bid-strategy"),
    ({"stochasticConfig": {"enabled": True}}, "stochastic"),
])
def test_studies_that_leave_the_rows_out_are_refused(options: dict[str, Any], why: str) -> None:
    ctx = mh.RunContext(model=model_of(case_of()), options=options, notes=[], network=None)
    with pytest.raises(HTTPException) as stop:
        mh.run_guards(ctx)
    assert stop.value.status_code == 400 and why in str(stop.value.detail)


def test_a_link_changed_outside_the_plant_is_refused() -> None:
    model = model_of(case_of())
    model["links"][0]["p_nom"] *= 2
    with pytest.raises(HTTPException, match="was changed"):
        solve(model)


def _results(model: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
    from backend.app.composites import results
    from backend.tests._plants_fixtures import bundle

    return results.plant_results(bundle(model, res), plant_id="ccgt")["plants"][0]


def test_results_by_configuration_add_up_to_the_plant() -> None:
    case = case_of([50.0, 50.0, 100.0, 180.0, 180.0, 180.0, 50.0, 0.0],
                   moves={("gt", OFF): {}, (OFF, "gt"): {}, ("gt", "cc"): {"cost": 100.0, "hours": 1.0, "fuel": 40.0, "output": 60.0}, ("cc", "gt"): {"cost": 50.0}}, vom=2.0)
    case.vom = 5.0
    model = model_of(case)
    res = run(model)
    plant = _results(model, res)
    got = plant["configurations"]
    gt, cc = got["byConfiguration"]
    path = got["series"]["configuration"]
    assert gt["hours"] == path.count("gt") and cc["hours"] == path.count("cc") and got["offHours"] == path.count("off")
    assert got["transitionCost"] == pytest.approx(150.0) and got["transitionCount"] == 3
    assert gt["meanEfficiency"] == pytest.approx(0.36) and 0.48 < cc["meanEfficiency"] < 0.55
    assert abs(got["fuelBalanceErrorMwhTh"]) < 1e-3
    rows = [*got["byConfiguration"], *got["transitions"]]
    assert sum(r["generationMwh"] for r in rows) == pytest.approx(plant["generationMwh"])
    assert plant["operatingCost"] == pytest.approx(5.0 * (plant["generationMwh"] - cc["generationMwh"]) + 2.0 * cc["generationMwh"])
    # the plant's costs and the backstop are the objective, and the breakdown of the run says the same
    total = plant["operatingCost"] + plant["fuelCost"] + plant["commitmentCost"] + BACKSTOP * sum(series(res, "generators-p", "backstop"))
    assert total == pytest.approx(best(case)[0], rel=1e-6)
    lines = {r["label"]: r["value"] for r in res["costBreakdown"]}
    assert lines["Transitions between plant configurations"] == pytest.approx(150.0)
    assert sum(lines.values()) == pytest.approx(total, rel=1e-4)


def test_results_of_one_configuration() -> None:
    case = Case({"cc": {"min": 40.0, "max": 160.0, "eta": 0.5}}, {(OFF, "cc"): {"cost": 900.0}, ("cc", OFF): {}}, [100.0, 0.0, 100.0], GAS, BACKSTOP, start=OFF)
    model = model_of(case)
    plant = _results(model, run(model))
    got = plant["configurations"]
    assert got["single"] and got["byConfiguration"][0]["hours"] == 2.0 and got["offHours"] == 1.0
    assert [t["count"] for t in got["transitions"]] == [2.0, 1.0] and got["transitionCost"] == 1800.0
    assert "commitmentCost" not in plant                                                               # the total of a plain plant stays as it was


def test_a_fuel_price_on_the_link_is_paid_on_the_fuel_burnt() -> None:
    """The gas bus has a free supply without a price of its own, so the fuel-costs module prices the Link: 30 per MWh of fuel, plus the O&M of the mode."""
    case = Case({"gt": {**SMALL, "vom": 3.0}, "cc": {**LARGE, "vom": 1.0}}, {**ALL_FREE, ("gt", "cc"): {"cost": 100.0}}, LOAD, 30.0, BACKSTOP, start="gt", vom=4.0)
    model = model_of(case)
    supply = next(g for g in model["generators"] if g["name"] == "ccgt_gas_supply")
    supply.update(carrier="pipe", marginal_cost=0.0)
    model["carriers"] = [{**c, **({"fuel_cost_thermal": 30.0} if c["name"] == "gas" else {})} for c in model["carriers"]] + [{"name": "pipe"}]
    model["RAGNAROK_VariableOM"] = [{"component": "Link", "name": "ccgt", "vom": 4.0}]
    n, objective, _ = solve(model, {"fuelCosts": {"enabled": True}})
    assert n.links_t.marginal_cost["ccgt"].iloc[0] == pytest.approx(30.0 + 4.0 * n.links.at["ccgt", "efficiency"])
    assert_allclose(objective, best(case)[0], rtol=1e-6)
    res = run(model, fuelCosts={"enabled": True})
    unit = next(u for u in res["fuelCosts"]["units"] if u["name"] == "ccgt")
    burnt, made = sum(series(res, "links-p0", "ccgt")), -sum(series(res, "links-p1", "ccgt"))
    assert unit["dispatchWeighted"]["fuel"] == pytest.approx(30.0 * burnt / made, rel=1e-4)


def test_a_fuel_contract_counts_the_fuel_once() -> None:
    """At most 300 MWh a year from the contract at 10 instead of 25: what is taken is 300 of what the plant burns, transitions included."""
    case = case_of(moves={**ALL_FREE, ("gt", "cc"): {"fuel": 30.0}})
    model = model_of(case)
    model["carriers"] = [{**c, **({"fuel_cost_thermal": 25.0} if c["name"] == "gas" else {})} for c in model["carriers"]]
    model["RAGNAROK_FuelContracts"] = [{"name": "LNG", "carrier": "gas", "quantity": 300.0 * 8760 / 8, "price": 10.0, "beyond": "spot"}]
    res = run(model, fuelCosts={"enabled": True})
    assert sum(series(res, "links-p0", "ccgt")) > 300
    print("CONTRACT", res["fuelContracts"], res["costBreakdown"])
    assert sum(r["value"] for r in res["costBreakdown"]) == pytest.approx(best(case)[0] - 300.0 * 15.0, rel=1e-4)
