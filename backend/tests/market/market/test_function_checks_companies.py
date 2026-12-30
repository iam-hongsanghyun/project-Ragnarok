"""Function checks of the companies in a market run: contracts, tariffs, refunds, accounts, project finance, limits and the grid.

The checks are those of :mod:`.test_function_checks`: (1) a run without the function, (2) every required value that is missing stops the start and its dry run with the
same words, (3) optional values may be empty, (4) the result is that of the formula, (5) a value that comes from elsewhere is followed. The model is the one of
:mod:`backend.tests._market_run_checks`: one bus, one generator, one load, one day.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from backend.app.exchange import ExchangeError, Tables
from backend.app.exchange.lookups import rows_of
from backend.market.market.contracts.market_contracts import match
from backend.market.market.contracts.market_contracts.routes import PartnersRequest, partners
from backend.market.structure.stages.market_baseline.costs import project_cost
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.tests._market_checks import COST, LOAD, SIZE, model, run, series
from backend.tests._market_run_checks import (
    DAY,
    LT,
    OUTLOOK,
    PROJECT,
    YEAR,
    MarketFunction,
    cells,
    check,
    check_stops,
    invests,
    play,
    project,
    server,
    words,
)

__all__ = ["server"]
RTOL = 1e-9
P = "RAGNAROK_Sim"
TWO_YEARS = {"toYear": YEAR + 1, "seriesYear": YEAR}
Z10 = 1.2815515655446004  # the normal distribution is at 10 % this far below its mean
ENERGY = 0.5 * 8760  # MWh a year of 1 MW of the new plant


def contract(**more: Any) -> dict[str, Any]:
    return {"contract": "c", "kind": "ppa", "seller": "Gen", "buyer": "Works", "subject": "g", "price": 70.0, "price_unit": "currency/MWh"} | more


TARIFF = {"contract": "t", "kind": "tariff", "seller": "Pool", "buyer": "company", "price": 30.0, "price_unit": "currency/MWh"}
RULE = {"seller": "Pool", "costs": "purchases", "margin": 0.1, "energy_share": 1, "follow": 1}
LOAN = {"max_debt_share": 0.5, "spread": 0.02, "dscr": 1.0, "tenor_years": 20}
#: One year of life: the loan of half the investment is paid back at 6 %, of which 3 % are a spread that follows from risk (worked out in the test of its value).
RISKY = {"loan_terms": "from_risk", "volatility": "stated", "cv_uncontracted": 550 / 1080 / Z10, "cv_contracted": 0.0, "default_calibration": 0.5, "loss_given_default": 0.4,
         "lender_margin": 0.01, "dscr_rule": "stated", "dscr": 1.0, "max_debt_share": 0.5, "tenor_years": 1}
SMALL = {"capex": 1000.0, "fixed_cost": 0.0, "variable_cost": 0.0, "availability": 10 / 8760, "life_years": 1, "debt_energy": 1.0}
LINE: Tables = {"buses": [{"name": "b"}, {"name": "c"}], "lines": [{"name": "L", "bus0": "b", "bus1": "c", "s_nom": 100, "x": 0.1, "r": 0.01, "owner": "Pool"}],
                f"{P}GridAssets": [{"asset": "L", "actor": "Pool", "value": 1e6, "value_year": YEAR, "life_years": 10}]}


def deals(**more: Any) -> Tables:
    return {f"{P}Contracts": [contract(**more)]}


def build(**mw: float) -> Tables:
    """Decisions of ``Gen`` to build, in this order."""
    return {f"{P}_decisions": [{"step": 1, "actor": "Gen", "kind": "build", "subject": k, "time": str(YEAR), "quantity": v, "unit": "MW"} for k, v in mw.items()]}


def accounts(debt: float, rate: float = 0.1) -> Tables:
    return {f"{P}_state_accounts": [{"actor": "Gen", "account": "cash", "value": 0.0}, {"actor": "Gen", "account": "debt", "value": debt, "rate": rate}]}


def also(sheet: str, *columns: str) -> tuple[tuple[str, int, str], ...]:
    return tuple((P + sheet, 0, c) for c in columns)


FUNCTIONS = [
    MarketFunction("companies", {f"{P}Actors": project()[f"{P}Actors"], f"{P}Sites": project()[f"{P}Sites"], f"{P}Demands": project()[f"{P}Demands"]}),
    MarketFunction("market rules", {f"{P}Market": words()}),
    MarketFunction("ppa", deals()),
    MarketFunction("contract for difference", deals(kind="cfd", buyer="Pool")),
    MarketFunction("capacity contract", deals(kind="capacity", buyer="Pool", price=87_600.0, price_unit="currency/MW/year")),
    MarketFunction("contract with a quantity", deals(quantity=10.0, quantity_unit="MW"), missing=also("Contracts", "quantity_unit")),
    MarketFunction("price that rises", deals(escalation=0.1, price_year=YEAR - 1), missing=also("Contracts", "price_year")),
    MarketFunction("charges of a contract", deals(grid_charge=5.0, grid_charge_to="Pool", other_charge=2.0, other_charge_to="outside"),
                   missing=also("Contracts", "grid_charge_to", "other_charge_to")),
    MarketFunction("take-or-pay", {**deals(quantity=100.0, quantity_unit="MW", take_or_pay=0.8, settlement="hour", untaken="seller", quantity_form="fixed"),
                                   f"{P}Actors": [*project()[f"{P}Actors"], {"actor": "Town", "type": "home"}],
                                   f"{P}Sites": [*project()[f"{P}Sites"], {"site": "town", "actor": "Town", "bus": "b"}],
                                   f"{P}Demands": [*project()[f"{P}Demands"], {"demand": "homes", "site": "town", "use": "home", "annual_mwh": DAY * 365 / 2, "shape": "w"}]},
                   own=(f"{P}Contracts",), missing=also("Contracts", "settlement", "untaken", "quantity_form")),
    MarketFunction("minimum supply", deals(quantity=100.0, quantity_unit="MW", min_supply=0.9, settlement="hour", shortfall_rule="penalty", shortfall_price=10.0, curtailment_counts="no"),
                   missing=also("Contracts", "settlement", "shortfall_rule", "shortfall_price", "curtailment_counts")),
    MarketFunction("tariff", {f"{P}Contracts": [TARIFF]}),
    MarketFunction("tariff by hour", {f"{P}Contracts": [TARIFF], f"{P}Tariffs": [{"contract": "t", "price": 10.0, "hours": "0-11"}, {"contract": "t", "price": 50.0, "hours": "12-23"}]},
                   own=(f"{P}Tariffs",)),
    MarketFunction("tariff that follows cost", {f"{P}Contracts": [TARIFF], f"{P}TariffRules": [RULE]}, TWO_YEARS, own=(f"{P}TariffRules",)),
    MarketFunction("tariff groups", {f"{P}Contracts": [TARIFF], f"{P}TariffRules": [RULE], f"{P}TariffGroups": [{"seller": "Pool", "group": "g", "by": "all", "weight": 1}]}, TWO_YEARS,
                   own=(f"{P}TariffGroups",)),
    MarketFunction("refund", {f"{P}Contracts": [TARIFF], f"{P}Refunds": [{"refund": "back", "payer": "Pool", "incomes": "tariff", "share": 0.5, "by": "all", "way": "mwh", "pay": "year_end"}]},
                   own=(f"{P}Refunds",), missing=also("Refunds", "share")),
    MarketFunction("accounts", accounts(1000.0)),
    MarketFunction("project finance", invests(), LT, missing=(*also("Finance", "equity_return"), *also("OutlookValues", "price"))),
    MarketFunction("loan", invests(LOAN, {"debt_energy": 1.0}), LT, own=(f"{P}Finance",), missing=(*also("Finance", "spread", "dscr"), *also("Projects", "debt_energy"))),
    MarketFunction("tax", invests({"tax_rate": 0.25, "return_basis": "after_tax", "depreciation_years": 20, "tax_losses": "refund"}), LT, own=(f"{P}Finance",),
                   missing=also("Finance", "return_basis", "depreciation_years", "tax_losses")),
    MarketFunction("inflation", invests({"terms": "nominal", "inflation": 0.02, "money_year": YEAR}), LT, own=(f"{P}Finance",), missing=also("Finance", "inflation", "money_year")),
    MarketFunction("return of equity from risk", invests({"equity_return": None, "equity_return_rule": "from_risk", "risk_free_rate": 0.02, "equity_risk_price": 0.4, "equity_risk_years": "operating",
                                                          "volatility": "stated", "cv_uncontracted": 0.3, "cv_contracted": 0.0}), LT, own=(f"{P}Finance",),
                   missing=also("Finance", "risk_free_rate", "equity_risk_price", "equity_risk_years", "volatility", "cv_uncontracted", "cv_contracted")),
    MarketFunction("loan from risk", invests(RISKY, SMALL, price=108.0), LT, own=(f"{P}Finance",),
                   missing=also("Finance", "volatility", "cv_uncontracted", "cv_contracted", "default_calibration", "loss_given_default", "lender_margin", "dscr_rule", "dscr")),
    MarketFunction("price outlook of the days", {k: v for k, v in invests(**{f"{P}Outlooks": [OUTLOOK | {"price": "last_year"}], f"{P}OutlookDays": [{"weight": 365, "from": "01-01", "to": "01-01"}]}).items()
                                                 if k != f"{P}OutlookValues"}, LT, own=(f"{P}Outlooks", f"{P}OutlookDays")),
    MarketFunction("limit on building", invests(**{f"{P}BuildLimits": [{"kind": "building", "applies_to": "sun", "mw": 3.0}], f"{P}Projects": [PROJECT, PROJECT | {"project": "other"}],
                                                   **build(new=2, other=2)}), LT, own=(f"{P}BuildLimits",)),
    MarketFunction("debt limit", invests(LOAN, {"debt_energy": 1.0}, **{f"{P}DebtLimits": [{"actor": "Gen", "debt_limit": 1e6}], **build(new=5)}), LT, own=(f"{P}DebtLimits",)),
    MarketFunction("finance of the grid, own money", {**LINE, f"{P}GridFinance": [{"line": "all", "source": "own", "kind": "own", "share": 1, "rate": 0.05}]}, own=(f"{P}GridAssets", f"{P}GridFinance")),
    MarketFunction("finance of the grid, loan", {**LINE, f"{P}GridFinance": [{"line": "all", "source": "bank", "kind": "loan", "share": 1, "rate": 0.05, "years": 10, "provider": "outside"}]},
                   own=(f"{P}GridFinance",), missing=also("GridFinance", "years", "provider")),
]
BY_NAME = {f.name: f for f in FUNCTIONS}


def of(name: str, sheets: Tables | None = None) -> Any:
    """The run of a function; ``sheets`` stand in the place of its own."""
    f = BY_NAME[name]
    return play(project(**{**f.sheets, **(sheets or {})}), f.settings)


def annuity(rate: float, years: int = 20) -> float:
    """a = r / (1 - (1 + r)^-N), 1/yr."""
    return rate / (1 - (1 + rate) ** -years)


# ── 1: without the function ────────────────────────────────────────────────────
def test_the_model_solves_with_the_tables_of_the_companies_and_without() -> None:
    """Nothing of a market run is asked for, or changes anything, where no market run is asked for."""
    tables = {k: v for k, v in project(**invests(**deals())).items() if k.startswith(P)}
    for sheets in ({}, tables):
        np.testing.assert_allclose(series(run(model({"owner": "Gen"}, **sheets)), "generators-p", "g"), LOAD, rtol=RTOL)


def test_a_market_day_needs_no_contract_no_finance_and_no_grid() -> None:
    """smp = cost of the plant that is on; the user pays smp x use, the plant pays its fuel."""
    day = play(project())
    np.testing.assert_allclose(day.smp(), np.full(LOAD.size, COST), rtol=RTOL)
    np.testing.assert_allclose([day.paid("energy", "Works", "Pool"), day.paid("energy", "Pool", "Gen"), day.paid("fuel", "Gen")], [COST * DAY] * 3, rtol=RTOL)
    assert {r["reason"] for r in day.results["ledger"]} == {"energy", "fuel"}


# ── 2 and 3 ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("function", "sheet", "row", "column"), cells(FUNCTIONS))
def test_a_missing_value_stops_the_start_and_its_dry_run(server: dict[str, Any], function: MarketFunction, sheet: str, row: int, column: str) -> None:
    check_stops(server, function, sheet, row, column)


@pytest.mark.parametrize("rule", [r["name"] for r in words()])
def test_a_missing_market_rule_is_named_or_not_needed(server: dict[str, Any], rule: str) -> None:
    """A rule that this market does not read may be left out: the day then runs. Every other one is named."""
    sheets, settings = project(**{f"{P}Market": words(**{rule: None})}), BY_NAME["companies"].settled()
    said = check(server, sheets, settings)
    assert any(f"{P}Market" in t and rule in t for t in said) if said else play(sheets).smp()


@pytest.mark.parametrize("function", FUNCTIONS, ids=lambda f: f.name)
def test_optional_values_may_be_empty(server: dict[str, Any], function: MarketFunction) -> None:
    sheets = function.with_blanks()
    assert check(server, sheets, function.settled()) == []
    assert play(sheets, function.settings).smp()


def test_without_a_loan_nobody_asks_for_its_terms(server: dict[str, Any]) -> None:
    finance = BY_NAME["project finance"].sheets[f"{P}Finance"][0]
    assert finance["max_debt_share"] == 0 and not {"dscr", "spread"} & finance.keys()
    assert check(server, project(**invests()), BY_NAME["project finance"].settled()) == []


def test_a_turn_that_is_not_stated_stops_where_it_is_needed() -> None:
    """2, 2 and 1 MW for a limit of 3: the second waits and the third would fit. Who goes first is only known to matter once they have decided."""
    projects = [PROJECT | {"project": n} for n in ("new", "other", "third")]
    with pytest.raises(ExchangeError, match=f"{P}BuildLimits, row 1: .*queue"):
        of("limit on building", {f"{P}Projects": projects, **build(new=2, other=2, third=1)})


@pytest.mark.parametrize(("limit", "plants", "said"), [({}, 2, True), ({"queue": "in_order"}, 2, False), ({"mw": 20.0}, 2, False), ({}, 1, False)])
def test_a_turn_that_can_matter_is_said_before_the_run(server: dict[str, Any], limit: dict[str, Any], plants: int, said: bool) -> None:
    """Two plants of 10 MW each for a limit of 3 MW can wait for each other; for one of 20 MW, or one plant alone, nobody passes anybody."""
    f = BY_NAME["limit on building"]
    row = f.sheets[f"{P}BuildLimits"][0]
    given = project(**{**f.sheets, f"{P}BuildLimits": [{k: v for k, v in (row | limit).items() if not (k == "queue" and "queue" not in limit)}],
                       f"{P}Projects": [PROJECT | {"project": n} for n in ("new", "other")[:plants]]})
    server["sheets"] = given
    found = check_inputs(given, f.settled())
    assert found["problems"] == [] and any("BuildLimits, row 1: queue is blank" in n for n in found["notes"]) is said


def test_a_stated_price_that_a_later_year_needs_is_said_before_the_run() -> None:
    sheets, settings = project(**invests()), BY_NAME["project finance"].settled() | TWO_YEARS
    said = check_inputs(sheets, settings)
    assert said["problems"] == [] and any(f"{P}OutlookValues: no row for new in {YEAR + 1}" in n for n in said["notes"])
    with pytest.raises(ExchangeError, match=f"{P}OutlookValues: no row for new in {YEAR + 1}"):
        play(sheets, LT | TWO_YEARS)


# ── 4: contracts and tariffs ───────────────────────────────────────────────────
def test_what_the_contracts_pay() -> None:
    """ppa: price x use. cfd: (price - smp) x output. capacity: price x MW x hours / 8760. quantity: price x 10 MW x 24 h, the rest at smp."""
    np.testing.assert_allclose(of("ppa").paid("ppa", "Works", "Gen"), 70 * DAY, rtol=RTOL)
    assert of("ppa").paid("energy") == 0
    np.testing.assert_allclose(of("contract for difference").paid("cfd", "Pool", "Gen"), (70 - COST) * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("capacity contract").paid("capacity", "Pool", "Gen"), 87_600 * SIZE * 24 / 8760, rtol=RTOL)
    part = of("contract with a quantity")
    np.testing.assert_allclose([part.paid("ppa"), part.paid("energy", "Works", "Pool")], [70 * 10 * 24, COST * (DAY - 240)], rtol=RTOL)
    np.testing.assert_allclose(of("price that rises").paid("ppa"), 70 * 1.1 * DAY, rtol=RTOL)
    more = of("charges of a contract")
    np.testing.assert_allclose([more.paid("grid_charge", "Works", "Pool"), more.paid("other_charge", "Works", "outside")], [5 * DAY, 2 * DAY], rtol=RTOL)


def test_take_or_pay_and_minimum_supply() -> None:
    """Paid and not used in an hour: max(min(0.8 x 100, offered) - use, 0), with 1.5 x use offered. Missing in an hour: max(0.9 x 100 - output, 0)."""
    unused = np.maximum(np.minimum(80.0, 1.5 * LOAD) - LOAD, 0)
    paid = of("take-or-pay")
    np.testing.assert_allclose([paid.paid("ppa"), paid.paid("take_or_pay", "Works", "Gen")], [70 * DAY, 70 * unused.sum()], rtol=RTOL)
    np.testing.assert_allclose(of("minimum supply").paid("shortfall", "Gen", "Works"), 10 * np.maximum(90 - LOAD, 0).sum(), rtol=RTOL)


def test_tariffs_and_refunds() -> None:
    """A stated tariff; by hour; after a year the cost of a MWh x (1 + margin); half of the income goes back."""
    np.testing.assert_allclose(of("tariff").paid("tariff", "Works", "Pool"), 30 * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("tariff by hour").paid("tariff"), 10 * LOAD[:12].sum() + 50 * LOAD[12:].sum(), rtol=RTOL)
    for name in ("tariff that follows cost", "tariff groups"):
        np.testing.assert_allclose(of(name).paid("tariff"), (30 + 1.1 * COST) * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("refund").paid("refund", "Pool", "Works"), 0.5 * 30 * DAY, rtol=RTOL)


def test_the_accounts_hold_what_was_paid() -> None:
    """Interest = rate x debt. What a company got less what it paid is the change of its cash less its debt, and all payments together are 0."""
    done = of("accounts")
    np.testing.assert_allclose(done.paid("interest", "Gen"), 0.1 * 1000, rtol=RTOL)
    held = {(r["actor"], r["account"]): r["value"] for r in done.state["state_accounts"]}
    np.testing.assert_allclose(held["Gen", "cash"] - held["Gen", "debt"], -1000 + done.paid("energy", receiver="Gen") - done.paid("fuel") - 100, rtol=RTOL)


# ── 4: finance ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("name", "yearly"), [
    ("project finance", 1e6 * annuity(0.1)),
    ("loan", 0.5e6 * annuity(0.03 + 0.02) + 0.5e6 * annuity(0.1)),
    ("tax", (1e6 * annuity(0.1) - 0.25 * 1e6 / 20) / (1 - 0.25)),
    ("inflation", 1e6 * annuity(1.1 / 1.02 - 1)),
    ("return of equity from risk", 1e6 * annuity(0.02 + 0.4 * 0.3)),
])
def test_the_needed_price(name: str, yearly: float) -> None:
    """p = (A + F) / E + v, with A the yearly capital cost: I a(r_e); D a(r_d) + (I - D) a(r_e) with a loan over the whole life; (I a(r_e) - t I / N) / (1 - t) with tax;
    a(real r_e) with inflation; r_e = r_f + lambda x volatility from risk."""
    np.testing.assert_allclose(of(name).seen("needed_price", "new"), (yearly + 20_000) / ENERGY + 2, rtol=1e-8)


def test_a_loan_whose_terms_follow_from_risk() -> None:
    """Debt service 500 x 1.06 = 530 and income 500 x 1.1 + 530 = 1080 for 10 MWh. 1 - 1/DSCR = 550/1080 = z(10 %) x cv, so the chance of a shortfall is 0.1, the default
    rate 0.5 x 0.1 and the spread 0.05 x 0.4 + 0.01 = 3 %, on 3 %."""
    row = of("loan from risk").results["project_finance"][0]
    np.testing.assert_allclose([row["needed_price"], row["loan_rate"], row["wacc_after_tax"]], [108, 0.06, 0.5 * 0.06 + 0.5 * 0.1], rtol=1e-8)


def test_the_outlook_of_the_days_gives_the_price_the_plants_make() -> None:
    np.testing.assert_allclose(of("price outlook of the days").seen("expected_price", "new"), COST, rtol=1e-8)


def test_the_limits_hold_back_what_does_not_fit() -> None:
    """2 of 3 MW are begun and the next 2 wait. 5 MW x 1 000 000 x 50 % = 2 500 000 of debt are above 1 000 000."""
    status = {r["asset"]: r["status"] for r in of("limit on building").state["state_assets"]}
    assert (status["new"], status["other"]) == ("running", "waiting")
    held = next(r for r in of("debt limit").state["state_assets"] if r["asset"] == "new")
    assert held["status"] == "waiting" and "debt limit" in held["note"]
    free = of("debt limit", {f"{P}DebtLimits": [{"actor": "Gen", "debt_limit": 2.5e6}]})
    assert next(r for r in free.state["state_assets"] if r["asset"] == "new")["status"] == "running"
    np.testing.assert_allclose(free.paid("loan", receiver="Gen"), 2.5e6, rtol=RTOL)


@pytest.mark.parametrize("name", ["finance of the grid, own money", "finance of the grid, loan"])
def test_what_the_grid_recovers(name: str) -> None:
    """Value x a(5 %, 10 years), whoever pays; with a loan the interest and the principal of the year are together the same."""
    done = of(name)
    np.testing.assert_allclose(done.state["state_grid_years"][0]["recovery"], 1e6 * annuity(0.05, 10), rtol=RTOL)
    if name.endswith("loan"):
        np.testing.assert_allclose([done.paid("interest", "Pool"), done.paid("interest", "Pool") + done.paid("principal", "Pool")], [0.05 * 1e6, 1e6 * annuity(0.05, 10)], rtol=RTOL)


# ── a ppa that is found ────────────────────────────────────────────────────────
OFFER: Tables = invests(**{f"{P}Contracts": [TARIFF | {"price": 100.0}], f"{P}PpaOffers": [{"offer": "o", "years": 20, "subject": "new"}], f"{P}Market": words(ppa_price_rule="middle")})


def test_a_ppa_is_signed_in_the_middle_and_pays_that_price() -> None:
    """The seller asks what the market pays (60), the buyer pays at most its tariff (100): 80. The signed row then pays 80 for what the plant makes."""
    sheets = project(**OFFER)
    signed = match(sheets, YEAR).signed[0].contract
    np.testing.assert_allclose(signed["price"], (60 + 100) / 2, rtol=1e-8)
    rows = [*sheets[f"{P}Contracts"], signed]
    done = play(project(**{**OFFER, f"{P}Contracts": rows, **build(new=10)}), LT)
    np.testing.assert_allclose(done.paid("ppa", "Works", "Gen"), 80 * 10 * 0.5 * 24, rtol=1e-8)


def test_what_a_ppa_needs_is_named() -> None:
    sheets = project(**OFFER)
    for sheet, row, said in ((f"{P}PpaOffers", {"offer": "o"}, "years is blank"), (f"{P}Market", None, "ppa_price_rule")):
        given = {**sheets, sheet: words() if row is None else [row]}
        with pytest.raises(ExchangeError, match=f"{sheet}.*{said}"):
            match(given, YEAR)
    without = {k: v for k, v in sheets.items() if k != f"{P}Market"} | {f"{P}Market": words()}
    answer = partners(PartnersRequest(sessionId="none", sheets=without, year=YEAR, policy=""))
    assert answer["signed"] == [] and "ppa_price_rule" in answer["why_none"]


def test_the_optional_values_of_an_offer_may_be_empty() -> None:
    f = MarketFunction("offer", OFFER, LT, own=(f"{P}PpaOffers",))
    np.testing.assert_allclose(match(f.with_blanks(), YEAR).signed[0].contract["price"], 80, rtol=1e-8)


# ── 5: values that come from elsewhere ─────────────────────────────────────────
def test_the_cost_of_the_plant_arrives_in_the_price_the_ledger_and_the_next_tariff() -> None:
    """Fuel cost of the generator -> smp -> what the user pays -> cost of the seller -> its tariff of the next year."""
    dear = model({"owner": "Gen", "marginal_cost": 35.0})["generators"]
    np.testing.assert_allclose(play(project(generators=dear)).paid("energy", "Works", "Pool"), 35 * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("tariff that follows cost", {"generators": dear}).paid("tariff"), (30 + 1.1 * 35) * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("contract for difference", {"generators": dear}).paid("cfd"), (70 - 35) * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("price outlook of the days", {"generators": dear}).seen("expected_price", "new"), 35, rtol=1e-8)


def test_a_contract_price_arrives_in_the_income_of_the_seller() -> None:
    for price in (70.0, 90.0):
        done = of("ppa", {f"{P}Contracts": [contract(price=price)], **accounts(0.0)})
        cash = next(r["value"] for r in done.state["state_accounts"] if r["actor"] == "Gen" and r["account"] == "cash")
        np.testing.assert_allclose(cash, (price - COST) * DAY, rtol=RTOL)


def test_the_finance_rates_arrive_in_the_capital_cost_an_optimised_lt_builds_with() -> None:
    """K = D a(r_d) + (I - D) a(r_e): the base rate and the return of equity of RAGNAROK_SimFinance, in the cost of :mod:`.market_baseline.costs`."""
    for base, equity in ((0.03, 0.1), (0.05, 0.1), (0.03, 0.12)):
        tables = project(**invests(LOAN | {"base_rate": base, "equity_return": equity}, {"debt_energy": 1.0}))
        found = project_cost(tables, rows_of(tables, f"{P}Projects")[0], YEAR, "")
        assert found is not None
        np.testing.assert_allclose([found.capital, found.fixed], [0.5e6 * annuity(base + 0.02) + 0.5e6 * annuity(equity), 20_000], rtol=1e-8)


def test_the_risk_free_rate_arrives_in_the_needed_price() -> None:
    finance = BY_NAME["return of equity from risk"].sheets[f"{P}Finance"][0] | {"risk_free_rate": 0.04}
    np.testing.assert_allclose(of("return of equity from risk", {f"{P}Finance": [finance]}).seen("needed_price", "new"), (1e6 * annuity(0.04 + 0.12) + 20_000) / ENERGY + 2, rtol=1e-8)
