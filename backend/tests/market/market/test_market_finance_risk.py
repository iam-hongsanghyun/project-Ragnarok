"""Loan terms that follow from risk, the further instruments and who pays: cases solved by hand, limits, refusals, and stated terms as before."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from backend.app.exchange import ExchangeError, Tables
from backend.app.exchange.lookups import rows_of
from backend.app.finance.formulas import (
    FORMULAS,
    OPENED,
    RECORD,
    SOURCES,
    registry,
)
from backend.market.market.companies.project_finance import compare, describe
from backend.market.market.companies.project_finance.cashflow import Loan, Terms, cash_flow
from backend.market.market.companies.project_finance.risk import (
    EquityRisk,
    LoanTermsError,
    Rate,
    Risk,
    Volatility,
    cfads_cv,
    equity_return,
    mixed_cv,
    required_cushion,
    settle,
    shortfall_chance,
)
from backend.market.policy.support.market_policies import view as policies_view
from backend.market.structure.stages.market_baseline.costs import project_cost
from backend.paths import REPO_ROOT
from backend.tests.market.market.test_market_project_finance import (
    POLICIES,
    decide,
    rule,
    with_policies,
    world,
)

ROOT = REPO_ROOT
Z10 = 1.2815515655446004  # the normal distribution is at 10 % this far below its mean
RISK = {"loan_terms": "from_risk", "volatility": "from_market", "price_cv": 0.2, "output_cv": 0.08, "price_output_correlation": -0.3, "default_calibration": 0.2,
        "loss_given_default": 0.4, "lender_margin": 0.01, "dscr_rule": "from_shortfall", "accepted_shortfall": 0.05, "payer_discount_rate": 0.03, "source": "test"}


def small(**finance: Any) -> Tables:
    """1,000 per MW, 10 MWh, one year, no tax, return 10 %, base rate 3 %; k 0.5, LGD 0.4, margin 1 %."""
    tables = world()
    tables["RAGNAROK_SimProjects"] = [{"project": "one", "actor": "Sun", "carrier": "solar", "bus": "N", "max_mw": 1, "capex": 1000, "fixed_cost": 0, "variable_cost": 0,
                                       "availability": 10 / 8760, "lead_years": 0, "life_years": 1, "finance": "f"}]
    tables["RAGNAROK_SimFinance"] = [{"finance": "f", "base_rate": 0.03, "max_debt_share": 0.5, "tenor_years": 1, "equity_return": 0.1, "tax_rate": 0, "terms": "real",
                                      "loan_terms": "from_risk", "volatility": "stated", "cv_uncontracted": 550 / 1080 / Z10, "cv_contracted": 0, "default_calibration": 0.5,
                                      "loss_given_default": 0.4, "lender_margin": 0.01, "dscr_rule": "stated", "dscr": 1, "payer_discount_rate": 0.02, **finance}]
    tables["RAGNAROK_SimProjects"][0]["debt_energy"] = 1
    return tables


def with_risk(**finance: Any) -> Tables:
    tables = with_policies()
    tables["RAGNAROK_SimFinance"][0].update(RISK | finance)
    return tables


# ── each formula ───────────────────────────────────────────────────────────────
def test_the_chance_of_a_shortfall_and_the_dscr_are_the_same_formula_both_ways() -> None:
    assert shortfall_chance(np.array([1.25]), np.array([0.2 / Z10]))[0] == pytest.approx(0.1, rel=1e-12)
    assert shortfall_chance(np.array([1.0]), np.array([0.3]))[0] == pytest.approx(0.5)
    np.testing.assert_allclose(1 / required_cushion(np.array([0.2 / Z10]), 0.1), [1.25], rtol=1e-12)
    # without volatility there is no shortfall while the service is covered, and always one where it is not
    np.testing.assert_array_equal(shortfall_chance(np.array([1.01, 1.0, 0.99]), np.zeros(3)), [0, 0, 1])


def test_the_volatility_of_cfads_by_hand_and_by_drawing() -> None:
    """10 MWh at 50 with a cost of 10 and 100 fixed: a = 400, b = 0.5 * 500, CFADS = 300, sigma^2 = 40^2 + 50^2 + 2 * 0.3 * 40 * 50 = 5300."""
    terms = Terms(capex=1, connection=0, subsidy=0, fixed_cost=100, variable_cost=10, energy=10, life=1, building_years=0, equity_return=0.1, tax_rate=0, covered=(0.5,))
    risk = Risk(Rate(0.03), 0.5, 0.4, 0.01, correlation=0.3, price_cv=0.2, output_cv=0.1)
    price = np.array([50.0])
    cv = cfads_cv(risk, terms, cash_flow(terms, price), price)[0]
    assert cv == pytest.approx(np.sqrt(5300) / 300, rel=1e-12)
    x, y = np.random.default_rng(1).multivariate_normal([0, 0], [[1, 0.3], [0.3, 1]], 400_000).T
    drawn = 10 * (1 + 0.1 * x) * (0.5 * 50 + 0.5 * 50 * (1 + 0.2 * y) - 10) - 100
    assert drawn.std() == pytest.approx(np.sqrt(5300), rel=0.01)  # the dropped term is 0.5 % of the variance
    lean = replace(terms, fixed_cost=0)
    assert cfads_cv(risk, lean, cash_flow(lean, price), price)[0] == pytest.approx(np.sqrt(5300) / 400) and cv > np.sqrt(5300) / 400
    taxed = replace(terms, tax_rate=0.25, tax_losses="refund", depreciation_years=1, capex=300)  # no profit, so no tax, but a bad year gets a quarter back
    assert cfads_cv(risk, taxed, cash_flow(taxed, price), price)[0] == pytest.approx(0.75 * cv)


def test_a_part_covered_project_lies_between_its_two_pure_cases() -> None:
    np.testing.assert_allclose(mixed_cv(0.5, 0.3, 0, np.array([0, 0.5, 1])), [0.5, np.sqrt(0.09 + 0.25 * 0.16), 0.3], rtol=1e-12)
    # u^2 = 0.09 + 0.16 + 2 * 0.5 * 0.3 * 0.4 = 0.37, so z is 0.4 again
    np.testing.assert_allclose(mixed_cv(np.sqrt(0.37), 0.3, 0.5, np.array([0, 0.5, 1])), [np.sqrt(0.37), np.sqrt(0.09 + 0.04 + 0.06), 0.3], rtol=1e-12)


def test_the_rate_of_the_market_loan() -> None:
    assert Rate(0.03, fee=0.005).of(0.02) == pytest.approx(0.055)
    assert Rate(0.03, support=0.01, fee=0.005, foreign_share=0.25, foreign_rate=0.02 + 0.015).of(0.02) == pytest.approx(0.75 * 0.045 + 0.25 * 0.035)


# ── whole projects by hand ─────────────────────────────────────────────────────
def test_a_whole_project_with_its_debt_share_binding() -> None:
    """With a spread of 3 % the service is 500 * 1.06 = 530 and R = 500 * 1.1 + 530 = 1080. 1 - 1/DSCR = 550/1080 = Z10 * cv, so the chance is
    0.1, PD = 0.05 and the spread 0.05 * 0.4 + 0.01 = 3 % again."""
    got = describe(small(), "one", 2030)
    risk, numbers = got["from_risk"], got["numbers"]
    assert numbers["needed_price"] == pytest.approx(108, rel=1e-9) and numbers["debt_limited_by"] == "share" and numbers["loan_rate"] == pytest.approx(0.06)
    assert risk["dscr"] == pytest.approx(1080 / 530) and risk["shortfall_chance"] == pytest.approx(0.1) and risk["default_rate"] == pytest.approx(0.05)
    assert risk["spread"] == pytest.approx(0.03) and got["items"]["spread"]["value"] == risk["spread"]
    assert numbers["wacc_after_tax"] == pytest.approx(0.08) and numbers["wacc_first_year"] == pytest.approx(0.08)


def test_a_whole_project_with_the_dscr_of_an_accepted_chance() -> None:
    """cv = 0.25 / Z10 and an accepted chance of 10 % give DSCR = 1 / 0.75. D = 0.75 R / 1.06 and (1000 - D) 1.1 = 0.25 R."""
    tables = small(max_debt_share=1, cv_uncontracted=0.25 / Z10, dscr_rule="from_shortfall", accepted_shortfall=0.1, dscr=None)
    del tables["RAGNAROK_SimProjects"][0]["debt_energy"]  # the volatility holds the risk of output already
    got = describe(tables, "one", 2030)
    r = 1100 / (0.25 + 0.75 * 1.1 / 1.06)
    assert got["numbers"]["needed_price"] == pytest.approx(r / 10, rel=1e-9) and got["numbers"]["debt_share"] == pytest.approx(0.75 * r / 1.06 / 1000)
    assert got["numbers"]["debt_limited_by"] == "dscr" and got["items"]["dscr"]["value"] == pytest.approx(4 / 3)
    assert got["from_risk"]["shortfall_chance"] == pytest.approx(0.1) and any("acts mainly through more debt" in n for n in got["notes"])


def test_the_loan_that_is_made_has_the_terms_of_the_expected_price() -> None:
    """At 70 per MWh the plant earns 700 and owes 500 * (1 + r): the DSCR and so the rate differ from those at the needed price."""
    tables = small()
    out = decide(tables, 2030, ("build", "one", 1))
    got = describe(small(), "one", 2030)["from_risk_at_expected_price"]
    assert out["state_loans"][0]["rate"] == pytest.approx(got["market_loan_rate"]) and got["market_loan_rate"] > 0.06
    assert got["dscr"] == pytest.approx(700 / (500 * (1 + got["market_loan_rate"])))


def test_the_price_of_a_capacity_optimisation_uses_the_same_loan_terms() -> None:
    tables = with_risk()
    pv = next(c for c in rows_of(tables, "RAGNAROK_SimProjects"))
    cost = project_cost(tables, pv, 2030, "")
    assert cost is not None and cost.capital + cost.fixed == pytest.approx(describe(tables, "pv", 2030)["numbers"]["yearly_cost"], rel=1e-9)


# ── limits ─────────────────────────────────────────────────────────────────────
def test_without_volatility_only_the_margin_is_left() -> None:
    got = describe(small(cv_uncontracted=0), "one", 2030)
    assert got["from_risk"]["spread"] == pytest.approx(0.01) and got["from_risk"]["shortfall_chance"] == 0
    near = describe(small(cv_uncontracted=1e-6), "one", 2030)
    assert near["numbers"]["needed_price"] == pytest.approx(got["numbers"]["needed_price"], rel=1e-9)
    sized = describe(small(cv_uncontracted=1e-9, max_debt_share=1, dscr_rule="from_shortfall", accepted_shortfall=0.1), "one", 2030)
    assert sized["items"]["dscr"]["value"] == pytest.approx(1, abs=1e-8) and sized["numbers"]["debt_share"] == pytest.approx(1)


def test_without_debt_nothing_of_the_risk_is_asked_for() -> None:
    tables = small(max_debt_share=0)
    for column in ("volatility", "default_calibration", "dscr_rule", "lender_margin", "dscr"):
        tables["RAGNAROK_SimFinance"][0][column] = None
    got = describe(tables, "one", 2030)
    assert got["from_risk"] is None and got["numbers"]["needed_price"] == pytest.approx(110)


def test_a_full_guarantee_leaves_the_margin_and_a_full_contract_the_risk_of_output() -> None:
    tables = small()
    tables["RAGNAROK_SimPolicies"] = [rule("g", "guarantee", 1, "0-1"), rule("g", "guarantee_risk_price", 0.01, "0-1"), rule("g", "guarantee_fee", 0.005, "0-1"),
                                      rule("c", "long_contract", "cfd", "contract")]
    tables["RAGNAROK_SimContracts"] = [{"contract": "cfd", "kind": "cfd", "seller": "entrant", "buyer": "State", "price": 100, "price_unit": "currency/MWh"}]
    guaranteed = describe(tables, "one", 2030, "g")
    assert guaranteed["from_risk"]["spread"] == pytest.approx(0.01) and guaranteed["numbers"]["loan_rate"] == pytest.approx(0.03 + 0.01 + 0.005)
    assert guaranteed["from_risk"]["default_rate"] > 0.04  # the risk is still there, the guarantor has it
    covered = describe(tables, "one", 2030, "c")
    assert covered["from_risk"]["cv"] == 0 and covered["from_risk"]["spread"] == pytest.approx(0.01)
    market = with_risk()
    assert describe(market, "pv", 2030, "contract")["from_risk"]["cv"] < describe(market, "pv", 2030)["from_risk"]["cv"]


def test_a_contract_acts_through_more_debt_where_the_accepted_chance_stays() -> None:
    policy = compare(with_risk(max_debt_share=0.9), ["pv"], ["contract"], 2030)["projects"][0]["policies"][0]
    results, items = policy["together"]["results"], {x["item"]: x for x in policy["together"]["items"]}
    assert results["debt_share"]["change"] > 0.05 and results["needed_price"]["change"] < 0 and results["wacc_after_tax"]["change"] < 0
    assert items["cv"]["change"] < 0 and items["dscr"]["change"] < 0 and "spread" not in items


# ── stated terms are as they were ──────────────────────────────────────────────
STATED = json.loads((ROOT / "backend/tests/fixtures/market_finance_stated.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", STATED)
@pytest.mark.parametrize("loan_terms", [None, "stated"])
def test_stated_terms_give_the_results_of_before(name: str, loan_terms: str | None) -> None:
    """The fixture was written by the code before ``loan_terms`` existed (commit 5c3c2e8e)."""
    tables = with_policies()
    finance, project, contract = tables["RAGNAROK_SimFinance"][0], tables["RAGNAROK_SimProjects"][0], tables["RAGNAROK_SimContracts"][0]
    finance["loan_terms"] = loan_terms
    if name == "bind":
        project["building_years"] = 2
        finance.update(dscr=1.6, contract_dscr=1.3)
    elif name == "nom":
        finance.update(terms="nominal", inflation=0.02, money_year=2028)
        project.update(building_years=1, variable_cost=5)
    elif name == "part":
        contract.update(subject="pv", quantity=10, quantity_unit="MW", years=8, seller="Sun")
    elif name == "refund":
        finance.update(tax_losses="refund", dscr=1.5)
    for policy, want in STATED[name].items():
        got = describe(tables, "pv", 2030, policy)
        for key, value in want.items():
            now = got["public_money"][key.removeprefix("public_")] if key.startswith("public_") else got["numbers"][key]
            assert now == (value if value is None else pytest.approx(value, rel=1e-12, abs=1e-9)), (policy, key)


# ── further instruments and who pays ───────────────────────────────────────────
def payers(policy: dict[str, Any]) -> dict[str, float]:
    return {x["item"]: x["value"] for x in policy["who_pays"]["items"]}


def test_public_connection_lowers_the_investment_and_is_booked() -> None:
    tables = with_risk()
    tables["RAGNAROK_SimPolicies"] += [rule("grid", "public_connection", 0.4, "0-1"), rule("too much", "public_connection", 100_001, "currency/MW")]
    policy = compare(tables, ["pv"], ["grid"], 2030)["projects"][0]["policies"][0]
    assert next(x for x in policy["together"]["items"] if x["item"] == "net_investment")["change"] == pytest.approx(-40_000)
    assert payers(policy) == {"public_connection": pytest.approx(40_000)} and policy["public_money"]["public_connection"] == pytest.approx(40_000)
    with pytest.raises(ExchangeError, match="more than the connection cost of 100000"):
        describe(tables, "pv", 2030, "too much")


def test_foreign_capital_is_an_instrument_of_its_own() -> None:
    tables = small()
    tables["RAGNAROK_SimPolicies"] = [rule("f", "foreign_share", 0.5, "0-1"), rule("f", "foreign_rate", 0.02, "0-1"), rule("f", "hedging_cost", 0.01, "0-1"),
                                      rule("half", "foreign_share", 0.5, "0-1")]
    got = compare(tables, ["one"], ["f"], 2030)["projects"][0]["policies"][0]
    assert [x["instrument"] for x in got["alone"]] == ["foreign_capital"]
    assert got["numbers"]["loan_rate"] == pytest.approx(0.5 * (0.03 + got["from_risk"]["spread"]) + 0.5 * 0.03)
    with pytest.raises(ExchangeError, match="no row for foreign_rate, hedging_cost"):
        describe(tables, "one", 2030, "half")


def test_who_pays_by_hand() -> None:
    """One year, half of 1,000 lent, payer at 2 %. Stated terms, so the rates are known: 5 % and what the policy changes."""
    tables = small(loan_terms="stated", spread=0.02, contract_spread=0.02, contract_dscr=1)
    tables["RAGNAROK_SimPolicies"] = [
        rule("support", "interest_support", 0.01, "0-1"), rule("loan", "policy_loan_share", 0.4, "0-1"), rule("loan", "policy_loan_rate", 0.01, "0-1"),
        rule("loan", "policy_loan_tenor", 1, "year"), rule("loan", "policy_loan_lender", "Bank", "actor"), rule("sub", "investment_subsidy", 100, "currency/MW"),
        rule("g", "guarantee", 0.8, "0-1"), rule("g", "guarantee_spread", 0.01, "0-1"), rule("g", "guarantee_dscr", 1, "-"), rule("g", "guarantee_default", 0.05, "0-1"),
        rule("g", "guarantee_loss", 0.5, "0-1"), rule("g", "guarantee_risk_price", 0.01, "0-1"), rule("g", "guarantee_fee", 0.004, "0-1"),
        rule("cfd", "long_contract", "cfd", "contract"), rule("rec", "rec_price", 20, "currency/MWh"), rule("rec", "rec_weight", 1.5, "-"), rule("rec", "rec_payer", "State", "actor")]
    tables["RAGNAROK_SimContracts"] = [{"contract": "cfd", "kind": "cfd", "seller": "entrant", "buyer": "State", "price": 100, "price_unit": "currency/MWh"}]
    got = {p["policy"]: p for p in compare(tables, ["one"], [], 2030)["projects"][0]["policies"]}
    assert payers(got["support"]) == {"interest_support": pytest.approx(500 * 0.01 / 1.02)}
    assert payers(got["loan"]) == {"policy_loan": pytest.approx(200 - 200 * 1.01 / 1.02)} and got["loan"]["who_pays"]["items"][0]["payer"] == "Bank"
    assert payers(got["sub"]) == {"investment_subsidy": pytest.approx(100)}
    assert got["g"]["numbers"]["loan_rate"] == pytest.approx(0.03 + 0.01 + 0.004)
    # the loss is on the guaranteed 80 %, the fee on all of the loan
    assert payers(got["g"]) == {"guarantee_mean_loss": pytest.approx(500 * 0.8 * 0.05 * 0.5 / 1.02), "guarantee_fee": pytest.approx(-500 * 0.004 / 1.02)}
    assert got["g"]["who_pays"]["total_with_risk_price"] == pytest.approx(500 * (0.8 * 0.025 - 0.004 + 0.8 * 0.01) / 1.02)
    assert payers(got["cfd"]) == {"cfd": pytest.approx((100 - 70) * 10 / 1.02)} and got["cfd"]["who_pays"]["items"][0]["payer"] == "State"
    assert payers(got["rec"]) == {"rec_payment": pytest.approx(300 / 1.02)} and got["rec"]["who_pays"]["items"][0]["payer"] == "State"
    assert got["rec"]["numbers"]["expected_price"] == pytest.approx(70 + 30)
    # against the certificates, the contract saves what was paid for them
    swap = compare(tables, ["one"], ["cfd"], 2030, against="rec")["projects"][0]
    assert payers(swap["policies"][0]) == {"cfd": pytest.approx(300 / 1.02), "avoided_rec_payment": pytest.approx(-300 / 1.02)}
    assert swap["policies"][0]["who_pays"]["total"] == pytest.approx(0) and swap["base"]["expected_price"] == pytest.approx(100)
    assert {x["instrument"] for x in swap["policies"][0]["alone"]} == {"long_contract", "rec_income"}


def test_support_and_fee_of_the_building_years_and_a_payer_without_a_rate() -> None:
    """Half of 1,000 is lent half a year before the start at 5 %: the lender earns 6 % and the public adds the difference."""
    tables = small(loan_terms="stated", spread=0.03)
    tables["RAGNAROK_SimProjects"][0].update(lead_years=1, building_years=1)
    tables["RAGNAROK_SimPolicies"] = [rule("s", "interest_support", 0.01, "0-1")]
    debt = 500 * 1.05**0.5
    assert payers(describe(tables, "one", 2030, "s")) == {"interest_support": pytest.approx(500 * (1.06**0.5 - 1.05**0.5) + 0.01 * debt / 1.02)}
    tables["RAGNAROK_SimFinance"][0]["payer_discount_rate"] = None
    assert describe(tables, "one", 2030, "s")["who_pays"]["missing"] == "payer_discount_rate is blank in RAGNAROK_SimFinance"


def test_certificates_let_a_plant_sell_below_its_cost() -> None:
    tables = small(max_debt_share=0)
    tables["RAGNAROK_SimProjects"][0]["variable_cost"] = 60
    tables["RAGNAROK_SimOutlooks"][0].update(price="last_year", sells="in_merit")
    tables["prices"] = [{"name": "smp", "snapshot": f"2029-01-01 {h:02d}:00", "value": v} for h, v in enumerate((20, 50, 60, 100))]
    tables["RAGNAROK_SimPolicies"] = [rule("rec", "rec_price", 10, "currency/MWh"), rule("rec", "rec_weight", 1.2, "-"), rule("rec", "rec_payer", "outside", "actor")]
    assert describe(tables, "one", 2030)["outlook"]["sold_share"] == 0.5 and describe(tables, "one", 2030, "rec")["outlook"]["sold_share"] == 0.75


# ── what is refused ────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("change", "said"), [
    ({"loan_terms": "guess"}, "loan_terms is 'guess'"),
    ({"volatility": None}, "volatility is blank .loan_terms is from_risk"),
    ({"default_calibration": None}, "default_calibration is blank"),
    ({"loss_given_default": 1.2}, "loss_given_default is 1.2"),
    ({"dscr_rule": None}, "dscr_rule is blank"),
    ({"dscr": None}, "dscr is blank .dscr_rule is stated"),
    ({"dscr_rule": "from_shortfall"}, "accepted_shortfall is blank"),
    ({"dscr_rule": "from_shortfall", "accepted_shortfall": 0.5}, "above 0 and below 0.5"),
    ({"cv_contracted": 0.9}, "below cv_contracted 0.9"),
    ({"volatility": "from_market", "price_cv": 0.1, "output_cv": 0.1}, "price_output_correlation is blank"),
    ({"dscr_rule": "from_shortfall", "accepted_shortfall": 0.001, "cv_uncontracted": 0.4}, "row 1: one: no DSCR keeps the chance of a shortfall at 0.001"),
    ({"default_calibration": 20}, "the default rate is .*, above 1"),
    ({"loan_terms": "stated"}, "dscr is blank|spread is blank"),
])
def test_what_is_missing_or_cannot_be(change: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        describe(small(**change), "one", 2030)


def test_loan_terms_that_do_not_settle_stop_with_a_message() -> None:
    """The price covers the service only at a high rate: a low spread leads to a high one and a high one back to a low one, with nothing between."""
    terms = Terms(capex=1000, connection=0, subsidy=0, fixed_cost=0, variable_cost=0, energy=10, life=1, building_years=0, equity_return=0.1, tax_rate=0,
                  max_debt_share=0.5, loans=(Loan("market", 1, 0.05, 1),))
    risk = Risk(Rate(0.03), calibration=1, loss_share=1, margin=0.01, stated_cv=(1e-9, 1e-9))

    def priced(t: Terms) -> tuple[np.ndarray, np.ndarray]:
        price = np.array([1000.0 if t.loans[0].rate > 0.3 else 40.0])
        return price, price

    with pytest.raises(LoanTermsError, match="do not settle in 500 tries"):
        settle(terms, risk, priced)


# ── the required return of equity from risk ─────────────────────────────────────
def equity(tables_debt: float = 0, **finance: Any) -> Tables:
    """:func:`small` with volatility of price only (cP 0.2), stated loan terms at 5 %, r_f 3 % and lambda 0.5."""
    return small(**{"loan_terms": "stated", "spread": 0.02, "dscr": 1, "max_debt_share": tables_debt, "volatility": "from_market", "price_cv": 0.2, "output_cv": 0, "price_output_correlation": 0,
                    "equity_return": None, "equity_return_rule": "from_risk", "risk_free_rate": 0.03, "equity_risk_price": 0.5, "equity_risk_years": "operating", **finance})


def test_without_debt_the_return_of_equity_is_that_of_the_volatility_of_cfads() -> None:
    """v = 0.2, so r = 0.03 + 0.5 * 0.2 = 0.13 and R = 1130. With 100 fixed, x = R - 100 = 1000 (1.03 + 0.5 * 0.2 (x + 100) / x)."""
    got = describe(equity(), "one", 2030)
    found = got["equity_risk"]
    np.testing.assert_allclose([found["equity_volatility"], found["equity_return"], got["numbers"]["needed_price"]], [0.2, 0.13, 113], rtol=1e-9, atol=0)
    assert (found["risk_free_rate"], found["equity_risk_price"], found["years"], got["money"]["equity_return"]) == (0.03, 0.5, "operating", found["equity_return"])
    tables = equity()
    tables["RAGNAROK_SimProjects"][0]["fixed_cost"] = 100
    x = (1130 + np.sqrt(1130**2 + 40_000)) / 2
    fixed = describe(tables, "one", 2030)
    np.testing.assert_allclose([fixed["numbers"]["needed_price"], fixed["equity_risk"]["equity_volatility"]], [(x + 100) / 10, 0.2 * (x + 100) / x], rtol=1e-9, atol=0)


def test_debt_raises_the_return_of_equity_and_a_contract_lowers_it() -> None:
    """Half of 1,000 lent at 5 %: S = 525 and E = 500 (1.03 + 0.5 * 0.2 (E + 525) / E), so E^2 - 565 E - 26250 = 0."""
    left = (565 + np.sqrt(565**2 + 4 * 26_250)) / 2
    got = describe(equity(0.5), "one", 2030)
    np.testing.assert_allclose([got["numbers"]["needed_price"], got["equity_risk"]["equity_volatility"]], [(left + 525) / 10, 0.2 * (left + 525) / left], rtol=1e-9, atol=0)
    path, volatility = np.array([150.0]), EquityRisk(Volatility(price_cv=0.2), 0.03, 0.5, "operating")
    plain = Terms(capex=1000, connection=0, subsidy=0, fixed_cost=0, variable_cost=0, energy=10, life=1, building_years=0, equity_return=0.1, tax_rate=0, loans=(Loan("market", 1, 0.05, 1),))
    at = [equity_return(volatility, t, cash_flow(t, path), path).rate for t in (replace(plain, max_debt_share=d) for d in (0.0, 0.3, 0.6))]
    assert at[0] < at[1] < at[2]
    tables = equity(0.5, contract_spread=0.02, contract_dscr=1)
    tables["RAGNAROK_SimPolicies"] = [rule("c", "long_contract", "cfd", "contract")]
    tables["RAGNAROK_SimContracts"] = [{"contract": "cfd", "kind": "cfd", "seller": "entrant", "buyer": "State", "price": 100, "price_unit": "currency/MWh"}]
    project = compare(tables, ["one"], ["c"], 2030)["projects"][0]
    policy = project["policies"][0]
    moved = policy["together"]["results"]
    assert moved["equity_return"]["change"] < 0 and moved["equity_volatility"]["to"] == 0 and moved["needed_price"]["change"] < 0
    assert policy["equity_risk"]["equity_return"] == moved["equity_return"]["to"] and project["base_equity_risk"]["equity_return"] == project["equity_return"]
    assert "equity_return" not in {x["item"] for x in policy["together"]["items"]}  # a result, not what the policy states


@pytest.mark.parametrize("loan", [{}, {"loan_terms": "from_risk", "output_cv": 0.08, "price_output_correlation": -0.3}])
@pytest.mark.parametrize("years", ["operating", "first", "loan"])
def test_a_price_of_risk_of_zero_is_the_stated_risk_free_rate(loan: dict[str, Any], years: str) -> None:
    more = {**RISK, "loan_terms": "stated", **loan}
    risk = with_risk(**more, equity_return=None, equity_return_rule="from_risk", risk_free_rate=0.03, equity_risk_price=0, equity_risk_years=years)
    stated = with_risk(**more, equity_return=0.03, equity_return_rule="stated")
    a, b = describe(risk, "pv", 2030), describe(stated, "pv", 2030)
    for k in ("needed_price", "expected_price", "wacc_after_tax", "wacc_first_year", "equity_value_at_expected_price", "yearly_cost", "yearly_cost_without_connection"):
        np.testing.assert_allclose(a["numbers"][k], b["numbers"][k], rtol=1e-9, atol=0, err_msg=k)
    assert a["equity_risk"]["equity_return"] == 0.03 and "equity_risk" not in b


@pytest.mark.parametrize("loan_terms", ["stated", "from_risk"])
def test_price_loan_and_return_agree_and_the_years_are_those_named(loan_terms: str) -> None:
    rates = {}
    for years, n in (("operating", 20), ("first", 1), ("loan", 12)):
        tables = with_risk(loan_terms=loan_terms, equity_return=None, equity_return_rule="from_risk", risk_free_rate=0.03, equity_risk_price=0.1, equity_risk_years=years)
        got = describe(tables, "pv", 2030)
        found = got["equity_risk"]
        each = [y["equity_volatility"] for y in found["by_year"] if y["counted"]]
        assert len(each) == n
        np.testing.assert_allclose(found["equity_volatility"], np.mean(each), rtol=1e-12)
        np.testing.assert_allclose(found["equity_return"], 0.03 + 0.1 * np.mean(each), rtol=1e-12)
        same = with_risk(loan_terms=loan_terms, equity_return=found["equity_return"])  # the same return, stated
        np.testing.assert_allclose(got["numbers"]["needed_price"], describe(same, "pv", 2030)["numbers"]["needed_price"], rtol=1e-8, atol=0)
        rates[years] = found["equity_return"]
        cost = project_cost(tables, rows_of(tables, "RAGNAROK_SimProjects")[0], 2030, "")
        assert cost is not None and cost.capital + cost.fixed == pytest.approx(got["numbers"]["yearly_cost"], rel=1e-9)
    assert rates["loan"] > rates["operating"]  # nothing is owed after the loan


def test_a_policy_can_make_the_return_follow_from_risk_or_state_it() -> None:
    tables = equity(equity_return=0.1, equity_return_rule=None, equity_risk_price=None)
    tables["RAGNAROK_SimPolicies"] = [rule("r", "equity_risk_price", 0.5, "0-1"), rule("s", "equity_return", 0.05, "0-1"), rule("two", "equity_return", 0.05, "0-1"), rule("two", "equity_risk_price", 0.5, "0-1")]
    np.testing.assert_allclose(describe(tables, "one", 2030, "r")["numbers"]["needed_price"], 113, rtol=1e-9, atol=0)
    with pytest.raises(ExchangeError, match="Keep one of them"):
        describe(tables, "one", 2030, "two")
    tables["RAGNAROK_SimFinance"][0].update(equity_return_rule="from_risk", equity_risk_price=0.5)
    item = {x["item"]: x for x in compare(tables, ["one"], ["s"], 2030)["projects"][0]["policies"][0]["together"]["items"]}["equity_return"]
    np.testing.assert_allclose([item["from"], item["to"]], [0.13, 0.05], rtol=1e-9)


def test_the_risk_free_rate_is_not_the_base_rate_of_the_loan() -> None:
    """r_f 4 % beside a base rate of 3 %: r = 0.04 + 0.5 * 0.2 = 0.14 and R = 1140 without debt."""
    got = describe(equity(risk_free_rate=0.04), "one", 2030)
    found = got["equity_risk"]
    np.testing.assert_allclose([found["equity_return"], got["numbers"]["needed_price"]], [0.04 + 0.5 * 0.2, 114], rtol=1e-9, atol=0)
    assert (found["risk_free_rate"], found["loan_base_rate"]) == (0.04, 0.03)


@pytest.mark.parametrize("cheaper", [rule("p", "base_rate", 0.01, "0-1"), rule("p", "interest_support", 0.02, "0-1")])
def test_cheaper_debt_moves_the_return_of_equity_only_through_its_volatility(cheaper: dict[str, Any]) -> None:
    tables = equity(0.5, risk_free_rate=0.04)
    tables["RAGNAROK_SimPolicies"] = [cheaper]
    project = compare(tables, ["one"], ["p"], 2030)["projects"][0]
    a, policy = project["base_equity_risk"], project["policies"][0]
    b, moved = policy["equity_risk"], policy["together"]["results"]
    assert a["risk_free_rate"] == b["risk_free_rate"] == 0.04 and b["equity_volatility"] < a["equity_volatility"]
    assert "risk_free_rate" not in {x["item"] for x in policy["together"]["items"]}
    np.testing.assert_allclose(moved["equity_return"]["change"], 0.5 * moved["equity_volatility"]["change"], rtol=1e-9, atol=0)


def test_a_policy_can_state_the_risk_free_rate() -> None:
    tables = equity()
    tables["RAGNAROK_SimPolicies"] = [rule("f", "risk_free_rate", 0.05, "0-1"), rule("both", "risk_free_rate", 0.05, "0-1"), rule("both", "equity_risk_price", 0.5, "0-1")]
    policy = compare(tables, ["one"], ["f"], 2030)["projects"][0]["policies"][0]
    item = {x["item"]: x for x in policy["together"]["items"]}
    assert set(item) == {"risk_free_rate"} and (item["risk_free_rate"]["from"], item["risk_free_rate"]["to"]) == (0.03, 0.05)
    np.testing.assert_allclose(policy["numbers"]["needed_price"], 115, rtol=1e-9, atol=0)
    # the finance row states a return and no risk-free rate: the policy needs both of its rows, so they are one path
    tables["RAGNAROK_SimFinance"][0].update(equity_return=0.1, equity_return_rule=None, equity_risk_price=None, risk_free_rate=None)
    policy = compare(tables, ["one"], ["both"], 2030)["projects"][0]["policies"][0]
    assert [x["instrument"] for x in policy["alone"]] == ["equity_risk_price"]
    np.testing.assert_allclose([policy["numbers"]["needed_price"], policy["alone"][0]["results"]["needed_price"]["to"]], [115, 115], rtol=1e-9, atol=0)
    alone = describe(tables, "one", 2030, "f")
    np.testing.assert_allclose(alone["numbers"]["needed_price"], 110, rtol=1e-9, atol=0)
    assert any("risk_free_rate of the policy is not used" in n for n in alone["notes"])
    held = policies_view.policies(tables, "f", 2030)["projects"][0]["held"][0]
    assert held["unused"] and held["why_unused"] == "the required return of equity is stated" and not policies_view.policies(tables, "both", 2030)["projects"][0]["held"][0]["unused"]


def test_a_stated_return_does_not_see_the_risk_free_rate() -> None:
    """The answer with and without the unused input is the same, and R = 1100 by the stated return of 10 %."""
    plain = {"equity_return": 0.1, "equity_risk_price": None, "equity_risk_years": None}
    for said in (None, "stated"):
        without, with_it = (describe(equity(equity_return_rule=said, risk_free_rate=r, **plain), "one", 2030) for r in (None, 0.04))
        assert without == with_it and "equity_risk" not in without
        np.testing.assert_allclose(without["numbers"]["needed_price"], 110, rtol=1e-12, atol=0)


@pytest.mark.parametrize(("change", "said"), [
    ({"risk_free_rate": None}, "risk_free_rate is blank .equity_return_rule is from_risk"),
    ({"equity_risk_price": None}, "equity_risk_price is blank .equity_return_rule is from_risk"),
    ({"equity_risk_years": None}, "equity_risk_years is blank"),
    ({"volatility": None}, "volatility is blank .equity_return_rule is from_risk"),
    ({"equity_return_rule": "guess"}, "equity_return_rule is 'guess'; it can be stated, from_risk"),
    ({"equity_return_rule": None}, "equity_return is blank"),
    ({"equity_risk_years": "loan"}, "one: equity_risk_years is loan, but the project has no loan"),
])
def test_what_the_return_of_equity_from_risk_needs(change: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        describe(equity(**change), "one", 2030)


@pytest.mark.parametrize("price_of_risk", [0, 0.5])
@pytest.mark.parametrize("fixed_cost", [0, 100])
def test_a_year_without_equity_cash_flow_stops_with_its_year(price_of_risk: float, fixed_cost: float) -> None:
    """Paid for in full by the public, the project needs a price at which nothing is left for equity."""
    tables = equity(equity_risk_price=price_of_risk)
    tables["RAGNAROK_SimProjects"][0]["fixed_cost"] = fixed_cost
    tables["RAGNAROK_SimPolicies"] = [rule("all", "investment_subsidy", 1, "0-1")]
    with pytest.raises(ExchangeError, match="one under all: the required return of equity cannot follow from risk: in operating year 1 the cash flow left for equity"):
        describe(tables, "one", 2030, "all")


def test_a_return_that_does_not_settle_says_its_last_values(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.market.market.companies.project_finance import risk

    monkeypatch.setattr(risk, "root", lambda f, middle, width: 150.0)
    with pytest.raises(ExchangeError, match=r"one: the required return of equity and the needed price do not settle: the last values are a price of 150 per MWh, a return of 0.13"):
        describe(equity(), "one", 2030)


# ── formulas and references ────────────────────────────────────────────────────
def test_every_formula_has_a_source_that_was_read_or_says_why_not() -> None:
    assert {s["seen"] for s in SOURCES.values()} == {OPENED, RECORD}
    used = set()
    for name, f in FORMULAS.items():
        assert f["kind"] in ("definition", "practice", "assumption") and f["formula"] and f["says"]
        used |= {s for s, _ in f["references"]}
        assert f["no_reference"] or any(SOURCES[s]["seen"] == OPENED for s, _ in f["references"]), name
        assert all("not read" in what for s, what in f["references"] if SOURCES[s]["seen"] == RECORD), name
    assert used == set(SOURCES)
    assert all(r["url"].startswith("https://") for f in registry()["formulas"] for r in f["references"])


def test_the_formulas_used_are_named_and_the_document_holds_the_registry() -> None:
    tables = with_risk()
    for policy in ("", *POLICIES):
        assert set(describe(tables, "pv", 2030, policy)["formulas"]) <= set(FORMULAS)
    risky, stated = describe(tables, "pv", 2030)["formulas"], describe(world(), "pv", 2030)["formulas"]
    assert {"cfads_cv", "shortfall_chance", "default_rate", "spread", "required_dscr"} <= set(risky) and not {"shortfall_chance", "spread"} & set(stated)
    sys.path.insert(0, str(ROOT / "scripts"))
    from gen_finance_formulas_doc import DOC, with_formulas

    text = DOC.read_text(encoding="utf-8")
    assert with_formulas(text) == text, "run python scripts/gen_finance_formulas_doc.py"


def test_the_api_gives_the_steps_and_the_formulas() -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app

    client = TestClient(app)
    body = {"sessionId": "finance-risk-none", "year": 2030, "tables": small()}
    assert client.post("/api/market/project-finance", json={**body, "project": "one"}).json()["from_risk"]["shortfall_chance"] == pytest.approx(0.1)
    some = client.get("/api/market/project-finance/formulas", params={"ids": "shortfall_chance, cfd"}).json()["formulas"]
    assert [f["id"] for f in some] == ["shortfall_chance", "cfd"] and some[0]["no_reference"] and some[1]["references"][0]["seen"] == "opened"
    assert len(client.get("/api/market/project-finance/formulas").json()["formulas"]) == len(FORMULAS)
    bad = client.get("/api/market/project-finance/formulas", params={"ids": "x"})
    assert bad.status_code == 422 and "no formula named x" in bad.json()["detail"]
