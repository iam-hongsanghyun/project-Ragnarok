"""Runs that go through every place where the engine once imported a part give the numbers they gave then.

``fixtures/engine_parts_baseline.json`` was captured on commit 2b77d27a, before those imports were cut, with
``python -m backend.tests.run.test_engine_parts_baseline``. The objective, the dispatch, the prices, the notes and every kept result block of
every case are compared. Changed since: the summary states emissions below 1 kt in tonnes (06ba5724); the notes name the stochastic overrides that were applied.
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from backend.app.hook_registry import module_hooks
from backend.app.session.payloads import RunPayload
from backend.component.network.reduction.slice_model import slice_model
from backend.model.time.temporal_cluster import temporal_cluster
from backend.paths import BACKEND_DIR
from backend.run.engine import day_ahead
from backend.run.engine.network import cost_basis, validate_model
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.derive_outputs import derive_results_from_outputs
from backend.run.engine.results.from_outputs import derive_imported_result
from backend.tests.market.market.test_no_contract_baseline import priced
from backend.tests.market.policy.test_co2_only_baseline import CAP, SCENARIO, compare, model

FIXTURE = BACKEND_DIR / "tests" / "fixtures" / "engine_parts_baseline.json"
HOURS = 24
KEPT = (
    "objectiveValue", "narrative", "summary", "costBreakdown", "generatorEnergy", "systemPriceSeries", "storageSocSeries", "lineLoading",
    "nodalBalance", "appliedConstraints", "expansionResults", "co2Shadow", "annualBudgets", "stochastic", "rolling", "dayAhead", "fuelCosts",
    "fuelContracts", "pollutants", "emissionsBreakdown", "powerFlow", "contingency", "acFeasibility", "phaseShifters", "chainFollow",
)
SERIES = ("generators-p", "generators-status", "buses-marginal_price", "storage_units-state_of_charge", "storage_units-p", "lines-p0", "transformers-p0")
ROLLING = {"rollingConfig": {"enabled": True, "horizonHours": 12, "overlapHours": 4}}


def _short(m: dict[str, Any], hours: int = HOURS) -> dict[str, Any]:
    keep = {r["snapshot"] for r in m["snapshots"][:hours]}
    return {k: [r for r in rows if "snapshot" not in r or r["snapshot"] in keep] for k, rows in m.items()}


def _run(m: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    """A run whose result also holds the objective of the (last) problem."""
    with module_hooks.isolated(empty=False):
        module_hooks.register("study", "objective-probe", lambda ctx: {"objectiveValue": float(ctx.network.objective)}, module="test",
                              order=1, payload_keys=("objectiveValue",))
        return run_pypsa(m, {**SCENARIO, **(scenario or {})}, {"enableLoadShedding": False, **options})


def _carbon_and_yearly_budget() -> dict[str, Any]:
    annual = [
        {"component": "global_constraints", "name": "cap", "attribute": "constant", "annual": 1_000.0 * 8760 / HOURS},
        {"component": "generators", "name": "gas", "attribute": "e_sum_max", "annual": 1_200.0 * 8760 / HOURS},
    ]
    return _short(model(global_constraints=[{**CAP, "constant": 0.0}], RAGNAROK_AnnualBudgets=annual))


def _stochastic() -> dict[str, Any]:
    dear = {"sheet": "generators", "attribute": "marginal_cost", "scopeType": "carrier", "scopeValue": "gas", "operation": "multiply", "value": 2}
    more = {"sheet": "loads", "attribute": "p_set", "scopeType": "all", "scopeValue": "", "operation": "multiply", "value": 1.2}
    return _run(_short(model()), {"carbonPrice": 40.0}, stochasticConfig={"enabled": True, "scenarios": [
        {"name": "base", "weight": 0.6, "overrides": []}, {"name": "dear", "weight": 0.4, "overrides": [dear, more]}]})


def _contracts_and_cap() -> dict[str, Any]:
    m = priced(RAGNAROK_FuelContracts=[{"name": "LNG", "carrier": "gas", "price": 9.0, "quantity": 3_200.0 * 8760 / HOURS,
                                        "take_or_pay": 2_500.0 * 8760 / HOURS}])
    m["RAGNAROK_CarrierOutputCap"] = [{"snapshot": r["snapshot"], "gas": 105.0 if 4 <= i < 16 else None} for i, r in enumerate(m["snapshots"])]
    return _short(m)


def _units(**sheets: Any) -> dict[str, Any]:
    """Slow coal, fast gas, wind and a battery on one bus, with a forecast of the load."""
    m = _short(model(**sheets))
    at = [r["snapshot"] for r in m["snapshots"]]
    m["carriers"] += [{"name": "coal", "co2_emissions": 0.34}, {"name": "battery"}]
    m["generators"] = [
        {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 90, "marginal_cost": 12, "p_min_pu": 0.4, "committable": True, "start_up_cost": 900.0,
         "min_up_time": 4, "up_time_before": 0},
        {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 120, "marginal_cost": 45, "efficiency": 0.5},
        {"name": "wind", "bus": "b", "carrier": "wind", "p_nom": 60, "marginal_cost": 0.5},
    ]
    m["generators-p_max_pu"] = [{"snapshot": s, "wind": round(0.2 + 0.6 * ((i * 7) % 11) / 10, 3)} for i, s in enumerate(at)]
    m["storage_units"] = [{"name": "battery", "bus": "b", "carrier": "battery", "p_nom": 25, "max_hours": 4, "efficiency_store": 0.95,
                           "efficiency_dispatch": 0.9, "marginal_cost": 0.1}]
    m[day_ahead.LOAD_SHEET] = [{"snapshot": r["snapshot"], "L": round(r["L"] * (1.05 if i % 3 else 0.9), 3)} for i, r in enumerate(m["loads-p_set"])]
    return m


def _day_ahead() -> dict[str, Any]:
    return _run(_units(), enableLoadShedding=True, loadSheddingCost=3000.0,
                rollingConfig={"enabled": True, "horizonHours": 12, "overlapHours": 0},
                dayAheadConfig={"enabled": True, "intervalHours": 2, "lookaheadHours": 2, "windErrorPct": 15, "errorPersistence": 0.9, "errorCorrelation": 0.5, "seed": 3})


def _follows_a_storage_plan() -> dict[str, Any]:
    at = [r["snapshot"] for r in model()["snapshots"]]
    plan = [{"kind": "storage_level", "name": "battery", "time": at[i], "value": level, "unit": "MWh", "price": 30.0 + i, "method": "target", "band": 0.25}
            for i, level in ((0, 0.0), (6, 40.0), (12, 80.0), (18, 30.0), (24, 0.0))]
    m = _units(RAGNAROK_ChainPaths=plan)
    return _run(m, enableLoadShedding=True, loadSheddingCost=3000.0, **ROLLING)


def _grid(hours: int = 3, *, solved: bool = False) -> dict[str, Any]:
    """Three buses in a ring. ``solved``: for an optimisation, so without a stated output (PyPSA would keep it)."""
    at = [f"2030-01-01T{h:02d}:00:00" for h in range(hours)]
    stated = {} if solved else {"p_set": 150.0}
    return {
        "buses": [{"name": b, "v_nom": 380.0} for b in ("A", "B", "C")],
        "carriers": [{"name": "gas"}, {"name": "coal"}],
        "snapshots": [{"snapshot": s} for s in at],
        "lines": [{"name": f"{a}{b}", "bus0": a, "bus1": b, "x": x, "r": 0.01, "s_nom": 150.0} for a, b, x in (("A", "B", 0.1), ("B", "C", 0.12), ("A", "C", 0.2))],
        "generators": [
            {"name": "cheap", "bus": "A", "carrier": "coal", "p_nom": 400.0, "marginal_cost": 10.0, **stated},
            {"name": "dear", "bus": "C", "carrier": "gas", "p_nom": 300.0, "marginal_cost": 60.0, **stated},
        ],
        "loads": [{"name": "L", "bus": "C", "p_set": 200.0}, {"name": "K", "bus": "B", "p_set": 40.0, "q_set": 5.0}],
        "loads-p_set": [{"snapshot": s, "L": 200.0 + 40.0 * i} for i, s in enumerate(at)],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
    }


def _shifter() -> dict[str, Any]:
    m = _grid(solved=True)
    m["transformers"] = [{"name": "pst", "bus0": "A", "bus1": "B", "x": 0.1, "s_nom": 60.0, "phase_shift_min": -8.0, "phase_shift_max": 8.0}]
    return m


def _grown() -> dict[str, Any]:
    m = _grid(solved=True)
    for line in m["lines"]:
        line.update(s_nom_extendable=True, capital_cost=20.0, length=100.0)
    return m


def _read_back(kind: str) -> dict[str, Any]:
    """A solved run with priced and limited pollutants and a fuel contract, read again from its stored outputs."""
    m = _contracts_and_cap()
    del m["RAGNAROK_CarrierOutputCap"]
    m["RAGNAROK_Pollutants"] = [{"name": "SOx", "price": 900.0, "limit": 2.4 * 8760 / HOURS}]
    m["RAGNAROK_EmissionFactors"] = [{"pollutant": "SOx", "carrier": "gas", "factor": 0.3, "unit": "kg/MWh_fuel"},
                                     {"pollutant": "SOx", "carrier": "oil", "factor": 1.2, "unit": "kg/MWh_fuel"}]
    scenario = {**SCENARIO, "carbonPrice": 25.0}
    solved = _run(m, scenario)
    if kind == "solved":
        return solved
    options = {"enableLoadShedding": False, "buildVersion": 4}
    if kind == "imported":
        return derive_imported_result(m, scenario, options, solved["outputs"])
    return derive_results_from_outputs(m, solved["outputs"], scenario, options)


def _new_time_axis(change: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    m = _contracts_and_cap()
    m["RAGNAROK_CarrierOutputFloor"] = [{"snapshot": r["snapshot"], "gas": 10.0 + i} for i, r in enumerate(m["snapshots"])]
    return change(m)["model"]


def _old_workbook() -> dict[str, Any]:
    m = _short(model())
    m["RAGNAROK_Schema"] = [{"ragnarok_schema_version": 2}]
    m["generators"][0].update(e_sum_max=8_000.0, ramp_limit_up=0.5)
    m["generators"][2]["e_sum_max"] = 1e12
    out, report = cost_basis.migrate_cost_basis(m, discount_rate=0.05)
    part, half = cost_basis.migrate_cost_basis(m, discount_rate=0.05, time_units=False)
    return {"model": out, "report": report.as_dict(), "notes": report.notes, "budgetsOnly": {"model": part, "report": half.as_dict()}}


def _checked(options: dict[str, Any], *rows: dict[str, Any], **carriers: Any) -> dict[str, Any]:
    m = _short(model(global_constraints=list(rows)), 4)
    m["carriers"][0].update(carriers)
    return validate_model(RunPayload(model=m, scenario=dict(SCENARIO), options=options))


CASES: dict[str, Callable[[], dict[str, Any]]] = {
    "carbon_and_yearly_budget": lambda: _run(_carbon_and_yearly_budget(), {"carbonPrice": 12.0}),
    "carbon_and_yearly_budget_rolling": lambda: _run(_carbon_and_yearly_budget(), {"carbonPrice": 12.0}, **ROLLING),
    "yearly_budget_switched_off": lambda: _run(
        {k: v for k, v in _carbon_and_yearly_budget().items() if k != "global_constraints"}, annualBudgets={"enabled": False}),
    "stochastic": _stochastic,
    "contracts_and_cap_rolling": lambda: _run(_contracts_and_cap(), **ROLLING),
    "day_ahead": _day_ahead,
    "storage_plan_rolling": _follows_a_storage_plan,
    "power_flow": lambda: _run(_grid(), powerFlowConfig={"enabled": True}),
    "power_flow_linear": lambda: _run(_grid(), powerFlowConfig={"enabled": True, "linear": True}),
    "n_minus_1": lambda: _run(_grid(), contingencyConfig={"enabled": True}),
    "power_flow_after_the_solve": lambda: _run(_shifter(), nonLinearPowerFlowAfterOptimise={"enabled": True, "distributeSlack": True}),
    "lines_grow_in_rounds": lambda: _run(_grown(), iterativeExpansion={"enabled": True, "maxIterations": 4}),
    "pollutants_solved": lambda: _read_back("solved"),
    "pollutants_imported": lambda: _read_back("imported"),
    "pollutants_derived": lambda: _read_back("derived"),
    "axis_blocks": lambda: _new_time_axis(lambda m: temporal_cluster(m, method="resample", offset="4h")),
    "axis_filter": lambda: _new_time_axis(lambda m: slice_model(m, start=3, end=9)),
    "old_workbook": _old_workbook,
    "checks_found": lambda: _checked({"consistencyCheck": True}, {**CAP, "sense": "<"}, max_growth=5.0),
    "checks_consistency": lambda: _checked({"consistencyCheck": {"strict": ["all"], "checkDtypes": True}}, CAP, max_growth=5.0),
}
#: Cases that are not a run: every value is kept.
WHOLE = ("axis_blocks", "axis_filter", "old_workbook", "checks_found", "checks_consistency")


def kept(name: str, result: dict[str, Any]) -> dict[str, Any]:
    if name not in WHOLE:
        series = (result.get("outputs") or {}).get("series") or {}
        result = {**{k: result.get(k) for k in KEPT}, "series": {k: series[k] for k in SERIES if k in series},
                  "static": (result.get("outputs") or {}).get("static")}
    return json.loads(json.dumps(result, default=str))


@pytest.mark.parametrize("name", CASES)
def test_the_result_is_the_one_before_the_cut(name: str) -> None:
    compare(json.loads(FIXTURE.read_text(encoding="utf-8"))[name], kept(name, CASES[name]()), name)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURE
    whole = len(sys.argv) > 2  # everything, for a comparison by hand
    found = {k: json.loads(json.dumps(run(), default=str)) if whole else kept(k, run()) for k, run in CASES.items()}
    target.write_text(json.dumps(found, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
