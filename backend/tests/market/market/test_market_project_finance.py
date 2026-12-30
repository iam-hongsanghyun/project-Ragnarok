"""Finance of candidate projects: the example, cases solved by hand, each policy alone, and the queue of plants being built."""

from __future__ import annotations

import copy
import json
from typing import Any

import numpy as np
import pytest

from backend.app.exchange import ExchangeError, Tables, run_part
from backend.app.exchange.lookups import rows_of
from backend.market.market.companies.project_finance import compare, describe, run
from backend.market.market.companies.project_finance.cashflow import (
    Loan,
    Terms,
    cash_flow,
    needed_price,
    price_path,
    wacc,
    yearly_cost,
)
from backend.market.market.companies.project_finance.inputs import Case, contracts_of
from backend.paths import REPO_ROOT

EXAMPLE = json.loads((REPO_ROOT / "docs/market-exchange/two_regions.json").read_text(encoding="utf-8"))


def annuity(rate: float, years: int) -> float:
    return rate / (1 - (1 + rate) ** -years)


def step(year: int, number: str = "1", policy: str = "") -> dict[str, Any]:
    return {"step": number, "stage": "LT", "start": f"{year}-01-01", "end": f"{year}-12-31", "run": "t", "policy": policy, "seed": 1}


def seen(out: Tables, name: str, item: str) -> float:
    return next(r["value"] for r in out["seen"] if r["name"] == name and r["item"] == item)


# ── the example of docs/market-exchange.md ─────────────────────────────────────
def example(rule: str) -> Tables:
    """The example after its first day, asked in 2031."""
    tables = {**copy.deepcopy(EXAMPLE["sheets"]), **copy.deepcopy(EXAMPLE["state"])}
    next(r for r in tables["RAGNAROK_SimMarket"] if r["name"] == "price_rule")["value"] = rule
    day, times = EXAMPLE["answers"][rule]["price"]["day1"], ("2030-01-01 00:00", "2030-01-01 12:00")
    zones = [("smp", "", "N")] if rule == "uniform" else [("zone", b, b) for b in "NS"]
    tables["prices"] = [{"name": n, "place": p, "snapshot": t, "value": day[b][bus]} for n, p, bus in zones for t, b in zip(times, ("night", "day"))]
    return tables


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_the_example_needs_its_prices_and_picks_its_site(rule: str) -> None:
    out = run_part("project_finance", run, example(rule), step(2031))
    margin = {}
    for project, wanted in EXAMPLE["answers"]["needed_price"].items():
        assert seen(out, "needed_price", project) == pytest.approx(wanted, abs=1e-3)
        margin[project] = seen(out, "expected_price", project) - seen(out, "needed_price", project)
    best = max(margin, key=lambda k: margin[k])
    assert best == EXAMPLE["answers"][rule]["build"] and margin[best] > 0
    assert seen(out, "expected_price", "wind_s") == pytest.approx({"uniform": 60, "zonal": 80}[rule])
    assert {(r["actor"], r["time"]) for r in out["seen"]} == {("Entrant", 2033)}


def test_grid_losses_of_the_site_lower_what_it_sells_unless_they_are_paid() -> None:
    tables = example("uniform")
    tables["RAGNAROK_SimOutlooks"][0]["curtailment"] = "bus"
    want = EXAMPLE["answers"]["uniform"]
    tables["dispatch"] = [
        {"asset": g, "snapshot": t, "market_mw": want["market_mw"]["day1"][b][g], "mw": want["mw"]["day1"][b][g], "available_mw": 300}
        for t, b in (("2030-01-01 00:00", "night"), ("2030-01-01 12:00", "day")) for g in ("coal", "gas1")]
    paid = describe(tables, "wind_n", 2031)
    lost = (60 + 100) / (260 + 300)  # coal at N: sold 260 and 300 MW in the market, let out 200 and 200
    assert paid["outlook"]["curtailed_share"] == pytest.approx(lost) and paid["outlook"]["curtailed_is_paid"]
    assert paid["numbers"]["needed_price"] == pytest.approx(45.785, abs=1e-3)
    next(r for r in tables["RAGNAROK_SimMarket"] if r["name"] == "constrained_off")["value"] = "none"
    assert describe(tables, "wind_n", 2031)["numbers"]["needed_price"] == pytest.approx(45.785 / (1 - lost), abs=2e-3)


# ── cases solved by hand ───────────────────────────────────────────────────────
PLAIN = Terms(capex=1000, connection=0, subsidy=0, fixed_cost=0, variable_cost=0, energy=10, life=2, building_years=0, equity_return=0.1, tax_rate=0)


def test_a_loan_shorter_than_the_life_with_tax() -> None:
    """1000 invested, half lent for 1 year at 5 %, 2 years of life, tax 20 %, return 10 %.

    Year 1: CFADS = R - 0.2 (R - 500 - 25) = 0.8 R + 105, service 525. Year 2: CFADS = 0.8 R + 100.
    500 = (0.8 R - 420) / 1.1 + (0.8 R + 100) / 1.21, so 605 = 0.88 R - 462 + 0.8 R + 100 and R = 967 / 1.68.
    """
    terms = Terms(**{**PLAIN.__dict__, "tax_rate": 0.2, "max_debt_share": 0.5, "loans": (Loan("market", 1, 0.05, 1),), "depreciation_years": 2, "tax_losses": "refund"})
    price = needed_price(terms)
    assert price == pytest.approx(967 / 1.68 / 10, rel=1e-10)
    flow, r = cash_flow(terms, price_path(terms, price)), 967 / 1.68
    assert flow.limited_by == "share" and flow.debt == pytest.approx(500)
    np.testing.assert_allclose(flow.service, [525, 0], atol=1e-9)
    np.testing.assert_allclose(flow.equity, [0.8 * r - 420, 0.8 * r + 100], rtol=1e-10)
    # WACC: 1000 = (0.8 R + 100) (1/x + 1/x^2) without the tax saved by interest
    a = 0.8 * r + 100
    x = (a + np.sqrt(a * a + 4000 * a)) / 2000
    assert wacc(terms, flow).after_tax == pytest.approx(x - 1, abs=1e-10)
    assert wacc(terms, flow).first_year == pytest.approx(0.5 * 0.05 * 0.8 + 0.5 * 0.1)


def test_a_loan_limited_by_dscr() -> None:
    """All of the 2 years' CFADS / 2 serves the loan: D = R/2 a, and 1000 - D = R/2 b with a, b the annuity factors at 5 and 10 %."""
    terms = Terms(**{**PLAIN.__dict__, "max_debt_share": 0.9, "dscr": 2.0, "loans": (Loan("market", 1, 0.05, 2),)})
    a, b = 1 / 1.05 + 1 / 1.05**2, 1 / 1.1 + 1 / 1.1**2
    price = needed_price(terms)
    assert price * 10 == pytest.approx(2000 / (a + b), rel=1e-10)
    flow = cash_flow(terms, price_path(terms, price))
    assert flow.limited_by == "dscr" and flow.lowest_dscr == pytest.approx(2) and flow.debt == pytest.approx(1000 * a / (a + b))
    np.testing.assert_allclose(flow.balances["market"][-1], 0, atol=1e-8)
    assert cash_flow(Terms(**{**terms.__dict__, "debt_energy": 0.8}), price_path(terms, price)).debt == pytest.approx(0.8 * flow.debt)


def test_interest_while_it_is_built() -> None:
    """Two parts paid 1.5 and 0.5 years before the start; the loan half grows at 5 %, the own half at 10 %."""
    terms = Terms(**{**PLAIN.__dict__, "building_years": 2, "max_debt_share": 0.5, "loans": (Loan("market", 1, 0.05, 2),)})
    grown = [250 * (1 + r) ** 1.5 + 250 * (1 + r) ** 0.5 for r in (0.05, 0.1)]
    flow = cash_flow(terms, price_path(terms, needed_price(terms)))
    assert flow.debt == pytest.approx(grown[0]) and flow.building_interest == pytest.approx(grown[0] - 500)
    assert needed_price(terms) * 10 == pytest.approx(grown[1] * annuity(0.1, 2) + grown[0] * annuity(0.05, 2), rel=1e-10)


def test_two_loans_keep_their_shares_and_stay_under_the_dscr() -> None:
    for tenors in ((5, 12), (12, 5), (2, 20), (8, 8)):
        terms = Terms(**{**PLAIN.__dict__, "life": 20, "max_debt_share": 1.0, "dscr": 1.5,
                         "loans": (Loan("market", 0.6, 0.07, tenors[0]), Loan("policy", 0.4, 0.02, tenors[1]))})
        flow = cash_flow(terms, price_path(terms, 11.0))
        assert flow.limited_by == "dscr" and flow.lowest_dscr == pytest.approx(1.5)
        assert flow.balances["policy"][0] == pytest.approx(0.4 * flow.debt)
        for loan in terms.loans:
            assert flow.balances[loan.name][loan.tenor] == pytest.approx(0, abs=1e-6) and flow.services[loan.name].min() >= -1e-9


def test_real_and_nominal_give_the_same_price_without_tax() -> None:
    real = Terms(**{**PLAIN.__dict__, "life": 20, "fixed_cost": 30, "variable_cost": 4, "building_years": 3, "energy": 50,
                    "max_debt_share": 0.0})
    nominal = Terms(**{**real.__dict__, "equity_return": 1.1 * 1.02 - 1, "inflation": 0.02, "years_to_start": 5})
    assert needed_price(nominal) == pytest.approx(needed_price(real) * 1.02**5, rel=1e-9)


# ── a project with debt and tax, read from tables ──────────────────────────────
def world(**finance: Any) -> Tables:
    return {
        "RAGNAROK_SimActors": [{"actor": "Sun", "type": "entrant"}, {"actor": "Wind", "type": "entrant"}, {"actor": "Bank", "type": "finance"}],
        "RAGNAROK_SimProjects": [{"project": "pv", "actor": "Sun", "carrier": "solar", "bus": "N", "max_mw": 100, "capex": 900_000, "connection_cost": 100_000,
                                  "fixed_cost": 10_000, "variable_cost": 0, "availability": 0.2, "lead_years": 2, "life_years": 20, "finance": "f", "debt_energy": 0.9}],
        "RAGNAROK_SimFinance": [{"finance": "f", "base_rate": 0.03, "spread": 0.02, "max_debt_share": 0.6, "dscr": 1.1, "tenor_years": 12, "equity_return": 0.09,
                                 "tax_rate": 0.2, "terms": "real", "return_basis": "after_tax", "depreciation_years": 10, "tax_losses": "carry",
                                 "contract_spread": 0.01, "contract_dscr": 1.05, "lender": "Bank", **finance}],
        "RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}],
        "RAGNAROK_SimOutlooks": [{"applies_to": "all", "price": "stated", "sells": "available", "curtailment": "ignored", "building": "ignored"}],
        "RAGNAROK_SimOutlookValues": [{"applies_to": "all", "year": y, "price": 70.0} for y in range(2030, 2045)],
    }


def rule(policy: str, instrument: str, value: Any, unit: str, applies_to: str = "all", **more: Any) -> dict[str, Any]:
    return {"policy": policy, "instrument": instrument, "applies_to": applies_to, "value": value, "unit": unit, **more}


GUARANTEE = [("guarantee", 0.8, "0-1"), ("guarantee_spread", 0.005, "0-1"), ("guarantee_dscr", 1.05, "-"), ("guarantee_default", 0.02, "0-1"),
             ("guarantee_loss", 0.5, "0-1"), ("guarantee_risk_price", 0.01, "0-1")]
LOAN = [("policy_loan_share", 0.5, "0-1"), ("policy_loan_rate", 0.01, "0-1"), ("policy_loan_tenor", 18, "year")]
POLICIES: dict[str, tuple[list[tuple[str, Any, str]], set[str]]] = {
    "subsidy": ([("investment_subsidy", 0.1, "0-1")], {"net_investment"}),
    "support": ([("interest_support", 0.01, "0-1")], {"interest_support", "loan_rate"}),
    "loan": (LOAN, {"policy_loan_share", "loan_rate", "tenor"}),
    "guarantee": (GUARANTEE, {"spread", "loan_rate", "dscr"}),
    "contract": ([("long_contract", "auction", "contract")], {"contracted_share", "spread", "loan_rate", "dscr"}),
    "base": ([("base_rate", 0.02, "0-1")], {"base_rate", "loan_rate"}),
}


def with_policies() -> Tables:
    tables = world()
    tables["RAGNAROK_SimContracts"] = [{"contract": "auction", "kind": "cfd", "seller": "entrant", "buyer": "Bank", "price": 65, "price_unit": "currency/MWh", "years": 20}]
    tables["RAGNAROK_SimPolicies"] = [rule(p, *row) for p, (rows, _) in POLICIES.items() for row in rows]
    tables["RAGNAROK_SimPolicies"] += [rule("both", *row) for p in ("subsidy", "support") for row in POLICIES[p][0]]
    return tables


@pytest.mark.parametrize("name", POLICIES)
def test_each_policy_alone_moves_its_own_items_only(name: str) -> None:
    got = compare(with_policies(), ["pv"], [name], 2030)["projects"][0]
    assert got["equity_return"] == 0.09
    policy = got["policies"][0]
    assert {x["item"] for x in policy["together"]["items"]} == POLICIES[name][1]
    assert policy["together"]["results"]["needed_price"]["change"] < 0
    assert policy["alone"][0]["results"] == policy["together"]["results"] and policy["interaction"]["needed_price"] == 0
    wacc_change = policy["together"]["results"]["wacc_after_tax"]["change"]
    assert wacc_change == pytest.approx(0, abs=1e-4) if name == "subsidy" else wacc_change < -1e-4
    # Only a contract changes what the project is paid, and it does so in the price, not in the cost.
    assert policy["numbers"]["expected_price"] == pytest.approx(65 if name == "contract" else 70)


def test_no_policy_is_the_base_case_and_two_policies_leave_an_interaction() -> None:
    tables = with_policies()
    assert describe(tables, "pv", 2030)["numbers"] == describe(world(), "pv", 2030)["numbers"]
    late = with_policies()
    late["RAGNAROK_SimPolicies"] = [{**r, "from_year": 2035} for r in late["RAGNAROK_SimPolicies"]]
    policy = compare(late, ["pv"], ["both"], 2030)["projects"][0]["policies"][0]
    assert not policy["together"]["items"] and policy["numbers"] == describe(world(), "pv", 2030)["numbers"]
    both = compare(tables, ["pv"], ["both"], 2030)["projects"][0]["policies"][0]
    whole, parts = both["together"]["results"]["needed_price"]["change"], [x["results"]["needed_price"]["change"] for x in both["alone"]]
    assert whole == pytest.approx(sum(parts) + both["interaction"]["needed_price"]) and both["interaction"]["needed_price"] > 0


# ── a policy that states the required return of equity ──────────────────────────
CARBON = [rule("r", "carbon_price", 20, "currency/t", to_year=2035), rule("r", "carbon_price", 60, "currency/t", from_year=2036), rule("r", "carbon_receiver", "outside", "actor")]
RISKY = {"loan_terms": "from_risk", "volatility": "stated", "cv_uncontracted": 0.3, "cv_contracted": 0.1, "default_calibration": 0.5, "loss_given_default": 0.4,
         "lender_margin": 0.01, "dscr_rule": "stated"}


def returns(value: float, carbon: bool, **finance: Any) -> tuple[Tables, Tables]:
    """The same project twice: ``value`` stated by the policy ``r``, and as its own return of equity."""
    more = CARBON if carbon else [rule("r", "investment_subsidy", 0.1, "0-1")]
    out = []
    for own, rows in ((0.09, [rule("r", "equity_return", value, "0-1")]), (value, [])):
        tables = world(**finance, equity_return=own)
        tables["RAGNAROK_SimProjects"][0].update(building_years=2, co2=0.4)
        out.append(tables | {"RAGNAROK_SimPolicies": [*rows, *more]})
    return out[0], out[1]


@pytest.mark.parametrize(("value", "carbon", "finance"), [(0.05, False, {}), (0.12, True, {}), (0.06, False, RISKY), (1.2, False, {"max_debt_share": 0}), (-0.02, False, {})])
def test_a_policy_with_a_return_of_equity_is_the_project_with_that_return(value: float, carbon: bool, finance: dict[str, Any]) -> None:
    from backend.market.policy.support.policy_choice.options import describe as choices

    stated, own = returns(value, carbon, **finance)
    a, b = describe(stated, "pv", 2030, "r"), describe(own, "pv", 2030, "r")
    assert a["numbers"].keys() == b["numbers"].keys()
    for k, x in b["numbers"].items():
        np.testing.assert_allclose(a["numbers"][k], x, rtol=1e-12, atol=0, err_msg=k) if isinstance(x, float) else None
        assert isinstance(x, float) or a["numbers"][k] == x
    np.testing.assert_allclose([r["equity"] for r in a["cash_flow"]], [r["equity"] for r in b["cash_flow"]], rtol=1e-12, atol=1e-6)
    assert a["numbers"]["needed_price"] != describe(world(), "pv", 2030)["numbers"]["needed_price"]
    assert a["money"]["equity_return"] == value and a["money"]["equity_return_without_policy"] == 0.09 and "equity_return_without_policy" not in b["money"]
    x, y = choices(stated, "pv", 2030, "r")["options"][0], choices(own, "pv", 2030, "r")["options"][0]
    for k in ("needed_price", "expected_price", "equity_profit", "equity_profit_at_decision", "invested", "equity_invested"):
        np.testing.assert_allclose(x[k], y[k], rtol=1e-12, atol=0, err_msg=k)


def test_the_needed_price_at_a_stated_return_is_the_annuity_at_it() -> None:
    """Without loan and tax: p* = (I a(r_e, L) + F) / E."""
    tables = world(max_debt_share=0, tax_rate=0) | {"RAGNAROK_SimPolicies": [rule("r", "equity_return", 0.05, "0-1")]}
    np.testing.assert_allclose(describe(tables, "pv", 2030, "r")["numbers"]["needed_price"], (1_000_000 * annuity(0.05, 20) + 10_000) / (0.2 * 8760), rtol=1e-10, atol=0)


def test_a_return_of_equity_holds_only_for_whom_and_when_the_row_says() -> None:
    tables = world()
    tables["RAGNAROK_SimProjects"].append(tables["RAGNAROK_SimProjects"][0] | {"project": "pv2"})
    tables["RAGNAROK_SimPolicies"] = [rule("r", "equity_return", 0.05, "0-1", "pv", to_year=2030)]
    none = describe(tables, "pv2", 2030)
    assert {k: v for k, v in describe(tables, "pv2", 2030, "r").items() if k != "policy"} == {k: v for k, v in none.items() if k != "policy"}
    assert none["money"]["equity_return"] == 0.09 and "equity_return" not in none["items"]
    assert [describe(tables, "pv", y, "r")["money"]["equity_return"] for y in (2030, 2031)] == [0.05, 0.09]


def test_the_comparison_says_which_return_of_equity_a_policy_states() -> None:
    tables = world() | {"RAGNAROK_SimPolicies": [rule("r", "equity_return", 0.05, "0-1"), rule("r", "base_rate", 0.02, "0-1"), rule("s", "equity_return", 0.07, "0-1")]}
    got = compare(tables, ["pv"], ["r"], 2030)["projects"][0]
    policy, wanted = got["policies"][0], {"item": "equity_return", "from": 0.09, "to": 0.05, "change": pytest.approx(-0.04), "unit": "0-1"}
    assert got["equity_return"] == 0.09 and wanted in policy["together"]["items"]
    alone = {x["instrument"]: x for x in policy["alone"]}
    assert alone["equity_return"]["items"] == [wanted] and "equity_return" not in {x["item"] for x in alone["base_rate"]["items"]}
    assert alone["equity_return"]["results"]["needed_price"]["change"] < 0 and alone["equity_return"]["results"]["wacc_after_tax"]["change"] < 0
    against = compare(tables, ["pv"], ["r"], 2030, against="s")["projects"][0]
    assert against["equity_return"] == 0.07 and (0.07, 0.05) in {(x["from"], x["to"]) for x in against["policies"][0]["together"]["items"]}


def test_the_guarantee_costs_its_mean_loss_and_more_with_a_price_of_risk() -> None:
    got = describe(with_policies(), "pv", 2030, "guarantee")
    left = [got["numbers"]["debt_per_mw"], *(r["loan_left"] for r in got["cash_flow"][:-1])]
    worth = sum(0.8 * b / 1.03**t for t, b in enumerate(left, start=1))
    assert got["public_money"]["guarantee_mean_loss"] == pytest.approx(0.02 * 0.5 * worth)
    assert got["public_money"]["guarantee_with_risk_price"] == pytest.approx((0.02 * 0.5 + 0.01) * worth)


def test_the_yearly_cost_gives_the_needed_price_and_an_annuity_does_not() -> None:
    got = describe(world(), "pv", 2030)["numbers"]
    assert got["yearly_cost"] / (0.2 * 8760) == pytest.approx(got["needed_price"], rel=1e-12)
    assert abs(got["price_by_annuity"] - got["needed_price"]) > 0.1
    assert got["yearly_cost_without_connection"] < got["yearly_cost"]
    assert yearly_cost(PLAIN, needed_price(PLAIN)) == pytest.approx(1000 * annuity(0.1, 2))


def test_the_last_year_the_mean_and_plants_being_built_are_choices() -> None:
    tables = world()
    outlook = tables["RAGNAROK_SimOutlooks"][0]
    tables["RAGNAROK_SimOutlookValues"] = [{"applies_to": "N", "year": y, "price": p} for y, p in ((2028, 50.0), (2029, 80.0), (2032, 66.0))]
    def price():
        return describe(tables, "pv", 2030)["numbers"]["expected_price"]
    assert price() == pytest.approx(66)
    outlook.update(price="last_year")
    assert price() == pytest.approx(80)
    outlook.update(price="mean_years", years=2)
    assert price() == pytest.approx(65)
    outlook.update(building="counted", building_effect=0.1)
    tables["state_assets"] = [{"asset": "pv", "component": "generators", "actor": "Sun", "status": "building", "mw": 40, "online_year": 2031, "project": "pv"}]
    assert price() == pytest.approx(61)


def test_a_plant_that_sells_only_when_the_price_pays_its_cost() -> None:
    tables = world(max_debt_share=0)
    tables["RAGNAROK_SimProjects"][0]["variable_cost"] = 60
    tables["RAGNAROK_SimOutlooks"][0].update(price="last_year", sells="in_merit")
    tables["prices"] = [{"name": "smp", "snapshot": f"2029-01-01 {h:02d}:00", "value": v} for h, v in enumerate((40, 50, 60, 100))]
    got = describe(tables, "pv", 2030)
    assert got["outlook"]["sold_share"] == 0.5 and got["numbers"]["expected_price"] == pytest.approx(80)
    for p in tables["prices"]:
        p["value"] = 10
    assert [(r["name"], r["value"]) for r in run(tables, step(2030))["seen"] if r["item"] == "pv"] == [("buildable_mw", 0)]


# ── what is refused ────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("table", "change", "said"), [
    ("RAGNAROK_SimFinance", {"depreciation_years": None}, "SimFinance, row 1: depreciation_years is blank"),
    ("RAGNAROK_SimFinance", {"return_basis": "gross"}, "return_basis is 'gross'"),
    ("RAGNAROK_SimFinance", {"terms": "nominal"}, "inflation is blank"),
    ("RAGNAROK_SimFinance", {"inflation": 0.02}, "real rates and prices hold no inflation"),
    ("RAGNAROK_SimFinance", {"base_rate": "low"}, "base_rate is 'low', not a number"),
    ("RAGNAROK_SimFinance", {"tenor_years": 25}, "longer than the life"),
    ("RAGNAROK_SimProjects", {"debt_energy": None}, "SimProjects, row 1: debt_energy is blank"),
    ("RAGNAROK_SimProjects", {"availability_like": "x"}, "availability or availability_like"),
    ("RAGNAROK_SimProjects", {"building_years": 3}, "longer than lead_years"),
    ("RAGNAROK_SimOutlooks", {"terms": "nominal"}, "terms is nominal, but the finance of the project is real"),
    ("RAGNAROK_SimOutlooks", {"price": "last_year"}, "no row for pv in 2020"),
])
def test_what_is_missing_or_mixed_is_named(table: str, change: dict[str, Any], said: str) -> None:
    tables = world()
    tables[table][0].update(change)
    with pytest.raises(ExchangeError, match=said):
        describe(tables, "pv", 2021 if "2020" in said else 2030)


@pytest.mark.parametrize(("rows", "said"), [
    ([rule("p", "policy_loan_share", 0.5, "0-1")], "no row for policy_loan_rate, policy_loan_tenor"),
    ([rule("p", "interest_support", 1, "%")], "unit of interest_support is '%'"),
    ([rule("p", "interest_support", 0.01, "0-1", terms="nominal")], "terms is nominal"),
    ([rule("p", "equity_return", -1, "0-1")], "must be above -1"),
    ([rule("p", "carbon_price", 30, "currency/t")], "SimProjects, row 1: co2 is blank"),
    ([rule("other", "base_rate", 0.01, "0-1")], "no row with policy 'p'"),
])
def test_a_policy_that_cannot_be_read_is_named(rows: list[dict[str, Any]], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        describe({**world(), "RAGNAROK_SimPolicies": rows}, "pv", 2030, "p")


def test_a_contract_needs_its_loan_terms_and_the_narrower_row_wins() -> None:
    tables = with_policies()
    del tables["RAGNAROK_SimFinance"][0]["contract_dscr"]
    describe(tables, "pv", 2030)  # the contract is only in force under its policy
    with pytest.raises(ExchangeError, match=r"contract_dscr is blank .contract auction covers pv"):
        describe(tables, "pv", 2030, "contract")
    tables["RAGNAROK_SimPolicies"].append(rule("base", "base_rate", 0.01, "0-1", "solar"))
    assert describe(tables, "pv", 2030, "base")["items"]["base_rate"]["value"] == 0.01


def test_a_contract_pays_its_quantity_and_a_capacity_contract_lowers_the_needed_price() -> None:
    """10 MW of 100 MW with 1,752 MWh/MW each is half of the energy; 17,520 per MW and year is 10 per MWh."""
    tables = world()
    contract = {"contract": "a", "seller": "Sun", "buyer": "Bank", "subject": "pv", "kind": "ppa", "price": 100, "price_unit": "currency/MWh", "quantity": 10, "quantity_unit": "MW"}
    tables["RAGNAROK_SimContracts"] = [contract]
    got = describe(tables, "pv", 2030)
    assert got["items"]["contracted_share"]["value"] == pytest.approx(0.5) and got["numbers"]["expected_price"] == pytest.approx(85)
    tables["RAGNAROK_SimContracts"] = [{**contract, "kind": "capacity", "price": 17520, "price_unit": "\ud1b5\ud654/MW/\ub144", "quantity": None}]  # Korean unit words are read
    assert describe(tables, "pv", 2030)["numbers"]["needed_price"] == pytest.approx(describe(world(), "pv", 2030)["numbers"]["needed_price"] - 10)


# ── plants being built, retired plants and loans ───────────────────────────────
def decide(tables: Tables, year: int, *rows: tuple[str, str, float]) -> Tables:
    """One year: asked before and after the decisions, as the clock does. The state goes on in ``tables``."""
    s = step(year, str(year))
    for decisions in ([], rows):
        tables["decisions"] = [{"step": str(year), "actor": "Sun", "kind": k, "subject": n, "quantity": q, "unit": "MW"} for k, n, q in decisions]
        out = run_part("project_finance", run, tables, s)
        tables.update({k: v for k, v in out.items() if k != "seen"})
    again = run_part("project_finance", run, tables, s)
    assert again == out  # asking twice builds nothing twice
    return out


def test_a_plant_comes_online_after_its_lead_time_and_is_not_built_twice() -> None:
    tables = world()
    out = decide(tables, 2030, ("build", "pv", 60))
    assert out["state_assets"] == [{"asset": "pv", "component": "generators", "actor": "Sun", "status": "building", "mw": 60, "decided_year": 2030, "project": "pv", "online_year": 2032}]
    assert seen(out, "under_construction", "solar") == 60 and seen(out, "buildable_mw", "pv") == 40
    out = decide(tables, 2031, ("build", "pv", 40))
    assert [(a["asset"], a["online_year"]) for a in out["state_assets"]] == [("pv", 2032), ("pv 2031", 2033)]
    assert not [r for r in out["seen"] if r["item"] == "pv"]
    assert [a["status"] for a in decide(tables, 2032)["state_assets"]] == ["running", "building"]
    with pytest.raises(ExchangeError, match="would have 110 MW, more than max_mw 100"):
        decide(tables, 2033, ("build", "pv", 10))
    tables["decisions"] = []
    out = decide(tables, 2033, ("retire", "pv", 60))
    assert out["state_assets"][0]["status"] == "retired" and out["state_assets"][0]["retire_year"] == 2033
    assert seen(out, "buildable_mw", "pv") == 60


def test_the_queue_keeps_its_order_and_its_yearly_limit() -> None:
    tables = world()
    pv = tables["RAGNAROK_SimProjects"][0]
    tables["RAGNAROK_SimProjects"] = [{**pv, "project": n, "max_mw": 60} for n in ("a", "b", "c")]
    tables["RAGNAROK_SimProjects"][2]["max_mw"] = 30
    tables["RAGNAROK_SimBuildLimits"] = [{"kind": "connection", "applies_to": "N", "mw": 100, "queue": "in_order"}, {"kind": "building", "applies_to": "wind", "mw": 1}]
    out = decide(tables, 2030, ("build", "a", 60), ("build", "b", 60), ("build", "c", 30))
    # c would fit beside a, but b is before it
    assert [a["status"] for a in out["state_assets"]] == ["building", "waiting", "waiting"]
    assert seen(out, "under_construction", "solar") == 150 and len(out["state_loans"]) == 1
    out = decide(tables, 2031)
    assert [(a["status"], a["online_year"]) for a in out["state_assets"]] == [("building", 2032), ("building", 2033), ("building", 2033)]
    tables["RAGNAROK_SimBuildLimits"][0]["mw"] = 20
    with pytest.raises(ExchangeError, match="could never begin"):
        decide(world() | {k: tables[k] for k in ("RAGNAROK_SimProjects", "RAGNAROK_SimBuildLimits")}, 2030, ("build", "a", 60))


def test_loans_are_made_once_and_keep_their_terms() -> None:
    tables = world()
    tables["RAGNAROK_SimProjects"][0]["building_years"] = 2
    tables["state_loans"] = [{"loan": "old", "borrower": "Wind", "lender": "Bank", "balance": 1000.0, "rate": 0.1, "end_year": 2031}]
    out = decide(tables, 2030, ("build", "pv", 100))
    old = [r for r in out["state_loan_payments"] if r["loan"] == "old"]
    pay = 1000 * annuity(0.1, 2)
    assert [r["interest"] + r["repaid"] for r in old] == pytest.approx([pay, pay]) and old[-1]["balance"] == 0
    new = [r for r in out["state_loan_payments"] if r["loan"] == "pv"]
    numbers = describe(world() | {"RAGNAROK_SimProjects": tables["RAGNAROK_SimProjects"]}, "pv", 2030)["numbers"]
    assert [r["year"] for r in new] == list(range(2030, 2044)) and out["state_loans"][1]["end_year"] == 2043
    assert out["state_loans"][1]["lender"] == "Bank" and out["state_loans"][1]["rate"] == pytest.approx(0.05)
    lent = 0.6 * 1_000_000 * 100
    assert new[1]["balance"] == pytest.approx(lent / 2 * (1.05**1.5 + 1.05**0.5)) and new[-1]["balance"] == pytest.approx(0, abs=1e-3)
    assert numbers["debt_limited_by"] == "share"
    before = 0.0
    for r in new:
        assert r["balance"] == pytest.approx(before + r["drawn"] - r["repaid"], abs=1e-3)
        before = r["balance"]
    tables["RAGNAROK_SimFinance"][0]["base_rate"] = 0.2
    later = decide(tables, 2033)
    assert [r for r in later["state_loan_payments"] if r["loan"] == "pv"] == new
    assert later["state_loans"][1]["rate"] == pytest.approx(0.05) and later["state_loans"][1]["balance"] == pytest.approx(new[2]["balance"])
    assert later["state_loans"][0]["balance"] == 0


# ── the API ────────────────────────────────────────────────────────────────────
def test_the_api_answers_and_names_what_is_missing() -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app

    client, tables = TestClient(app), with_policies()
    body = {"sessionId": "project-finance-none", "year": 2030, "tables": tables}
    one = client.post("/api/market/project-finance", json={**body, "project": "pv", "policy": "loan"})
    assert one.status_code == 200 and one.json()["numbers"]["needed_price"] == describe(tables, "pv", 2030, "loan")["numbers"]["needed_price"]
    both = client.post("/api/market/project-finance/compare", json=body).json()
    assert [p["policy"] for p in both["projects"][0]["policies"]] == [*POLICIES, "both"]
    del tables["RAGNAROK_SimFinance"][0]["tax_rate"]
    bad = client.post("/api/market/project-finance", json={**body, "project": "pv"})
    assert bad.status_code == 422 and "RAGNAROK_SimFinance, row 1: tax_rate is blank" in bad.json()["detail"]
    assert client.post("/api/market/project-finance", json={**body, "tables": {}, "project": "pv"}).status_code == 422


# ── as the market clock calls it ───────────────────────────────────────────────
def test_an_offered_contract_waits_for_its_signature() -> None:
    tables = with_policies()
    row = tables["RAGNAROK_SimContracts"][0]
    pv = next(c for c in rows_of(tables, "RAGNAROK_SimProjects") if c.row["project"] == "pv")
    named = rows_of({"RAGNAROK_SimPolicies": [rule("p", "long_contract", "auction", "contract")]}, "RAGNAROK_SimPolicies")[0]

    def sale() -> tuple[str, ...]:
        return contracts_of(Case(tables, pv, "Sun", "entrant", 2030, "p"), 1000.0, 25, "real", {"long_contract": named}).names

    row["terms"] = "real"
    assert sale() == ("auction",)
    row["status"] = "offered"
    assert sale() == ()


def test_a_plant_without_a_project_name_belongs_to_the_project_of_its_name() -> None:
    tables = world()
    tables["state_assets"] = [{"asset": "pv", "component": "generators", "actor": "Sun", "status": "building", "mw": 60, "online_year": 2031}]
    out = run_part("project_finance", run, tables, step(2030))
    assert seen(out, "buildable_mw", "pv") == 40 and seen(out, "under_construction", "solar") == 60
    assert out["state_assets"][0]["project"] == "pv"
    with pytest.raises(ExchangeError, match="would have 110 MW"):
        decide(tables, 2030, ("build", "pv", 50))


def wider(year: int, state: Tables | None = None, mw: float | None = None, **spec: object) -> Tables:
    """A line of 100 MW that ``Grid`` may widen by 50 MW, two years after it decides."""
    tables = {**world(), "lines": [{"name": "NS", "bus0": "N", "bus1": "S", "s_nom": 100, "x": 0.1}],
              "RAGNAROK_SimLines": [{"line": "NS", "actor": "Grid", "max_mw": 50, "capex": 1, "fixed_cost": 0, "rate": 0.05, "life_years": 40, "lead_years": 2} | spec]}
    tables |= state or {}
    if mw is not None:
        tables["decisions"] = [{"step": "1", "actor": "Grid", "kind": "expand_line", "subject": "NS", "quantity": mw, "unit": "MW"}]
    return run_part("project_finance", run, tables, step(year))


def test_a_line_is_wider_when_its_building_time_is_over() -> None:
    def lines(out: Tables) -> list[tuple[object, ...]]:
        return [(a["asset"], a["status"], a["mw"]) for a in out["state_assets"] if a["component"] == "lines"]

    out = wider(2030, mw=30)
    assert lines(out) == [("NS 2030", "building", 30)]
    assert not any(r["name"] == "under_construction" and r["value"] == 30 for r in out["seen"])  # it is no plant
    assert lines(wider(2030, out, 30)) == lines(out)  # the clock may ask twice in a step
    out = wider(2031, out, 20)
    assert lines(out) == [("NS 2030", "building", 30), ("NS 2031", "building", 20)]
    out = wider(2032, out)
    assert sorted(lines(out)) == [("NS", "running", 130), ("NS 2031", "building", 20)]
    assert lines(wider(2033, out)) == [("NS", "running", 150)]
    with pytest.raises(ExchangeError, match="max_mw is 50"):
        wider(2032, out, 1)


def test_only_the_stated_actor_widens_a_line_that_has_a_cost() -> None:
    with pytest.raises(ExchangeError, match="Grid may not expand NS; Other may"):
        wider(2030, None, 10, actor="Other")
    tables = {**world(), "decisions": [{"step": "1", "actor": "Sun", "kind": "expand_line", "subject": "NS", "quantity": 10, "unit": "MW"}]}
    with pytest.raises(ExchangeError, match="RAGNAROK_SimLines: no row with line 'NS'"):
        run(tables, step(2030))


def test_hours_of_energy_and_days_that_stand_for_several() -> None:
    """Weights of the energy sum, not of the objective: (3 * 20 + 1 * 60) / 4. With the first day standing for 5: (5 * 3 * 20 + 60) / 16."""
    tables = world()
    tables["RAGNAROK_SimOutlooks"][0]["price"] = "last_year"
    times = ("2029-01-01 00:00", "2029-01-02 00:00")
    tables["snapshots"] = [{"snapshot": times[0].replace("2029", "2030"), "objective": 1, "generators": 3}, {"snapshot": times[1].replace("2029", "2030"), "objective": 9}]
    tables["prices"] = [{"name": "smp", "place": "", "snapshot": t, "value": v} for t, v in zip(times, (20, 60))]
    assert describe(tables, "pv", 2030)["numbers"]["expected_price"] == pytest.approx(30)
    tables["step"] = [{"step": n, "stage": "ST", "start": t, "end": t, "run": "t", "seed": 1, "weight": w} for n, t, w in ((2, times[0], 5), (3, times[1], 1))]
    assert describe(tables, "pv", 2030)["numbers"]["expected_price"] == pytest.approx(360 / 16)
