"""Terms of the contract and price studies against hand-computed values (one bus, a few hours)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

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


def test_a_contract_that_cannot_be_read_and_an_unknown_bus_are_refused_by_name() -> None:
    with pytest.raises(HTTPException, match="capPrice"):
        _run(structure="cap")
    with pytest.raises(HTTPException, match="'nowhere' is not a bus of the model"):
        _run(settlement="bus", settlementBus="nowhere")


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
