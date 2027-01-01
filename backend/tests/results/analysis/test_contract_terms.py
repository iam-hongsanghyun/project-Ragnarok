"""Terms of the contract and price studies against hand-computed values (one bus, a few hours)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.results.analysis.contracts.procurement import _cost_coefficients, generate_scenarios
from backend.results.analysis.contracts.procurement.routes import OptimizeRequest, optimize
from backend.run.engine.results import run_pypsa

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _model() -> dict[str, list[dict[str, Any]]]:
    """Load 50, 150, 150, 50 MW; coal 100 MW at 20 and oil at 80: the price is 20, 80, 80, 20."""
    snaps = [f"2030-01-01T0{h}:00:00" for h in range(4)]
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "coal"}, {"name": "oil"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(snaps, (50, 150, 150, 50))],
        "generators": [
            {"name": "c", "bus": "b", "carrier": "coal", "p_nom": 100, "marginal_cost": 20, "owner": "A"},
            {"name": "o", "bus": "b", "carrier": "oil", "p_nom": 100, "marginal_cost": 80},
        ],
    }


def _run(**ppa: Any) -> dict[str, Any]:
    return run_pypsa(_model(), SCENARIO, {"ppaConfig": {"enabled": True, "volumeType": "flat", "flatMW": 10, "strikePrice": 50, **ppa}})


@pytest.mark.parametrize(("terms", "seller"), [
    ({}, 0.0),                                                    # 10 x (30 - 30 - 30 + 30)
    ({"structure": "floor"}, 600.0),                              # 10 x (30 + 30)
    ({"structure": "cap", "capPrice": 70}, -200.0),               # 10 x (-10 - 10)
    ({"structure": "collar", "capPrice": 70}, 400.0),
    ({"shape": [0, 1, 0.5] + [0] * 21}, -450.0),                  # 10 x (-30 - 15)
    ({"flatMW": -10, "structure": "floor"}, -600.0),              # the owner buys the floor's other side
])
def test_the_payment_of_each_structure(terms: dict[str, Any], seller: float) -> None:
    ppa = _run(**terms)["ppa"]
    np.testing.assert_allclose([ppa["sellerNet"], ppa["buyerNet"]], [seller, -seller], atol=0.02)


def test_a_contract_that_cannot_be_read_is_refused_and_a_bus_without_a_price_is_named() -> None:
    with pytest.raises(HTTPException, match="capPrice"):
        _run(structure="cap")
    result = _run(settlement="bus", settlementBus="nowhere")
    assert result["ppa"] is None
    assert any("nowhere" in n for n in result["narrative"])


def test_the_price_follows_the_unit_inside_its_limits() -> None:
    model = _model()
    model["storage_units"] = [{"name": "s", "bus": "b", "carrier": "battery", "p_nom": 200, "max_hours": 10, "marginal_cost": 1,
                               "state_of_charge_initial": 30, "cyclic_state_of_charge": False}]
    model["generators"][1]["p_nom"] = 0
    model["loads-p_set"][2]["L"] = 80  # one hour above the 100 MW of coal: the battery serves the last 50 MW from what it charged
    formation = run_pypsa(model, SCENARIO, {})["priceFormation"]
    assert formation["series"][1]["setterCarrier"] == "battery"
    assert formation["series"][1]["marginalCarrier"] == "coal"
    assert formation["series"][3]["setterCarrier"] == "coal"


def test_other_instruments_pay_as_stated() -> None:
    observed = generate_scenarios(np.array([20.0, 80.0]), n_bootstrap=0, hours=np.array([1.0, 2.0]))
    others = [{"kind": k, "strike": 50.0, "premium": 5.0, "minMw": -1.0, "maxMw": 1.0} for k in ("swap", "cap", "floor")]
    spot, coeff, names, bounds = _cost_coefficients(observed, np.array([1.0, 1.0]), {"others": others})
    np.testing.assert_allclose(spot, [180.0])
    # swap (55-20)*1 + (55-80)*2; cap 5*1 + (5-30)*2; floor (5-30)*1 + 5*2
    np.testing.assert_allclose(coeff, [[-15.0, -45.0, -15.0]])
    assert names == ["swap 1", "cap 2", "floor 3"]
    assert bounds == [(-1.0, 1.0)] * 3


def test_a_net_seller_is_calculated_and_a_short_load_refused() -> None:
    result = optimize(OptimizeRequest(prices=[10.0, 20.0, 30.0], loadMw=[-1.0, -2.0, -1.5], alpha=0.0, bootstrap=0, forward={"enabled": True, "price": 25, "minMw": -1, "maxMw": 0}))
    # load -1, -2, -1.5: 10 + 40 + 45 of income; one MW sold forward at 25 earns 75 - 60 more
    np.testing.assert_allclose([result["baseline"]["expectedCost"], result["optimal"]["expectedCost"]], [-95.0, -110.0])
    assert len(result["notes"]) == 1
    with pytest.raises(HTTPException) as short:
        optimize(OptimizeRequest(prices=[10.0, 20.0, 30.0], loadMw=[1.0, 2.0], alpha=0.0, bootstrap=0))
    assert short.value.status_code == 422
