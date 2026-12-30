"""The five function checks of the stages of a market: day-ahead and real time, scenarios, the chain LT / PASA / MT / ST, and the stages of the market simulation.

One bus, 24 hours, one or two generators, one pass of every stage. A chain needs a day in the middle of the run, because its plans have one point per day: those cases
run from noon to noon, in two windows of 12 h. Each formula is in the docstring of its test.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.exchange import Tables
from backend.app.hook_registry import module_hooks as mh
from backend.app.session import model_store, session_store
from backend.market.structure.stages.chain import definition, runner, settings
from backend.market.structure.stages.chain import routes as chain_routes
from backend.results.results.history import run_store
from backend.run.engine import day_ahead
from backend.run.engine.results import run_pypsa
from backend.run.queue import submit
from backend.tests._market_checks import (  # noqa: F401
    COST,
    ETA,
    HOURS,
    LOAD,
    RATE,
    SHED,
    STAMPS,
    VOLL,
    Function,
    Run,
    _payload,
    check_stops,
    dry_run,
    made,
    model,
    no_solve,
    price,
    refused,
    rows,
    run,
    series,
    without_module,
)
from backend.tests._market_run_checks import (  # noqa: F401
    DAY,
    LT,
    OFF,
    OUTLOOK,
    SETTINGS,
    YEAR,
    MarketFunction,
    cells,
    check,
    invests,
    play,
    project,
    server,
    words,
)
from backend.tests._market_run_checks import check_stops as check_market_stops
from backend.tests._market_run_checks import refused as start_refused

RTOL = 1e-6
P = "RAGNAROK_Sim"
MWH = float(LOAD.sum())
FIRST, LAST = LOAD[:12], LOAD[12:]  # 546 and 690 MWh
WINDOWS = {"rollingConfig": {"horizonHours": 12, "overlapHours": 0}}
CHAIN = "chain settings"


def annuity(rate: float, years: float) -> float:
    """a = r / (1 - (1 + r)^-N), 1/yr."""
    return rate / (1 - (1 + rate) ** -years)


# ── day-ahead and scenarios ──────────────────────────────────────────────────

ROLLING = {**SHED, "rollingConfig": {"enabled": True, "horizonHours": HOURS, "overlapHours": 0}}
#: Coal is cheap and slow: once on it makes at least 24 MW, and it stays on for 6 h.
SLOW = {"carriers": [{"name": "gas"}, {"name": "coal"}], "generators": [
    {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 60.0, "marginal_cost": 10.0, "p_min_pu": 0.4, "committable": True, "min_up_time": 6, "up_time_before": 0},
    {"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 50.0}]}
DAY_AHEAD_BLANKS = ("intervalHours", "lookaheadHours", "loadErrorPct", "windErrorPct", "solarErrorPct", "carrierErrorPct", "seed", "knownHours", "slowMinUpHours", "reserveHeldPct",
                    "storageBandPct", "outages", "pricing", "errorPersistence", "errorCorrelation")
LOW = {"sheet": "generators", "attribute": "marginal_cost", "scopeType": "name", "scopeValue": "g", "operation": "set", "value": 15.0}
DEAR = {"sheet": "generators", "attribute": "marginal_cost", "operation": "multiply", "value": 2.0}
SCENARIOS = {"enabled": True, "scenarios": [{"name": "low", "weight": 0.25, "overrides": [LOW]}, {"name": "high", "weight": 0.75, "overrides": [DEAR]}]}
ORDINARY = [
    Function("day-ahead", sheets=SLOW, options={**ROLLING, "dayAheadConfig": {"enabled": True}}, blank={"options.dayAheadConfig": DAY_AHEAD_BLANKS}),
    Function("day-ahead forecast error", sheets=SLOW, options={**ROLLING, "dayAheadConfig": {"enabled": True, "loadErrorPct": 5.0, "errorPersistence": 0.0, "errorCorrelation": 0.0}},
             blank={"options.dayAheadConfig": tuple(k for k in DAY_AHEAD_BLANKS if k not in ("loadErrorPct", "errorPersistence", "errorCorrelation"))},
             missing={"options.dayAheadConfig.errorPersistence": "dayAheadConfig.errorPersistence", "options.dayAheadConfig.errorCorrelation": "dayAheadConfig.errorCorrelation"},
             where="Market > Day-ahead > Day-ahead and real time"),
    Function("stochastic", options={**SHED, "stochasticConfig": SCENARIOS},
             blank={"options.stochasticConfig.scenarios.1.overrides.0": ("scopeType", "scopeValue")},
             missing={"options.stochasticConfig.scenarios.0.name": "every scenario needs a name", "options.stochasticConfig.scenarios.0.weight": "a weight above 0",
                      "options.stochasticConfig.scenarios.1.overrides.0.sheet": "needs a sheet", "options.stochasticConfig.scenarios.1.overrides.0.attribute": "an attribute",
                      "options.stochasticConfig.scenarios.1.overrides.0.value": "a number as value"},
             where="Market > Horizon > Stochastic"),
]
ORDINARY_OF = {f.name: f for f in ORDINARY}

# ── the chain ────────────────────────────────────────────────────────────────

NOON = [t.isoformat() for t in pd.date_range("2030-01-01T12:00", periods=HOURS, freq="h")]
MIDNIGHT, END = "2030-01-02T00:00:00", "2030-01-02T12:00:00"


def noon(*units: dict[str, Any], **sheets: Any) -> dict[str, Any]:
    """Sheets of a run from noon to noon. ``h`` costs 30 in the first window and 90 in the second, so what is scarce is worth saving for the second."""
    return {
        "carriers": [{"name": "gas"}, {"name": "water"}], "snapshots": [{"snapshot": s} for s in NOON],
        "generators": [*units, {"name": "h", "bus": "b", "carrier": "gas", "p_nom": 100.0}],
        "generators-marginal_cost": [{"snapshot": s, "h": 30.0 if i < 12 else 90.0} for i, s in enumerate(NOON)],
        "loads-p_set": [{"snapshot": s, "L": mw} for s, mw in zip(NOON, LOAD.tolist(), strict=True)], **sheets}


def limited(most: float = 500.0) -> dict[str, Any]:
    return noon({"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": COST, "e_sum_max": most})


def lake(**sheets: Any) -> dict[str, Any]:
    """120 MWh flow in before midnight and none after it."""
    return noon(storage_units=[{"name": "R", "bus": "b", "carrier": "water", "p_nom": 100.0, "max_hours": 48.0, "p_min_pu": 0.0, "state_of_charge_initial": 0.0,
                                "cyclic_state_of_charge": False}],
                **{"storage_units-inflow": [{"snapshot": s, "R": 10.0 if i < 12 else 0.0} for i, s in enumerate(NOON)]}, **sheets)


def chained(**stated: Any) -> dict[str, Any]:
    """Options of a chain with steps of 1 h in LT and MT, where the starting values are 4 h and 3 h."""
    return {**SHED, **WINDOWS, "chainRun": definition.standard(), "chainSettings": {"stepHours": 1, "ltStepHours": 1, **stated}}


def _two(**first: Any) -> list[dict[str, Any]]:
    return [{"name": n, "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": c} | (first if n == "g" else {}) for n, c in (("g", COST), ("h", 30.0))]


INFLOWS = "RAGNAROK_InflowScenarios"
TWO_INFLOWS = {INFLOWS: [{"name": "dry", "factor": 0.5}, {"name": "normal"}]}
EXTENDABLE = {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 10.0}
NAMED = {f"sheets.{INFLOWS}.0.name": f"column name of the sheet {INFLOWS}"}
_KNOWN = [s.key for s in settings.SPECS]


def _function(name: str, stated: dict[str, Any] | None = None, columns: dict[str, tuple[str, ...]] | None = None, **more: Any) -> Function:
    """A function of the chain. Check 3 leaves every other chain setting empty, and the ``columns`` of its sheets."""
    options = chained(**(stated or {}))
    return Function(name, options=options, blank={"options.chainSettings": tuple(k for k in _KNOWN if k not in options["chainSettings"]), **(columns or {})}, **more)


CHAINS = [
    _function("chain plan of a yearly limit", sheets=limited()),
    _function("chain plan of a storage", sheets=lake()),
    _function("chain prices in the place of levels", {"method": "price"}, sheets=lake()),
    _function("chain capacities of LT", unit=EXTENDABLE),
    _function("chain reliability target", {"ltStepHours": 4, "adequacyLoop": "on", "loleTarget": 1.0, "loleSamples": 1}, unit=EXTENDABLE | {"forced_outage_rate": 0.0, "mean_time_to_repair": 1.0},
              missing={"options.chainSettings.loleTarget": "loleTarget"}, where=CHAIN),
    _function("chain reliability target in energy", {"ltStepHours": 4, "adequacyLoop": "on", "reliabilityMeasure": "eue", "eueTarget": 1.0, "loleSamples": 1},
              unit=EXTENDABLE | {"forced_outage_rate": 0.0, "mean_time_to_repair": 1.0}, missing={"options.chainSettings.eueTarget": "eueTarget"}, where=CHAIN),
    _function("chain maintenance dates of PASA", sheets={"generators": _two(maintainable=True, maintenance_duration=24)},
              columns={"sheets.generators.0": ("maintenance_events", "maintenance_pu", "maintenance_source")}),
    _function("chain outages as a mean loss", {"outages": "average"}, sheets={"generators": _two(forced_outage_rate=0.4, mean_time_to_repair=2.0)},
              columns={"sheets.generators.0": ("partial_outage_rate", "partial_outage_capacity_pu", "partial_outage_repair_hours", "outage_unit_mw")},
              missing={"sheets.generators.0.forced_outage_rate": "forced_outage_rate is blank", "sheets.generators.0.mean_time_to_repair": "mean_time_to_repair is blank"}, where="sheet generators"),
    _function("chain outages as samples", {"outages": "samples", "outageSamples": 1}, sheets={"generators": _two(forced_outage_rate=0.4, mean_time_to_repair=2.0)},
              missing={"sheets.generators.0.forced_outage_rate": "forced_outage_rate is blank", "sheets.generators.0.mean_time_to_repair": "mean_time_to_repair is blank"}, where="sheet generators"),
    _function("chain inflow scenarios", {"method": "hard", "inflowScenarios": "on"}, sheets=lake(**TWO_INFLOWS),
              columns={f"sheets.{INFLOWS}.1": ("factor", "source", "year", "probability")}, missing=NAMED | {f"sheets.{INFLOWS}": INFLOWS}, where=INFLOWS),
    _function("chain value of water (SDDP)", {"inflowScenarios": "sddp", "sddpStageHours": 12}, sheets=lake(**TWO_INFLOWS),
              columns={f"sheets.{INFLOWS}.1": ("factor", "source", "year", "probability")}, missing=NAMED | {f"sheets.{INFLOWS}": INFLOWS}, where=INFLOWS),
    _function("chain plan made again", {"method": "hard", "mtUpdate": "every", "mtUpdateWindows": 1}, sheets=limited()),
]
CHAIN_OF = {f.name: f for f in CHAINS}


@pytest.fixture(autouse=True)
def _own_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stages of a chain are kept as runs of their own."""
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")


def chain(given: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> tuple[Run, dict[str, Any]]:
    """The chain as the queue takes it and its worker solves it: ``(result of ST, what the run says of its stages)``."""
    asked = submit._resolve_payload_model(_payload(given, scenario, options))
    submit._refuse_invalid_model(asked)
    _, used, result, _ = runner.solve(run_pypsa, asked.model, asked.scenario, asked.options)
    return result, used["chainRun"]


def chain_of(name: str) -> tuple[Run, dict[str, Any]]:
    given, options = CHAIN_OF[name].without()
    return chain(*given, **options)


def planned(said: dict[str, Any]) -> dict[str, float]:
    """The plan MT made: time -> value."""
    return {r["time"]: r["value"] for r in run_store.get_run(said["mtRun"])["result"]["chainPlan"]["rows"]}


def halves(values: np.ndarray) -> list[float]:
    """MWh before and after midnight."""
    return [float(values[:12].sum()), float(values[12:].sum())]


# ── check 1: without the module ──────────────────────────────────────────────


@pytest.mark.parametrize("module", ["day_ahead", "stochastic", "chain"])
def test_the_model_runs_without_the_module(module: str) -> None:
    for given in (lambda: run(model()), lambda: dry_run(model())):
        given()
    with without_module(module):
        np.testing.assert_allclose(made(run(model())), LOAD, rtol=RTOL)
        assert dry_run(model())


def test_the_core_runs_with_no_module_of_the_market_and_the_policy() -> None:
    """Every hook that comes from ``backend/market`` is away at once."""
    ours = {h.module for kind in mh.registered() for h in mh.hooks(kind) if h.fn.__module__.startswith("backend.market.")}
    assert {"fuel-costs", "reserves", "capacity_market", "carbon-pricing", "constraints", "annual-budgets", "stochastic", "day_ahead", "chain"} <= ours
    with without_module(*ours):
        assert dry_run(model())
        result = run(model())
    np.testing.assert_allclose(made(result), LOAD, rtol=RTOL)
    np.testing.assert_allclose(price(result), COST, rtol=RTOL)


# ── check 2: a required value is missing ─────────────────────────────────────


@pytest.mark.parametrize(("function", "path", "said"), rows([*ORDINARY, *CHAINS]))
def test_a_missing_value_stops_the_run_and_its_dry_run(no_solve: None, function: Function, path: str, said: str) -> None:  # noqa: F811
    check_stops(function, path, said)


@pytest.mark.parametrize(("function", "path", "said"), rows(CHAINS))
def test_the_preview_of_a_chain_says_the_same(no_solve: None, function: Function, path: str, said: str) -> None:  # noqa: F811
    (given, scenario), options = function.without(path)
    model_store.save_model("default", copy.deepcopy(given), filename="case.xlsx", scenario_name="")
    body = {"snapshotStart": 0, "snapshotCount": HOURS, **{k: v for k, v in options.items() if k != "chainRun"}}
    seen = chain_routes.chain_preview(chain_routes.PreviewBody(definition=options["chainRun"], scenario={"discountRate": RATE, **scenario}, options=body))
    assert not seen["canRun"] and seen["problem"] == refused(run, given, scenario, **options)


OVERNIGHT = {"p_nom": 0.0, "p_nom_extendable": True, "overnight_cost": 1000.0, "lifetime": 20.0}


def test_an_overnight_cost_without_a_discount_rate_is_said_by_the_run_its_dry_run_and_the_preview(no_solve: None) -> None:  # noqa: F811
    given, options = model(OVERNIGHT), chained()
    model_store.save_model("default", copy.deepcopy(given), filename="case.xlsx", scenario_name="")
    by_run = refused(run, given, **options)
    assert "discount_rate" in by_run and "(g)" in by_run
    assert refused(dry_run, given, **options) == by_run == refused(run, given) == refused(dry_run, given)
    body = {"snapshotStart": 0, "snapshotCount": HOURS, **{k: v for k, v in options.items() if k != "chainRun"}}
    ask = lambda: chain_routes.chain_preview(chain_routes.PreviewBody(definition=options["chainRun"], scenario={"discountRate": RATE}, options=body))  # noqa: E731
    seen = ask()
    assert not seen["canRun"] and seen["problem"] == by_run
    model_store.save_model("default", model(OVERNIGHT | {"discount_rate": RATE}), filename="case.xlsx", scenario_name="")
    assert ask()["canRun"]


@pytest.mark.parametrize(("stated", "said"), [
    ({"source": "year"}, "column year"), ({"source": "series"}, "RAGNAROK_InflowSeries"), ({"probability": 0.5}, "column probability"),
])
def test_what_a_choice_of_an_inflow_scenario_needs_is_named(no_solve: None, stated: dict[str, Any], said: str) -> None:  # noqa: F811
    given = model(**lake(**{INFLOWS: [{"name": "dry"} | stated, {"name": "normal"}]}))
    by_run = refused(run, given, **chained(inflowScenarios="on"))
    assert said in by_run and refused(dry_run, given, **chained(inflowScenarios="on")) == by_run


def test_the_column_of_the_regions_is_named(no_solve: None) -> None:  # noqa: F811
    options = chained(adequacyLoop="on", loleTarget=1.0, pasaNetwork="column")
    by_run = refused(run, model(EXTENDABLE), **options)
    assert "pasaRegionColumn" in by_run and refused(dry_run, model(EXTENDABLE), **options) == by_run


# ── check 3: optional values are empty ───────────────────────────────────────


@pytest.mark.parametrize("function", ORDINARY, ids=lambda f: f.name)
def test_optional_values_may_be_empty(function: Function) -> None:
    (given, options), (blank, empty) = function.without(), function.with_blanks()
    np.testing.assert_allclose(made(run(*blank, **empty)), made(run(*given, **options)), rtol=RTOL, atol=1e-6)


@pytest.mark.parametrize("function", CHAINS, ids=lambda f: f.name)
def test_optional_values_of_a_chain_may_be_empty(function: Function) -> None:
    given, options = function.with_blanks()
    result, _ = chain(*given, **options)
    made_all = sum(float(v) for r in result["outputs"]["series"]["generators-p"] for k, v in r.items() if k in ("g", "h") or "shedding" in k)
    water = sum(halves(series(result, "storage_units-p", "R"))) if "storage_units" in given[0] else 0.0
    np.testing.assert_allclose(made_all + water, MWH, rtol=RTOL)


# ── check 4: the result is that of the formula ───────────────────────────────


def test_real_time_serves_what_the_forecast_missed() -> None:
    """The forecast is right: coal gives min(D, 60). It says 10 MW, less than the 24 MW coal makes at least: coal stays off, and gas gives all of D at 50."""
    known = run(model(**SLOW), **ORDINARY_OF["day-ahead"].options)
    np.testing.assert_allclose(made(known, "coal"), np.minimum(LOAD, 60.0), rtol=RTOL)
    np.testing.assert_allclose(known["dayAhead"]["cost"]["realTime"], 10 * np.minimum(LOAD, 60).sum() + 50 * np.maximum(LOAD - 60, 0).sum(), rtol=RTOL)
    low = {day_ahead.LOAD_SHEET: [{"snapshot": s, "L": 10.0} for s in STAMPS]}
    missed = run(model(**SLOW, **low), **ORDINARY_OF["day-ahead"].options)
    np.testing.assert_allclose(made(missed, "g"), LOAD, rtol=RTOL)
    np.testing.assert_allclose([missed["dayAhead"]["cost"][k] for k in ("dayAhead", "realTime")], [50 * 10 * HOURS, 50 * MWH], rtol=RTOL)


def test_a_forecast_error_is_drawn_and_the_day_is_still_served() -> None:
    result = run(model(**SLOW), **ORDINARY_OF["day-ahead forecast error"].options)
    seen = result["dayAhead"]["forecast"]["load"]
    assert seen["meanAbsoluteErrorMw"] > 0
    np.testing.assert_allclose(seen["actualMwh"], MWH, rtol=RTOL)
    np.testing.assert_allclose(made(result, "coal") + made(result, "g"), LOAD, rtol=RTOL)


def test_each_scenario_costs_what_its_own_values_make() -> None:
    """C_s = c_s sum(D): 15 in one, twice the cost in the other."""
    f = ORDINARY_OF["stochastic"]
    seen = run(model(), **f.options)["stochastic"]["scenarios"]
    np.testing.assert_allclose([s["totalOperatingCost"] for s in seen], [15 * MWH, 2 * COST * MWH], rtol=RTOL)
    np.testing.assert_allclose([s["totalEnergyMwh"] for s in seen], [MWH, MWH], rtol=RTOL)


def test_a_yearly_limit_is_kept_for_the_dear_hours() -> None:
    """E = 500 MWh at 20 against 30 before midnight and 90 after it: MT plans none before midnight at a price of 90 - 20, and ST follows."""
    result, said = chain_of("chain plan of a yearly limit")
    assert planned(said) == pytest.approx({NOON[0]: 0.0, MIDNIGHT: 0.0, END: 500.0}, abs=1e-6)
    np.testing.assert_allclose([r["price"] for r in run_store.get_run(said["mtRun"])["result"]["chainPlan"]["rows"]], 70.0, rtol=RTOL)
    np.testing.assert_allclose(halves(made(result)), [0.0, 500.0], rtol=RTOL, atol=1e-6)
    np.testing.assert_allclose(halves(made(result, "h")), [FIRST.sum(), LAST.sum() - 500], rtol=RTOL)


@pytest.mark.parametrize("name", ["chain plan of a storage", "chain prices in the place of levels"])
def test_water_is_kept_for_the_dear_hours(name: str) -> None:
    """12 x 10 MWh flow in before midnight. A MWh saves 30 there and 90 after it, so the level at midnight is 120."""
    result, said = chain_of(name)
    assert planned(said) == pytest.approx({NOON[0]: 0.0, MIDNIGHT: 120.0, END: 0.0}, abs=1e-6)
    np.testing.assert_allclose(halves(series(result, "storage_units-p", "R")), [0.0, 120.0], rtol=RTOL, atol=1e-6)


def test_lt_builds_the_highest_load() -> None:
    """P = max(D) = 63 MW, I = 10 P. On blocks of 4 h LT sees their mean: P = (60 + 61 + 62 + 63) / 4, and ST sheds what is above it."""
    result, said = chain_of("chain capacities of LT")
    built = said["capacities"]
    np.testing.assert_allclose([built["rows"][0]["value"], built["investment"]], [63.0, 630.0], rtol=RTOL)
    np.testing.assert_allclose(made(result), LOAD, rtol=RTOL)
    result, said = chain(model(EXTENDABLE), **chained(ltStepHours=4))
    np.testing.assert_allclose(said["capacities"]["rows"][0]["value"], 61.5, rtol=RTOL)
    np.testing.assert_allclose(made(result), np.minimum(LOAD, 61.5), rtol=RTOL)


@pytest.mark.parametrize(("name", "short", "left"), [("chain reliability target", 2 * 8760 / HOURS, 0.0), ("chain reliability target in energy", (0.5 + 1.5) * 8760 / HOURS, 1.0)])
def test_the_loop_builds_until_the_target_is_met(name: str, short: float, left: float) -> None:
    """The first LT builds 61.5 MW: 2 hours of the day are short, by 0.5 and 1.5 MW, in a year 8760 / 24 times that. The target of 1 h leaves no whole hour, so
    63 MW are built; the target of 1 MWh a year leaves 24 / 8760 MWh of the highest hour, so 63 - 24 / 8760 MW are."""
    result, said = chain_of(name)
    found = said["adequacy"]
    key = found["measure"]
    np.testing.assert_allclose([p[key] for p in found["passes"]], [short, left], rtol=1e-3, atol=1e-9)
    assert found["met"]
    built = 63.0 - left * HOURS / 8760
    np.testing.assert_allclose(said["capacities"]["rows"][0]["value"], built, rtol=RTOL)
    np.testing.assert_allclose(made(result), np.minimum(LOAD, built), rtol=RTOL)


def test_pasa_dates_the_maintenance_and_the_later_stages_obey() -> None:
    """The one day is the only place for 24 h of maintenance: g is out, and h serves the load."""
    result, said = chain_of("chain maintenance dates of PASA")
    assert said["maintenance"]["placed"] == 1
    np.testing.assert_allclose(made(result), 0.0, atol=1e-6)
    np.testing.assert_allclose(made(result, "h"), LOAD, rtol=RTOL)


def test_outages_take_a_share_or_an_hour() -> None:
    """Mean loss: g gives at most (1 - 0.4) 100 = 60 MW. A sample: g gives all of the load or nothing, and is out in some hours."""
    result, _ = chain_of("chain outages as a mean loss")
    np.testing.assert_allclose(made(result), np.minimum(LOAD, 60.0), rtol=RTOL)
    result, said = chain_of("chain outages as samples")
    up = made(result) > 1e-6
    assert 0 < up.sum() < HOURS and said["outages"]["samples"][0]["outages"] >= 1
    np.testing.assert_allclose(made(result), np.where(up, LOAD, 0.0), rtol=RTOL, atol=1e-6)
    np.testing.assert_allclose(made(result) + made(result, "h"), LOAD, rtol=RTOL)


def test_the_plan_of_two_inflows_is_their_mean_and_the_value_of_water_is_expected() -> None:
    """Level at midnight: (60 + 120) / 2 = 90. SDDP: the least expected cost is 30 x 546 + 90 (690 - 90)."""
    _, said = chain_of("chain inflow scenarios")
    np.testing.assert_allclose(planned(said)[MIDNIGHT], 90.0, rtol=RTOL)
    result, said = chain_of("chain value of water (SDDP)")
    found = run_store.get_run(said["mtRun"])["result"]["chainPlan"]["sddp"]
    np.testing.assert_allclose(found["bound"], 30 * FIRST.sum() + 90 * (LAST.sum() - 90), rtol=RTOL)
    np.testing.assert_allclose(halves(series(result, "storage_units-p", "R")), [0.0, 120.0], rtol=RTOL, atol=1e-6)


def test_a_plan_that_is_made_again_from_the_same_state_is_the_same() -> None:
    result, _ = chain_of("chain plan made again")
    np.testing.assert_allclose(halves(made(result)), [0.0, 500.0], rtol=RTOL, atol=1e-6)


# ── check 5: links ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("most", [300.0, 600.0])
def test_link_limit_to_the_plan_of_mt_to_st(most: float) -> None:
    result, said = chain(model(**limited(most)), **chained())
    np.testing.assert_allclose(planned(said)[END], most, rtol=RTOL)
    np.testing.assert_allclose(halves(made(result)), [0.0, most], rtol=RTOL, atol=1e-6)


@pytest.mark.parametrize("rate", [0.05, 0.1])
def test_link_rate_of_an_asset_to_the_investment_of_lt(rate: float) -> None:
    """I = P x overnight x a(r, N) x 24 / 8760."""
    _, said = chain(model({"p_nom": 0.0, "p_nom_extendable": True, "overnight_cost": 100.0, "lifetime": 10.0, "discount_rate": rate}), **chained())
    np.testing.assert_allclose(said["capacities"]["investment"], 63 * 100 * annuity(rate, 10) * HOURS / 8760, rtol=RTOL)


@pytest.mark.parametrize("rate", [0.05, 0.1])
def test_link_discount_rate_of_the_settings_does_not_change_a_stated_yearly_cost(rate: float) -> None:
    _, said = chain(model(EXTENDABLE), {"discountRate": rate}, **chained())
    np.testing.assert_allclose(said["capacities"]["investment"], 630.0, rtol=RTOL)


@pytest.mark.parametrize("fuel", [5.0, 25.0])
def test_link_fuel_price_of_a_scenario_to_its_cost(fuel: float) -> None:
    """c = fuel / efficiency; the other scenario has twice the price of the carrier."""
    override = {"sheet": "carriers", "attribute": "fuel_price", "scopeType": "carrier", "scopeValue": "gas"}
    asked = {"enabled": True, "scenarios": [{"name": "one", "weight": 0.5, "overrides": [override | {"operation": "set", "value": fuel}]},
                                            {"name": "two", "weight": 0.5, "overrides": [override | {"operation": "multiply", "value": 2.0}]}]}
    seen = run(model(carriers=[{"name": "gas", "fuel_cost_thermal": 12.0}]), **SHED, stochasticConfig=asked)["stochastic"]["scenarios"]
    np.testing.assert_allclose([s["totalOperatingCost"] for s in seen], [fuel / ETA * MWH, 24.0 / ETA * MWH], rtol=RTOL)
    unused = run(model(), **SHED, stochasticConfig=asked)  # no price is stated, so there is none to change, and the run says so
    np.testing.assert_allclose([s["totalOperatingCost"] for s in unused["stochastic"]["scenarios"]], COST * MWH, rtol=RTOL)
    assert any("carriers.fuel_price overrides change nothing" in n for n in unused["narrative"])


@pytest.mark.parametrize("shedding", [200.0, VOLL])
def test_link_cost_of_shedding_to_the_day_ahead_and_the_real_time_cost(shedding: float) -> None:
    """40 MW of gas: what the load has above it is lost, in both markets at the same price."""
    result = run(model({"p_nom": 40.0}), **{**ROLLING, "loadSheddingCost": shedding}, dayAheadConfig={"enabled": True})
    lost = float((LOAD - 40).sum())
    np.testing.assert_allclose([result["dayAhead"]["cost"][k] for k in ("sheddingDayAhead", "sheddingRealTime")], [lost * shedding] * 2, rtol=RTOL)


# ── the stages of the market simulation ──────────────────────────────────────


def stages(**ways: str) -> dict[str, Any]:
    return {"stages": OFF | ways}


BASELINE = [{"name": k, "value": v} for k, v in {"time": "all", "series_year": YEAR, "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": RATE,
                                                 "last_year": YEAR}.items()]
#: Every hour stands for a 24th of the year.
WHOLE_YEAR = [{"snapshot": s, "objective": 365, "generators": 365, "stores": 365} for s in STAMPS]
CHEAP = {**invests(plant={"capex": 100_000}), "snapshots": WHOLE_YEAR}
TWO_OWNED = [{"name": n, "bus": "b", "carrier": k, "p_nom": size, "marginal_cost": c, "owner": "Gen"} for n, k, c, size in (("g", "gas", COST, 60.0), ("h", "oil", 30.0, 100.0))]
SHIFT = {f"{P}Sites": [{"site": s, "actor": "Works", "bus": "b"} for s in ("works", "other")],
         f"{P}Demands": [{**project()[f"{P}Demands"][0], "move_share": 1.0}],
         f"{P}Moves": [{"demand": "use", "to_site": "other", "max_mw": 10.0, "cost": 3.0, "factor": 0.5}],
         f"{P}_decisions": [{"step": 3, "actor": "Works", "kind": "demand", "subject": "use", "place": place, "time": s, "quantity": float(mw), "unit": "MW"}
                            for place, take in (("works", LOAD - 8), ("other", np.full(HOURS, 4.0))) for s, mw in zip(STAMPS, take, strict=True)]}
LOOKS = {k: v for k, v in invests().items() if k != f"{P}OutlookValues"} | {
    "generators": TWO_OWNED, f"{P}Outlooks": [OUTLOOK | {"price": "last_year"}], f"{P}OutlookDays": [{"weight": 365}]}
MUST: Tables = {"generators": TWO_OWNED, f"{P}MustRun": [{"rule": "v", "reason": "voltage", "owner": "Pool", "units": "carrier=oil", "kind": "min_mw", "value": 15}]}
MARKET = [
    MarketFunction("a day of the market", settings=stages(ST="simulate")),
    MarketFunction("a day at least cost (ST optimised)", settings=stages(ST="optimise")),
    MarketFunction("a plan of the months (MT optimised)", {"generators": TWO_OWNED, "RAGNAROK_PeriodBudgets": [{"measure": "energy", "carrier": "gas", "sense": "<=", "value": 500.0}]},
                   stages(MT="optimise", ST="simulate")),
    MarketFunction("adequacy (PASA simulated)", settings=stages(PASA="simulate", ST="simulate")),
    MarketFunction("adequacy (PASA optimised)", settings=stages(PASA="optimise", ST="simulate")),
    MarketFunction("building at least cost (LT optimised)", {**CHEAP, f"{P}Baseline": BASELINE}, stages(LT="optimise", ST="simulate"), own=(f"{P}Baseline",)),
    MarketFunction("demand of a year", {**CHEAP, f"{P}Baseline": BASELINE, f"{P}DemandPath": [{"demand": "use", "year": YEAR, "annual_mwh": 365 * DAY}]}, stages(LT="optimise"),
                   own=(f"{P}DemandPath",)),
    MarketFunction("price outlook", LOOKS, LT, own=(f"{P}OutlookDays",)),
    MarketFunction("must run", MUST, own=(f"{P}MustRun",)),
    MarketFunction("demand that moves", SHIFT, own=(f"{P}Moves",)),
    MarketFunction("periods of a year", settings={"days": "periods", "periods": [{"from": "01-01", "to": "01-01", "weight": 365}]}),
    MarketFunction("several years of one series", settings={"toYear": YEAR + 1, "seriesYear": YEAR}),
    MarketFunction("steps of 2 h", settings={"timing": {"ST": {"hours": 2}}}),
]
MARKET_OF = {f.name: f for f in MARKET}


def outcome(name: str, **sheets: Any) -> Any:
    f = MARKET_OF[name]
    return play(project(**{**f.sheets, **sheets}), f.settings)


@pytest.mark.parametrize(("function", "sheet", "row", "column"), cells(MARKET))
def test_a_missing_value_of_a_stage_stops_the_start_and_its_dry_run(server: dict[str, Any], function: MarketFunction, sheet: str, row: int, column: str) -> None:  # noqa: F811
    check_market_stops(server, function, sheet, row, column)


@pytest.mark.parametrize("setting", ["fromYear", "toYear", "days", "seed", "actors"])
def test_a_missing_run_setting_is_named(server: dict[str, Any], setting: str) -> None:  # noqa: F811
    stated = {k: v for k, v in SETTINGS.items() if k != setting}
    said = check(server, project(), stated)
    assert len(said) == 1 and said[0].startswith(f"{setting} is not set") and start_refused(server, project(), stated) == said


def test_periods_that_are_asked_for_and_not_stated_are_named(server: dict[str, Any]) -> None:  # noqa: F811
    said = check(server, project(), SETTINGS | {"days": "periods"})
    assert said == ["periods is not set (days is periods)"] == start_refused(server, project(), SETTINGS | {"days": "periods"})


@pytest.mark.parametrize("name", ["time", "demand", "retirement", "project_cost", "last_year"])
def test_a_missing_setting_of_the_optimised_lt_is_named(server: dict[str, Any], name: str) -> None:  # noqa: F811
    f = MARKET_OF["building at least cost (LT optimised)"]
    given = project(**{**f.sheets, f"{P}Baseline": [r for r in BASELINE if r["name"] != name]})
    said = check(server, given, f.settled())
    assert [s for s in said if f"{P}Baseline" in s and name in s] and start_refused(server, given, f.settled()) == said


@pytest.mark.parametrize(("actors", "where"), [("table", f"{P}_decisions"), ("mago", f"{P}Rules")])
def test_a_plant_nobody_offers_for_is_named(server: dict[str, Any], monkeypatch: pytest.MonkeyPatch, actors: str, where: str) -> None:  # noqa: F811
    """With ``offer_rule = offer`` a plant needs an offer. The run stopped at its first day; now the check names the plant. ``missing_price = at_cost`` needs none."""
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    rules = {"offer_rule": "offer", "payment_rule": "market_price", "price_setting": "units", "missing_offer": "full"}
    given, stated = project(**{f"{P}Market": words(**rules)}), SETTINGS | {"actors": actors}
    said = check(server, given, stated)
    (one,) = [s for s in said if "nobody makes an offer for g" in s]
    assert where in one and "missing_price" in one and start_refused(server, given, stated) == said
    assert not [s for s in check(server, project(**{f"{P}Market": words(**rules, missing_price="at_cost")}), stated) if "nobody makes an offer" in s]


@pytest.mark.parametrize("function", MARKET, ids=lambda f: f.name)
def test_optional_values_of_a_stage_may_be_empty(server: dict[str, Any], function: MarketFunction) -> None:  # noqa: F811
    assert check(server, function.with_blanks(), function.settled()) == []
    blank, plain = (play(sheets, function.settings) for sheets in (function.with_blanks(), function.without()))
    for table in ("dispatch", "decisions", "pasa"):
        assert json.dumps(blank.results.get(table), default=str) == json.dumps(plain.results.get(table), default=str)


def dispatched(done: Any, asset: str, column: str = "mw") -> np.ndarray:
    return np.array([r[column] for r in done.results["dispatch"] if r["asset"] == asset])


@pytest.mark.parametrize("name", ["a day of the market", "a day at least cost (ST optimised)", "adequacy (PASA simulated)", "adequacy (PASA optimised)"])
def test_a_day_serves_the_load_at_the_cost_of_the_plant(name: str) -> None:
    done = outcome(name)
    np.testing.assert_allclose(dispatched(done, "g"), LOAD, rtol=RTOL)
    np.testing.assert_allclose(done.smp(), COST, rtol=RTOL)
    np.testing.assert_allclose(done.paid("energy", "Works"), COST * DAY, rtol=RTOL)


@pytest.mark.parametrize("name", ["adequacy (PASA simulated)", "adequacy (PASA optimised)"])
def test_adequacy_is_what_the_load_has_above_the_plants(name: str) -> None:
    """50 MW: short by at most 63 - 50 MW and sum(D - 50)+ MWh."""
    done = outcome(name, generators=[{**TWO_OWNED[0], "p_nom": 50.0}], **{f"{P}Market": words(shortage_value=VOLL)})
    np.testing.assert_allclose([done.results["pasa"][0][k] for k in ("value", "mwh")], [13.0, np.maximum(LOAD - 50, 0).sum()], rtol=RTOL)


def test_the_least_cost_building_and_what_its_day_does() -> None:
    """A MW saves (20 - 2) x 0.5 x 8760 = 78,840 a year and costs 1e5 a(r) + 20,000 = 31,746 (r = 10 %): all 10 MW are built, and give 5 MW in each hour. At 1e6 it costs more than it saves."""
    done = outcome("building at least cost (LT optimised)")
    assert [(r["kind"], r["subject"], r["quantity"]) for r in done.results["decisions"]] == [("build", "new", pytest.approx(10.0))]
    np.testing.assert_allclose(dispatched(done, "new"), 5.0, rtol=RTOL)
    np.testing.assert_allclose(dispatched(done, "g"), LOAD - 5, rtol=RTOL)
    dear = {k: v for k, v in invests().items()}
    assert outcome("building at least cost (LT optimised)", **dear).results["decisions"] == []


@pytest.mark.parametrize(("used", "built"), [(DAY * 365, 10.0), (0.0, 0.0)])
def test_link_demand_of_a_year_to_what_is_built(used: float, built: float) -> None:
    done = outcome("demand of a year", **{f"{P}DemandPath": [{"demand": "use", "year": YEAR, "annual_mwh": used}]})
    np.testing.assert_allclose(sum(r["quantity"] for r in done.results["decisions"] if r["kind"] == "build"), built, rtol=RTOL, atol=1e-9)


@pytest.mark.parametrize("most", [500.0, 800.0])
def test_link_plan_of_mt_to_the_days(most: float) -> None:
    done = outcome("a plan of the months (MT optimised)", RAGNAROK_PeriodBudgets=[{"measure": "energy", "carrier": "gas", "sense": "<=", "value": most}])
    np.testing.assert_allclose([dispatched(done, "g").sum(), dispatched(done, "h").sum()], [most, DAY - most], rtol=1e-5)


@pytest.mark.parametrize("dear", [30.0, 60.0])
def test_link_costs_of_the_plants_to_the_outlook_to_the_expected_price(dear: float) -> None:
    """g has 60 MW, so h sets the price in the 3 hours above it: p = (21 x 20 + 3 c_h) / 24."""
    done = outcome("price outlook", generators=[TWO_OWNED[0], {**TWO_OWNED[1], "marginal_cost": dear}])
    np.testing.assert_allclose(done.seen("expected_price", "new"), (21 * COST + 3 * dear) / HOURS, rtol=RTOL)


def test_a_plant_that_must_run_takes_the_place_of_a_cheaper_one() -> None:
    """Oil gives at least 15 MW; the market alone would take it for D - 60."""
    done = outcome("must run")
    np.testing.assert_allclose(dispatched(done, "h"), np.maximum(LOAD - 60, 15.0), rtol=RTOL)
    np.testing.assert_allclose(dispatched(done, "h", "market_mw"), np.maximum(LOAD - 60, 0.0), rtol=RTOL, atol=1e-9)


def test_demand_that_moves_takes_the_factor_and_pays_for_it() -> None:
    """8 MW leave, 8 x 0.5 = 4 MW arrive. The cost is for what leaves: 3 x 8 x 24."""
    done = outcome("demand that moves")
    for site, want in (("works", LOAD - 8), ("other", np.full(HOURS, 4.0))):
        np.testing.assert_allclose([r["mw"] for r in done.results["demand"] if r["site"] == site], want, rtol=RTOL)
    np.testing.assert_allclose(dispatched(done, "g"), LOAD - 4, rtol=RTOL)
    np.testing.assert_allclose(done.paid("move", "Works"), 3 * 8 * HOURS, rtol=RTOL)


def test_days_stand_for_their_weight_and_years_follow_each_other() -> None:
    """A day that stands for 365 pays 365 times as much; two years pay twice; steps of 2 h have the mean load and the same energy."""
    np.testing.assert_allclose(outcome("periods of a year").paid("energy", "Works"), 365 * COST * DAY, rtol=RTOL)
    np.testing.assert_allclose(outcome("several years of one series").paid("energy", "Works"), 2 * COST * DAY, rtol=RTOL)
    two = outcome("steps of 2 h")
    np.testing.assert_allclose(dispatched(two, "g"), LOAD.reshape(-1, 2).mean(axis=1), rtol=RTOL)
    np.testing.assert_allclose(two.paid("energy", "Works"), COST * DAY, rtol=RTOL)
