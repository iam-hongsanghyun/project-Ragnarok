"""The price range of a ppa and who signs, by hand (``_contract_example``: 100 MW give 960 MWh a day, 600 of them in hours and MW the factory uses)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError
from backend.market.market.contracts.market_contracts import match, ranges
from backend.market.market.companies.project_finance import describe
from backend.tests._contract_example import match_tables, offer, standing

DEAR = 2_000_000  # currency/MW: more than the market pays back
#: Yearly cost of the dear plant (currency/MW) at 10% over 20 years.
YEARLY = DEAR * 0.1 / (1 - 1.1**-20)
#: What 6 MWh a day must earn when the other 3.6 earn 50.
NEEDED = (YEARLY - 3.6 * 365 * 50) / (6 * 365)


def one(tables: dict[str, Any], **more: Any) -> Any:
    found = ranges(tables, 2030, **more)
    assert len(found) == 1
    return found[0]


def test_a_seller_that_earns_in_the_market_asks_what_the_market_pays() -> None:
    pair = one(match_tables([offer(grid_charge=5, grid_charge_to="Grid", other_charge=2, other_charge_to="outside", renewable_value=4)]))
    assert pair.lowest.price == pytest.approx(50) and not pair.lowest.from_need
    assert pair.highest.price == pytest.approx(100 - 5 - 2 + 4)
    assert (pair.mw, pair.mwh) == (50, pytest.approx(600 * 365))
    assert pair.gain == pytest.approx(47 * 600 * 365)


def test_a_seller_that_loses_in_the_market_asks_its_required_price_and_the_row_pays_it() -> None:
    tables = match_tables([offer()], capex=DEAR)
    pair = one(tables)
    assert pair.lowest.from_need and pair.lowest.price == pytest.approx(NEEDED)
    # The finance of the project with the signed row gives the equity exactly its return.
    row = match(match_tables([offer()], capex=DEAR, rule="seller_lowest"), 2030).signed[0].contract
    done = describe(tables | {"RAGNAROK_SimContracts": [*tables["RAGNAROK_SimContracts"], row]}, "pv", 2030)
    assert done["numbers"]["equity_value_at_expected_price"] == pytest.approx(0, abs=1e-3)


@pytest.mark.parametrize(("charge", "signs"), [(5, True), (30, False)])
def test_a_pair_that_signs_and_that_a_higher_grid_charge_breaks(charge: float, signs: bool) -> None:
    found = match(match_tables([offer(grid_charge=charge, grid_charge_to="Grid")], capex=DEAR), 2030)
    assert found.pairs[0].highest.price == pytest.approx(100 - charge)
    assert len(found.signed) == signs
    if signs:
        assert found.signed[0].contract["price"] == pytest.approx((NEEDED + 95) / 2)


@pytest.mark.parametrize(("rule", "price"), [("seller_lowest", 50), ("buyer_highest", 100), ("middle", 75), ("share", 65)])
def test_the_rule_splits_the_difference(rule: str, price: float) -> None:
    tables = match_tables([offer()], rule=rule)
    tables["RAGNAROK_SimMarket"].append({"name": "ppa_seller_share", "value": 0.3})
    assert match(tables, 2030).signed[0].contract["price"] == pytest.approx(price)


def test_sun_saves_the_tariff_of_its_own_hours_only() -> None:
    # 300 MWh at 6 h and 300 at 12 h; the night at 60 is not saved.
    rows = [{"contract": "t", "hours": "6-11", "price": 80}, {"contract": "t", "hours": "12-17", "price": 100}, {"contract": "t", "hours": "18-5", "price": 60}]
    assert one(match_tables([offer()], RAGNAROK_SimTariffs=rows)).highest.price == pytest.approx(90)


def test_a_tariff_that_changes_by_year_needs_a_discount_rate_and_every_year() -> None:
    rows = [{"contract": "t", "to_year": 2030, "price": 100}, {"contract": "t", "from_year": 2031, "to_year": 2031, "price": 80}]
    said = one(match_tables([offer(years=2)], RAGNAROK_SimTariffs=rows))
    assert said.missing and "discount_rate is blank" in said.why
    pair = one(match_tables([offer(years=2, discount_rate=0.1)], RAGNAROK_SimTariffs=rows))
    assert pair.highest.price == pytest.approx((100 / 1.1 + 80 / 1.21) / (1 / 1.1 + 1 / 1.21))
    said = match(match_tables([offer(years=3, discount_rate=0.1)], RAGNAROK_SimTariffs=rows), 2030)
    assert not said.signed and "no price of t" in said.missing[0] and "2032" in said.missing[0]


@pytest.mark.parametrize(("change", "text"), [
    ({"tariff": None}, "no tariff per MWh of Factory for work"), ({"RAGNAROK_SimOutlooks": []}, "no row for pv"),
])
def test_what_is_missing_is_named(change: dict[str, Any], text: str) -> None:
    found = match(match_tables([offer()], **change), 2030)
    assert not found.signed and text in found.missing[0]


def test_no_rule_no_matching() -> None:
    tables = match_tables([offer()])
    tables["RAGNAROK_SimMarket"].pop()
    with pytest.raises(ExchangeError, match="no row named ppa_price_rule"):
        match(tables, 2030)
    assert ranges(tables, 2030)[0].fits


def test_an_on_site_plant_pays_the_grid_only_for_the_rest() -> None:
    terms = offer(grid_charge=20, grid_charge_to="Grid")
    tables = match_tables([terms | {"on_site": "works"}])
    assert one(tables).highest.price == pytest.approx(100)
    # The office takes 10 MW more in both hours, through the grid: 120 of 720 MWh.
    tables["RAGNAROK_SimDemands"][1]["annual_mwh"] = 10 * 8760
    assert one(tables).highest.price == pytest.approx(100 - 20 * 120 / 720)
    assert "not at the site" in one(match_tables([terms | {"on_site": "office"}])).why


def test_the_largest_gain_first_and_then_what_is_left() -> None:
    # pv has 60 MW: 36 and 60 MW. wind gives 100% at another price; it gains less per MWh but in more hours, so it is first.
    tables = match_tables([offer(seller=None)])
    tables["RAGNAROK_SimProjects"] = [tables["RAGNAROK_SimProjects"][0] | {"max_mw": 60},
                                      tables["RAGNAROK_SimProjects"][0] | {"project": "wind", "actor": "Coal", "availability_like": None, "availability": 1, "max_mw": 20}]
    found = match(tables, 2030)
    assert [p.gain for p in found.pairs] == pytest.approx([50 * (36 + 50) * 6 * 365, 50 * 20 * 24 * 365])
    assert [(s.contract["subject"], s.contract["quantity"]) for s in found.signed] == [("pv", 50), ("wind", 20)]
    # wind gets what pv leaves: 14 MW at 6 h, none at 12 h, 20 MW in the other two.
    assert found.signed[1].pair.mwh == pytest.approx((20 + 14 + 0 + 20) * 6 * 365)


def test_a_signed_contract_lasts_and_only_the_rest_is_judged_again() -> None:
    tables = match_tables([offer(years=5)])
    row = match(tables, 2030).signed[0].contract
    assert row["years"] == 5 and "from_year" not in row
    later = standing(match_tables([offer(years=5)], contracts=[row]))
    later["state_assets"][0]["online_year"] = 2030
    found = match(later, 2031)
    assert not found.signed and "no hour" in found.pairs[0].why
    assert len(match(later, 2035).signed) == 1  # its five years are over
    # With more use there is something left: 60 - 50 = 10 at 6 h and 30 at 12 h.
    later["RAGNAROK_SimDemands"][0]["annual_mwh"] = 80 * 8760
    again = match(later, 2031).signed[0]
    assert again.pair.mwh == pytest.approx(40 * 6 * 365) and (again.contract["from_year"], again.contract["to_year"]) == (2031, 2035)


def test_a_penalty_moves_both_sides_by_the_same() -> None:
    # 600 MWh a day is 25 MW all day; in the 12 h without sun 300 MWh are missing: 6000 a day on 600 MWh.
    terms = offer(min_supply=1, shortfall_rule="penalty", shortfall_price=20, settlement="hour", curtailment_counts="no")
    for tables in (match_tables([terms]), standing(match_tables([terms]))):
        pair = one(tables)
        assert pair.contract["quantity_unit"] == "MWh/year" and pair.contract["quantity"] == pytest.approx(600 * 365)
        assert pair.lowest.price == pytest.approx(50 + 10, abs=0.05) and pair.highest.price == pytest.approx(100 + 10, abs=0.05)


def test_the_smallest_size_and_another_way_to_sell() -> None:
    assert "below min_mw" in one(match_tables([offer(min_mw=51)])).why
    plant = standing(match_tables([offer()]))
    assert one(plant).lowest.price == pytest.approx(50)
    assert one(plant, others={("pv", "Sun"): 65.0}).lowest.price == pytest.approx(65)
    # Worth 1000 per MW more than the market on the start-up day, spread over the 6 MWh a day.
    base = one(match_tables([offer()])).lowest
    more = one(match_tables([offer()]), others={("pv", "Sun"): base.other + 1000}).lowest
    assert more.price - base.price == pytest.approx(1000 * 0.1 / (1 - 1.1**-20) / (6 * 365))


def test_certificates_the_seller_keeps_are_no_value_for_the_buyer() -> None:
    rows = [{"applies_to": "solar", "weight": 1, "under_ppa": "seller"}]
    pair = one(match_tables([offer(renewable_value=9)], RAGNAROK_SimCertificates=rows))
    assert pair.highest.renewable_value == 0 and "renewable_value is not counted" in pair.notes[0]


def burning(*policies: tuple[str, float | str, str], rule: str = "paid", **plant: Any) -> dict[str, Any]:
    """A coal plant of Sun that stands and gives all it has in every hour: 28 per MWh, 0.36 t per MWh of fuel at 40 %, so 0.9 t/MWh. Last year's prices were 40, 50, 30 and 80."""
    tables = match_tables([offer()])
    tables["RAGNAROK_SimProjects"] = []
    tables["carriers"] = [{"name": "coal", "co2_emissions": 0.36}]
    tables["generators"] = [{"name": "pit", "bus": "N", "carrier": "coal", "owner": "Sun", "p_nom": 100, "marginal_cost": 28, "efficiency": 0.4} | plant]
    tables["RAGNAROK_SimOutlooks"][0] |= {"price": "last_year", "sells": "in_merit"}
    tables["prices"] = [{"name": "smp", "snapshot": f"2029-01-10 {h}", "value": v} for h, v in (("00:00", 40), ("06:00", 50), ("12:00", 30), ("18:00", 80))]
    tables["RAGNAROK_SimMarket"].append({"name": "carbon_in_offer", "value": rule})
    tables["RAGNAROK_SimPolicies"] = [{"policy": "K", "instrument": i, "applies_to": "all", "value": v, "unit": u} for i, v, u in policies]
    return tables


CO2, FLOOR = ("carbon_price", 20, "currency/t"), ("carbon_floor", 30, "currency/t")
HALF, TO = ("carbon_paid_share", 0.5, "0-1"), ("carbon_receiver", "outside", "actor")


@pytest.mark.parametrize(("policies", "rule", "cost", "price"), [
    ((), "paid", 28, (40 + 50 + 30 + 80) / 4),
    ((CO2,), "paid", 28 + 0.9 * 20, (50 + 80) / 2),  # 46: a price alone
    ((CO2, HALF, TO), "paid", 28 + 0.9 * 20 / 2, (40 + 50 + 80) / 3),  # 37
    ((CO2, FLOOR, HALF, TO), "paid", 28 + 0.9 * 30 / 2, (50 + 80) / 2),  # 41.5: the floor closes the hour at 40
    ((CO2, FLOOR, HALF, TO), "full", 28 + 0.9 * 30, 80),  # 55: free allowances count at what they are worth
])
def test_a_plant_that_stands_sells_in_the_hours_that_pay_its_fuel_and_its_carbon(policies: tuple[Any, ...], rule: str, cost: float, price: float) -> None:
    """The seller asks what the market pays in the hours it would sell in: those whose price is at least fuel and carbon."""
    assert price == pytest.approx(sum(p for p in (40, 50, 30, 80) if p >= cost) / sum(p >= cost for p in (40, 50, 30, 80)))
    found = ranges(burning(*policies, rule=rule), 2030, "K" if policies else "")
    assert [(p.plant, p.lowest and p.lowest.price) for p in found] == [("pit", pytest.approx(price))]


def test_a_plant_built_from_a_project_has_the_emissions_of_the_project() -> None:
    tables = burning(CO2, FLOOR, HALF, TO)
    base = match_tables([offer()])["RAGNAROK_SimProjects"][0]
    tables["RAGNAROK_SimProjects"] = [base | {"project": "unit", "carrier": "coal", "availability_like": None, "availability": 1, "variable_cost": 28, "co2": 0.4, "max_mw": 100}]
    tables["generators"] = []
    tables["state_assets"] = [{"asset": "unit", "component": "generators", "actor": "Sun", "status": "running", "mw": 100, "project": "unit", "online_year": 2025}]
    assert ranges(tables, 2030, "K")[0].lowest.price == pytest.approx((40 + 50 + 80) / 3)  # 28 + 0.4 * 15 = 34
    tables["RAGNAROK_SimProjects"][0]["co2"] = None  # then that of its carrier, 0.36, as in the daily market: 33.4
    assert ranges(tables, 2030, "K")[0].lowest.price == pytest.approx((40 + 50 + 80) / 3)
