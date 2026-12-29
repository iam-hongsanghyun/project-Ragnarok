"""The finance of a project sees the terms of its ppa as the ledger settles them (``_contract_example``: 960 MWh a day for 100 MW, 600 within the use)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError
from backend.market.market.companies.project_finance import describe
from backend.tests._contract_example import finance_tables, paid, ppa, settle

E = 9.6 * 365  # MWh per MW and year


def _first(contracts: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    out = describe(finance_tables(contracts, **more), "pv", 2030)
    return out["cash_flow_at_expected_price"][0] | {"names": out["contracts"], "all": out}


def test_without_terms_the_whole_energy_is_covered_as_before() -> None:
    assert _first([ppa()])["revenue"] == pytest.approx(E * 70)
    assert _first([])["revenue"] == pytest.approx(E * 50)


def test_as_produced_covers_what_the_buyer_uses_in_the_same_hour() -> None:
    row = _first([ppa(quantity_form="as_produced")])
    assert row["revenue"] == pytest.approx(365 * (6.0 * 70 + 3.6 * 50)) and row["names"] == ["c"]
    # a grid charge is the buyer's: the project does not see it
    assert _first([ppa(grid_charge=9, grid_charge_to="Grid")])["revenue"] == pytest.approx(row["revenue"])


@pytest.mark.parametrize(("terms", "extra"), [
    ({"untaken": "seller"}, 2.64 * 70),  # beside what the energy earns in the market
    ({"untaken": "buyer"}, 2.64 * (70 - 50)),  # the market income of it goes to the buyer
])
def test_take_or_pay(terms: dict[str, Any], extra: float) -> None:
    contract = ppa(quantity_form="as_produced", take_or_pay=0.9, settlement="month", **terms)
    assert _first([contract])["revenue"] == pytest.approx(365 * (6.0 * 70 + 3.6 * 50 + extra))


def test_minimum_supply_costs_the_penalty_and_the_ledger_says_the_same() -> None:
    contract = ppa(min_supply=0.5, shortfall_rule="penalty", shortfall_price=20, settlement="year", curtailment_counts="no", quantity=100, quantity_unit="MW")
    revenue = _first([contract])["revenue"]
    assert revenue == pytest.approx(365 * (6.0 * 70 + 3.6 * 50 - 2.4 * 20))
    ledger, _ = settle([("2030-01-10", {})], [contract], weight=365)
    assert paid(ledger, "ppa") - paid(ledger, "shortfall") == pytest.approx(100 * (revenue - 365 * 3.6 * 50))


def test_replacement_is_a_swap_with_the_market_and_more_than_the_plant_makes_is_refused() -> None:
    # Fixed 30 MW: 360 of 720 MWh a day come from the plant, 360 from the market at 50.
    terms = {"min_supply": 1, "shortfall_rule": "replace", "settlement": "year", "curtailment_counts": "no", "quantity_unit": "MW", "quantity_form": "fixed"}
    assert _first([ppa(quantity=30, **terms)])["revenue"] == pytest.approx(365 * (9.6 * 50 + 7.2 * (70 - 50)))
    with pytest.raises(ExchangeError, match="short in the market"):
        _first([ppa(quantity=50, **terms)])


def test_credit_of_one_year_is_used_in_later_ones() -> None:
    # The year is one period: 90% of 960 are the least, 600 are taken, so credit only grows.
    row = _first([ppa(quantity_form="as_produced", take_or_pay=0.9, settlement="year", untaken="carry_over")])
    assert row["revenue"] == pytest.approx(365 * (6.0 * 70 + 3.6 * 50 + 2.64 * 70))


def test_a_second_contract_gets_what_the_first_leaves() -> None:
    # 20 MW first (240 MWh a day), then the rest of the 50 MW.
    out = _first([ppa(contract="a", price=90, quantity=20, quantity_unit="MW"), ppa(quantity_form="as_produced")])
    assert out["revenue"] == pytest.approx(365 * (2.4 * 90 + 3.6 * 70 + 3.6 * 50))
