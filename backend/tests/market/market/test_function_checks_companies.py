"""Function checks of the companies in a market run: contracts, tariffs, refunds, accounts, project finance, limits and the grid.

The checks are those of :mod:`.test_function_checks`: (1) a run without the function, (2) every required value that is missing stops the start and its dry run with the
same words, (3) optional values may be empty, (4) the result is that of the formula, (5) a value that comes from elsewhere is followed. The model is the one of
:mod:`backend.tests._market_run_checks`: one bus, one generator, one load, one snapshot that stands for the day.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from backend.app.exchange import ExchangeError, Tables, definitions
from backend.app.exchange.lookups import rows_of
from backend.market.market.contracts.market_contracts import match
from backend.market.market.contracts.market_contracts.routes import PartnersRequest, partners
from backend.market.market.contracts.market_contracts.view import sheets as contract_sheets
from backend.market.market.contracts.market_tariffs.view import sheets as tariff_sheets
from backend.market.structure.stages.market_baseline.costs import project_cost
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.tests._market_checks import COST, HOURS, LOAD, SIZE, model, run, series
from backend.tests._market_run_checks import (
    DAY,
    LT,
    OUTLOOK,
    PROJECT,
    USED,
    YEAR,
    MarketFunction,
    Played,
    check,
    check_stops,
    invests,
    needing,
    play,
    project,
    refused,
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
                                   f"{P}Demands": [*project()[f"{P}Demands"], {"demand": "homes", "site": "town", "use": "home", "annual_mwh": USED / 2, "shape": "w"}]},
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
def test_the_model_runs_without_the_tables_of_the_companies_and_a_day_without_contracts() -> None:
    """A run reads nothing of a market run. A market day needs no contract, no finance and no grid: smp = cost of the plant that is on, and the user pays smp x use."""
    tables = {k: v for k, v in project(**invests(**deals())).items() if k.startswith(P)}
    np.testing.assert_allclose(series(run(model({"owner": "Gen"}, **tables)), "generators-p", "g"), LOAD, rtol=RTOL)
    day = play(project())
    np.testing.assert_allclose(day.smp(), COST, rtol=RTOL)
    np.testing.assert_allclose([day.paid("energy", "Works", "Pool"), day.paid("energy", "Pool", "Gen"), day.paid("fuel", "Gen")], [COST * DAY] * 3, rtol=RTOL)
    assert {r["reason"] for r in day.results["ledger"]} == {"energy", "fuel"}


# ── 2: a required value is missing ─────────────────────────────────────────────
@pytest.mark.parametrize("function", needing(FUNCTIONS))
def test_a_missing_value_stops_the_start_and_its_dry_run(server: dict[str, Any], function: MarketFunction) -> None:
    check_stops(server, function)


def test_a_missing_market_rule_is_named_or_not_needed(server: dict[str, Any]) -> None:
    """A rule that this market does not read may be left out: the day then runs. Every other one is named."""
    for rule in (r["name"] for r in words()):
        sheets = project(**{f"{P}Market": words(**{rule: None})})
        said = check(server, sheets, BY_NAME["companies"].settled())
        assert any(f"{P}Market" in t and rule in t for t in said) if said else play(sheets).smp(), rule


def test_a_turn_that_can_matter_is_said_before_the_run_and_stops_where_it_is_needed() -> None:
    """2, 2 and 1 MW for a limit of 3: the second waits and the third would fit. Who goes first is only known to matter once they have decided."""
    f = BY_NAME["limit on building"]
    found = check_inputs(f.without(), f.settled())
    assert found["problems"] == [] and any("BuildLimits, row 1: queue is blank" in n for n in found["notes"])
    projects = [PROJECT | {"project": n} for n in ("new", "other", "third")]
    with pytest.raises(ExchangeError, match=f"{P}BuildLimits, row 1: .*queue"):
        of("limit on building", {f"{P}Projects": projects, **build(new=2, other=2, third=1)})


def test_a_stated_price_that_a_later_year_needs_is_said_before_the_run() -> None:
    sheets, settings = project(**invests()), BY_NAME["project finance"].settled() | TWO_YEARS
    said = check_inputs(sheets, settings)
    assert said["problems"] == [] and any(f"{P}OutlookValues: no row for new in {YEAR + 1}" in n for n in said["notes"])
    with pytest.raises(ExchangeError, match=f"{P}OutlookValues: no row for new in {YEAR + 1}"):
        play(sheets, LT | TWO_YEARS)


# ── 3 and 4: the optional values are empty, and the result is the one of the formula ──
def needed(yearly: float) -> tuple[Callable[[Played], Any], float]:
    """p = (A + F) / E + v, with A the yearly capital cost."""
    return lambda d: d.seen("needed_price", "new"), (yearly + 20_000) / ENERGY + 2


def paid(*what: tuple[str, ...]) -> Callable[[Played], list[float]]:
    return lambda d: [d.paid(*w) for w in what]


def status(done: Played) -> list[str]:
    return [r["status"] for name in ("new", "other") for r in done.state["state_assets"] if r["asset"] == name]


def risky(done: Played) -> list[float]:
    row = done.results["project_finance"][0]
    return [row["needed_price"], row["loan_rate"], row["wacc_after_tax"]]


def cash_less_debt(done: Played) -> list[float]:
    held = {(r["actor"], r["account"]): r["value"] for r in done.state["state_accounts"]}
    return [done.paid("interest", "Gen"), held["Gen", "cash"] - held["Gen", "debt"]]


RECOVERY = 1e6 * annuity(0.05, 10)
#: What a run gives, and what the formula gives.
RESULTS: dict[str, tuple[Callable[[Played], Any], Any]] = {
    "companies": (paid(("energy", "Works", "Pool")), [COST * DAY]),
    "market rules": (paid(("energy", "Works", "Pool")), [COST * DAY]),
    "ppa": (paid(("ppa", "Works", "Gen"), ("energy",)), [70 * DAY, 0]),
    "contract for difference": (paid(("cfd", "Pool", "Gen")), [(70 - COST) * DAY]),
    "capacity contract": (paid(("capacity", "Pool", "Gen")), [87_600 * SIZE * HOURS / 8760]),
    "contract with a quantity": (paid(("ppa",), ("energy", "Works", "Pool")), [70 * 10 * HOURS, COST * (DAY - 10 * HOURS)]),
    "price that rises": (paid(("ppa",)), [70 * 1.1 * DAY]),
    "charges of a contract": (paid(("grid_charge", "Works", "Pool"), ("other_charge", "Works", "outside")), [5 * DAY, 2 * DAY]),
    #: Paid and not used in an hour: max(min(0.8 x 100, offered) - use, 0), with 1.5 x use offered.
    "take-or-pay": (paid(("ppa",), ("take_or_pay", "Works", "Gen")), [70 * DAY, 70 * (np.minimum(80, 1.5 * LOAD) - LOAD).sum()]),
    "minimum supply": (paid(("shortfall", "Gen", "Works")), [10 * (90 - LOAD).sum()]),
    "tariff": (paid(("tariff", "Works", "Pool")), [30 * DAY]),
    "tariff by hour": (paid(("tariff",)), [10 * DAY]),  # hour 0
    "tariff that follows cost": (paid(("tariff",)), [(30 + 1.1 * COST) * DAY]),  # after a year the cost of a MWh x (1 + margin)
    "tariff groups": (paid(("tariff",)), [(30 + 1.1 * COST) * DAY]),
    "refund": (paid(("refund", "Pool", "Works")), [0.5 * 30 * DAY]),
    "accounts": (cash_less_debt, [100, -1000 - 100]),  # interest = rate x debt; the market pays what the fuel costs
    "project finance": needed(1e6 * annuity(0.1)),
    "loan": needed(0.5e6 * annuity(0.03 + 0.02) + 0.5e6 * annuity(0.1)),
    "tax": needed((1e6 * annuity(0.1) - 0.25 * 1e6 / 20) / (1 - 0.25)),
    "inflation": needed(1e6 * annuity(1.1 / 1.02 - 1)),
    "return of equity from risk": needed(1e6 * annuity(0.02 + 0.4 * 0.3)),
    #: Debt service 500 x 1.06 = 530 and income 500 x 1.1 + 530 = 1080 for 10 MWh. 1 - 1/DSCR = 550/1080 = z(10 %) x cv, so the chance of a shortfall is 0.1, the default
    #: rate 0.5 x 0.1 and the spread 0.05 x 0.4 + 0.01 = 3 %, on 3 %.
    "loan from risk": (risky, [108, 0.06, 0.5 * 0.06 + 0.5 * 0.1]),
    "price outlook of the days": (lambda d: d.seen("expected_price", "new"), COST),
    "limit on building": (lambda d: [s == "running" for s in status(d)], [True, False]),  # 2 of 3 MW are begun and the next 2 wait
    "debt limit": (lambda d: [s == "waiting" for s in status(d)], [True]),  # 5 MW x 1 000 000 x 50 % is above 1 000 000
    "finance of the grid, own money": (lambda d: d.state["state_grid_years"][0]["recovery"], RECOVERY),
    "finance of the grid, loan": (lambda d: [d.paid("interest", "Pool"), d.paid("interest", "Pool") + d.paid("principal", "Pool")], [0.05 * 1e6, RECOVERY]),
}


@pytest.mark.parametrize("function", FUNCTIONS, ids=lambda f: f.name)
def test_the_result_is_that_of_the_formula(server: dict[str, Any], function: MarketFunction) -> None:
    sheets = function.with_blanks()
    assert check(server, sheets, function.settled()) == []
    read, expected = RESULTS[function.name]
    np.testing.assert_allclose(read(play(sheets, function.settings)), expected, rtol=1e-8)


# ── a ppa that is found ────────────────────────────────────────────────────────
OFFER: Tables = invests(**{f"{P}Contracts": [TARIFF | {"price": 100.0}], f"{P}PpaOffers": [{"offer": "o", "years": 20, "subject": "new"}], f"{P}Market": words(ppa_price_rule="middle")})


def test_a_ppa_is_signed_in_the_middle_and_pays_that_price() -> None:
    """The seller asks what the market pays (60), the buyer pays at most its tariff (100): 80. The signed row then pays 80 for what the plant makes."""
    sheets = MarketFunction("offer", OFFER, LT, own=(f"{P}PpaOffers",)).with_blanks()
    signed = match(sheets, YEAR).signed[0].contract
    np.testing.assert_allclose(signed["price"], (60 + 100) / 2, rtol=1e-8)
    done = play(project(**{**OFFER, f"{P}Contracts": [*sheets[f"{P}Contracts"], signed], **build(new=10)}), LT)
    np.testing.assert_allclose(done.paid("ppa", "Works", "Gen"), 80 * 10 * 0.5 * HOURS, rtol=1e-8)


def test_what_a_ppa_needs_is_named() -> None:
    sheets = project(**OFFER)
    for sheet, rows, said in ((f"{P}PpaOffers", [{"offer": "o"}], "years is blank"), (f"{P}Market", words(), "ppa_price_rule")):
        with pytest.raises(ExchangeError, match=f"{sheet}.*{said}"):
            match({**sheets, sheet: rows}, YEAR)
    answer = partners(PartnersRequest(sessionId="none", sheets={**sheets, f"{P}Market": words()}, year=YEAR, policy=""))
    assert answer["signed"] == [] and "ppa_price_rule" in answer["why_none"]


# ── 5: values that come from elsewhere ─────────────────────────────────────────
def test_the_cost_of_the_plant_arrives_in_the_price_the_ledger_and_the_next_tariff() -> None:
    """Fuel cost of the generator -> smp -> what the user pays -> cost of the seller -> its tariff of the next year."""
    dear = model({"owner": "Gen", "marginal_cost": 35.0})["generators"]
    np.testing.assert_allclose(of("tariff that follows cost", {"generators": dear}).paid("tariff"), (30 + 1.1 * 35) * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("contract for difference", {"generators": dear}).paid("cfd"), (70 - 35) * DAY, rtol=RTOL)
    np.testing.assert_allclose(of("price outlook of the days", {"generators": dear}).seen("expected_price", "new"), 35, rtol=1e-8)


def test_the_finance_rates_arrive_in_the_capital_cost_an_optimised_lt_builds_with() -> None:
    """K = D a(r_d) + (I - D) a(r_e): the base rate and the return of equity of RAGNAROK_SimFinance, in the cost of :mod:`.market_baseline.costs`."""
    tables = project(**invests(LOAN | {"base_rate": 0.05, "equity_return": 0.12}, {"debt_energy": 1.0}))
    found = project_cost(tables, rows_of(tables, f"{P}Projects")[0], YEAR, "")
    assert found is not None
    np.testing.assert_allclose([found.capital, found.fixed], [0.5e6 * annuity(0.05 + 0.02) + 0.5e6 * annuity(0.12), 20_000], rtol=1e-8)


def test_the_check_names_every_cell_that_cannot_be_read(server: dict[str, Any]) -> None:
    """A word, a number out of its range, an unknown option and an unknown name are refused before the run, all at once, and not by the step that reads them."""
    sheets = project(**invests(plant={"availability": 1.5, "capex": "x"}, finance={"terms": "zz"}, RAGNAROK_SimMustRun=[
        {"rule": "v", "reason": "voltage", "owner": "nobody", "units": "g", "kind": "min_mw", "value": -1}]))
    said = check(server, sheets, LT)
    for row, why in (("SimProjects, row 1", "availability is 1.5; it must be at least 0 and at most 1"), ("SimProjects, row 1", "capex is 'x', not a number"),
                     ("SimFinance, row 1", "terms is 'zz'; it can be real, nominal"), ("SimMustRun, row 1", "value is -1; it must be at least 0"),
                     ("SimMustRun, row 1", "owner nobody is not in RAGNAROK_SimActors")):
        assert [s for s in said if row in s and why in s], (why, said)
    assert refused(server, sheets, LT) == said
    columns = {(t, c["name"]): c for t, table in definitions().items() for c in table["columns"]}
    for sheet in (*contract_sheets().values(), *tariff_sheets().values()):  # the forms offer the words the check accepts
        for field in sheet["fields"]:
            if field["kind"] == "choice" and not field["name"].endswith("_unit"):
                assert [c["value"] for c in field["choices"]] == columns[sheet["sheet"], field["name"]]["choices"], (sheet["sheet"], field["name"])
