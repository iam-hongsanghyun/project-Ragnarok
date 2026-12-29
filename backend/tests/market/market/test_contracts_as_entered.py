"""Contract prices that rise, turns that the user states, and a return of equity before tax, against values worked out by hand."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.app.exchange import ExchangeError, run_part
from backend.market.market.companies import market_ledger
from backend.market.market.companies.build_limits.building import start_building
from backend.market.market.companies.project_finance import describe
from backend.market.market.companies.project_finance.cashflow import Loan, Terms, cash_flow, needed_price, price_path
from backend.market.market.contracts.contract_terms import price_in, rank
from backend.market.market.contracts.market_contracts import view
from backend.tests._market_example import EXAMPLE, day_step, day_tables
from backend.tests.market.market.test_market_project_finance import PLAIN, rule, world


def _run(*rows: dict[str, Any]) -> dict[str, Any]:
    contracts = [*EXAMPLE["sheets"]["RAGNAROK_SimContracts"], *({"price_unit": "currency/MWh"} | r for r in rows)]
    return run_part("market_ledger", market_ledger.run, day_tables("uniform", 1, RAGNAROK_SimContracts=contracts), day_step(1))


def _paid(out: dict[str, Any], contract: str) -> tuple[float, float]:
    rows = [r for r in out["ledger"] if r["subject"] == contract]
    return sum(r["amount"] for r in rows), sum(r["quantity"] for r in rows)


PPA = {"contract": "c", "kind": "ppa", "seller": "GenA", "buyer": "Compute", "subject": "coal", "price": 50, "quantity": 20, "quantity_unit": "MW"}


def test_a_price_rises_from_its_year() -> None:
    row = {"escalation": 0.1, "price_year": 2028, "from_year": 2025}
    np.testing.assert_allclose([price_in(row, 1, 50.0, y) for y in (2027, 2028, 2030)], [50 / 1.1, 50, 60.5], rtol=1e-12)
    np.testing.assert_allclose(price_in(row | {"price_year": None}, 1, 50.0, 2027), 60.5, rtol=1e-12)
    np.testing.assert_allclose(price_in(row | {"escalation": -0.5}, 1, 50.0, 2030), 12.5, rtol=1e-12)
    assert price_in({}, 1, 50.0, 2030) == 50.0
    with pytest.raises(ExchangeError, match="price_year is needed"):
        price_in({"escalation": 0.1}, 1, 50.0, 2030)


def test_the_accounts_and_the_finance_use_the_price_of_the_year() -> None:
    # 20 MW for 24 h at 50 x 1.1^2
    np.testing.assert_allclose(_paid(_run(PPA | {"escalation": 0.1, "price_year": 2028}), "c")[0], 20 * 24 * 60.5, rtol=1e-9)
    # The finance of a project: a ppa on all its output in its first two years, 100 and 110. Without the rise it is 100 in both.
    tables = world()
    first = describe(tables, "pv", 2030)["numbers"]
    ppa = {"contract": "a", "seller": "Sun", "buyer": "Bank", "subject": "pv", "kind": "ppa", "price": 100, "price_unit": "currency/MWh"}
    start = 2032
    prices = {}
    for rise in (None, 0.1):
        tables["RAGNAROK_SimContracts"] = [ppa | {"from_year": start, "to_year": start + 1, "escalation": rise}]
        prices[rise] = describe(tables, "pv", 2030)["numbers"]["equity_value_at_expected_price"]
    assert first["equity_value_at_expected_price"] < prices[None] < prices[0.1]


def test_the_stated_turn_decides_who_gets_a_scarce_output() -> None:
    """Two ppas of 150 MW on coal, which makes 200 MW: the first gets 150 MW, the second 50 MW."""
    a, b = PPA | {"contract": "a", "quantity": 150, "buyer": "Kepco"}, PPA | {"contract": "b", "quantity": 150, "buyer": "Kepco"}
    out = _run(a, b)
    np.testing.assert_allclose([_paid(out, "a")[1], _paid(out, "b")[1]], [150 * 24, 50 * 24], rtol=1e-9)
    out = _run(a, b | {"priority": 1})
    np.testing.assert_allclose([_paid(out, "a")[1], _paid(out, "b")[1]], [50 * 24, 150 * 24], rtol=1e-9)
    assert [rank({"kind": k}, 1) for k in ("ppa", "reduction", "tariff", "cfd", "capacity")] == [2, 3, 4, 5, 6]


def test_a_return_before_tax() -> None:
    """1000 paid from equity, 2 years, tax 20 % on revenue less 500 a year: before tax the revenue is the annuity at 10 %, 1000 / (1/1.1 + 1/1.21)."""
    terms = Terms(**{**PLAIN.__dict__, "tax_rate": 0.2, "depreciation_years": 2, "tax_losses": "refund", "before_tax": True})
    annuity = 1000 / (1 / 1.1 + 1 / 1.21)
    np.testing.assert_allclose(needed_price(terms) * 10, annuity, rtol=1e-9)
    # After tax: 0.8 R + 100 is the annuity.
    np.testing.assert_allclose(needed_price(Terms(**{**terms.__dict__, "before_tax": False})) * 10, (annuity - 100) / 0.8, rtol=1e-9)
    assert describe(world(return_basis="before_tax"), "pv", 2030)["numbers"]["needed_price"] < describe(world(), "pv", 2030)["numbers"]["needed_price"]


def test_a_loan_rate_below_zero_is_used() -> None:
    """All of 1000 lent for a year at -2 %: the service is 980."""
    terms = Terms(**{**PLAIN.__dict__, "max_debt_share": 1.0, "loans": (Loan("market", 1, -0.02, 1),)})
    np.testing.assert_allclose(cash_flow(terms, price_path(terms, 200.0)).service, [980, 0], atol=1e-9)
    tables = world()
    tables["RAGNAROK_SimPolicies"] = [rule("p", "interest_support", 0.06, "0-1")]
    got = describe(tables, "pv", 2030, "p")
    np.testing.assert_allclose(got["items"]["loan_rate"]["value"], -0.01, atol=1e-12)
    assert any("below 0" in n for n in got["notes"])


def test_what_is_left_out_is_said() -> None:
    tables = world()
    tables["RAGNAROK_SimContracts"] = [{"contract": "t", "kind": "reduction", "seller": "Sun", "buyer": "Bank", "subject": "pv", "price": 9, "price_unit": "EUR/MWh"}]
    assert any("t (reduction)" in n for n in describe(tables, "pv", 2030)["notes"])
    assert any("EUR" in n for n in view.contracts(tables, 2030)["notes"])


def test_a_yearly_limit_holds_its_queue_or_lets_the_next_that_fits_go() -> None:
    """100 MW may begin a year. 60 begins; 50 does not fit; 30 behind it goes only where the limit says so."""
    def began(queue: str | None) -> dict[str, str]:
        tables = world()
        pv = tables["RAGNAROK_SimProjects"][0]
        tables["RAGNAROK_SimProjects"] = [pv | {"project": n} for n in "abc"]
        tables["RAGNAROK_SimBuildLimits"] = [{"kind": "building", "applies_to": "solar", "mw": 100, "queue": queue}]
        assets = [{"asset": n, "project": n, "status": "waiting", "mw": mw, "decided_year": 2030} for n, mw in (("a", 60), ("b", 50), ("c", 30))]
        start_building(tables, assets, 2030)
        return {a["asset"]: a["status"] for a in assets}

    assert began("in_order") == {"a": "building", "b": "waiting", "c": "waiting"}
    assert began("next_that_fits") == {"a": "building", "b": "waiting", "c": "building"}
    with pytest.raises(ExchangeError, match=r"row 1.*queue is blank, and c would fit in 2030 while b waits before it"):
        began(None)
    with pytest.raises(ExchangeError, match="queue"):
        began("lottery")
