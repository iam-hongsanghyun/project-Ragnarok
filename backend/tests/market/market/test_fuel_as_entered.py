"""Fuel costs with what the user enters: storage VOM, amounts below 0, own price units, buses named otherwise. Hand-computed."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.market.market import fuel as fc
from backend.market.market.fuel import contracts, edit
from backend.run.engine.network import build_network


def _model(**sheets: Any) -> dict[str, Any]:
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "coal", "fuel_cost_thermal": 20.0}],
        "snapshots": [{"snapshot": f"2030-01-01T{h:02d}:00:00"} for h in range(2)],
        "loads": [{"name": "L", "bus": "b", "p_set": 10.0}],
        "generators": [{"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 50, "efficiency": 0.4}],
        **sheets,
    }


def _cost(model: dict[str, Any], sheet: str, name: str) -> tuple[list[float], str]:
    n, notes = build_network(model, {"carbonPrice": 0.0, "discountRate": 0.0}, {})
    return list(getattr(n, sheet + "_t").marginal_cost[name]), " ".join(map(str, notes))


def test_a_storage_unit_has_a_vom_on_what_it_discharges() -> None:
    model = _model(storage_units=[{"name": "s", "bus": "b", "p_nom": 5, "max_hours": 2}], RAGNAROK_VariableOM=[{"component": "StorageUnit", "name": "s", "vom": 1.5}])
    assert _cost(model, "storage_units", "s")[0] == [1.5, 1.5]


def test_a_vom_and_a_multiplier_below_0_are_used() -> None:
    """20 / 0.4 - 4 = 46."""
    model = _model(RAGNAROK_VariableOM=[{"component": "Generator", "carrier": "coal", "vom": -4}])
    np.testing.assert_allclose(_cost(model, "generators", "coal")[0], [46.0, 46.0], rtol=1e-12)
    assert fc.read_price_scenarios({"RAGNAROK_FuelPriceScenarios": [{"scenario": "a", "carrier": "coal", "multiplier": -1}]})[0].multiplier == -1


def test_a_flat_price_that_is_text_stops_the_run() -> None:
    with pytest.raises(HTTPException) as stopped:
        _cost(_model(carriers=[{"name": "coal", "fuel_cost_thermal": "20 USD"}]), "generators", "coal")
    assert "'20 USD'" in str(stopped.value.detail)


def test_an_efficiency_below_0_is_used_with_a_note_and_0_says_why_it_cannot_be() -> None:
    """20 / -0.5 = -40."""
    model = _model()
    model["generators"][0]["efficiency"] = -0.5
    cost, notes = _cost(model, "generators", "coal")
    np.testing.assert_allclose(cost, [-40.0, -40.0], rtol=1e-12)
    assert "used as entered" in notes
    model["generators"][0]["efficiency"] = 0
    with pytest.raises(HTTPException, match="fuel price / 0"):
        _cost(model, "generators", "coal")


def test_a_bus_carrier_is_electricity_when_the_user_says_so() -> None:
    model = _model(buses=[{"name": "b", "carrier": "HV"}])
    del model["generators"][0]["efficiency"]
    cost, notes = _cost(model, "generators", "coal")
    assert cost == [20.0, 20.0] and "'HV' is read as a fuel" in notes
    model["carriers"].append({"name": "HV", "is_electricity": True})
    cost, notes = _cost(model, "generators", "coal")  # now it burns coal, and a blank efficiency is 1
    assert cost == [20.0, 20.0] and "no efficiency is stated for Generator coal" in notes
    model["generators"][0]["efficiency"] = 0.4
    cost, notes = _cost(model, "generators", "coal")
    np.testing.assert_allclose(cost, [50.0, 50.0], rtol=1e-12)
    assert "read as a fuel" not in notes


def test_a_price_is_stated_in_the_unit_of_the_carriers_sheet() -> None:
    """30 per tonne with 7.5 MWh in a tonne = 4 per MWh of heat; the built-in unit of coal does not matter."""
    model = {"carriers": [{"name": "coal", "fuel_unit": "tonne", "fuel_unit_mwh": 7.5}, {"name": "straw", "fuel_unit": "bale", "fuel_unit_mwh": 0}]}
    np.testing.assert_allclose(edit.convert_price("coal", 30, "tonne", model), 4.0, rtol=1e-12)
    with pytest.raises(HTTPException, match="above 0"):
        edit.convert_price("straw", 1, "bale", model)


def test_a_contract_can_pay_the_buyer_but_not_for_fuel_that_is_not_taken() -> None:
    row = {"name": "c", "carrier": "gas", "price": -2, "quantity": 5}
    assert contracts.read({contracts.SHEET: [row]})[0].price == -2
    with pytest.raises(ValueError, match="no linear form"):
        contracts.read({contracts.SHEET: [{**row, "take_or_pay": 3}]})
    assert contracts.read({contracts.SHEET: [{**row, "take_or_pay": 3, "unused_price": 0}]})[0].unused_price == 0
