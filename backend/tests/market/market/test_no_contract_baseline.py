"""A model with fuel prices and no fuel contract gives the numbers it gave before contracts existed (upgrade G3).

``fixtures/no_contract_baseline.json`` was captured on commit d299ca56, before that change, with
``python -m backend.tests.market.market.test_no_contract_baseline``. Every number of every kept result block is compared.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from backend.app.hook_registry import module_hooks
from backend.paths import BACKEND_DIR
from backend.market.structure.stages.chain import paths
from backend.run.engine.results import run_pypsa
from backend.tests.market.policy.test_co2_only_baseline import SCENARIO, _run, compare, kept, model

FIXTURE = BACKEND_DIR / "tests" / "fixtures" / "no_contract_baseline.json"
ROLLING = {"rollingConfig": {"enabled": True, "horizonHours": 24, "overlapHours": 0}}


def priced(**sheets: Any) -> dict[str, Any]:
    """The model of the CO2 baseline with a gas price that moves, a flat oil price and a variable O&M."""
    m = model(RAGNAROK_VariableOM=[{"component": "Generator", "carrier": "gas", "vom": 2.0}], **sheets)
    m["RAGNAROK_FuelPrices"] = [{"snapshot": r["snapshot"], "gas": 14.0 + i % 5} for i, r in enumerate(m["snapshots"])]
    m["carriers"][1]["fuel_cost_thermal"] = 70.0
    m["generators"][2]["efficiency"] = 0.9
    return m


def _links() -> dict[str, Any]:
    """Gas from a priced supply generator and from a priced bus without one."""
    m = priced()
    m["buses"] += [{"name": "gas bus", "carrier": "gas"}, {"name": "oil bus", "carrier": "oil"}]
    m["generators"] = [g for g in m["generators"] if g["name"] != "oil"] + [
        {"name": "gas supply", "bus": "gas bus", "carrier": "gas", "p_nom": 1000}, {"name": "oil supply", "bus": "oil bus", "carrier": "wind", "p_nom": 1000}]
    m["links"] = [{"name": "ccgt", "bus0": "gas bus", "bus1": "b", "carrier": "gas", "p_nom": 100, "efficiency": 0.55},
                  {"name": "engine", "bus0": "oil bus", "bus1": "b", "carrier": "oil", "p_nom": 300, "efficiency": 0.4}]
    return m


def _budgeted() -> dict[str, Any]:
    return priced(RAGNAROK_PeriodBudgets=[{"name": "gas energy", "measure": "energy", "carrier": "gas", "sense": "<=", "value": 3_000.0}])


def _committed() -> dict[str, Any]:
    m = priced()
    m["generators"][1].update(committable=True, p_min_pu=0.4, start_up_cost=500.0)
    return m


def mt_then_st(m: dict[str, Any], step_hours: float = 4) -> dict[str, Any]:
    """MT makes the plan, ST follows it."""
    data = module_hooks.run_submit({
        "model": m, "scenario": dict(SCENARIO),
        "options": {"snapshotStart": 0, "snapshotCount": 48, "snapshotWeight": 1.0, "enableLoadShedding": False, "chainStage": {"kind": "dispatch"},
                    "chainSettings": {"stepHours": step_hours}, **ROLLING},
    })
    mt = run_pypsa(data["model"], data["scenario"], data["options"])
    return {"mt": mt, "st": _run({**m, paths.SHEET: mt["chainPlan"]["rows"]}, **ROLLING)}


def pathway(m: dict[str, Any], **options: Any) -> dict[str, Any]:
    for sheet in ("snapshots", "loads-p_set", "RAGNAROK_FuelPrices"):
        if sheet in m and sheet != "RAGNAROK_FuelPrices":
            m[sheet] = [{**r, "period": p} for p in (2030, 2040) for r in m[sheet]]
    periods = [{"period": 2030, "objectiveWeight": 1.0, "yearsWeight": 10.0}, {"period": 2040, "objectiveWeight": 0.5, "yearsWeight": 5.0}]
    return _run(m, pathwayConfig={"enabled": True, "periods": periods, "snapshotMappingMode": "explicit_period_column"}, **options)


def _stochastic() -> dict[str, Any]:
    override = {"sheet": "carriers", "attribute": "fuel_price", "scope": "name", "scope_value": "gas", "op": "multiply", "value": 2}
    return _run(priced(), stochasticConfig={"enabled": True, "scenarios": [
        {"name": "base", "weight": 0.6, "overrides": []}, {"name": "dear", "weight": 0.4, "overrides": [override]}]})


CASES: dict[str, Callable[[], dict[str, Any]]] = {
    "price": lambda: _run(priced(), {"carbonPrice": 35.0}, companyStatementConfig={"enabled": True}),
    "links": lambda: _run(_links()),
    "commitment": lambda: _run(_committed()),
    "rolling_budget": lambda: _run(_budgeted(), **ROLLING),
    "chain_stages": lambda: mt_then_st(_budgeted()),
    "pathway": lambda: pathway(priced()),
    "stochastic": _stochastic,
}


@pytest.mark.parametrize("case", CASES)
def test_without_contracts_the_numbers_are_those_of_before(case: str) -> None:
    compare(json.loads(FIXTURE.read_text(encoding="utf-8"))[case], kept(CASES[case]()), case)


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps({k: kept(f()) for k, f in CASES.items()}, separators=(",", ":")), encoding="utf-8")
