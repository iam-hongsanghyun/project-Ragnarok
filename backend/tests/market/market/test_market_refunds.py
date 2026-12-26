"""Refunds by hand. The state gets 1200 a year; the mill uses 240 MWh in one site, homes 480 MWh in two."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.market.contracts.refund_rules import Worth, lacking
from backend.market.structure.stages.market_clock import seen
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.tests._market_example import sheets
from backend.tests.market.structure.test_market_clock import SETTINGS, _go, _rows
from backend.tests.market.market.test_market_supply_tariff import RULE, paid, town, year

ALL: Row = {"refund": "back", "payer": "State", "incomes": "charge", "share": 0.5, "by": "all", "way": "mwh", "pay": "year_end"}


def country(*rows: Row, rules: tuple[Row, ...] = (), charge: float = 1200, **more: Any) -> Tables:
    """The towns of the tariff tests with a charge the state gets: a contract per MW and year of the plant."""
    tables = town(*rules, RAGNAROK_SimRefunds=list(rows), **more)
    tables["RAGNAROK_SimActors"].append({"actor": "State", "type": "state"})
    tables["RAGNAROK_SimSites"] = [{"site": "mill", "actor": "Mill", "bus": "N", "customers": 1}, {"site": "homes", "actor": "Homes", "bus": "S", "customers": 9}, {"site": "flats", "actor": "Homes", "bus": "S", "customers": 90}]
    tables["RAGNAROK_SimDemands"].append({"demand": "flats", "site": "flats", "use": "home"})
    tables["state_year_money"] = [{"year": y, "payer": "Gen", "receiver": "State", "reason": "charge", "amount": charge} for y in (2030,)]
    return tables


def close(tables: Tables, y: int = 2030, **more: Any) -> tuple[Tables, list[Row]]:
    return year(tables, y, homes=10, flats=10, **more)


def got(ledger: list[Row]) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in ledger:
        if r["reason"] == "refund":
            out[r["receiver"]] = out.get(r["receiver"], 0.0) + r["amount"]
    return out


@pytest.mark.parametrize(("change", "mill", "homes"), [
    ({"way": "customer"}, 6, 594),  # 600 over 100 customers
    ({"way": "site"}, 200, 400),
    ({"way": "mwh"}, 200, 400),
    ({"way": "bill"}, 200, 400),
    ({"by": "use", "value": "home"}, 0, 600),
    ({"by": "voltage", "value": "154"}, 600, 0),
    ({"by": "type", "value": "home, industry", "share": 1}, 400, 800),
    ({"share": None, "amount": 900}, 300, 600),
    ({"share": None, "amount": 3000}, 400, 800),  # no more than came in
])
def test_the_three_ways_at_year_end(change: Row, mill: float, homes: float) -> None:
    tables, ledger = close(country(ALL | change))
    assert got(ledger) == pytest.approx({k: v for k, v in (("Mill", mill), ("Homes", homes)) if v})
    assert tables["state_refunds"][0]["paid"] == pytest.approx(mill + homes)


def test_the_bill_is_the_most_and_goes_by_what_was_paid() -> None:
    tables = country(ALL | {"way": "bill"}, charge=1e6)
    tables["RAGNAROK_SimContracts"][0]["price"] = 80
    after, ledger = close(tables)
    assert got(ledger) == pytest.approx({"Mill": 240 * 80, "Homes": 480 * 40}) and "no more than that" in after["state_refunds"][0]["note"]


def test_who_pays_the_rest() -> None:
    asked = ALL | {"share": None, "amount": 3000}
    after, _ = close(country(asked))
    assert "had 1200 left of charge, and no rest_payer" in after["state_refunds"][0]["note"]
    _, ledger = close(country(asked | {"rest_payer": "outside"}))
    assert paid(ledger, "refund", "State") == pytest.approx(1200) and paid(ledger, "refund", "outside") == pytest.approx(1800)
    _, ledger = close(country(asked | {"incomes": None, "rest_payer": "Gen"}))
    assert paid(ledger, "refund", "Gen") == pytest.approx(3000)


def test_two_refunds_do_not_hand_out_the_same_money() -> None:
    _, ledger = close(country(ALL | {"share": 0.7}, ALL | {"refund": "more", "share": 0.7}))
    assert paid(ledger, "refund", "State") == pytest.approx(1200)


def test_a_lump_sum_of_the_next_year_comes_once_whatever_is_used() -> None:
    tables, ledger = close(country(ALL | {"way": "customer", "pay": "next_year", "to_year": 2030}))
    assert not got(ledger)
    tables, ledger = close(tables, 2031, steel=1)
    assert got(ledger) == pytest.approx({"Mill": 6, "Homes": 594})
    _, ledger = close(tables, 2032)
    assert not got(ledger)


def test_a_rate_of_the_next_year_is_fixed_and_ends_with_the_money() -> None:
    """600 over 720 MWh. The mill at half load gets half; at three times the load all 1200 MWh share the 600."""
    start, _ = close(country(ALL | {"pay": "next_year", "to_year": 2030}))
    after, ledger = close(start, 2031, steel=5)
    assert got(ledger) == pytest.approx({"Mill": 100, "Homes": 400}) and after["state_refunds"][0]["paid"] == pytest.approx(500)
    _, ledger = close(start, 2031, steel=30)
    assert got(ledger) == pytest.approx({"Mill": 360, "Homes": 240})


def test_only_a_refund_per_mwh_changes_the_price_at_the_margin() -> None:
    use = ("steel", "mill")
    for change, margin, lump, when in (({"way": "mwh"}, 600 / 720, None, None), ({"way": "bill"}, 600 / 720, None, None), ({"way": "bill", "pay": "next_year"}, 0, 200, "2031"),
                                       ({"way": "mwh", "pay": "next_year"}, 600 / 720, None, None), ({"way": "site"}, 0, 200, "2030"), ({"way": "customer", "pay": "next_year"}, 0, 6, "2031")):
        tables, _ = close(country(ALL | change))
        assert Worth(tables).per_mwh(*use, 2031, 40.0) == pytest.approx(margin)
        rows = [r for r in seen._refunds(tables, 2031) if r["actor"] == "Mill"]
        assert [(r["name"], r["item"], r["time"], r["value"]) for r in rows] == [("refund_per_mwh", "steel", "2031", pytest.approx(margin)) if margin else ("refund_lump", None, when, pytest.approx(lump))]
    ended, _ = close(country(ALL | {"to_year": 2030}))
    assert Worth(ended).per_mwh(*use, 2031, 40.0) == 0


def test_a_refund_of_penalties_and_with_a_tariff_that_follows_cost() -> None:
    """The RPS penalty of the seller is booked when the year ends and is refunded in the same closing. The tariff takes the penalty as a cost."""
    rps = {"RAGNAROK_SimObligations": [{"obligation": "rps", "applies_to": "Seller", "share": 0.1, "base": "sales", "penalty_price": 10, "penalty_to": "State"}]}
    tables = country(ALL | {"incomes": "certificate_shortfall", "share": 1}, rules=(RULE | {"costs": "purchases, certificates"},), **rps)
    tables["RAGNAROK_SimMarket"] += [{"name": "certificate_price_rule", "value": "stated"}, {"name": "certificate_price", "value": 7}]
    after, ledger = close(tables)
    assert sum(got(ledger).values()) == pytest.approx(720) == paid(ledger, "certificate_shortfall", "Seller")
    assert after["state_tariff_years"][0]["cost"] == pytest.approx(720 * 50 + 720)


@pytest.mark.parametrize(("change", "said"), [
    ({"share": None}, "state share"), ({"amount": 5}, "state share"), ({"way": "month"}, "way is 'month'"), ({"pay": None}, "pay is None"), ({"incomes": None}, "incomes is blank"),
    ({"by": "use"}, "value is blank"), ({"share": 2}, "share is 2, not from 0 to 1"),
])
def test_what_is_missing_is_named(change: Row, said: str) -> None:
    tables = country(ALL | change)
    assert said in lacking(tables, None)[0]
    with pytest.raises(ExchangeError, match=said):
        close(tables)


def test_customers_are_asked_for_and_the_clock_says_what_is_missing() -> None:
    tables = country(ALL | {"way": "customer"})
    del tables["RAGNAROK_SimSites"][1]["customers"]
    assert "RAGNAROK_SimSites, row 2: customers is blank" in lacking(tables, None)[0]
    tables = sheets()
    tables["RAGNAROK_SimRefunds"] = [ALL | {"payer": "Kepco", "incomes": "tariff", "share": 1.0, "way": "month"}]
    assert any("way is 'month'" in p for p in check_inputs(tables, SETTINGS)["problems"])
    tables["RAGNAROK_SimRefunds"][0]["way"] = "mwh"
    assert not [p for p in check_inputs(tables, SETTINGS)["problems"] if "Refund" in p]
    _, done = _go(tables)
    ledger = _rows(done, "ledger")
    assert sum(r["amount"] for r in ledger if r["reason"] == "refund") == pytest.approx(sum(r["amount"] for r in ledger if r["reason"] == "tariff"))
