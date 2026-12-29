"""The RPS obligation by hand (``_contract_example``): in a day pv of Sun makes 960 MWh and Factory uses 1200."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.companies.market_ledger.certificates import Obliged
from backend.market.market.companies.project_finance import describe
from backend.market.market.contracts.market_contracts import ranges
from backend.market.policy.support.obligations import check_year
from backend.market.policy.support.policy_reach import Subject
from backend.tests._contract_example import (
    day,
    finance_tables,
    match_tables,
    offer,
    paid,
    ppa,
    settle,
    standing,
)

ONE = [("2030-01-10", {})]
CFD = {"contract": "d", "kind": "cfd", "seller": "Sun", "buyer": "Pool", "subject": "pv", "price": 60, "price_unit": "currency/MWh"}


def rps(rule: str = "found", price: float | None = None, share: float = 0.5, ask: float | None = 10, contracts: list[dict[str, Any]] | None = None, days: Any = ONE,
        obligation: dict[str, Any] | None = None, **grant: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    market = [*day("2030-01-10", [])["RAGNAROK_SimMarket"], {"name": "certificate_price_rule", "value": rule}, *([{"name": "certificate_price", "value": price}] if price is not None else [])]
    owed = {"obligation": "rps", "applies_to": "Factory", "share": share, "base": "use", "penalty_price": 40, "penalty_to": "outside"} | (obligation or {})
    ledger, state = settle(days, contracts or [], RAGNAROK_SimMarket=market, RAGNAROK_SimObligations=[owed],
                           RAGNAROK_SimCertificates=[{"applies_to": "solar", "weight": 1, "ask_price": ask} | grant])
    assert sum(net_payments(ledger).values()) == pytest.approx(0, abs=1e-6)
    return ledger, state


def year(state: dict[str, Any]) -> dict[str, Any]:
    return state["state_certificate_years"][-1]


@pytest.mark.parametrize(("share", "ask", "price", "traded", "short"), [
    (0.5, 10, 10, 600, 0),  # below the penalty: enough at 10
    (0.5, 40, 40, 600, 0),  # at the penalty
    (1.0, 10, 40, 960, 240),  # not enough: who is left pays the penalty, so everyone would pay up to it
    (0.5, 50, 40, 0, 600),  # above the penalty nobody buys
])
def test_the_price_that_is_found(share: float, ask: float, price: float, traded: float, short: float) -> None:
    ledger, state = rps(share=share, ask=ask)
    assert paid(ledger, "certificates", "Factory", "2030") == pytest.approx(traded * price)
    assert paid(ledger, "certificate_shortfall", "Factory", "2030") == pytest.approx(short * 40)
    assert year(state) == {"year": 2030, "price": price, "rule": "found", "obliged": 1200 * share, "own": 0, "traded": pytest.approx(traded), "short": pytest.approx(short), "left": 0}


@pytest.mark.parametrize(("price", "traded"), [(25, 600), (40, 600), (55, 0)])
def test_a_stated_price_below_at_and_above_the_penalty(price: float, traded: float) -> None:
    ledger, _ = rps("stated", price, ask=None)
    assert paid(ledger, "certificates") == pytest.approx(traded * price)
    assert paid(ledger, "certificate_shortfall") == pytest.approx((600 - traded) * 40)


def test_a_stated_price_below_what_the_owner_asks() -> None:
    assert paid(rps("stated", 8)[0], "certificates") == 0


def test_the_weight_and_a_day_that_stands_for_more() -> None:
    assert year(rps(share=1.0, weight=1.5)[1])["traded"] == pytest.approx(1200)  # 1440 certificates
    state = settle(ONE, [], weight=10, RAGNAROK_SimMarket=[*day("2030-01-10", [])["RAGNAROK_SimMarket"], {"name": "certificate_price_rule", "value": "found"}],
                   RAGNAROK_SimObligations=[{"obligation": "rps", "applies_to": "company", "share": 1, "base": "use", "penalty_price": 40, "penalty_to": "outside"}],
                   RAGNAROK_SimCertificates=[{"applies_to": "pv", "weight": 1, "ask_price": 0}])[1]
    assert (year(state)["obliged"], year(state)["short"]) == (pytest.approx(12000), pytest.approx(2400))


def test_certificates_that_last_are_carried_over_and_used_first() -> None:
    days = [("2030-01-10", {}), ("2030-01-20", {})]
    _, state = rps(share=0.5, days=days, valid_years=1)
    assert year(state)["left"] == pytest.approx(2 * 960 - 2 * 600)
    assert state["state_certificates"][0]["until"] == 2031
    assert not rps(share=0.5, days=days)[1]["state_certificates"]  # without a stated time they lapse


@pytest.mark.parametrize(("who", "own", "traded"), [("buyer", 600, 0), ("seller", 0, 600), ("none", 0, 360)])
def test_energy_under_a_ppa_gives_its_certificates_once(who: str, own: float, traded: float) -> None:
    # 600 MWh go to the factory, 360 to the market.
    _, state = rps(contracts=[ppa()], under_ppa=who)
    assert (year(state)["own"], year(state)["traded"], year(state)["short"]) == (pytest.approx(own), pytest.approx(traded), pytest.approx(600 - own - traded))


def test_energy_under_a_ppa_and_a_cfd_counts_under_the_ppa() -> None:
    _, state = rps(share=1, contracts=[ppa(), CFD], under_ppa="seller", under_long_contract="none")
    assert year(state)["traded"] == pytest.approx(600)
    _, state = rps(share=1, contracts=[CFD], under_long_contract="seller")
    assert year(state)["traded"] == pytest.approx(960)
    with pytest.raises(ExchangeError, match="under_long_contract is blank, and pv sells under a cfd"):
        rps(contracts=[CFD])


@pytest.mark.parametrize(("obligation", "owed"), [
    ({"applies_to": "Sun", "base": "generation"}, 480), ({"applies_to": "Sun", "base": "generation", "left_out": "solar"}, 0), ({"applies_to": "Retail", "base": "sales"}, 600),
    ({"applies_to": "company", "base": "use"}, 600), ({"from_year": 2031}, 0),
])
def test_what_the_share_is_taken_of(obligation: dict[str, Any], owed: float) -> None:
    tariff = {"contract": "t", "kind": "tariff", "seller": "Retail", "buyer": "company", "price": 1, "price_unit": "currency/MWh"}
    assert year(rps(obligation=obligation, contracts=[tariff])[1])["obliged"] == pytest.approx(owed)


@pytest.mark.parametrize(("change", "said"), [
    ({"ask": None}, "ask_price is blank"), ({"rule": "stated"}, "no row named certificate_price"), ({"obligation": {"base": "sun"}}, "not one of generation"),
    ({"obligation": {"applies_to": "Nobody"}}, "applies_to 'Nobody'"), ({"obligation": {"penalty_to": "Nobody"}}, "penalty_to 'Nobody'"), ({"share": -0.5}, "cannot be below 0"),
])
def test_what_is_missing_or_wrong_is_named(change: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        rps(**change)


def test_without_the_sheets_nothing_changes() -> None:
    ledger, state = settle(ONE, [ppa()])
    assert not [n for n in state if "certificate" in n or "obligation" in n]
    assert not [r for r in ledger if "certificate" in r["reason"]]
    check_year(day("2030-01-10", []), 2030)


def test_a_policy_that_pays_for_the_certificates_has_them() -> None:
    tables = day("2030-01-10", [], RAGNAROK_SimMarket=[{"name": "certificate_price_rule", "value": "found"}], RAGNAROK_SimCertificates=[{"applies_to": "pv", "weight": 2, "ask_price": 1}])
    for payer, holder in ((None, ["Sun"]), ("Factory", ["Factory"]), ("outside", [])):
        obliged = Obliged(tables, 2030)
        obliged.issue(Subject("pv", "", "Sun"), 10.0, [], payer)
        assert [(r["actor"], r["number"]) for r in obliged.state()["state_certificates"]] == [(h, 20) for h in holder]


def certificates(price: float | None = 20, rule: str = "stated", **grant: Any) -> dict[str, Any]:
    names = [{"name": "certificate_price_rule", "value": rule}, *([{"name": "certificate_price", "value": price}] if price is not None else [])]
    return {"RAGNAROK_SimObligations": [{"obligation": "rps", "applies_to": "Factory", "share": 1, "base": "use", "penalty_price": 40, "penalty_to": "outside"}],
            "RAGNAROK_SimCertificates": [{"applies_to": "solar", "weight": 1.5, "ask_price": 0} | grant], "market": names}


def finance(contracts: list[dict[str, Any]], more: dict[str, Any], **extra: Any) -> dict[str, Any]:
    more = dict(more)
    names = more.pop("market")
    tables = finance_tables(contracts) | more | extra
    tables["RAGNAROK_SimMarket"] = [*tables["RAGNAROK_SimMarket"], *names]
    return describe(tables, "pv", 2030)


def test_a_project_counts_certificates_as_the_ledger_issues_them() -> None:
    e = 9.6 * 365

    def first(out: dict[str, Any]) -> float:
        return out["cash_flow_at_expected_price"][0]["revenue"]

    assert first(finance([], certificates())) == pytest.approx(e * (50 + 30))
    ppas = [ppa(quantity_form="as_produced")]
    free = 365 * (6 * 70 + 3.6 * 80)
    assert first(finance(ppas, certificates(under_ppa="buyer"))) == pytest.approx(free)
    assert first(finance(ppas, certificates(under_ppa="seller"))) == pytest.approx(free + 365 * 6 * 30)
    with pytest.raises(ExchangeError, match="under_ppa is blank"):
        finance(ppas, certificates())
    # The needed price is what the energy must earn in all, so it does not move.
    assert finance([], certificates())["numbers"]["needed_price"] == pytest.approx(describe(finance_tables([]), "pv", 2030)["numbers"]["needed_price"])


def test_a_project_expects_the_price_that_was_found_last() -> None:
    past = {"state_certificate_years": [{"year": y, "price": p, "rule": "found", "obliged": 1, "own": 0, "traded": 1, "short": 0, "left": 0} for y, p in ((2028, 90), (2029, 10))]}
    assert finance([], certificates(20, "found"), **past)["items"]["certificate_income"]["value"] == pytest.approx(15)
    assert finance([], certificates(20, "found"))["items"]["certificate_income"]["value"] == pytest.approx(30)
    with pytest.raises(ExchangeError, match="No certificate price was found before 2030"):
        finance([], certificates(None, "found"))


@pytest.mark.parametrize(("who", "lowest"), [("seller", 50), ("buyer", 80), ("none", 80)])
def test_a_seller_that_loses_its_certificates_by_a_ppa_asks_more(who: str, lowest: float) -> None:
    more = certificates(under_ppa=who)
    names = more.pop("market")
    for make in (lambda t: t, standing):
        tables = make(match_tables([offer()]) | more)
        tables["RAGNAROK_SimMarket"] = [*tables["RAGNAROK_SimMarket"], *names]
        assert ranges(tables, 2030)[0].lowest.price == pytest.approx(lowest)
