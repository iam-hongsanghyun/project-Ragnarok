"""Heat and gas of a site against bills worked out by hand. 10 MW of power at 50, and a boiler that burns 10 MW of gas at an efficiency of 0.9: 9 MW of heat."""
from __future__ import annotations

from typing import Any

import pytest

from backend.market.procurement import site as making
from backend.market.procurement.tables import SITES
from backend.model.build import conversions
from backend.tests.market.procurement.test_procurement_run import (
    TARIFF,
    H,
    close,
    lines,
    one_hour,
    refused,
    site_of,
    solve,
)
from backend.tests.market.procurement.test_procurement_tariff import FIRST, JAN, over

GAS = {"tariff": "G", "line": "gas", "energy": "gas", "part": "energy", "price": 40}


def heated(model: dict[str, Any], **boiler: Any) -> dict[str, Any]:
    """The model with the heat of its site."""
    static, moving = making.add_heat(model, **{"site": "Plant", "use": "gas", "mw": 10, "boiler_efficiency": 0.9, **boiler})
    return {**model, **static, **moving}


def with_pump(model: dict[str, Any], **row: Any) -> dict[str, Any]:
    """A heat pump that makes 3 MWh of heat from 1 MWh of power, of a size the run chooses."""
    pump = {"name": "pump", "bus0": "b", "bus1": "Plant heat", "carrier": "heat pump", "efficiency": 3, "p_nom_extendable": True, "p_nom_max": 50, **row}
    return {**model, "links": [*model["links"], pump]}


@pytest.mark.parametrize(("cost", "taken"), [(80, True), (90, False)])
def test_a_heat_pump_on_each_side_of_its_break_even(cost: float, taken: bool) -> None:
    """9 MW of heat cost 400 an hour with gas, and 3 MW x 50 = 150 with the pump, so 1 MW of it may cost 83.33 an hour."""
    model = with_pump(heated(one_hour(tariff=[TARIFF, GAS])), fom_cost=cost * H)
    model["carriers"] = [*({**c, "co2_emissions": 0.2} if c["name"] == "gas" else c for c in model["carriers"]), {"name": "AC", "co2_emissions": 0.4}]
    result = solve(model)
    site = site_of(result)
    plan = (500 + 150 + 240) if taken else 900
    close([site["total"], result["runMeta"]["totalCost"]], [plan * H] * 2)
    change = site["compared"]["change"]
    close([change["gasMwh"], change["powerMwh"], change["gasBill"], change["powerBill"], change["total"]], [v * H for v in ((-10, 3, -400, 150, -10) if taken else (0, 0, 0, 0, 0))])
    close([site["compared"]["today"]["tonnes"], change["tonnes"]], [6 * H, (-2 + 1.2) * H if taken else 0])
    close([site["otherDemand"][0]["mwh"], site["demandMwh"], site["gasMwh"]], [9 * H, 10 * H, 0 if taken else 10 * H])


def test_gas_under_a_tariff_and_an_offer_with_a_demand_charge_at_the_meter() -> None:
    """January: 4 MW of gas at the gas market price 30 + 5, 6 MW at 40, and 1000 for each MW of all gas."""
    offer = {"offer": "hub", "energy": "gas", "structure": "index", "margin": 5, "max_mw": 4}
    charge = {"tariff": "G", "line": "capacity", "energy": "gas", "part": "demand", "demand_basis": "month", "demand_of": "meter", "price": 1000}
    model = heated(over(FIRST[:1], [10], offer, tariff=[TARIFF, GAS, charge]))
    model[SITES][0]["gas_market_price"] = 30
    result = solve(model)
    site = site_of(result)
    close([site["bills"]["gas"], site["bills"]["power"], site["total"]], [(140 + 240) * JAN + 10_000, 500 * JAN, result["runMeta"]["totalCost"]])
    close([site["gasMwh"], lines(site)["hub energy"], site["demand"][0]["billedMw"]], [10 * JAN, 140 * JAN, 10])
    assert site["compared"] is None and site["emissions"] == {"tonnes": None, "missing": ["gas", "AC"]}


def test_each_pair_of_a_power_and_a_gas_tariff_is_solved() -> None:
    """Gas at 30 and 20 an hour fixed costs 320 instead of 400; power at 45 and 60 an hour costs 510 instead of 500."""
    def pair(row: dict[str, Any], group: str, other: str, price: float, fixed: float) -> list[dict[str, Any]]:
        new = {**row, "tariff": other, "price": price, "choose_one": group}
        return [{**row, "choose_one": group}, new, {**{k: v for k, v in new.items() if k != "line"}, "part": "fixed", "price": fixed * H / 12}]

    result = solve(heated(one_hour(tariff=[*pair(TARIFF, "p", "P2", 45, 60), *pair(GAS, "g", "G2", 30, 20)])))
    site = site_of(result)
    assert (site["tariff"], site["gasTariff"]) == ("T", "G2")
    close([site["total"], result["runMeta"]["totalCost"], *(t["more"] for t in site["tariffs"])], [v * H for v in (820, 820, 0, 10, 80, 0)])


def test_a_chp_from_the_builder_and_the_carbon_price_on_bought_gas() -> None:
    """A CHP of 4 MW that stands burns 10 MW of bought gas (0.4 power, 0.5 heat). With carbon at 10 x 0.2 t gas costs 42: the CHP saves 4 x 50 + 5/0.9 x 42 - 10 x 42 an hour."""
    model = heated(one_hour(tariff=[TARIFF, GAS]))
    model["carriers"] = [{**c, **({"co2_emissions": 0.2} if c["name"] == "gas" else {})} for c in model["carriers"]]
    chp = conversions.with_values(conversions.get_template("chp"), {"efficiency": 0.4, "efficiency2": 0.5})
    made = conversions.build_conversion_fragment(chp, anchor_bus="b", p_nom=4, extendable=False, name="chp", model=model, carrier_buses={"gas": "Plant gas", "heat": "Plant heat"}, fuel_supply=False)["sheets"]
    assert "generators" not in made
    model = {**model, **{sheet: [*model.get(sheet, []), *rows] for sheet, rows in made.items()}}
    result = solve(model, scenario={"carbonPrice": 10.0})
    site = site_of(result)
    gas = 10 + 4 / 0.9
    close([site["gasMwh"], lines(site)["Plant carbon price on gas"]], [gas * H, 2 * gas * H])
    close([site["total"], result["runMeta"]["totalCost"]], [(6 * 50 + 42 * gas) * H] * 2)


@pytest.mark.parametrize(("change", "said"), [
    (lambda m: m[SITES][0].pop("gas_bus"), "gas_bus is missing"), (lambda m: m[SITES][0].update(gas_bus="x"), "'x' is not a bus"),
    (lambda m: m["buses"][2].update(carrier="AC"), "carrier"), (lambda m: m.pop("RAGNAROK_BuyTariffs"), "nothing supplies"),
    (lambda m: m["RAGNAROK_BuyTariffs"].append({**GAS, "line": "x", "energy": "power"}), "some lines are for power"),
    (lambda m: m.update(RAGNAROK_BuyOffers=[{"offer": "hub", "energy": "gas", "kind": "delivered", "structure": "index", "max_mw": 4}]), "gas_market_price"),
])
def test_a_missing_value_of_gas_is_named(change: Any, said: str) -> None:
    model = heated(one_hour(tariff=[TARIFF, GAS]))
    change(model)
    assert said in refused(model)


@pytest.mark.parametrize(("boiler", "said"), [
    ({"boiler_efficiency": None}, "boiler_efficiency is missing"), ({"mw": None}, "mw, series or yearly_mwh"), ({"boiler_efficiency": 0}, "above 0"), ({"site": "X"}, "no site 'X'"), ({"use": "steam"}, "steam"),
])
def test_heat_that_cannot_be_made_is_refused(boiler: dict[str, Any], said: str) -> None:
    with pytest.raises(ValueError, match=said):
        heated(one_hour(tariff=[TARIFF, GAS]), **boiler)
