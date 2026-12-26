"""``runMeta.totalCost``: the cost of a run before its lines are rounded, on every path that builds a cost breakdown."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from backend.app.hook_registry import module_hooks
from backend.component.demand.flexible import flexibility
from backend.run.engine.network.cost_basis import BUILD_VERSION_KEY, CURRENT_SCHEMA_VERSION
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.derive_outputs import derive_results_from_outputs
from backend.market.structure.stages.chain import figures
from backend.tests import _base_model as base

COST = {"coal": 10.0007, "gas": 20.0013, "oil": 50.013}  # currency/MWh: the total has a fraction
CARBON = 0.37  # currency/t
STORED = {"enableLoadShedding": False, BUILD_VERSION_KEY: CURRENT_SCHEMA_VERSION}  # as the run store writes the options of a run
SCENARIO = {"carbonPrice": CARBON, "discountRate": 0.05}
EXACT = sum(base.ENERGY[k] * COST[k] + CARBON * base.TONNES[k] for k in COST)
WINDOWS = {"rollingConfig": {"enabled": True, "horizonHours": 4, "overlapHours": 0}}
WEIGHTS = {2030: 1.0, 2040: 0.7}
PERIODS = {"pathwayConfig": {"enabled": True, "snapshotMappingMode": "repeat_all_snapshots",
                             "periods": [{"period": y, "objectiveWeight": w, "yearsWeight": 1.0} for y, w in WEIGHTS.items()]}}


def _model(*more: dict[str, Any]) -> dict[str, Any]:
    model = deepcopy(base.SHEETS)
    for row in model["generators"]:
        row["marginal_cost"] = COST[row["name"]]
    model["generators"] += more
    return model


def _run(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    """A run whose result also holds the objective of the solver."""
    with module_hooks.isolated(empty=False):
        module_hooks.register("study", "objective-probe", lambda ctx: {"objectiveValue": float(ctx.network.objective)}, module="test",
                              order=1, payload_keys=("objectiveValue",))
        return run_pypsa(model, dict(SCENARIO), {"enableLoadShedding": False, **options})


def _total(result: dict[str, Any]) -> float:
    return result["runMeta"]["totalCost"]


def _lines(result: dict[str, Any]) -> float:
    return sum(r["value"] for r in result["costBreakdown"])


@pytest.mark.parametrize("options", [{}, WINDOWS], ids=["one solve", "windows"])
def test_total_is_the_sum_before_rounding(options: dict[str, Any]) -> None:
    model = _model()
    result = _run(model, **options)
    assert _total(result) == pytest.approx(EXACT, rel=1e-9)
    assert abs(_lines(result) - EXACT) > 0.01 and all(isinstance(r["value"], int) for r in result["costBreakdown"])
    derived = derive_results_from_outputs(model, result["outputs"], SCENARIO, STORED)
    assert _total(derived) == pytest.approx(EXACT, rel=1e-9)
    assert figures.of_result(result)["cost"] == _total(result)


@pytest.mark.parametrize("options", [{}, PERIODS], ids=["one year", "periods"])
def test_total_with_sized_assets_is_the_objective(options: dict[str, Any]) -> None:
    """Capital and fixed cost are rounded per asset in the expansion results; the total takes them before that."""
    new = [{"name": n, "bus": "grid", "carrier": "gas", "p_nom": 0, "p_nom_extendable": True, "p_nom_min": 3, "p_nom_max": 3, "marginal_cost": 1.0, "efficiency": 0.5,
            "capital_cost": cost, "fom_cost": 150.0, "lifetime": 30, "build_year": 2030, "discount_rate": 0.05} for n, cost in (("a", 1111.0), ("b", 1112.0))]
    model = _model(*new)
    result = _run(model, **options)
    assert [r["p_nom_opt_mw"] for r in result["expansionResults"]] == [3, 3]
    assert _total(result) == pytest.approx(result["objectiveValue"], rel=1e-9)
    assert abs(_lines(result) - _total(result)) > 0.01
    if options:
        parts = [derive_results_from_outputs(model, result["outputs"], SCENARIO, {**STORED, **options}, period=y) for y in WEIGHTS]
        assert sum(map(_total, parts)) == pytest.approx(_total(result), rel=1e-6)


def test_runs_stored_without_the_total_use_the_lines_and_say_so() -> None:
    def bundle(fixed: bool, value: int, **meta: float) -> dict[str, Any]:
        return {"options": {"flexDemandFixed": fixed}, "result": {"costBreakdown": [{"label": "Fuel cost", "value": value}], "runMeta": {"modeledHours": 8.0, **meta}}}

    new, old = bundle(True, 900, totalCost=900.4), bundle(False, 600)
    assert flexibility.system_value(new, old)["value"] == pytest.approx(300.4)
    assert len(flexibility.system_notes(new, old)) == 1
    assert flexibility.system_notes(new, bundle(False, 600, totalCost=599.9)) == []
