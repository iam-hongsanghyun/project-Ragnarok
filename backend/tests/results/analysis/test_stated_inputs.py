"""A study that is switched on and lacks a value stops before the solve with the name of the value and where to enter it."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.results.analysis import is_given, missing, required
from backend.results.analysis.bidding.strategic import highest_level
from backend.results.analysis.company.company_statement import build_company_statement
from backend.results.analysis.company.finance import build_company_finance
from backend.results.analysis.contracts.procurement.routes import OptimizeRequest, optimize
from backend.run.engine.results import run_pypsa
from backend.tests.results.analysis.test_ess import _solved_base

SCENARIO = {"discountRate": 0.05, "carbonPrice": 0.0}
ESS = {"enabled": True, "bus": "b", "maxHours": 1, "minSizeMW": 1, "maxSizeMW": 1, "steps": 1, "capitalCostPerMW": 1000, "lifetimeYears": 15}
SWAP = {"enabled": True, "removeFilters": [{"field": "carrier", "values": ["gas"]}], "addCarrier": "wind", "addCapitalCost": 10, "addMarginalCost": 0}


def _model() -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas"}],
        "snapshots": [{"snapshot": f"2030-01-01T0{h}:00:00"} for h in range(3)],
        "loads": [{"name": "L", "bus": "b", "p_set": 100}],
        "generators": [{"name": "g1", "bus": "b", "carrier": "gas", "p_nom": 300, "marginal_cost": 50, "owner": "Acme"}],
    }


def _without(cfg: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in cfg.items() if k not in keys}


@pytest.mark.parametrize(
    ("options", "name", "field"),
    [
        ({"outageMcConfig": {"enabled": True}}, "The forced outage rate of", "outageMcConfig.forcedOutageRate"),
        ({"outageMcConfig": {"enabled": True, "forcedOutageRate": 0.05}}, "The mean time to repair", "outageMcConfig.mttrHours"),
        ({"elccConfig": {"enabled": True}}, "The forced outage rate of", "elccConfig.forcedOutageRate"),
        ({"convergenceConfig": {"enabled": True, "forcedOutageRate": 0.05, "mttrHours": 48, "maintenanceEnabled": True}}, "maintenance", "convergenceConfig.maintenanceWeeks"),
        *(({"essConfig": _without(ESS, k)}, "", f"essConfig.{k}") for k in ("maxHours", "maxSizeMW", "lifetimeYears", "capitalCostPerMW")),
        *(({"assetSwapConfig": _without(SWAP, k)}, "", f"assetSwapConfig.{k}") for k in ("addCapitalCost", "addMarginalCost")),
        ({"assetSwapConfig": {**SWAP, "addStorageMW": 5}}, "The duration of the paired storage", "assetSwapConfig.addStorageHours"),
        ({"financeConfig": {"enabled": True, "gearing": 0.5}}, "The interest rate of the loan", "financeConfig.interestRate"),
        ({"merchantConfig": {"enabled": True, "owner": "Acme", "priceSource": "series"}}, "The price the assets sell at", "merchantConfig.flatPrice"),
        ({"bidStrategyConfig": {"enabled": True, "owner": "Acme"}}, "The markup", "bidStrategyConfig.markup"),
        ({"bidStrategyConfig": {"enabled": True, "owner": "Acme", "mode": "optimal"}}, "The highest markup", "bidStrategyConfig.maxMarkup"),
        ({"ppaConfig": {"enabled": True, "owner": "Acme"}}, "The strike price", "ppaConfig.strikePrice"),
        ({"ppaConfig": {"enabled": True, "owner": "Acme", "volumeType": "flat", "strikePrice": 50}}, "The block of the contract", "ppaConfig.flatMW"),
        ({"lmpDecompositionConfig": {"enabled": True, "referenceMode": "bus"}}, "The reference bus", "lmpDecompositionConfig.referenceBus"),
    ],
)
def test_a_missing_input_is_named_with_its_place(options: dict[str, Any], name: str, field: str) -> None:
    with pytest.raises(HTTPException) as stop:
        run_pypsa(_model(), SCENARIO, options)
    detail = str(stop.value.detail)
    assert stop.value.status_code == 400 and name in detail and field in detail and "not given. Enter" in detail


def test_the_neutral_value_of_what_is_not_required() -> None:
    """No loan, no efficiency loss, no lifetime: the studies run; a company whose asset has no lifetime is named and has no cash flow."""
    res = run_pypsa(_model(), SCENARIO, {"essConfig": ESS, "financeConfig": {"enabled": True}})
    assert res["essBusinessCase"]["roundTripEfficiency"] == 1.0
    assert res["companyFinance"] is None  # Acme is the only company
    notes: list[str] = []
    model = {"generators": [{"name": "base1", "owner": "Acme"}]}
    assert build_company_finance(_solved_base(), model, owner_column="owner", discount_rate=0.05, currency="€", run_notes=notes) is None
    assert any("The lifetime of" in n and "base1" in n and "financeConfig.defaultLifetimeYears" in n for n in notes), notes


def test_a_statement_without_a_loan_has_no_interest() -> None:
    out = build_company_statement(_solved_base(), {"generators": [{"name": "base1", "owner": "Acme"}]}, owner_column="owner", currency="€", emissions_factors={}, debt={})
    assert out is not None and out["companies"][0]["interest"] == 0.0


def test_the_ranges_of_the_strategic_study_are_stated() -> None:
    with pytest.raises(ValueError, match=r"The highest adder on the bids .* is not given. Enter it in"):
        highest_level({})
    assert highest_level({"maxAdder": 0}) == 0.0


@pytest.mark.parametrize("forward", [{"enabled": True, "maxMw": 1}, {"enabled": True, "price": 25}])
def test_the_procurement_has_no_price_of_its_own(forward: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="prices"):
        OptimizeRequest(loadMw=[1.0, 1.0])
    with pytest.raises(HTTPException) as stop:
        optimize(OptimizeRequest(prices=[10.0, 20.0], loadMw=[1.0, 1.0], forward=forward, alpha=0.0, bootstrap=0))
    assert stop.value.status_code in (400, 422) and "not given. Enter it in" in str(stop.value.detail)


def test_zero_is_a_value_and_blank_is_none() -> None:
    assert is_given(0) and is_given(0.0) and not is_given(None) and not is_given("")
    np.testing.assert_allclose(required(0, "x", "y"), 0.0)
    assert str(missing("The rates", "the sheet", "are")) == "The rates are not given. Enter them in the sheet."
