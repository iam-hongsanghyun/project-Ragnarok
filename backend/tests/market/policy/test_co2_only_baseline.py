"""A model with only CO2 gives the numbers it gave before the emissions code knew other pollutants (upgrade G2).

``fixtures/co2_only_baseline.json`` was captured on commit 5f702679, before that change, with
``python -m backend.tests.market.policy.test_co2_only_baseline``. Every number of every kept result block is compared.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.hook_registry import module_hooks
from backend.paths import BACKEND_DIR
from backend.market.structure.stages.chain import paths
from backend.run.engine.results import run_pypsa

FIXTURE = BACKEND_DIR / "tests" / "fixtures" / "co2_only_baseline.json"
RTOL, ATOL = 1e-7, 1e-6
KEPT = (
    "costBreakdown", "emissionsBreakdown", "co2Shadow", "appliedConstraints", "generatorEconomics", "meritOrder", "annualBudgets", "summary",
    "carrierMix", "generatorEnergy", "systemPriceSeries", "systemEmissionsSeries", "expansionResults", "chainPlan", "pathway", "stochastic",
    "fuelCosts", "companyStatement",
)
SCENARIO = {"carbonPrice": 0.0, "discountRate": 0.0}
CAP = {"name": "cap", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 2_600.0}


def model(**sheets: Any) -> dict[str, Any]:
    """48 h on one bus. Gas 0.2 t/MWh of fuel at 50 % (0.4 t/MWh), oil 0.3 at 100 %, wind free but 20 MW."""
    stamps = [s.isoformat() for s in pd.date_range("2030-01-01", periods=48, freq="h")]
    load = [100.0 + 60.0 * np.sin(i / 48 * 2 * np.pi) for i in range(48)]
    return {
        "snapshots": [{"snapshot": s} for s in stamps],
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas", "co2_emissions": 0.2}, {"name": "oil", "co2_emissions": 0.3}, {"name": "wind"}],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "loads-p_set": [{"snapshot": s, "L": float(v)} for s, v in zip(stamps, load)],
        "generators": [
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": 90, "marginal_cost": 30, "efficiency": 0.5, "owner": "A"},
            {"name": "gas2", "bus": "b", "carrier": "gas", "p_nom": 100, "marginal_cost": 42, "efficiency": 0.6, "owner": "B"},
            {"name": "oil", "bus": "b", "carrier": "oil", "p_nom": 200, "marginal_cost": 90, "owner": "B"},
            {"name": "wind", "bus": "b", "carrier": "wind", "p_nom": 20, "marginal_cost": 0, "owner": "A"},
        ],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        **sheets,
    }


def _run(m: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(m, {**SCENARIO, **(scenario or {})}, {"enableLoadShedding": False, **options})


def _varying() -> dict[str, Any]:
    m = model()
    m["generators-efficiency"] = [{"snapshot": r["snapshot"], "gas": 0.4 + 0.2 * (i % 3) / 2} for i, r in enumerate(m["snapshots"])]
    return m


def _priced_fuel() -> dict[str, Any]:
    m = model(RAGNAROK_VariableOM=[{"component": "Generator", "carrier": "gas", "vom": 2.0}])
    m["carriers"][0]["fuel_cost_thermal"] = 14.0
    return m


def _yearly(tonnes: float = 1_350.0) -> dict[str, Any]:
    annual = [{"component": "global_constraints", "name": "cap", "attribute": "constant", "annual": tonnes * 8760 / 48}]
    return model(global_constraints=[{**CAP, "constant": 0.0}], RAGNAROK_AnnualBudgets=annual)


ROLLING = {"rollingConfig": {"enabled": True, "horizonSnapshots": 24, "overlapSnapshots": 8}}


def _mt_then_st() -> dict[str, Any]:
    """The chain's own two steps on one limit: MT makes the plan, ST follows it."""
    m = model(global_constraints=[{**CAP, "constant": 1_350.0}])
    data = module_hooks.run_submit({
        "model": m, "scenario": dict(SCENARIO),
        "options": {"snapshotStart": 0, "snapshotCount": 48, "snapshotWeight": 1.0, "enableLoadShedding": False, "chainStage": {"kind": "dispatch"},
                    "chainSettings": {"stepHours": 4}, "rollingConfig": {"enabled": True, "horizonHours": 24, "overlapHours": 0}},
    })
    mt = run_pypsa(data["model"], data["scenario"], data["options"])
    st = _run({**m, paths.SHEET: mt["chainPlan"]["rows"]}, rollingConfig={"enabled": True, "horizonHours": 24, "overlapHours": 0})
    return {"mt": mt, "st": st}


def _pathway() -> dict[str, Any]:
    m = model()
    m["snapshots"] = [{**r, "period": p} for p in (2030, 2040) for r in m["snapshots"]]
    m["loads-p_set"] = [{**r, "period": p} for p in (2030, 2040) for r in m["loads-p_set"]]
    m["global_constraints"] = [{**CAP, "constant": 1_350.0 * 10, "investment_period": 2030}]
    periods = [{"period": 2030, "objectiveWeight": 1.0, "yearsWeight": 10.0}, {"period": 2040, "objectiveWeight": 0.5, "yearsWeight": 5.0}]
    return _run(m, carbonPriceSchedule=[{"year": 2030, "price": 20.0}, {"year": 2040, "price": 80.0}],
                pathwayConfig={"enabled": True, "periods": periods, "snapshotMappingMode": "explicit_period_column"})


def _stochastic() -> dict[str, Any]:
    override = {"sheet": "generators", "attribute": "marginal_cost", "scope": "carrier", "scope_value": "gas", "op": "multiply", "value": 2}
    return _run(model(), {"carbonPrice": 40.0}, stochasticConfig={"enabled": True, "scenarios": [
        {"name": "base", "weight": 0.6, "overrides": []}, {"name": "dear", "weight": 0.4, "overrides": [override]}]})


CASES: dict[str, Callable[[], dict[str, Any]]] = {
    "no_policy": lambda: _run(model()),
    "price": lambda: _run(model(), {"carbonPrice": 35.0}, companyStatementConfig={"enabled": True}),
    "price_varying_efficiency": lambda: _run(_varying(), {"carbonPrice": 35.0}),
    "price_with_fuel_costs": lambda: _run(_priced_fuel(), {"carbonPrice": 35.0}),
    "limit": lambda: _run(model(global_constraints=[{**CAP, "constant": 1_350.0}])),
    "yearly_limit": lambda: _run(_yearly()),
    "yearly_limit_rolling": lambda: _run(_yearly(1_800.0), {"carbonPrice": 10.0}, **ROLLING),
    "chain_stages": _mt_then_st,
    "pathway": _pathway,
    "stochastic": _stochastic,
}


def kept(result: dict[str, Any]) -> dict[str, Any]:
    if "mt" in result:
        return {k: kept(v) for k, v in result.items()}
    return json.loads(json.dumps({k: result.get(k) for k in KEPT}, default=str))


def compare(old: Any, new: Any, where: str) -> None:
    """Every value of ``old`` is in ``new``; keys that ``new`` has besides are allowed."""
    if isinstance(old, dict):
        assert isinstance(new, dict) and set(old) <= set(new), where
        for k, v in old.items():
            compare(v, new[k], f"{where}.{k}")
    elif isinstance(old, list):
        assert isinstance(new, list) and len(old) == len(new), where
        for i, (a, b) in enumerate(zip(old, new)):
            compare(a, b, f"{where}[{i}]")
    elif isinstance(old, (int, float)) and not isinstance(old, bool):
        np.testing.assert_allclose(new, old, rtol=RTOL, atol=ATOL, err_msg=where)
    else:
        assert old == new, where


@pytest.mark.parametrize("case", CASES)
def test_only_co2_gives_the_numbers_of_before(case: str) -> None:
    compare(json.loads(FIXTURE.read_text(encoding="utf-8"))[case], kept(CASES[case]()), case)


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps({k: kept(f()) for k, f in CASES.items()}, separators=(",", ":")), encoding="utf-8")
