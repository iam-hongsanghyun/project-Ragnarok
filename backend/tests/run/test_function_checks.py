"""The functions of the run core, each on one bus, one generator and one load for 24 hours (20 MW for twelve hours, then 80 MW).

One row of :data:`FUNCTIONS` is one function; a new one is one more row. The checks: 1 a run without it, 2 a required value that is missing stops the
submission and the dry run with the same error, 3 the required values are enough, 4 the result is that of the formula stated in the row, 5 a value of
Settings or of another sheet reaches the function that reads it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from linopy import Model as Problem
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.run.engine.results import run_pypsa
from backend.run.scenarios import presets
from backend.tests._component_checks import (
    COST,
    DAY,
    ENERGY,
    LOAD,
    NIGHT,
    SIZE,
    YEARS,
    Desk,
    Function,
    Rows,
    annuity,
    cases,
    check_formula,
    check_missing,
    check_required_only,
    cost,
    one_day,
    open_desk,
    series,
)

VOLL = 1000.0  # currency per MWh not served
SHED = {"enableLoadShedding": True, "loadSheddingCost": VOLL}


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


def price(result: dict[str, Any]) -> float:
    return float(result["nodalPriceSeries"][0]["values"]["b"])


# ── the models ───────────────────────────────────────────────────────────────


def _sizes(**more: Any) -> Rows:
    return one_day(generator={"p_nom": 0, "p_nom_extendable": True, "capital_cost": 100, **more})


def _overnight() -> Rows:
    return one_day(generator={"p_nom": 0, "p_nom_extendable": True, "overnight_cost": 5000, "discount_rate": 0.07})


def _two_periods() -> Rows:
    model = one_day()
    for i, row in enumerate(model["snapshots"]):
        row["period"] = 2030 if i < 12 else 2035
    return model


def _commitment(**more: Any) -> Rows:
    return one_day((0.0,) * 12 + (DAY,) * 12, {"committable": True, "p_min_pu": 0.3, **more})


def _two_hour_steps() -> Rows:
    """The generator may rise by 10 % of its size in an hour, and a row stands for two hours."""
    model = one_day((NIGHT,) * 6 + (DAY,) * 6)
    model["snapshots"] = [{"snapshot": f"2030-06-03 {2 * i:02d}:00:00", "objective": 2, "stores": 2, "generators": 2} for i in range(12)]
    model["loads-p_set"] = [{"snapshot": r["snapshot"], "l": NIGHT if i < 6 else DAY} for i, r in enumerate(model["snapshots"])]
    model["RAGNAROK_TimeUnits"] = [{"component": "generators", "name": "g", "attribute": "ramp_limit_up", "value": 0.1, "unit": "per_hour"}]
    return model


def _scenarios(**weights: float) -> list[dict[str, Any]]:
    """Scenarios of one marginal cost each: 10 for the first, 30 for the second."""
    return [{"name": n, "weight": w, "overrides": [{"sheet": "generators", "attribute": "marginal_cost", "scopeType": "all", "operation": "set", "value": 10 + 20 * i}]}
            for i, (n, w) in enumerate(weights.items())]


TWO = {"enabled": True, "scenarios": _scenarios(low=0.4, high=0.6)}
HALVES = {"enabled": True, "horizonHours": 12, "overlapHours": 0}

# ── the formulas ─────────────────────────────────────────────────────────────


def _dispatch(r: dict[str, Any]) -> None:
    """cost = sum over t of c * L[t]."""
    assert_allclose(cost(r), COST * ENERGY, rtol=1e-9)


def _rolling(r: dict[str, Any]) -> None:
    """24 h in windows of 12 h are two windows; without storage or a limit over time they give the cost of one solve."""
    _dispatch(r)
    assert [w["acceptedCount"] for w in r["rolling"]["windows"]] == [12, 12]


def _ramp(r: dict[str, Any]) -> None:
    """p[t] <= p[t-1] + R * P with R = 0.25 per hour and P = 100 MW: 20, 45, 70, 80; what is missing to 80 MW is not served."""
    p = [*LOAD[:12], 45, 70, *LOAD[14:]]
    assert_allclose(series(r, "generators-p", "g"), p, rtol=1e-6)
    assert_allclose(cost(r), COST * sum(p) + VOLL * (ENERGY - sum(p)), rtol=1e-6)


def _time_units(r: dict[str, Any]) -> None:
    """R per row = 0.1 per hour * 2 h = 0.2: 20, 40, 60, 80 MW."""
    assert_allclose(series(r, "generators-p", "g"), [20] * 6 + [40, 60, 80, 80, 80, 80], rtol=1e-6)


def _starts(r: dict[str, Any]) -> None:
    """Off at zero load (it cannot run below 30 MW), so it starts once: cost = c * E + 1 * start-up cost."""
    assert r["commitment"]["totals"]["starts"] == 1
    assert_allclose(cost(r), COST * 12 * DAY + 500, rtol=1e-9)


def _stochastic(r: dict[str, Any]) -> None:
    """The cost of scenario s is c[s] * E with c = 10 and 30."""
    assert_allclose([s["totalOperatingCost"] for s in r["stochastic"]["scenarios"]], [10 * ENERGY, 30 * ENERGY], rtol=1e-9)
    assert [s["weight"] for s in r["stochastic"]["scenarios"]] == [0.4, 0.6]


def _cvar(r: dict[str, Any]) -> None:
    """Objective (1 - w) * E[C] + w * CVaR(a). With a = 0.5 the dear scenario (weight 0.6) alone fills the worst half, so its cost counts
    (1 - w) * 0.6 + w * 1 = 0.7 at w = 0.25, and one MWh in it is worth 0.7 / 0.6 * 30 = 35."""
    assert_allclose(price(r), ((1 - 0.25) * 0.6 + 0.25) / 0.6 * 30, rtol=1e-6)


def _mga(r: dict[str, Any]) -> None:
    """Least cost C = K * 80 + c * E; the largest size at (1 + s) * C is 80 + s * C / K."""
    least = 100 * DAY + COST * ENERGY
    found = {a["sense"]: a["capacityByCarrier"]["gas"] for a in r["nearOptimal"]["alternatives"]}
    assert_allclose(r["nearOptimal"]["optimum"]["cost"], least, rtol=1e-9)
    assert_allclose([found["min"], found["max"]], [DAY, DAY + 0.05 * least / 100], rtol=1e-6)


@pytest.mark.parametrize("more", [{}, {"directions": [{"gas": 1}]}], ids=["least and most", "direction"])
def test_4_the_alternatives_hand_the_solver_only_its_own_options(monkeypatch: pytest.MonkeyPatch, more: dict[str, Any]) -> None:
    """What a solve is given is what linopy takes or an option of HiGHS; an argument of the model among them is one that HiGHS does not know."""
    given: list[dict[str, Any]] = []
    real = Problem.solve
    monkeypatch.setattr(Problem, "solve", lambda self, *a, **k: (given.append(k), real(self, *a, **k))[1])
    found = run_pypsa(_sizes(), {}, {"mgaConfig": {"enabled": True, "slack": 0.05, **more}})
    assert len(given) >= 2 and found["nearOptimal"]["alternatives"]
    assert not [k for k in given if "include_objective_constant" in {**k, **(k.get("solver_options") or {})}]


def _pathway(r: dict[str, Any]) -> None:
    """cost = sum over p of w[p] * c * E[p], with w = 2 and 3."""
    assert_allclose(cost(r), 2 * COST * 12 * NIGHT + 3 * COST * 12 * DAY, rtol=1e-9)


def _annuity(r: dict[str, Any]) -> None:
    """cost = K * a(r, n) * (24 / 8760) * P + c * E, with K = 5000, r = 7 % and n = 20 years."""
    assert_allclose(cost(r), 5000 * annuity(0.07, 20) * YEARS * DAY + COST * ENERGY, rtol=1e-6)


def _shedding(r: dict[str, Any]) -> None:
    """60 MW serve 80 MW: cost = c * (E - 12 * 20) + VOLL * 12 * 20."""
    assert_allclose(cost(r), COST * (ENERGY - 240) + VOLL * 240, rtol=1e-9)


def _maintenance(r: dict[str, Any]) -> None:
    """One event of 3 h that takes the unit out whole, in the hours of least load: 3 * 20 MWh are not served."""
    assert r["maintenance"]["units"][0]["hoursInMaintenance"] == 3
    assert_allclose(cost(r), COST * (ENERGY - 60) + VOLL * 60, rtol=1e-6)


def _sampling(r: dict[str, Any]) -> None:
    """Two blocks of 6 h stand for 24 h: the weight of a row is 24 / 12 = 2, and the energy is that of the day."""
    assert (r["runMeta"]["snapshotCount"], r["runMeta"]["snapshotWeight"]) == (12, 2)
    _dispatch(r)


def _reserve(r: dict[str, Any]) -> None:
    """p + R <= 90 MW with R = 25 % of the load, 20 MW by day: 70 MW are served and 12 * 10 MWh are not."""
    assert_allclose(series(r, "generators-p", "g"), [NIGHT] * 12 + [90 - 0.25 * DAY] * 12, rtol=1e-6)
    assert_allclose(cost(r), COST * (ENERGY - 120) + VOLL * 120, rtol=1e-6)


def _day_ahead(r: dict[str, Any]) -> None:
    """With forecast errors real time still serves the actual load, so its cost is c * E, and the plan costs c times the forecast energy."""
    assert_allclose(cost(r), COST * ENERGY, rtol=1e-6)
    forecast = r["dayAhead"]["forecast"]["load"]
    assert forecast["forecastMwh"] != forecast["actualMwh"]
    assert_allclose(r["dayAhead"]["cost"]["dayAhead"], COST * forecast["forecastMwh"], rtol=1e-4)


def _window(r: dict[str, Any]) -> None:
    """Rows 6 to 18: 6 h of 20 MW and 6 h of 80 MW."""
    assert_allclose(cost(r), COST * 6 * (NIGHT + DAY), rtol=1e-9)


def _carbon(r: dict[str, Any]) -> None:
    """price = c + pi * e / eta = 10 + 30 * 0.2 / 0.5 = 22."""
    assert_allclose(price(r), COST + 30 * 0.2 / 0.5, rtol=1e-9)


def _two_stage(r: dict[str, Any]) -> None:
    """The size of the first stage is the peak, and the second one dispatches it: cost = K * 80 + c * E."""
    assert_allclose(cost(r), 100 * DAY + COST * ENERGY, rtol=1e-9)


def _cell(r: dict[str, Any]) -> None:
    """The cell of the scenario takes the place of that of the sheet: cost = 25 * E."""
    assert_allclose(cost(r), 25 * ENERGY, rtol=1e-9)


def _relaxed(r: dict[str, Any]) -> None:
    """As an LP the unit is on for the share p / P of itself: it starts 0.8 units, cost = c * E + 0.8 * start-up cost."""
    assert_allclose(cost(r), COST * 12 * DAY + 0.8 * 500, rtol=1e-6)


FUNCTIONS: dict[str, Function] = {
    "dispatch": Function(one_day, formula=_dispatch),
    "run window": Function(one_day, {"snapshotStart": 6, "snapshotEnd": 18}, formula=_window),
    "rolling horizon": Function(one_day, {"rollingConfig": HALVES}, {
        "rollingConfig.horizonHours": ("rollingConfig.horizonHours", "Rolling horizon"), "rollingConfig.overlapHours": ("rollingConfig.overlapHours", "Rolling horizon")}, _rolling),
    "ramp limits": Function(one_day, {"rampConfig": {"enabled": True, "rampLimitUp": 0.25, "rampLimitDown": 0.25}, **SHED}, {
        "rampConfig.rampLimitUp": ("rampLimitUp", "upward ramp limit", "Ramp-rate limits", "RAGNAROK_TimeUnits"),
        "rampConfig.rampLimitDown": ("rampLimitDown", "downward ramp limit", "Ramp-rate limits", "RAGNAROK_TimeUnits")}, _ramp),
    "time units": Function(_two_hour_steps, SHED, formula=_time_units),
    "unit commitment": Function(_commitment, formula=_starts, full_model=lambda: _commitment(start_up_cost=500)),
    "force LP": Function(_commitment, {"forceLp": True}, formula=_relaxed, full_model=lambda: _commitment(start_up_cost=500)),
    "operating reserve": Function(lambda: one_day(generator={"p_nom": 90}), {"reserveConfig": {"enabled": True, "requirementType": "fraction", "fraction": 0.25}, **SHED}, {
        "reserveConfig.fraction": ("reserveConfig.fraction", "Operating reserve")}, _reserve),
    "fixed reserve": Function(lambda: one_day(generator={"p_nom": 90}), {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 20}, **SHED}, {
        "reserveConfig.requirementMw": ("requirementMw", "Operating reserve")}, _reserve),
    "stochastic": Function(one_day, {"stochasticConfig": TWO}, {
        "stochasticConfig.scenarios.0.weight": ("scenario 'low'", "weight"), "stochasticConfig.scenarios.1.name": ("name",),
        "stochasticConfig.scenarios.0.overrides.0.value": ("scenario 'low'", "generators.marginal_cost", "value")}, _stochastic),
    "CVaR": Function(one_day, {"stochasticConfig": TWO, "riskPreference": {"alpha": 0.5, "omega": 0.25}}, {
        "riskPreference.alpha": ("alpha", "Risk (CVaR)"), "riskPreference.omega": ("omega", "Risk (CVaR)")}, _cvar),
    "near-optimal": Function(_sizes, {"mgaConfig": {"enabled": True, "slack": 0.05}}, {"mgaConfig.slack": ("mgaConfig.slack", "Near-optimal (MGA)")}, _mga),
    "pathway": Function(_two_periods, {"pathwayConfig": {"enabled": True, "periods": [{"period": 2030}, {"period": 2035}]}}, {
        "pathwayConfig.periods.0.period": ("Investment periods", "row 1", "period")}, _pathway,
        {"pathwayConfig": {"periods": [{"period": 2030, "objectiveWeight": 2}, {"period": 2035, "objectiveWeight": 3}]}}),
    "annuity": Function(_overnight, {}, {"generators[0].discount_rate": ("discount_rate", "overnight_cost", "g")}, _annuity,
                        full_model=lambda: {**_overnight(), "generators": [{**_overnight()["generators"][0], "lifetime": 20}]}),
    "load shedding": Function(lambda: one_day(generator={"p_nom": 60}), {"enableLoadShedding": True}, formula=_shedding, full=SHED),
    "maintenance": Function(lambda: one_day(generator={"maintainable": True, "maintenance_duration": 3, "maintenance_events": 1}), SHED, formula=_maintenance,
                            full_model=lambda: one_day(generator={"maintainable": True, "maintenance_duration": 3, "maintenance_events": 1, "maintenance_pu": 1})),
    "sampled blocks": Function(one_day, {"samplingConfig": {"enabled": True, "mode": "count", "blockSize": 6, "blockCount": 2}}, {
        f"samplingConfig.{k}": (f"samplingConfig.{k}", "Sampled blocks") for k in ("mode", "blockSize", "blockCount")}, _sampling),
    "day-ahead": Function(one_day, {"rollingConfig": HALVES, "dayAheadConfig": {"enabled": True, "loadErrorPct": 5, "errorPersistence": 0, "errorCorrelation": 0}}, {
        "dayAheadConfig.errorPersistence": ("errorPersistence", "Day-ahead and real time"), "dayAheadConfig.errorCorrelation": ("errorCorrelation", "Day-ahead and real time")},
        _day_ahead),
    "carbon cost": Function(lambda: one_day(generator={"efficiency": 0.5}, carriers=[{"name": "AC"}, {"name": "gas", "co2_emissions": 0.2}])),
    "scenario cell": Function(one_day, {"modelOverrides": [{"sheet": "generators", "name": "g", "column": "marginal_cost", "value": 25}]}, formula=_cell),
    "two-stage solve": Function(_sizes, {"twoStage": True}, formula=_two_stage),
}
BLOCKS = {key.split(".")[0] for f in FUNCTIONS.values() for key in f.options} & set(presets.config_blocks())


# ── the checks ───────────────────────────────────────────────────────────────


def test_1_the_core_solves_with_no_module_registered() -> None:
    """The host with an empty registry: nothing asks for an input of a module, and the result is c * E."""
    with mh.isolated(empty=True):
        result = run_pypsa(one_day(), {}, {})
    _dispatch(result)
    assert not set(result) & set(mh.declared_payload_keys())


def test_1_a_function_that_is_off_asks_for_nothing(desk: Desk) -> None:
    off = {name: {**presets.config_blocks()[name][0](), "enabled": False} for name in BLOCKS}
    desk.store(one_day())
    assert desk.dry_run(off).status_code == 200
    _dispatch(desk.solve(off))


@pytest.mark.parametrize(("name", "field"), cases(FUNCTIONS))
def test_2_a_missing_value_stops_both_ways_with_the_same_error(desk: Desk, name: str, field: str) -> None:
    check_missing(desk, FUNCTIONS[name], field)


@pytest.mark.parametrize("name", FUNCTIONS)
def test_3_the_required_values_are_enough(desk: Desk, name: str) -> None:
    assert cost(check_required_only(desk, FUNCTIONS[name])) > 0


@pytest.mark.parametrize("name", [n for n, f in FUNCTIONS.items() if f.formula])
def test_4_the_result_is_that_of_the_formula(desk: Desk, name: str) -> None:
    check_formula(desk, FUNCTIONS[name])


# ── 5 linked values ──────────────────────────────────────────────────────────


def _emitting() -> Rows:
    return one_day(generator={"efficiency": 0.5}, carriers=[{"name": "AC"}, {"name": "gas", "co2_emissions": 0.2}])


def test_5_the_carbon_price_of_settings_and_the_factor_of_the_carrier(desk: Desk) -> None:
    desk.store(_emitting(), {"carbonPrice": 30})
    _carbon(desk.solve())
    desk.settings(carbonPrice=60)
    assert_allclose(price(desk.solve()), COST + 60 * 0.2 / 0.5, rtol=1e-9)
    desk.store({**_emitting(), "carriers": [{"name": "AC"}, {"name": "gas", "co2_emissions": 0.3}]}, {"carbonPrice": 60})
    assert_allclose(price(desk.solve()), COST + 60 * 0.3 / 0.5, rtol=1e-9)


@pytest.mark.parametrize("voll", [700.0, 1400.0])
def test_5_the_lost_load_of_settings(desk: Desk, voll: float) -> None:
    desk.store(one_day(generator={"p_nom": 60}), {"loadShedding": True, "loadSheddingCost": voll})
    assert_allclose(cost(desk.solve()), COST * (ENERGY - 240) + voll * 240, rtol=1e-9)


def test_5_the_window_and_the_rolling_horizon_of_settings(desk: Desk) -> None:
    desk.store(one_day(), {"rolling": True, "rollingWindowHours": 12, "rollingOverlapHours": 0})
    _rolling(desk.solve())
    desk.settings(rollingWindowHours=8)
    assert len(desk.solve()["rolling"]["windows"]) == 3


@pytest.mark.parametrize("size", [100.0, 200.0])
def test_5_the_ramp_follows_the_size_of_the_unit(desk: Desk, size: float) -> None:
    desk.store(one_day(generator={"p_nom": size}))
    p = series(desk.solve(FUNCTIONS["ramp limits"].options), "generators-p", "g")
    assert_allclose(p[12], min(NIGHT + 0.25 * size, DAY), rtol=1e-6)
    assert SIZE == 100


# ── a flow: boxes that change the model and solve it ─────────────────────────


def _flow(value: float | None = 25, column: str = "marginal_cost", years: list[int] | None = None) -> dict[str, Any]:
    loop = [{"id": "years", "name": "Loop", "kind": "loop", "loop": {"mode": "years", "years": years}}] if years is not None else []
    box = {"groupId": "years" if loop else "all", "params": {}}
    change = {"sheet": "generators", "column": column, "op": "set", "value": value}
    return {"name": "F", "groups": [{"id": "all", "name": "All", "kind": "group"}, *loop], "nodes": [
        {**box, "id": "base", "name": "Base", "kind": "base", "groupId": "all"},
        {**box, "id": "edit", "name": "Edit", "kind": "edit", "parentId": "base", "params": {"adjustments": [change]}},
        {**box, "id": "solve", "name": "Solve", "kind": "solve", "parentId": "edit"}]}


@pytest.mark.parametrize(("flow", "words"), [(_flow(years=[]), ("Loop", "years of the loop")), (_flow(value=None), ("Edit", "value", "Box editor"))], ids=["years", "value"])
def test_2_a_flow_asks_for_its_inputs(desk: Desk, flow: dict[str, Any], words: tuple[str, ...]) -> None:
    desk.store(one_day())
    assert desk.client.put("/api/flow", json={"sessionId": "checks", "flow": flow}).status_code == 200
    run, dry = desk.post("/api/flow/run"), desk.post("/api/flow/run", dryRun=True)
    assert (run.status_code, dry.status_code) == (400, 400) and run.json() == dry.json() and not desk.sent
    assert all(w in dry.json()["detail"] for w in words), dry.text


def test_2_a_solve_box_is_checked_as_a_submitted_run(desk: Desk) -> None:
    """An overnight cost without a discount rate, entered by a box, stops at the box and not in the queue."""
    desk.store(one_day())
    desk.client.put("/api/flow", json={"sessionId": "checks", "flow": _flow(5000, "overnight_cost")})

    dry, run = desk.post("/api/flow/run", force=True, dryRun=True), desk.post("/api/flow/run", force=True)
    assert dry.status_code == run.status_code == 400, (dry.status_code, run.status_code, dry.text[:300])
    assert dry.json()["detail"] == run.json()["detail"] and "discount_rate" in str(dry.json()["detail"]) and not desk.sent


def test_4_a_flow_solves_the_changed_model_with_the_settings_of_the_project(desk: Desk) -> None:
    """cost = 25 * (E - 240) + VOLL * 240, with the 25 of the box and the lost load of Settings."""
    desk.store(one_day(generator={"p_nom": 60}), {"loadShedding": True, "loadSheddingCost": 700})
    desk.client.put("/api/flow", json={"sessionId": "checks", "flow": _flow()})
    assert desk.post("/api/flow/run").status_code == 200
    sent = desk.sent[-1]
    assert_allclose(cost(run_pypsa(sent.model, sent.scenario or {}, sent.options or {})), 25 * (ENERGY - 240) + 700 * 240, rtol=1e-9)


# ── a wrong run option is refused, the same by a dry run and a submission ────


def _refused(desk: Desk, options: dict[str, Any], *words: str) -> None:
    dry, run = desk.dry_run(options), desk.submit(options)
    assert dry.status_code == run.status_code == 400 and not desk.sent, (dry.text[:300], run.text[:300])
    for said in (dry.json()["detail"], run.json()["detail"]):
        assert all(w in str(said) for w in words), said


def test_2_a_text_for_a_number_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"rollingConfig": {"enabled": True, "horizonHours": 12, "overlapHours": "abc"}}, "overlapHours", "'abc'", "no number")


def test_2_an_option_that_does_not_exist_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"snapshotStrat": 3}, "snapshotStrat")


def test_2_a_window_after_the_last_snapshot_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"snapshotStart": 30, "snapshotEnd": 40}, "snapshotStart", "24 snapshots")


def test_5_a_window_that_runs_past_the_model_says_so(desk: Desk) -> None:
    desk.store(one_day())
    assert any("asked for 400 snapshots" in n for n in desk.solve({"snapshotStart": 0, "snapshotEnd": 400})["narrative"])


def test_2_an_overlap_as_long_as_the_window_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"rollingConfig": {"enabled": True, "horizonHours": 12, "overlapHours": 200}}, "overlap")


def test_2_a_scenario_override_of_a_column_that_does_not_exist_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"modelOverrides": [{"sheet": "generators", "name": "g", "column": "marginal_cst", "value": 5}]}, "modelOverrides[0]", "marginal_cst")


def test_2_a_scenario_override_with_a_text_for_a_number_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"modelOverrides": [{"sheet": "generators", "name": "g", "column": "marginal_cost", "value": "abc"}]}, "g.marginal_cost", "'abc'")


def test_2_a_stochastic_run_with_one_name_twice_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"stochasticConfig": {"enabled": True, "scenarios": [{"name": "a", "weight": 0.5}, {"name": "a", "weight": 0.5}]}}, "a is there more than once")


def test_2_a_solver_option_that_the_solver_does_not_take_is_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"solverOptions": {"no_such_option": 1, "mip_rel_gap": "abc"}}, "no_such_option", "mip_rel_gap does not take 'abc'")


def test_2_solver_options_that_are_a_list_are_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"solverOptions": [1]}, "solverOptions")


def test_3_a_blank_lost_load_value_is_that_of_settings(desk: Desk) -> None:
    desk.store(one_day(generator={"p_nom": 60}), {"loadSheddingCost": 700})
    assert_allclose(cost(desk.solve({"enableLoadShedding": True, "loadSheddingCost": ""})), COST * (ENERGY - 240) + 700 * 240, rtol=1e-9)


def test_2_losses_with_a_field_of_the_other_mode_are_refused(desk: Desk) -> None:
    desk.store(one_day())
    _refused(desk, {"transmissionLosses": {"mode": "secants", "segments": 3}}, "transmissionLosses.segments", "secants")


def test_2_a_text_in_a_number_cell_of_the_model_is_refused(desk: Desk) -> None:
    """The run took PyPSA's default, 0 MW, for it."""
    desk.store(one_day(generator={"p_nom": "12,5"}))
    _refused(desk, {}, "generators.p_nom", "'12,5'", "not a number")
    day = one_day(generator={"p_nom": "1_000"})  # float() reads it, pandas does not
    day["loads-p_set"][3]["l"] = "\u00a05"
    desk.store(day)
    _refused(desk, {}, "generators.p_nom", "'1_000'", "loads-p_set")


def test_2_a_blank_hour_of_demand_is_refused_before_the_queue(desk: Desk) -> None:
    day = one_day()
    day["loads-p_set"][3]["l"] = ""
    desk.store(day)
    _refused(desk, {}, "loads-p_set", "1 of 24 snapshots")


def test_2_a_time_limit_of_a_unit_that_is_not_there_is_refused_before_the_queue(desk: Desk) -> None:
    desk.store(one_day() | {"RAGNAROK_TimeUnits": [{"component": "generators", "name": "zz", "attribute": "min_up_time", "value": 2, "unit": "hours"}]})
    said = desk.submit()
    assert said.status_code == 400 and "generators.zz" in said.json()["detail"], said.text


def test_4_time_steps_that_are_no_dates_keep_their_labels() -> None:
    model = one_day() | {"snapshots": [{"snapshot": "0"}, {"snapshot": "first"}]}
    model.pop("loads-p_set", None)
    model["loads"][0]["p_set"] = 1.0
    assert [row["timestamp"] for row in run_pypsa(model, {}, {})["dispatchSeries"]] == ["0", "first"]
