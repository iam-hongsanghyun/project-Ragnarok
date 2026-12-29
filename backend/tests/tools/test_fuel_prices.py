"""I5 fuel-price importer — unit conversions to €/MWh thermal.

The conversions are the whole point (users hand-type €/MWh from $/MMBtu etc.),
so pin them against the documented energy contents.
"""
from __future__ import annotations

import pytest

from backend.app.units.fuel import MMBTU_PER_MWH
from backend.tools.data.databases.fuel_prices import convert_fuel_prices
from backend.tools.data.registry import registered_databases


def test_gas_mmbtu_to_mwh_thermal() -> None:
    rows = convert_fuel_prices({"gas_price": 10.0})
    gas = next(r for r in rows if r["name"] == "gas")
    assert gas["fuel_cost_thermal"] == pytest.approx(10.0 * MMBTU_PER_MWH, abs=1e-3)  # ≈ 34.12
    assert gas["raw_unit"] == "currency/MMBtu"


def test_coal_oil_biomass_divide_by_energy_content() -> None:
    rows = {r["name"]: r for r in convert_fuel_prices(
        {"coal_price": 120.0, "coal_content": 6.978, "oil_price": 85.0, "oil_content": 1.699, "biomass_price": 150.0, "biomass_content": 4.9})}
    assert rows["coal"]["fuel_cost_thermal"] == pytest.approx(120.0 / 6.978, abs=1e-2)
    assert rows["oil"]["fuel_cost_thermal"] == pytest.approx(85.0 / 1.699, abs=1e-2)
    assert rows["biomass"]["fuel_cost_thermal"] == pytest.approx(150.0 / 4.900, abs=1e-2)


def test_uranium_passes_through_as_thermal() -> None:
    rows = convert_fuel_prices({"uranium_cost": 6.0})
    assert next(r for r in rows if r["name"] == "nuclear")["fuel_cost_thermal"] == pytest.approx(6.0)


def test_an_empty_price_is_left_out_and_zero_counts() -> None:
    rows = convert_fuel_prices({"gas_price": 0.0, "coal_price": 100.0, "coal_content": 5.0, "oil_price": None, "biomass_price": -10.0, "biomass_content": 4.0})
    assert {r["name"]: r["fuel_cost_thermal"] for r in rows} == {"gas": 0.0, "coal": 20.0, "biomass": -2.5}


def test_own_energy_content_and_own_fuels() -> None:
    """100 per t / 5 MWh per t = 20; lignite 28 / 2.8 = 10; hydrogen is stated per MWh."""
    rows = convert_fuel_prices({"coal_price": 100.0, "coal_content": 5.0, "own_fuels": "lignite: 28 / 2.8, hydrogen: 90"})
    assert {r["name"]: r["fuel_cost_thermal"] for r in rows} == {"coal": 20.0, "lignite": 10.0, "hydrogen": 90.0}
    with pytest.raises(ValueError, match="two prices"):
        convert_fuel_prices({"coal_price": 1.0, "coal_content": 5.0, "own_fuels": "coal: 2"})


def test_a_price_per_tonne_without_its_energy_is_refused_by_name() -> None:
    with pytest.raises(ValueError, match="not given: Energy content of coal"):
        convert_fuel_prices({"coal_price": 100.0})


def test_registered_and_global() -> None:
    dbs = registered_databases()
    assert "fuel_prices" in dbs
    assert dbs["fuel_prices"].meta.targets == ["carriers"]


def test_importer_rows_carry_the_thermal_price_and_no_marginal_cost() -> None:
    gas = next(r for r in convert_fuel_prices({"gas_price": 10.0}) if r["name"] == "gas")
    # 10 $/MMBtu -> 34.1214 $/MWh_th: the INPUT of the fuel-costs module (marginal_cost = fuel / efficiency + VOM is made at run time)
    assert gas["fuel_cost_thermal"] == pytest.approx(34.1214, abs=1e-4)
    assert "marginal_cost" not in gas  # not a PyPSA carriers attribute
