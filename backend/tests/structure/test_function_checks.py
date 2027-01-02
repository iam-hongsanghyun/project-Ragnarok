"""The five function checks of the stages of a market: day-ahead and real time, scenarios, the chain LT / PASA / MT / ST, and the stages of the market simulation.

One bus, one or two generators, one pass of every stage, and as few hours as the stage takes: 1, or 2 where a stage plans over hours. A chain has windows, and needs a
midnight in the middle of the run because its plans have one point per day: 4 hours from 22:00, in two windows of 2 h.
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import Tables
from backend.app.hook_registry import module_hooks as mh
from backend.app.session import model_store, session_store
from backend.results.results.history import run_store
from backend.run.engine import day_ahead
from backend.run.engine.results import run_pypsa
from backend.run.queue import submit
from backend.structure.stages.chain import definition, runner, settings
from backend.structure.stages.chain import routes as chain_routes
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
    load_of,
    made,
    model,
    needing,
    no_solve,
    price,
    refused,
    run,
    series,
    stamps_of,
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
    Played,
    check,
    invests,
    play,
    project,
    server,
    words,
)
from backend.tests._market_run_checks import check_stops as check_market_stops
from backend.tests._market_run_checks import needing as needing_market
from backend.tests._market_run_checks import refused as start_refused

RTOL = 1e-6
P = "RAGNAROK_Sim"
MWH = float(LOAD.sum())
SPAN = 4  # hours of a chain
LOADS = load_of(SPAN)  # 60, 61 before midnight and 62, 63 after it
FIRST, LAST = LOADS[:2], LOADS[2:]
WINDOWS = {"rollingConfig": {"horizonHours": 2, "overlapHours": 0}}
CHAIN = "chain settings"


def annuity(rate: float, years: float) -> float:
    """a = r / (1 - (1 + r)^-N), 1/yr."""
    return rate / (1 - (1 + rate) ** -years)


# ── day-ahead and scenarios ──────────────────────────────────────────────────

ROLLING = {**SHED, "rollingConfig": {"enabled": True, "horizonHours": 2, "overlapHours": 0}}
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
    Function("day-ahead", hours=2, sheets=SLOW, options={**ROLLING, "dayAheadConfig": {"enabled": True}}, blank={"options.dayAheadConfig": DAY_AHEAD_BLANKS}),
    Function("day-ahead forecast error", hours=2, sheets=SLOW, options={**ROLLING, "dayAheadConfig": {"enabled": True, "loadErrorPct": 5.0, "errorPersistence": 0.0, "errorCorrelation": 0.0}},
             blank={"options.dayAheadConfig": tuple(k for k in DAY_AHEAD_BLANKS if k not in ("loadErrorPct", "errorPersistence", "errorCorrelation"))},
             missing={"options.dayAheadConfig.errorPersistence": "dayAheadConfig.errorPersistence", "options.dayAheadConfig.errorCorrelation": "dayAheadConfig.errorCorrelation"},
             where="Market > Day-ahead > Day-ahead and real time"),
    Function("stochastic", options={**SHED, "stochasticConfig": SCENARIOS},
             blank={"options.stochasticConfig.scenarios.1.overrides.0": ("scopeType", "scopeValue")},
             missing={"options.stochasticConfig.scenarios.0.name": "every scenario needs a name", "options.stochasticConfig.scenarios.0.weight": "a weight above 0",
                      "options.stochasticConfig.scenarios.1.overrides.0.sheet": "needs a sheet", "options.stochasticConfig.scenarios.1.overrides.0.attribute": "an attribute",
                      "options.stochasticConfig.scenarios.1.overrides.0.value": "a number as value"},
             where="Structure > Horizon > Stochastic"),
]
ORDINARY_OF = {f.name: f for f in ORDINARY}

# ── the chain ────────────────────────────────────────────────────────────────

NIGHT = [t.isoformat() for t in pd.date_range("2030-01-01T22:00", periods=SPAN, freq="h")]
MIDNIGHT, END = "2030-01-02T00:00:00", "2030-01-02T02:00:00"


def night(*units: dict[str, Any], **sheets: Any) -> dict[str, Any]:
    """Sheets of a run over midnight. ``h`` costs 30 in the first window and 90 in the second, so what is scarce is worth saving for the second."""
    return {
        "carriers": [{"name": "gas"}, {"name": "water"}], "snapshots": [{"snapshot": s} for s in NIGHT],
        "generators": [*units, {"name": "h", "bus": "b", "carrier": "gas", "p_nom": 100.0}],
        "generators-marginal_cost": [{"snapshot": s, "h": 30.0 if i < 2 else 90.0} for i, s in enumerate(NIGHT)],
        "loads-p_set": [{"snapshot": s, "L": mw} for s, mw in zip(NIGHT, LOADS.tolist(), strict=True)], **sheets}


def limited(most: float = 100.0) -> dict[str, Any]:
    return night({"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": COST, "e_sum_max": most})


def lake(**sheets: Any) -> dict[str, Any]:
    """20 MWh flow in before midnight and none after it."""
    return night(storage_units=[{"name": "R", "bus": "b", "carrier": "water", "p_nom": 100.0, "max_hours": 48.0, "p_min_pu": 0.0, "state_of_charge_initial": 0.0,
                                "cyclic_state_of_charge": False}],
                **{"storage_units-inflow": [{"snapshot": s, "R": 10.0 if i < 2 else 0.0} for i, s in enumerate(NIGHT)]}, **sheets)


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
    more.setdefault("hours", SPAN)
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
    _function("chain maintenance dates of PASA", sheets={"generators": _two(maintainable=True, maintenance_duration=SPAN)},
              columns={"sheets.generators.0": ("maintenance_events", "maintenance_pu", "maintenance_source")}),
    _function("chain outages as a mean loss", {"outages": "average"}, sheets={"generators": _two(forced_outage_rate=0.4, mean_time_to_repair=2.0)},
              columns={"sheets.generators.0": ("partial_outage_rate", "partial_outage_capacity_pu", "partial_outage_repair_hours", "outage_unit_mw")},
              missing={"sheets.generators.0.forced_outage_rate": "forced_outage_rate is blank", "sheets.generators.0.mean_time_to_repair": "mean_time_to_repair is blank"}, where="sheet generators"),
    _function("chain outages as samples", hours=24, stated={"outages": "samples", "outageSamples": 1}, sheets={"generators": _two(forced_outage_rate=0.4, mean_time_to_repair=2.0)},
              missing={"sheets.generators.0.forced_outage_rate": "forced_outage_rate is blank", "sheets.generators.0.mean_time_to_repair": "mean_time_to_repair is blank"}, where="sheet generators"),
    _function("chain inflow scenarios", {"method": "hard", "inflowScenarios": "on"}, sheets=lake(**TWO_INFLOWS),
              columns={f"sheets.{INFLOWS}.1": ("factor", "source", "year", "probability")}, missing=NAMED | {f"sheets.{INFLOWS}": INFLOWS}, where=INFLOWS),
    _function("chain value of water (SDDP)", {"inflowScenarios": "sddp", "sddpStageHours": 2}, sheets=lake(**TWO_INFLOWS),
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
    return [float(values[:2].sum()), float(values[2:].sum())]


# ── check 1: without the module ──────────────────────────────────────────────


def test_the_core_runs_with_no_module_of_the_market_and_the_policy() -> None:
    """Every hook that comes from ``backend/market`` and ``backend/structure`` (the chain and the stochastic run) is away at once."""
    ours = {h.module for kind in mh.registered() for h in mh.hooks(kind) if h.fn.__module__.startswith(("backend.market.", "backend.structure."))}
    assert {"fuel-costs", "reserves", "capacity_market", "carbon-pricing", "constraints", "annual-budgets", "stochastic", "day_ahead", "chain"} <= ours
    with without_module(*ours):
        assert dry_run(model())
        result = run(model())
    np.testing.assert_allclose(made(result), LOAD, rtol=RTOL)
    np.testing.assert_allclose(price(result), COST, rtol=RTOL)


# ── check 2: a required value is missing ─────────────────────────────────────


@pytest.mark.parametrize("function", needing([*ORDINARY, *CHAINS]))
def test_a_missing_value_stops_the_run_and_its_dry_run(no_solve: None, function: Function) -> None:  # noqa: F811
    check_stops(function)


def previewed(given: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    model_store.save_model("default", copy.deepcopy(given), filename="case.xlsx", scenario_name="")
    body = {"snapshotStart": 0, "snapshotCount": SPAN, **{k: v for k, v in options.items() if k != "chainRun"}}
    return chain_routes.chain_preview(chain_routes.PreviewBody(definition=options["chainRun"], scenario={"discountRate": RATE}, options=body))


def test_the_preview_of_a_chain_says_the_same(no_solve: None) -> None:  # noqa: F811
    (given, _), options = CHAIN_OF["chain inflow scenarios"].without(f"sheets.{INFLOWS}.0.name")
    seen = previewed(given, options)
    assert not seen["canRun"] and seen["problem"] == refused(run, given, **options)


OVERNIGHT = {"p_nom": 0.0, "p_nom_extendable": True, "overnight_cost": 1000.0, "lifetime": 20.0}


def test_an_overnight_cost_without_a_discount_rate_is_said_by_the_run_its_dry_run_and_the_preview(no_solve: None) -> None:  # noqa: F811
    given, options = model(OVERNIGHT, SPAN), chained()
    by_run = refused(run, given, **options)
    assert "discount_rate" in by_run and "(g)" in by_run
    assert refused(dry_run, given, **options) == by_run == refused(run, given)
    seen = previewed(given, options)
    assert not seen["canRun"] and seen["problem"] == by_run
    assert previewed(model(OVERNIGHT | {"discount_rate": RATE}, SPAN), options)["canRun"]


def test_what_a_choice_of_an_inflow_scenario_and_of_the_regions_needs_is_named(no_solve: None) -> None:  # noqa: F811
    asked = chained(inflowScenarios="on")
    for stated, said in (({"source": "year"}, "column year"), ({"source": "series"}, "RAGNAROK_InflowSeries"), ({"probability": 0.5}, "column probability")):
        given = model(None, SPAN, **lake(**{INFLOWS: [{"name": "dry"} | stated, {"name": "normal"}]}))
        by_run = refused(run, given, **asked)
        assert said in by_run and refused(dry_run, given, **asked) == by_run
    given, asked = model(EXTENDABLE, SPAN), chained(adequacyLoop="on", loleTarget=1.0, pasaNetwork="column")
    by_run = refused(run, given, **asked)
    assert "pasaRegionColumn" in by_run and refused(dry_run, given, **asked) == by_run


# ── checks 3 and 4: the optional values are empty, and the result is the one of the formula ──


def test_real_time_serves_what_the_forecast_missed() -> None:
    """The forecast is right: coal gives min(D, 60). It says 10 MW, less than the 24 MW coal makes at least: coal stays off, and gas gives all of D at 50."""
    (given, _), options = ORDINARY_OF["day-ahead"].with_blanks()
    load = load_of(2)
    known = run(given, **options)
    np.testing.assert_allclose(made(known, "coal"), np.minimum(load, 60.0), rtol=RTOL)
    np.testing.assert_allclose(known["dayAhead"]["cost"]["realTime"], 10 * np.minimum(load, 60).sum() + 50 * np.maximum(load - 60, 0).sum(), rtol=RTOL)
    missed = run({**given, day_ahead.LOAD_SHEET: [{"snapshot": s, "L": 10.0} for s in stamps_of(2)]}, **options)
    np.testing.assert_allclose(made(missed, "g"), load, rtol=RTOL)
    np.testing.assert_allclose([missed["dayAhead"]["cost"][k] for k in ("dayAhead", "realTime")], [50 * 10 * 2, 50 * load.sum()], rtol=RTOL)


def test_a_forecast_error_is_drawn_and_the_day_is_still_served() -> None:
    (given, _), options = ORDINARY_OF["day-ahead forecast error"].with_blanks()
    result = run(given, **options)
    seen = result["dayAhead"]["forecast"]["load"]
    assert seen["meanAbsoluteErrorMw"] > 0
    np.testing.assert_allclose(seen["actualMwh"], load_of(2).sum(), rtol=RTOL)
    np.testing.assert_allclose(made(result, "coal") + made(result, "g"), load_of(2), rtol=RTOL)


def test_each_scenario_costs_what_its_own_values_make() -> None:
    """C_s = c_s sum(D): 15 in one, twice the cost in the other."""
    (given, _), options = ORDINARY_OF["stochastic"].with_blanks()
    seen = run(given, **options)["stochastic"]["scenarios"]
    np.testing.assert_allclose([s["totalOperatingCost"] for s in seen], [15 * MWH, 2 * COST * MWH], rtol=RTOL)


Chained = tuple[Run, dict[str, Any]]


def water(result: Run) -> list[float]:
    return halves(series(result, "storage_units-p", "R"))


def plan_of_the_limit(c: Chained) -> list[float]:
    """MT plans none before midnight, at a price of 90 - 20, and ST follows."""
    rows = run_store.get_run(c[1]["mtRun"])["result"]["chainPlan"]["rows"]
    return [planned(c[1])[MIDNIGHT], planned(c[1])[END], *(r["price"] for r in rows), *halves(made(c[0])), *halves(made(c[0], "h"))]


def built(c: Chained) -> list[float]:
    found = c[1]["capacities"]
    return [found["rows"][0]["value"], found["investment"], *made(c[0])]


def looped(c: Chained) -> list[float]:
    found = c[1]["adequacy"]
    assert found["met"]
    return [*(p[found["measure"]] for p in found["passes"]), c[1]["capacities"]["rows"][0]["value"], *made(c[0])]


def sddp(c: Chained) -> list[float]:
    return [run_store.get_run(c[1]["mtRun"])["result"]["chainPlan"]["sddp"]["bound"], *water(c[0])]


LEFT = 63.0 - SPAN / 8760  # MW that leave 1 MWh a year of the highest hour
#: What a run gives, and what the formula gives.
CHAIN_RESULTS: dict[str, tuple[Callable[[Chained], list[float]], list[float]]] = {
    #: 100 MWh at 20 against 30 before midnight and 90 after it.
    "chain plan of a yearly limit": (plan_of_the_limit, [0, 100, 70, 70, 70, 0, 100, FIRST.sum(), LAST.sum() - 100]),
    #: 2 x 10 MWh flow in before midnight and are worth 90 after it.
    "chain plan of a storage": (lambda c: [planned(c[1])[MIDNIGHT], *water(c[0])], [20, 0, 20]),
    "chain prices in the place of levels": (lambda c: [planned(c[1])[MIDNIGHT], *water(c[0])], [20, 0, 20]),
    "chain capacities of LT": (built, [63, 630, *LOADS]),
    #: On blocks of 4 h LT sees the mean and builds 61.5 MW: 2 hours of the 4 are short, by 0.5 and 1.5 MW, in a year 8760 / 4 times that. The target of 1 h leaves no
    #: whole hour; the target of 1 MWh a year leaves 4 / 8760 MWh of the highest hour.
    "chain reliability target": (looped, [2 * 8760 / SPAN, 0, 63, *LOADS]),
    "chain reliability target in energy": (looped, [2 * 8760 / SPAN, 1, LEFT, *np.minimum(LOADS, LEFT)]),
    "chain maintenance dates of PASA": (lambda c: [c[1]["maintenance"]["placed"], *made(c[0]), *made(c[0], "h")], [1, 0, 0, 0, 0, *LOADS]),
    "chain outages as a mean loss": (lambda c: list(made(c[0])), list(np.minimum(LOADS, 60.0))),  # at most (1 - 0.4) 100 MW
    "chain inflow scenarios": (lambda c: [planned(c[1])[MIDNIGHT]], [(10 + 20) / 2]),  # the mean of the two
    "chain value of water (SDDP)": (sddp, [30 * FIRST.sum() + 90 * (LAST.sum() - 15), 0, 20]),  # the least expected cost
    "chain plan made again": (lambda c: halves(made(c[0])), [0, 100]),
}


@pytest.mark.parametrize("name", CHAIN_RESULTS)
def test_the_result_of_a_chain_is_that_of_the_formula(name: str) -> None:
    given, options = CHAIN_OF[name].with_blanks()
    read, expected = CHAIN_RESULTS[name]
    np.testing.assert_allclose(read(chain(*given, **options)), expected, rtol=1e-3 if "target" in name else RTOL, atol=1e-6)


def test_a_sample_of_outages_takes_whole_hours() -> None:
    """g gives all of the load or nothing, and is out in some hours of the day."""
    given, options = CHAIN_OF["chain outages as samples"].with_blanks()
    result, said = chain(*given, **options)
    up, load = made(result) > 1e-6, load_of(24)
    assert 0 < up.sum() < 24 and said["outages"]["samples"][0]["outages"] >= 1
    np.testing.assert_allclose(made(result), np.where(up, load, 0.0), rtol=RTOL, atol=1e-6)
    np.testing.assert_allclose(made(result) + made(result, "h"), load, rtol=RTOL)


# ── check 5: links ───────────────────────────────────────────────────────────


def test_link_rate_of_an_asset_and_not_that_of_the_settings_to_the_investment_of_lt() -> None:
    """I = P x overnight x a(r, N) x hours / 8760."""
    _, said = chain(model(OVERNIGHT | {"discount_rate": 0.1}, SPAN), {"discountRate": 0.03}, **chained())
    np.testing.assert_allclose(said["capacities"]["investment"], 63 * 1000 * annuity(0.1, 20) * SPAN / 8760, rtol=RTOL)


def test_link_fuel_price_of_a_scenario_to_its_cost() -> None:
    """c = fuel / efficiency; the other scenario has twice the price of the carrier."""
    override = {"sheet": "carriers", "attribute": "fuel_price", "scopeType": "carrier", "scopeValue": "gas"}
    asked = {"enabled": True, "scenarios": [{"name": "one", "weight": 0.5, "overrides": [override | {"operation": "set", "value": 5.0}]},
                                            {"name": "two", "weight": 0.5, "overrides": [override | {"operation": "multiply", "value": 2.0}]}]}
    seen = run(model(carriers=[{"name": "gas", "fuel_cost_thermal": 12.0}]), **SHED, stochasticConfig=asked)["stochastic"]["scenarios"]
    np.testing.assert_allclose([s["totalOperatingCost"] for s in seen], [5.0 / ETA * MWH, 24.0 / ETA * MWH], rtol=RTOL)
    unused = run(model(), **SHED, stochasticConfig=asked)  # no price is stated, so there is none to change, and the run says so
    np.testing.assert_allclose([s["totalOperatingCost"] for s in unused["stochastic"]["scenarios"]], COST * MWH, rtol=RTOL)
    assert any("carriers.fuel_price overrides change nothing" in n for n in unused["narrative"])


def test_link_cost_of_shedding_to_the_day_ahead_and_the_real_time_cost() -> None:
    """40 MW of gas: what the load has above it is lost, in both markets at the same price."""
    result = run(model({"p_nom": 40.0}, 2), **{**ROLLING, "loadSheddingCost": 200.0}, dayAheadConfig={"enabled": True})
    np.testing.assert_allclose([result["dayAhead"]["cost"][k] for k in ("sheddingDayAhead", "sheddingRealTime")], float((load_of(2) - 40).sum()) * 200.0, rtol=RTOL)


# ── the stages of the market simulation ──────────────────────────────────────


def stages(**ways: str) -> dict[str, Any]:
    return {"stages": OFF | ways}


BASELINE = [{"name": k, "value": v} for k, v in {"time": "all", "series_year": YEAR, "demand": "uses", "retirement": "none", "project_cost": "policy", "discount_rate": RATE,
                                                 "last_year": YEAR}.items()]
#: The two hours stand for half of the year each.
WHOLE_YEAR = [{"snapshot": s, "objective": 4380, "generators": 4380, "stores": 4380} for s in stamps_of(2)]
USED_2 = float(load_of(2).mean()) * 8760  # MWh a year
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
#: 50 MW for the load of 62 and 63 MW.
SHORT: Tables = {"generators": [{**TWO_OWNED[0], "p_nom": 50.0}], f"{P}Market": words(shortage_value=VOLL)}
MARKET = [
    MarketFunction("a day of the market", settings=stages(ST="simulate")),
    MarketFunction("a day at least cost (ST optimised)", hours=2, settings=stages(ST="optimise")),
    MarketFunction("a plan of the months (MT optimised)", hours=2, sheets={"generators": TWO_OWNED, "RAGNAROK_PeriodBudgets": [{"measure": "energy", "carrier": "gas", "sense": "<=", "value": 50.0}]},
                   settings=stages(MT="optimise", ST="simulate")),
    MarketFunction("adequacy (PASA simulated)", SHORT, hours=2, settings=stages(PASA="simulate", ST="simulate")),
    MarketFunction("adequacy (PASA optimised)", SHORT, hours=2, settings=stages(PASA="optimise", ST="simulate")),
    MarketFunction("building at least cost (LT optimised)", {**CHEAP, f"{P}Baseline": BASELINE}, stages(LT="optimise", ST="simulate"), hours=2, own=(f"{P}Baseline",)),
    MarketFunction("demand of a year", {**CHEAP, f"{P}Baseline": BASELINE, f"{P}DemandPath": [{"demand": "use", "year": YEAR, "annual_mwh": USED_2}]}, stages(LT="optimise"), hours=2,
                   own=(f"{P}DemandPath",)),
    MarketFunction("price outlook", LOOKS, LT, own=(f"{P}OutlookDays",)),
    MarketFunction("must run", MUST, own=(f"{P}MustRun",)),
    MarketFunction("demand that moves", SHIFT, own=(f"{P}Moves",)),
    MarketFunction("periods of a year", settings={"days": "periods", "periods": [{"from": "01-01", "to": "01-01", "weight": 365}]}),
    MarketFunction("several years of one series", settings={"toYear": YEAR + 1, "seriesYear": YEAR}),
    MarketFunction("steps of 2 h", hours=2, settings={"timing": {"ST": {"hours": 2}}}),
]
MARKET_OF = {f.name: f for f in MARKET}


def outcome(name: str, **sheets: Any) -> Played:
    f = MARKET_OF[name]
    return play(project(f.hours, **{**f.sheets, **sheets}), f.settings)


@pytest.mark.parametrize("function", needing_market(MARKET))
def test_a_missing_value_of_a_stage_stops_the_start_and_its_dry_run(server: dict[str, Any], function: MarketFunction) -> None:  # noqa: F811
    check_market_stops(server, function)


def test_a_missing_run_setting_is_named(server: dict[str, Any]) -> None:  # noqa: F811
    for setting in ("fromYear", "toYear", "days", "seed", "actors"):
        stated = {k: v for k, v in SETTINGS.items() if k != setting}
        said = check(server, project(), stated)
        assert len(said) == 1 and said[0].startswith(f"{setting} is not set") and start_refused(server, project(), stated) == said
    said = check(server, project(), SETTINGS | {"days": "periods"})
    assert said == ["periods is not set (days is periods)"] == start_refused(server, project(), SETTINGS | {"days": "periods"})


def test_a_missing_setting_of_the_optimised_lt_is_named(server: dict[str, Any]) -> None:  # noqa: F811
    f = MARKET_OF["building at least cost (LT optimised)"]
    for name in ("time", "demand", "retirement", "project_cost", "last_year"):
        given = project(f.hours, **{**f.sheets, f"{P}Baseline": [r for r in BASELINE if r["name"] != name]})
        said = check(server, given, f.settled())
        assert [s for s in said if f"{P}Baseline" in s and name in s] and start_refused(server, given, f.settled()) == said


def test_a_plant_nobody_offers_for_is_named(server: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """With ``offer_rule = offer`` a plant needs an offer. The run stopped at its first day; now the check names the plant. ``missing_price = at_cost`` needs none."""
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    rules = {"offer_rule": "offer", "payment_rule": "market_price", "price_setting": "units", "missing_offer": "full"}
    for actors, where in (("table", f"{P}_decisions"), ("mago", f"{P}Rules")):
        given, stated = project(**{f"{P}Market": words(**rules)}), SETTINGS | {"actors": actors}
        said = check(server, given, stated)
        (one,) = [s for s in said if "nobody makes an offer for g" in s]
        assert where in one and "missing_price" in one and start_refused(server, given, stated) == said
        assert not [s for s in check(server, project(**{f"{P}Market": words(**rules, missing_price="at_cost")}), stated) if "nobody makes an offer" in s]


def dispatched(done: Played, asset: str, column: str = "mw") -> np.ndarray:
    return np.array([r[column] for r in done.results["dispatch"] if r["asset"] == asset])


def day(done: Played) -> list[float]:
    return [*dispatched(done, "g"), *done.smp(), done.paid("energy", "Works")]


def short(done: Played) -> list[float]:
    return [done.results["pasa"][0][k] for k in ("value", "mwh")]


def begun(done: Played) -> list[float]:
    return [r["quantity"] for r in done.results["decisions"] if (r["kind"], r["subject"]) == ("build", "new")]


def moved(done: Played) -> list[float]:
    return [*(r["mw"] for site in ("works", "other") for r in done.results["demand"] if r["site"] == site), *dispatched(done, "g"), done.paid("move", "Works")]


PAIR = load_of(2)
#: What a run gives, and what the formula gives.
MARKET_RESULTS: dict[str, tuple[Callable[[Played], Any], Any]] = {
    "a day of the market": (day, [*LOAD, COST, COST * DAY]),
    "a day at least cost (ST optimised)": (day, [*PAIR, COST, COST, COST * PAIR.sum()]),
    "a plan of the months (MT optimised)": (lambda d: [dispatched(d, "g").sum(), dispatched(d, "h").sum()], [50, PAIR.sum() - 50]),
    "adequacy (PASA simulated)": (short, [13, (PAIR - 50).sum()]),  # the most that is short, and all of it
    "adequacy (PASA optimised)": (short, [13, (PAIR - 50).sum()]),
    #: A MW saves (20 - 2) x 0.5 x 8760 = 78,840 a year and costs 1e5 a(r) + 20,000 = 31,746 (r = 10 %): all 10 MW are built, and give 5 MW in each hour.
    "building at least cost (LT optimised)": (lambda d: [*begun(d), *dispatched(d, "new"), *dispatched(d, "g")], [10, 5, 5, *(PAIR - 5)]),
    "demand of a year": (begun, [10]),
    "price outlook": (lambda d: d.seen("expected_price", "new"), 30),  # g has 60 MW, so h sets the price
    "must run": (lambda d: [*dispatched(d, "h"), *dispatched(d, "h", "market_mw")], [15, 63 - 60]),
    #: 8 MW leave, 8 x 0.5 = 4 MW arrive. The cost is for what leaves.
    "demand that moves": (moved, [63 - 8, 4, 63 - 4, 3 * 8]),
    "periods of a year": (lambda d: d.paid("energy", "Works"), 365 * COST * DAY),  # the day stands for 365
    "several years of one series": (lambda d: d.paid("energy", "Works"), 2 * COST * DAY),
    "steps of 2 h": (lambda d: [*dispatched(d, "g"), d.paid("energy", "Works")], [PAIR.mean(), COST * PAIR.sum()]),
}


@pytest.mark.parametrize("function", MARKET, ids=lambda f: f.name)
def test_the_result_of_a_stage_is_that_of_the_formula(server: dict[str, Any], function: MarketFunction) -> None:  # noqa: F811
    assert check(server, function.with_blanks(), function.settled()) == []
    read, expected = MARKET_RESULTS[function.name]
    np.testing.assert_allclose(read(play(function.with_blanks(), function.settings)), expected, rtol=1e-5)


def test_link_costs_and_demand_to_what_lt_builds() -> None:
    """At 1e6 a MW costs more than it saves; without any use nothing is saved."""
    assert begun(outcome("building at least cost (LT optimised)", **invests())) == []
    assert begun(outcome("demand of a year", **{f"{P}DemandPath": [{"demand": "use", "year": YEAR, "annual_mwh": 0.0}]})) == []


def test_day_ahead_refuses_an_unknown_carrier_and_reserve_says_when_it_cannot_be_held() -> None:
    f = ORDINARY_OF["day-ahead"]
    reserve = {"enabled": True, "providers": "all", "requirementType": "fixed", "requirementMw": 5.0}
    wrong = {"enabled": True, "carrierErrorPct": {"tide": 5.0}, "errorPersistence": 0.0, "errorCorrelation": 0.0}
    said = refused(dry_run, model(None, f.hours, **f.sheets), **{**f.options, "dayAheadConfig": wrong})
    assert "carrierErrorPct: no generator has the carrier tide" in said

    notes = run(model(None, f.hours, **f.sheets), **f.options, reserveConfig=reserve)["narrative"]
    assert not any("evaluates to zero" in n for n in notes)  # 5 MW are asked for; real time holds none of it

    g = ORDINARY_OF["stochastic"]
    assert "cannot be combined with stochastic" in refused(dry_run, model(g.unit, g.hours, **g.sheets), **g.options, reserveConfig=reserve)


def test_the_actor_market_does_not_start_while_the_experimental_functions_are_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from backend.app.main import app

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    sid, app_client = "test-market-switch", TestClient(app)
    model_store.save_model(sid, project(), filename="case.xlsx", scenario_name="")
    model_store.set_app_state(sid, {"project_ragnarok_settings": '{"showExperimental": false}'}, replace=False)
    for path, body in (("check", {"settings": SETTINGS}), ("runs", {"settings": SETTINGS}), ("dispatch", {"day": "2030-01-01"}), ("price-outlook", {"year": 2030}),
                       ("baseline/decide", {"way": "yearly", "year": 2030})):
        answer = app_client.post(f"/api/market/{path}", json={"sessionId": sid, **body})
        assert answer.status_code == 400 and answer.json()["detail"].startswith("Actor market is an experimental function, and they are off in this project."), path
