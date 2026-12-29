"""The terms of a ppa in the ledger, by hand on one plant and one factory (``_contract_example``)."""

from __future__ import annotations

import pytest

from backend.app.exchange import ExchangeError
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.contracts.contract_terms import Sums, Terms, charge, read
from backend.tests._contract_example import day, paid, ppa, settle

ONE = [("2030-01-10", {})]


def test_without_terms_only_the_use_of_the_same_hour_is_paid() -> None:
    ledger, state = settle(ONE, [ppa()])
    assert paid(ledger, "ppa") == 600 * 70  # 50 of 60 and 50 of 100 MW
    assert {r["reason"] for r in ledger} == {"ppa", "energy"}
    assert "state_contract_periods" not in state
    assert ledger == settle(ONE, [ppa(take_or_pay=None, grid_charge="", quantity_form=None)])[0]


def test_take_or_pay_with_low_use() -> None:
    # Offered 960, taken 600. 90% of 960 is 864, so 264 MWh are paid for and not used.
    terms = {"quantity_form": "as_produced", "take_or_pay": 0.9, "settlement": "month"}
    ledger, state = settle(ONE, [ppa(**terms, untaken="seller")])
    assert paid(ledger, "take_or_pay", "Factory", "2030-01") == pytest.approx(264 * 70)
    assert paid(ledger, "ppa") == 600 * 70
    # The seller keeps what 360 MWh earned in the market: 60 at 50 and 300 at 30.
    assert paid(ledger, "energy", "Pool") == 60 * 50 + 300 * 30
    assert paid(ledger, "resale") == 0
    # Or it hands the buyer the income of the 264 it paid for, at the mean price of the 360.
    ledger, _ = settle(ONE, [ppa(**terms, untaken="buyer")])
    assert paid(ledger, "resale", "Sun") == pytest.approx(264 * 12000 / 360)
    assert sum(net_payments(ledger).values()) == pytest.approx(0, abs=1e-9)
    assert state["state_contract_periods"][0]["offered"] == 0


def test_the_buyer_does_not_pay_for_a_fixed_quantity_that_was_not_offered() -> None:
    # 100 MW all day is 2400 MWh; 80% is 1920, but only 960 were offered.
    ledger, _ = settle(ONE, [ppa(take_or_pay=0.8, settlement="year", untaken="seller", quantity_form="fixed", quantity=100, quantity_unit="MW")])
    assert paid(ledger, "take_or_pay", time="2030") == pytest.approx((960 - 600) * 70)
    # 20 MW: 480 MWh stated, 384 to pay for; 20 MW are offered and used in two of four hours: 240.
    ledger, _ = settle(ONE, [ppa(take_or_pay=0.8, settlement="year", untaken="seller", quantity_form="fixed", quantity=20, quantity_unit="MW")])
    assert paid(ledger, "take_or_pay") == 0 and paid(ledger, "ppa") == 240 * 70


def test_a_period_across_months_and_what_is_carried_over() -> None:
    # January: 264 MWh paid for and not used. In February the factory uses 100 MW and takes all 960; 864 are its least, so 96 of them were paid for already.
    contract = ppa(quantity_form="as_produced", take_or_pay=0.9, settlement="month", untaken="carry_over")
    days = [("2030-01-10", {}), ("2030-01-20", {}), ("2030-02-05", {"use": 100.0})]
    ledger, state = settle(days, [contract])
    assert paid(ledger, "take_or_pay", time="2030-01") == pytest.approx(2 * 264 * 70)  # charged in February, for January
    assert paid(ledger, "carry_over", "Sun", "2030-02") == pytest.approx(96 * 70)
    assert state["state_contract_periods"][0]["credit"] == pytest.approx(2 * 264 - 96)
    # Over the year as one period: offered 2880, least 2592, taken 600 + 600 + 960.
    ledger, _ = settle(days, [contract | {"settlement": "year"}])
    assert paid(ledger, "take_or_pay") == paid(ledger, "take_or_pay", time="2030") == pytest.approx((2592 - 2160) * 70)
    # Hour by hour: least 54 and 90 MW against 50 taken.
    ledger, _ = settle(ONE, [contract | {"settlement": "hour", "untaken": "seller"}])
    assert paid(ledger, "take_or_pay", time="2030-01-10") == pytest.approx((4 + 40) * 6 * 70)


def test_a_run_that_stops_inside_a_month_keeps_the_open_period() -> None:
    ledger, state = settle(ONE, [ppa(quantity_form="as_produced", take_or_pay=0.9, settlement="month", untaken="seller")], close=False)
    assert paid(ledger, "take_or_pay") == 0
    row = state["state_contract_periods"][0]
    assert (row["period"], row["offered"], row["taken"], row["untaken_value"]) == ("2030-01", 960, 600, 12000)


def test_a_day_that_stands_for_several_counts_that_often() -> None:
    contract = [ppa(min_supply=0.5, shortfall_rule="penalty", shortfall_price=20, settlement="month", curtailment_counts="no", quantity=100, quantity_unit="MW")]
    # Half of 2400 MWh is 1200; 960 came: 240 are missing.
    assert paid(settle(ONE, contract)[0], "shortfall") == pytest.approx(240 * 20)
    assert paid(settle(ONE, contract, weight=31)[0], "shortfall") == pytest.approx(31 * 240 * 20)


@pytest.mark.parametrize(("counts", "missing"), [("no", 1200 - 600), ("yes", 1200 - 960)])
def test_minimum_supply_missed_with_and_without_curtailment(counts: str, missing: float) -> None:
    # The grid lets out 40 of the 100 MW at noon: 600 of 960 MWh.
    contract = [ppa(min_supply=0.5, shortfall_rule="penalty", shortfall_price=20, settlement="month", curtailment_counts=counts, quantity=100, quantity_unit="MW")]
    ledger, _ = settle([("2030-01-10", {"mw": (0.0, 60.0, 40.0, 0.0), "market": (0.0, 60.0, 100.0, 0.0)})], contract)
    assert paid(ledger, "shortfall", "Sun") == pytest.approx(missing * 20)


def test_missing_supply_is_replaced_from_the_market() -> None:
    # Fixed 50 MW: nothing at night (300 MWh at 40, 300 at 80), 600 MWh by day. All of it is owed: 600 MWh are bought at 60 and sold at 70.
    contract = [ppa(min_supply=1, shortfall_rule="replace", settlement="year", curtailment_counts="no", quantity=50, quantity_unit="MW", quantity_form="fixed")]
    ledger, _ = settle(ONE, contract)
    assert paid(ledger, "replacement", "Sun") == pytest.approx(600 * 60)
    assert paid(ledger, "ppa", "Factory") == pytest.approx(1200 * 70)
    # The factory paid the market 36000 for the hours without sun and got it back: 1200 MWh cost it 70 each.
    assert -net_payments(ledger)["Factory"] == pytest.approx(1200 * 70)


def test_a_yearly_quantity_is_used_up_by_what_is_taken() -> None:
    # 87600 MWh/year is 10 MW: 240 MWh of the day, all as stated. 80% of them are the least; the works takes 600.
    contract = ppa(quantity_form="as_produced", take_or_pay=0.8, settlement="month", untaken="seller", quantity=87600, quantity_unit="MWh/year")
    ledger, state = settle(ONE, [contract])
    assert paid(ledger, "take_or_pay") == 0
    assert state["state_balances"][0]["left"] == 87600 - 600


def test_grid_charge_other_charge_and_an_on_site_ppa() -> None:
    charges = {"grid_charge": 5, "grid_charge_to": "Grid", "other_charge": 2, "other_charge_to": "outside"}
    # Both sites: 60 MW at 60 and 60 of 100 MW. All of it goes through the grid.
    ledger, _ = settle(ONE, [ppa(**charges)], office=10.0)
    assert paid(ledger, "grid_charge", "Factory") == 720 * 5 and paid(ledger, "other_charge", "Factory") == 720 * 2
    # At the works 50 MW are used first; only the 10 MW of the office pay for the grid.
    ledger, _ = settle(ONE, [ppa(**charges, on_site="works")], office=10.0)
    assert paid(ledger, "ppa") == 720 * 70
    assert paid(ledger, "grid_charge") == 120 * 5 and paid(ledger, "other_charge") == 720 * 2


def test_an_on_site_ppa_comes_before_the_others_and_keeps_its_cap() -> None:
    other = ppa(contract="a", price=99)
    ledger, _ = settle(ONE, [other, ppa(on_site="works", quantity=30, quantity_unit="MW")])
    assert paid(ledger, "ppa", subject="c") == 30 * 12 * 70  # the site first, up to 30 MW
    assert paid(ledger, "ppa", subject="a") == 20 * 12 * 99


def test_a_tariff_by_hour() -> None:
    tariff = {"contract": "t", "kind": "tariff", "seller": "Retail", "buyer": "company", "price": 1, "price_unit": "currency/MWh"}
    rows = [{"contract": "t", "hours": "6-17", "price": 100}, {"contract": "t", "hours": "18-5", "price": 60}]
    ledger, _ = settle(ONE, [tariff], RAGNAROK_SimTariffs=rows)
    assert paid(ledger, "tariff") == 600 * 100 + 600 * 60
    with pytest.raises(ExchangeError, match="no price of t for 2030-01-10 00:00"):
        settle(ONE, [tariff], RAGNAROK_SimTariffs=rows[:1])
    with pytest.raises(ExchangeError, match="row 3: t has a price"):
        settle(ONE, [tariff], RAGNAROK_SimTariffs=[*rows, {"contract": "t", "weekdays": "4", "price": 5}])


@pytest.mark.parametrize(("terms", "said"), [
    ({"take_or_pay": 0.8}, "quantity_form is blank"), ({"quantity_form": "as_produced", "take_or_pay": 0.8}, "settlement is blank"),
    ({"quantity_form": "as_produced", "take_or_pay": 0.8, "settlement": "month"}, "untaken is blank"),
    ({"take_or_pay": 1.2}, "between 0 and 1"),
    ({"min_supply": 0.8}, "quantity is blank"),
    ({"min_supply": 0.8, "quantity": 1, "quantity_unit": "MW"}, "shortfall_rule is blank"),
    ({"min_supply": 0.8, "quantity": 1, "quantity_unit": "MW", "shortfall_rule": "penalty"}, "shortfall_price is blank"),
    ({"min_supply": 0.8, "quantity": 1, "quantity_unit": "MW", "shortfall_rule": "replace", "settlement": "year"}, "curtailment_counts is blank"),
    ({"grid_charge": 5}, "grid_charge_to is blank"), ({"grid_charge": 5, "grid_charge_to": "Nobody"}, "not in RAGNAROK_SimActors"),
    ({"on_site": "nowhere"}, "not in RAGNAROK_SimSites"), ({"quantity_form": "fixed"}, "quantity is blank"),
    ({"min_mw": 5, "quantity": 1, "quantity_unit": "MW"}, "below min_mw"),
    ({"on_site": "office"}, "pv is at N, not at the site office"), ({"quantity_form": "as_produced", "take_or_pay": 1, "settlement": "year", "untaken": "seller", "buyer": "company"}, "must be one actor"),
])
def test_what_is_missing_or_wrong_is_named(terms: dict, said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        settle(ONE, [ppa(**terms)])


def test_terms_are_for_a_ppa_only() -> None:
    with pytest.raises(ExchangeError, match="terms of a ppa, not of a cfd"):
        read(ppa(kind="cfd", take_or_pay=1), 1)


def test_a_bill_is_never_for_more_than_was_offered_or_stated() -> None:
    terms = Terms(take_or_pay=1.0, settlement="year", untaken="seller")
    assert charge(terms, Sums(stated=100, offered=1000, taken=40)).unused == 60
    assert charge(terms, Sums(offered=80, taken=40)).bill(10, 40) == 800


def test_payments_add_up_to_nothing_with_every_term() -> None:
    contract = ppa(quantity_form="as_produced", take_or_pay=0.9, min_supply=0.9, shortfall_rule="replace", settlement="month", untaken="buyer", curtailment_counts="yes", quantity=100, quantity_unit="MW",
                   grid_charge=5, grid_charge_to="Grid", other_charge=1, other_charge_to="outside", on_site="works")
    ledger, _ = settle([("2030-01-10", {}), ("2030-03-10", {"use": 0.0})], [contract], office=10.0)
    assert {"take_or_pay", "resale", "replacement", "grid_charge", "other_charge"} <= {r["reason"] for r in ledger}
    assert sum(net_payments(ledger).values()) == pytest.approx(0, abs=1e-6)
    assert day("2030-01-10", [contract])["dispatch"]
