"""What a company is shown to bid with and to compare projects by: the break-even bid, the MW each combination lets it build, the money invested. Worked out by hand beside each number."""

from __future__ import annotations

from itertools import pairwise
from typing import Any

import pytest

from backend.app.exchange import Row, Tables
from backend.market.policy.support.policy_choice import (
    asked,
    describe,
    offer,
    open_to_applicants,
    settle,
)
from backend.market.policy.support.policy_choice.break_even import _search
from backend.market.market.companies.project_finance import run
from backend.tests.market.policy.test_market_policy_bids import CONTRACT, REC, auction
from backend.tests.market.policy.test_market_policy_choice import (
    LOANS,
    SHARE,
    SUBSIDY,
    SUPPORT,
    ask,
    case_of,
    limit,
    said,
)
from backend.tests.market.market.test_market_project_finance import rule, step

#: No loan and no tax: the value of the equity is what comes in less what is spent. 0.2 x 8760 = 1752 MWh/MW, 10 000 a year of fixed cost, 1 000 000 invested, 9 %.
PLAIN = {"max_debt_share": 0, "tax_rate": 0}
ENERGY, FIXED, CAPEX, R = 1752.0, 10_000.0, 1_000_000.0, 0.09


def worth(years: int) -> float:
    """1 a year for so many years at 9 %."""
    return (1 - (1 + R) ** -years) / R


def market(tables: Tables, price: float) -> Tables:
    tables["RAGNAROK_SimOutlookValues"] = [r | {"price": price} for r in tables["RAGNAROK_SimOutlookValues"]]
    return tables


def bare(tables: Tables, *instruments: str) -> Tables:
    """The tables without the policies that :func:`case_of` states besides these, which would be mandatory."""
    tables["RAGNAROK_SimPolicies"] = [r for r in tables["RAGNAROK_SimPolicies"] if r["instrument"] in instruments]
    return tables


def option(tables: Tables, combination: str, project: str = "p1") -> Row:
    return next(r for r in describe(tables, project, 2030, "K")["options"] if r["combination"] == combination)


#: The price at which such a project just earns its return, with nobody's help.
NEEDED = (CAPEX / worth(20) + FIXED) / ENERGY


# ── the break-even bid ────────────────────────────────────────────────────────


@pytest.mark.parametrize("pays", ["stated", "own_bid", "last_bid"])
def test_a_grant_makes_up_for_what_the_market_does_not_pay(pays: str) -> None:
    tables = market(case_of(said(SUBSIDY, **SHARE, pays=pays, highest_bid=150_000), limits=(limit(SUBSIDY, mw=100),), **PLAIN), 60)
    wanted = CAPEX - (60 * ENERGY - FIXED) * worth(20)
    got = option(tables, SUBSIDY)
    assert 100_000 < wanted < 150_000 and got["break_even_bid"] == pytest.approx(wanted, rel=1e-8)  # above the 100 000 that is stated, so at that it loses
    assert (got["bid_unit"], got["highest_bid"], got["bid_why"]) == ("currency/MW", 150_000, None) and got["equity_profit"] == pytest.approx(100_000 - wanted)
    assert "break_even_bid" not in option(tables, "none")


def test_a_project_that_pays_by_itself_needs_no_grant_and_one_that_loses_too_much_has_no_bid() -> None:
    def shown(price: float) -> Row:
        return option(market(case_of(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, mw=100),), **PLAIN), price), SUBSIDY)

    assert shown(NEEDED + 1)["break_even_bid"] == 0
    # at 5 it does not earn its fixed cost, so a grant of all that is invested is not enough
    got = shown(5)
    assert got["break_even_bid"] is None and "no bid for investment_subsidy up to 1e+06 currency/MW, which is all it can pay" in got["bid_why"]


def test_a_grant_for_the_connection_goes_up_to_its_cost() -> None:
    """The connection is 100 000 of the million."""
    tables = bare(case_of(said("public_connection", **SHARE), limits=(limit("public_connection", mw=100),), **PLAIN))
    tables["RAGNAROK_SimPolicies"].append(rule("K", "public_connection", 50_000, "currency/MW"))
    price = NEEDED - 70_000 / worth(20) / ENERGY
    assert option(market(tables, price), "public_connection")["break_even_bid"] == pytest.approx(70_000, rel=1e-8)
    assert option(market(tables, price - 5), "public_connection")["break_even_bid"] is None


def test_a_contract_for_all_years_at_its_needed_price_and_one_for_ten_with_the_market_after_it() -> None:
    tables = bare(market(auction(said(CONTRACT, **SHARE), limits=(limit(CONTRACT, mw=100),), **PLAIN), 60), CONTRACT)
    got = option(tables, CONTRACT)
    assert got["break_even_bid"] == pytest.approx(NEEDED) == pytest.approx(got["needed_price"]) and got["bid_unit"] == "currency/MWh"
    tables["RAGNAROK_SimContracts"][0]["years"] = 10
    got = option(tables, CONTRACT)
    wanted = (NEEDED * worth(20) - 60 * (worth(20) - worth(10))) / worth(10)  # the first ten years make up for the last ten
    assert got["break_even_bid"] == pytest.approx(wanted, rel=1e-8) and wanted > got["needed_price"] + 1


def test_payments_for_capacity_and_certificates_are_bid_in_their_own_unit() -> None:
    tables = bare(market(auction(said(CONTRACT, **SHARE), limits=(limit(CONTRACT, mw=100),), **PLAIN), 60), CONTRACT)
    tables["RAGNAROK_SimContracts"][0] |= {"kind": "capacity", "price": 1000, "price_unit": "currency/MW/year"}
    got = option(tables, CONTRACT)
    assert got["bid_unit"] == "currency/MW/year" and got["break_even_bid"] == pytest.approx((NEEDED - 60) * ENERGY, rel=1e-8)
    tables = bare(market(case_of(said(REC, **SHARE), limits=(limit(REC, mw=100),), **PLAIN), 60))
    tables["RAGNAROK_SimPolicies"] += [rule("K", "rec_price", 20, "currency/MWh"), rule("K", "rec_weight", 1.5, "-"), rule("K", "rec_payer", "Bank", "actor")]
    got = option(tables, REC)
    assert got["bid_unit"] == "currency/MWh" and got["break_even_bid"] == pytest.approx((NEEDED - 60) / 1.5, rel=1e-8)  # of one certificate, and it gets 1.5 for a MWh


@pytest.mark.parametrize("finance", [{}, {"dscr": 1.6}, {"loan_terms": "from_risk", "volatility": "stated", "cv_uncontracted": 0.2, "cv_contracted": 0.05, "default_calibration": 0.2,
                                          "loss_given_default": 0.4, "lender_margin": 0.01, "dscr_rule": "stated", "payer_discount_rate": 0.03}])
@pytest.mark.parametrize("block", [SUBSIDY, CONTRACT])
def test_with_a_loan_and_tax_a_project_that_is_paid_its_break_even_bid_has_a_profit_of_0(block: str, finance: dict[str, Any]) -> None:
    """The policy states what was found, and the finance is worked out afresh."""
    tables = bare(market(auction(said(block, **SHARE), limits=(limit(block, mw=100),), **finance), 45), block)
    if block == SUBSIDY:
        tables["RAGNAROK_SimContracts"] = []  # one that no policy opens holds for everyone
    bid = option(tables, block)["break_even_bid"]
    assert bid > 0
    if block == SUBSIDY:
        tables["RAGNAROK_SimPolicies"][0]["value"] = bid
    else:
        tables["RAGNAROK_SimContracts"][0]["price"] = bid
    assert option(tables, block)["equity_profit"] == pytest.approx(0, abs=1e-3)  # of a million


def test_a_policy_that_pays_no_amount_is_bid_for_with_the_needed_price() -> None:
    tables = case_of(said(SUPPORT, **SHARE), said(LOANS, **SHARE), limits=(limit(SUPPORT, mw=100), limit(LOANS, mw=100)))
    for name in (SUPPORT, f"{SUPPORT} + {LOANS}"):
        got = option(tables, name)
        assert got["break_even_bid"] == got["needed_price"] and got["bid_unit"] == "currency/MWh"
    tables["RAGNAROK_SimPolicies"][0] |= {"value": 0.1, "unit": "0-1"}  # a share of the investment is no amount
    tables["RAGNAROK_SimPolicyRules"], tables["RAGNAROK_SimPolicyLimits"] = [said(SUBSIDY, **SHARE)], [limit(SUBSIDY, mw=100)]
    got = option(tables, SUBSIDY)
    assert got["break_even_bid"] == got["needed_price"] and got["bid_unit"] == "currency/MWh"


def test_two_bids_in_one_application_are_named() -> None:
    tables = case_of(said(SUBSIDY, **SHARE), said(SUPPORT, **SHARE), limits=(limit(SUBSIDY, mw=100), limit(SUPPORT, mw=100)))
    got = option(tables, f"{SUBSIDY} + {SUPPORT}")
    assert got["break_even_bid"] is None and got["bid_why"] == f"{SUBSIDY} and {SUPPORT} take bids, and an application states one"


def test_the_search_takes_the_good_side_of_a_jump_and_says_when_nothing_moves() -> None:
    found, moved = _search(lambda x: x if x >= 7 else x - 20, 1, None, None)
    assert moved and found == pytest.approx(7) and found >= 7
    assert _search(lambda x: x - 7 if x > 3 else None, 1, None, None)[0] == pytest.approx(7)  # below 3 there is no finance
    assert _search(lambda x: -5.0, 1, None, None) == (None, False) and _search(lambda x: x - 7, 1, 0, 5) == (None, True) and _search(lambda x: x + 7, 1, 0, 5) == (0, True)


def test_a_company_that_bids_its_break_even_price_and_is_paid_it_earns_its_return() -> None:
    """From what it is shown to what is kept: the bid is the grant, and at it the project is worth 0."""
    tables = market(case_of(said(SUBSIDY, **SHARE, pays="own_bid"), limits=(limit(SUBSIDY, mw=100),), projects=1, **PLAIN), 60)
    bid = option(tables, SUBSIDY)["break_even_bid"]
    out = settle(tables, step(2030, policy="K"), [ask("p1", SUBSIDY, price=bid)])
    assert out.tables["state_awards"][0]["paid"] == bid and out.tables["policy_years"][0]["cost"] == pytest.approx(100 * bid)


# ── the profit at the amount that is paid ─────────────────────────────────────


def shown(tables: Tables, combination: str) -> tuple[Row, list[Row]]:
    got = describe(tables, "p1", 2030, "K")
    return next(r for r in got["options"] if r["combination"] == combination), [r for r in got["bid_points"] if r["combination"] == combination]


def on_line(points: list[Row], bid: float, column: str = "equity_profit_at_decision") -> float:
    """What a rule reads between two points."""
    a, b = next((a, b) for a, b in pairwise(points) if a["bid"] <= bid <= b["bid"])
    return a[column] + (b[column] - a[column]) * (bid - a["bid"]) / (b["bid"] - a["bid"])


def stating(tables: Tables, block: str, value: float) -> Row:
    """The combination worked out afresh with the policy stating ``value``."""
    if block == SUBSIDY:
        tables = tables | {"RAGNAROK_SimPolicies": [r | {"value": value} for r in tables["RAGNAROK_SimPolicies"]]}
    else:
        tables = tables | {"RAGNAROK_SimContracts": [r | {"price": value} for r in tables["RAGNAROK_SimContracts"]]}
    return option(tables, block)


def bidding(block: str, pays: str, price: float = 45, **finance: Any) -> Tables:
    tables = bare(market(auction(said(block, **SHARE, pays=pays), limits=(limit(block, mw=100),), **finance), price), block)
    return tables | ({"RAGNAROK_SimContracts": []} if block == SUBSIDY else {})


@pytest.mark.parametrize("pays", ["own_bid", "last_bid"])
def test_without_a_loan_and_tax_one_slope_gives_the_profit_at_any_bid(pays: str) -> None:
    """Built in two years. One more of a price brings 1752 a year for 20 years; one more of a grant is one less to invest."""
    today = 1.09**-2
    got, points = shown(bidding(CONTRACT, pays, **PLAIN), CONTRACT)
    assert (got["pays"], got["bid_profit_linear"], len(points)) == (pays, "yes", 2) and got["break_even_profit"] == pytest.approx(0, abs=1e-3)
    assert got["profit_per_bid_unit"] == pytest.approx(ENERGY * worth(20) * today)
    for bid in (got["break_even_bid"] + 3, got["break_even_bid"] + 20):
        assert (bid - got["break_even_bid"]) * got["profit_per_bid_unit"] == pytest.approx(stating(bidding(CONTRACT, pays, **PLAIN), CONTRACT, bid)["equity_profit_at_decision"], rel=1e-6)
    got, points = shown(bidding(SUBSIDY, pays, 60, **PLAIN), SUBSIDY)
    assert got["profit_per_bid_unit"] == pytest.approx(today) and got["bid_profit_linear"] == "yes"
    assert [p["bid"] for p in points] == [pytest.approx(got["break_even_bid"]), CAPEX]  # up to all that is invested
    assert on_line(points, 400_000, "invested") == pytest.approx(600_000) and got["invested"] == pytest.approx(900_000)  # the row itself is at the 100 000 stated


@pytest.mark.parametrize("finance", [{}, {"dscr": 1.6}])
@pytest.mark.parametrize("block", [SUBSIDY, CONTRACT])
def test_with_a_loan_and_tax_the_points_give_it_and_one_slope_does_not(block: str, finance: dict[str, Any]) -> None:
    tables = bidding(block, "own_bid", **finance)
    got, points = shown(tables, block)
    least, most = points[0]["bid"], points[-1]["bid"]
    assert got["bid_profit_linear"] == "no" and least == got["break_even_bid"] and [p["bid"] for p in points] == sorted(p["bid"] for p in points)
    for part in (0.17, 0.61):  # two bids, worked out afresh
        bid = least + part * (most - least)
        wanted = stating(tables, block, bid)
        for column in ("equity_profit_at_decision", "invested", "equity_invested"):
            assert on_line(points, bid, column) == pytest.approx(wanted[column], abs=3e-4 * CAPEX), (part, column)
    end = stating(tables, block, most)["equity_profit_at_decision"]
    assert abs((most - least) * got["profit_per_bid_unit"] - end) > 0.01 * CAPEX


def test_a_policy_that_pays_the_stated_value_has_no_points_and_the_highest_bid_ends_them() -> None:
    got, points = shown(bidding(CONTRACT, "stated"), CONTRACT)
    assert got["pays"] == "stated" and points == [] and got.get("profit_per_bid_unit") is None
    tables = bidding(CONTRACT, "own_bid", **PLAIN)
    tables["RAGNAROK_SimPolicyRules"][0]["highest_bid"] = 80
    assert shown(tables, CONTRACT)[1][-1]["bid"] == 80
    tables["RAGNAROK_SimPolicyRules"][0]["highest_bid"] = 20  # below the break-even one: there is nothing to bid
    got, points = shown(tables, CONTRACT)
    assert len(points) == 1 and got["highest_bid"] < got["break_even_bid"]


def test_a_project_that_pays_without_a_grant_has_a_profit_at_a_bid_of_0() -> None:
    got, points = shown(bidding(SUBSIDY, "own_bid", NEEDED + 1, **PLAIN), SUBSIDY)
    assert got["break_even_bid"] == 0 and got["break_even_profit"] == pytest.approx(ENERGY * worth(20) / 1.09**2) == pytest.approx(points[0]["equity_profit_at_decision"])


# ── what can be built ─────────────────────────────────────────────────────────

#: A bank that accepts so little risk that it lends for no project without a contract.
CAREFUL = {"loan_terms": "from_risk", "volatility": "stated", "cv_uncontracted": 0.4, "cv_contracted": 0.05, "default_calibration": 0.2, "loss_given_default": 0.4,
           "lender_margin": 0.01, "dscr_rule": "from_shortfall", "accepted_shortfall": 0.001, "payer_discount_rate": 0.03}


def test_a_project_that_only_a_chosen_policy_lets_be_financed_is_open_with_it() -> None:
    now = step(2030, policy="K")
    tables = auction(said(CONTRACT), projects=1, **CAREFUL)
    seen = run(tables, now)["seen"]
    general = [r for r in seen if r["name"] == "buildable_mw"]
    assert [r["value"] for r in general] == [0]
    offered = offer(tables, now)["policy_options"]
    assert {r["combination"]: (r["available"], r["mw"], r["buildable_mw"]) for r in offered} == {"none": ("no", 100, 0), CONTRACT: ("yes", 100, 100)}
    # whoever only applies sees that it can be built; for a rule that builds without a choice it stays 0
    applies = {"applies_to": "entrant", "stage": "LT", "decision": "apply", "rule": "r"}
    for rules, wanted in (([], 0), ([applies], 100), ([applies, applies | {"decision": "build"}], 0), ([applies | {"active": "no"}], 0)):
        shown = open_to_applicants(tables | {"RAGNAROK_SimRules": rules}, seen, offered)
        assert [r["value"] for r in shown if r["name"] == "buildable_mw"] == [wanted]
        assert [r for r in shown if r["name"] != "buildable_mw"] == [r for r in seen if r["name"] != "buildable_mw"]
    built = settle(tables, now, [ask("p1", CONTRACT)])
    assert run(tables | built.tables | {"decisions": built.decisions}, now)["state_loans"]


def test_without_anything_to_choose_a_loan_that_cannot_be_stops_as_before_unless_a_rule_applies() -> None:
    now = step(2030, policy="K")
    tables = bare(auction(projects=1, **CAREFUL), "interest_support") | {"RAGNAROK_SimContracts": []}
    with pytest.raises(ValueError, match="no DSCR keeps the chance"):
        run(tables, now)
    assert not asked(tables, now)
    tables["RAGNAROK_SimRules"] = [{"applies_to": "Sun", "stage": "LT", "decision": "apply", "rule": "r"}]
    assert asked(tables, now) and [r["value"] for r in run(tables, now)["seen"] if r["name"] == "buildable_mw"] == [0]
    assert [(r["combination"], r["buildable_mw"]) for r in offer(tables, now)["policy_options"]] == [("none", 0)]


# ── the money invested ────────────────────────────────────────────────────────


def test_the_money_invested_is_of_the_same_day_as_the_profit() -> None:
    """Built over two years, half in the middle of each: 500 000 each at -1.5 and -0.5. A grant of 100 000 is spent on it alike."""
    tables = case_of(said(SUBSIDY), max_debt_share=0.6, tax_rate=0)
    for p in tables["RAGNAROK_SimProjects"]:
        p["building_years"] = 2
    for name, money in (("none", 1_000_000), (SUBSIDY, 900_000)):
        got = option(tables, name)
        assert got["debt_share"] == pytest.approx(0.6)  # so 0.4 is equity
        assert got["invested"] == pytest.approx(money / 2 * (1.09**1.5 + 1.09**0.5)) and got["equity_invested"] == pytest.approx(0.4 * got["invested"])


def test_projects_that_take_longer_are_compared_on_the_day_of_the_decision() -> None:
    """The same project two and five years after the decision: the same profit when it starts, and today the later one is worth 1.09^3 times less."""
    tables = bare(case_of(projects=2, **PLAIN), "interest_support")
    tables["RAGNAROK_SimProjects"][1]["lead_years"] = 5
    soon, late = option(tables, "none", "p1"), option(tables, "none", "p2")
    profit = (70 * ENERGY - FIXED) * worth(20) - CAPEX
    assert soon["equity_profit"] == pytest.approx(profit) == pytest.approx(late["equity_profit"])
    assert soon["equity_profit_at_decision"] == pytest.approx(profit / 1.09**2) and late["equity_profit_at_decision"] == pytest.approx(profit / 1.09**5)
    assert soon["invested"] == soon["equity_invested"] == pytest.approx(CAPEX)
