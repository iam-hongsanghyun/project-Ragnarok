"""Policies that are automatic or chosen: which go together, their yearly limits, and who gets what. Every number is worked out by hand beside it."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import (
    ExchangeError,
    Row,
    Tables,
    run_part,
)
from backend.app.exchange.lookups import rows_of
from backend.app.main import app
from backend.market.market.companies import market_ledger
from backend.market.market.companies.project_finance import compare, run
from backend.market.market.companies.project_finance.inputs import Case
from backend.market.market.companies.project_finance.outlook import History
from backend.market.policy.support.market_policies import edit, view
from backend.market.policy.support.policy_choice import (
    Match,
    Want,
    describe,
    offer,
    options,
    problems,
    settle,
)
from backend.market.policy.support.policy_choice.allocate import Request, Wish, allocate
from backend.market.policy.support.policy_choice.outlay import outlay
from backend.market.policy.support.policy_reach import Certificates, Reach, Subject
from backend.market.policy.support.policy_rules import blocks_in, rules_of
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.store import RunStore, run_path
from backend.tests._market_example import actors, dispatch, sheets
from backend.tests.market.market.test_market_project_finance import LOAN, rule, step, world
from backend.tests.market.policy.test_market_policies import choose

RULES, PAIRS, LIMITS = "RAGNAROK_SimPolicyRules", "RAGNAROK_SimPolicyPairs", "RAGNAROK_SimPolicyLimits"
SUBSIDY, SUPPORT, LOANS = "investment_subsidy", "interest_support", "policy_loan"
SHARE = {"allocation": "bids", "budget_counts": "commitment", "carry_over": "no"}


def said(block: str, applies: str = "chosen", **more: Any) -> Row:
    return {"policy": "K", "block": block, "applies": applies, **more}


def limit(block: str, year: int | None = None, **more: float) -> Row:
    return {"policy": "K", "block": block, "year": year, **more}


def case_of(*rules: Row, projects: int = 3, limits: tuple[Row, ...] = (), pairs: tuple[tuple[str, str], ...] = (), **finance: Any) -> Tables:
    """Equal projects p1, p2 .. of 100 MW. A subsidy of 100 000 per MW is paid on the start-up day, two years after the decision."""
    tables = world(**finance)
    one = tables["RAGNAROK_SimProjects"][0]
    tables["RAGNAROK_SimProjects"] = [{**one, "project": f"p{i}", "priority": 10 - i} for i in range(1, projects + 1)]
    tables["RAGNAROK_SimPolicies"] = [rule("K", SUBSIDY, 100_000, "currency/MW"), rule("K", SUPPORT, 0.01, "0-1"), *(rule("K", *r) for r in LOAN)]
    return tables | {RULES: list(rules), LIMITS: list(limits), PAIRS: [{"policy": "K", "first": a, "second": b} for a, b in pairs]}


def ask(project: str, combination: str, mw: float = 100, **more: Any) -> Row:
    return {"step": "1", "actor": "Sun", "kind": "apply", "subject": project, "quantity": mw, "unit": "MW", "combination": combination, **more}


def settled(tables: Tables, *decisions: Row, year: int = 2030, **more: Any) -> tuple[dict[str, float], Tables]:
    """MW built by project, and the tables of the part."""
    out = settle(tables, step(year, policy="K"), list(decisions), **more)
    given = run_part("policy_choice", lambda *_: out.tables, tables, step(year))
    return {d["subject"]: d["quantity"] for d in out.decisions if d["kind"] == "build"}, given


def result(given: Tables, block: str) -> Row:
    return next(r for r in given["policy_years"] if r["block"] == block)


# ── which policies go together ────────────────────────────────────────────────


def test_automatic_policies_that_clash_are_taken_in_the_order_of_the_list() -> None:
    there = {SUBSIDY, SUPPORT, LOANS}
    auto = [said(b, "automatic") for b in (SUBSIDY, SUPPORT, LOANS)]
    clash = ((SUBSIDY, SUPPORT),)
    assert rules_of(case_of(*auto), "K").automatic(there) == there
    assert rules_of(case_of(*auto, pairs=clash), "K").automatic(there) == {SUBSIDY, LOANS}
    # the user puts the support first
    auto[1]["order"] = 1
    assert rules_of(case_of(*auto, pairs=clash), "K").order == [SUPPORT, SUBSIDY, LOANS]
    assert rules_of(case_of(*auto, pairs=clash), "K").automatic(there) == {SUPPORT, LOANS}
    # what clashes is not taken, also where the first is not for the project
    assert rules_of(case_of(*auto, pairs=clash), "K").automatic({SUBSIDY, LOANS}) == {SUBSIDY, LOANS}


@pytest.mark.parametrize("most, wanted", [
    (None, 8), (3, 8), (2, 7), (1, 4), (0, 1),  # of three: 1 with none, 3 with one, 3 with two, 1 with all
])
def test_the_most_policies_of_a_project_bounds_the_combinations(most: int | None, wanted: int) -> None:
    rules = rules_of(case_of(*(said(b) for b in (SUBSIDY, SUPPORT, LOANS)), said("all", "", max_policies=most)), "K")
    assert len(rules.combinations({SUBSIDY, SUPPORT, LOANS})) == wanted
    # an automatic one is counted, a mandatory one is neither counted nor in a combination
    rules = rules_of(case_of(said(SUBSIDY, "automatic"), said(SUPPORT), said("all", "", max_policies=most)), "K")
    assert rules.combinations({SUBSIDY, SUPPORT}) == {0: [set()], 1: [{SUBSIDY}]}.get(most, [{SUBSIDY}, {SUBSIDY, SUPPORT}])


def test_a_forbidden_pair_is_in_no_combination_and_a_refused_automatic_policy_opens_others() -> None:
    tables = case_of(said(SUBSIDY, "automatic"), said(SUPPORT), pairs=((SUPPORT, SUBSIDY),))
    there = {SUBSIDY, SUPPORT}
    assert rules_of(tables, "K").combinations(there) == [{SUBSIDY}]
    assert rules_of(tables, "K").after_refusals(there) == [(set(), {SUBSIDY})]
    tables[LIMITS] = [limit(SUBSIDY, mw=1)]
    assert rules_of(tables, "K").after_refusals(there) == [(set(), {SUBSIDY}), ({SUBSIDY}, set()), ({SUBSIDY}, {SUPPORT})]


@pytest.mark.parametrize("sheet, row, wanted", [
    (RULES, {"block": "subsidy"}, "is no policy"), (RULES, {"block": SUBSIDY, "applies": "maybe"}, "mandatory, automatic, chosen"),
    (RULES, {"block": "all", "max_policies": 1.5}, "not a whole number"), (PAIRS, {"first": SUBSIDY, "second": SUBSIDY}, "are both"),
    (LIMITS, {"block": SUBSIDY, "cost": -1}, "at least 0"), (LIMITS, {"block": SUBSIDY, "mw": "ten"}, "not a number"),
])
def test_a_rule_that_is_not_known_is_named(sheet: str, row: Row, wanted: str) -> None:
    with pytest.raises(ExchangeError, match=f"{sheet}, row 1: .*{wanted}"):
        rules_of({sheet: [{"policy": "K"} | row]}, "K")


# ── the finance of a combination ──────────────────────────────────────────────


def test_each_combination_has_the_finance_of_a_set_with_only_these_policies() -> None:
    tables = case_of(*(said(b) for b in (SUBSIDY, SUPPORT, LOANS)), projects=1)
    rows = {r["combination"]: r for r in describe(tables, "p1", 2030, "K")["options"]}
    assert len(rows) == 8 and rows["none"]["available"] == "yes"
    plain = {k: v for k, v in tables.items() if k not in (RULES, LIMITS, PAIRS)}
    of = {SUBSIDY: 0, SUPPORT: 1, LOANS: (2, 3, 4)}
    for name, row in rows.items():
        numbers = [i for b in blocks_in(name) for i in (of[b] if isinstance(of[b], tuple) else (of[b],))]
        only = plain | {"RAGNAROK_SimPolicies": [rule("other", SUBSIDY, 1, "currency/MW"), *(plain["RAGNAROK_SimPolicies"][i] for i in numbers)]}
        want = compare(only, ["p1"], ["K"], 2030)["projects"][0]["policies"][0]["numbers"] if numbers else compare(only, ["p1"], ["other"], 2030)["projects"][0]["base"]
        assert row["needed_price"] == pytest.approx(want["needed_price"], rel=1e-9) and row["equity_profit"] == pytest.approx(want["equity_value_at_expected_price"], rel=1e-9)
    # the subsidy is worth its amount to the equity that need not be paid, which is all of it without a loan
    no_loan = case_of(said(SUBSIDY), projects=1, max_debt_share=0, tax_rate=0)
    rows = {r["combination"]: r for r in describe(no_loan, "p1", 2030, "K")["options"]}
    assert rows[SUBSIDY]["equity_profit"] - rows["none"]["equity_profit"] == pytest.approx(100_000)


def test_the_finance_is_worked_out_once_for_terms_that_are_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.market.market.companies.project_finance import project

    calls = []
    real = project.solve_needed
    monkeypatch.setattr(project, "solve_needed", lambda s: calls.append(1) or real(s))
    tables = case_of(said(SUBSIDY), said(SUPPORT))
    out = offer(tables, step(2030, policy="K"))["policy_options"]
    assert len(out) == 3 * 4 and len(calls) == 4  # three equal projects, four combinations


def test_a_policy_that_is_not_chosen_does_not_count_for_the_price_a_company_sees() -> None:
    tables = case_of(said(SUBSIDY), said(SUPPORT, "automatic"), projects=1)
    both = {r["combination"]: r["needed_price"] for r in describe(tables, "p1", 2030, "K")["options"]}
    assert set(both) == {SUPPORT, f"{SUBSIDY} + {SUPPORT}"}
    seen = run(tables, step(2030, policy="K"))["seen"]
    assert next(r["value"] for r in seen if r["name"] == "needed_price") == pytest.approx(both[SUPPORT])
    notes = compare(tables, ["p1"], ["K"], 2030)["projects"][0]["policies"][0]["notes"]
    assert any("company has to choose" in n and SUBSIDY in n for n in notes)


def test_ppa_contracts_come_from_the_function_that_is_given() -> None:
    tables = case_of(said("ppa"), said("rec_income"), projects=1)
    tables["RAGNAROK_SimPolicies"] = [rule("K", "ppa", "o", "offer"), rule("K", "rec_price", 40, "currency/MWh"), rule("K", "rec_weight", 1, "-"), rule("K", "rec_payer", "Bank", "actor")]
    tables["RAGNAROK_SimPpaOffers"] = [{"offer": "o", "seller": "all", "years": 20}]
    rows = {r["combination"]: r for r in describe(tables, "p1", 2030, "K", matcher=None)["options"]}
    assert rows["ppa"]["available"] == "no" and "no part is connected" in rows["ppa"]["why"]
    asked = []

    def matcher(wants: list[Want], history: History, date: str) -> list[Match]:
        asked.append([w.case.taken for w in wants])
        return [Match(60.0, 90.0, ({"contract": f"matched {w.case.name}", "kind": "ppa", "seller": w.case.actor, "buyer": "Bank", "subject": w.case.name, "price": 80,
                                    "price_unit": "currency/MWh", "quantity": w.case.size, "quantity_unit": "MW"},), mw=w.case.size, mwh=w.case.size, places=(i,), price=80.0)
                for i, w in enumerate(wants)]

    rows = {r["combination"]: r for r in describe(tables, "p1", 2030, "K", matcher=matcher)["options"]}
    assert asked == [[{"ppa"}], [{"ppa", "rec_income"}]]
    assert (rows["ppa"]["lowest_price"], rows["ppa"]["highest_price"], rows["ppa"]["contract_price"]) == (60, 90, 80)
    assert rows["ppa"]["expected_price"] == pytest.approx(80) and rows["rec_income"]["expected_price"] == pytest.approx(70 + 40)
    # one MWh is sold once: under the contract it earns no certificate, though the pair is allowed
    both = next(r for c, r in rows.items() if set(c.split(" + ")) == {"ppa", "rec_income"})
    assert both["expected_price"] == pytest.approx(80)
    out = settle(tables, step(2030, policy="K"), [ask("p1", "ppa", 50)], matcher)
    assert [(c["contract"], c["quantity"]) for c in out.contracts] == [("matched p1", 50)]
    refuses = describe(tables, "p1", 2030, "K", matcher=lambda wants, *_: [Match(90.0, 60.0, why="the lowest price is above the highest")])["options"]
    assert "lowest price is above" in next(r["why"] for r in refuses if r["combination"] == "ppa")


# ── sharing out: numbers only ─────────────────────────────────────────────────
MW = ("a", "mw", 2030)


def wishes(*sizes: float, price: Callable[[int], float | None] = lambda i: None, least: float = 0) -> list[Request]:
    return [Request([Wish(frozenset({"a"}), q, {MW: 1.0}, least=least, price=price(i))]) for i, q in enumerate(sizes)]


def given(requests: list[Request], caps: dict[Any, float], method: str = "pro_rata") -> list[float]:
    return [sum(t.given for t in tried) for tried in allocate(requests, caps, {k[0]: method for k in caps}, 2030)]


def test_pro_rata_cuts_all_by_one_share_and_lets_go_who_accepts_no_less() -> None:
    assert given(wishes(100, 50, 50), {MW: 100}) == pytest.approx([50, 25, 25])
    assert given(wishes(100, 50, 50), {MW: 300}) == [100, 50, 50]
    # each accepts 60 MW at least: 200 asked for 150 is 75 each; for 100 it is 50, so one leaves and the other has room for all
    assert given(wishes(100, 100, least=60), {MW: 150}) == pytest.approx([75, 75])
    assert given(wishes(100, 100, least=60), {MW: 100}) == pytest.approx([100, 0])


def test_pro_rata_goes_on_with_those_that_do_not_use_the_full_limit() -> None:
    """The first uses 2 of the energy per MW, the second 0.5: 250 is asked, 100 is left, so 0.4 of each. MW would allow 0.75."""
    mwh = ("a", "mwh", 2030)
    requests = [Request([Wish(frozenset({"a"}), 100, {MW: 1.0, mwh: u})]) for u in (2.0, 0.5, 0.0)]
    # 0.4 stops the first two at 40 each; the third uses no energy and goes on to all of its 100, of 225 - 80 MW left
    assert given(requests, {MW: 225, mwh: 100}) == pytest.approx([40, 40, 100])


def test_the_lowest_bid_first_and_one_that_does_not_fit_leaves_room_for_the_next() -> None:
    bids = {0: 9.0, 1: 5.0, 2: 7.0}
    assert given(wishes(60, 60, 40, price=bids.get), {MW: 100}, "bids") == [0, 60, 40]
    # 5 takes 60, 7 wants 60 and does not fit, 9 wants 40 and fits
    assert given(wishes(40, 60, 60, price=bids.get), {MW: 100}, "bids") == [40, 60, 0]
    # equal bids: the first decision of the sheet
    assert given(wishes(60, 60, price=lambda i: 5.0), {MW: 100}, "bids") == [60, 0]


def test_a_request_moves_back_up_where_another_policy_let_the_winner_go() -> None:
    """The cheapest bid takes a, then b refuses it; the second was refused by a only because of it."""
    b = ("b", "mw", 2030)
    first = Request([Wish(frozenset("ab"), 100, {MW: 1, b: 1}, price=1.0)])
    second = Request([Wish(frozenset("a"), 100, {MW: 1}, price=2.0), Wish(frozenset(), 100, {})])
    out = allocate([first, second], {MW: 100, b: 50}, {"a": "bids", "b": "bids"}, 2030)
    assert [[(t.outcome, t.given) for t in tried] for tried in out] == [[("refused", 0)], [("selected", 100), ("not_used", 0)]]


# ── the limits of a year ──────────────────────────────────────────────────────
ENERGY = 0.2 * 8760  # MWh per MW


def test_a_policy_that_needs_another_is_only_had_with_it() -> None:
    """The subsidy needs the interest support, not the other way round."""
    needs = {PAIRS: [{"policy": "K", "first": SUBSIDY, "second": SUPPORT, "relation": "needs"}]}
    rules = rules_of(case_of(said(SUBSIDY), said(SUPPORT)) | needs, "K")
    assert set(rules.combinations([SUBSIDY, SUPPORT])) == {frozenset(), frozenset({SUPPORT}), frozenset({SUBSIDY, SUPPORT})}
    rules = rules_of(case_of(said(SUBSIDY, "automatic"), said(SUPPORT)) | needs, "K")
    assert rules.automatic([SUBSIDY, SUPPORT]) == frozenset() and set(rules.combinations([SUBSIDY, SUPPORT])) == {frozenset(), frozenset({SUBSIDY, SUPPORT})}
    assert rules_of(case_of(said(SUBSIDY)) | needs, "K").automatic([SUBSIDY]) == frozenset()  # the support is mandatory, so the subsidy may be chosen
    assert frozenset({SUBSIDY}) in rules_of(case_of(said(SUBSIDY)) | needs, "K").combinations([SUBSIDY])


def test_a_limit_on_the_number_of_projects() -> None:
    """Two projects are selected whatever their size: the two lowest bids."""
    tables = case_of(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, projects=2),))
    built, given = settled(tables, ask("p1", SUBSIDY, 100, price=3), ask("p2", SUBSIDY, 10, price=2), ask("p3", SUBSIDY, 55, price=1))
    assert built == {"p2": 10, "p3": 55}
    one = result(given, SUBSIDY)
    assert (one["projects_limit"], one["selected"], one["limited_by"]) == (2, 2, "projects")
    assert any("number of projects" in p for p in problems(case_of(said(SUBSIDY, **SHARE | {"allocation": "pro_rata"}), limits=(limit(SUBSIDY, projects=2),)), "K", [2030])[0])


def test_a_budget_counts_net_of_what_comes_back() -> None:
    """A policy loan of 40 % is paid back in full with interest: undiscounted, what goes out less the services is minus the interest."""
    tables = case_of()
    f = describe(tables, "p1", 2030, "K")
    assert f["options"]
    case = Case(tables, rows_of(tables, "RAGNAROK_SimProjects")[0], "Sun", "generator", 2030, "K", mw=100)
    finance = options(rules_of(tables, "K"), case, History(tables), "2030-01-01")[0].finance
    assert finance is not None and finance.at_expected is not None
    gross, net = outlay(finance, LOANS), outlay(finance, LOANS, net=True)
    services = finance.at_expected.services["policy"]
    assert gross and net
    np.testing.assert_allclose(sum(net.values()), sum(gross.values()) - services.sum(), rtol=1e-12)
    np.testing.assert_allclose(net[case.start + 3], -services[3], rtol=1e-12)
    assert outlay(finance, SUBSIDY, net=True) == outlay(finance, SUBSIDY)


def test_rows_that_act_on_nothing_are_said() -> None:
    tables = case_of()
    tables["RAGNAROK_SimPolicies"] += [rule("K", "investment_subsidie", 5, "currency/MW"), rule("K", "base_rate", 0.02, "0-1", "Nobody")]
    wrong, notes = problems(tables, "K", [2030])
    assert not wrong and len(notes) == 2 and "'investment_subsidie'" in notes[0] and "'Nobody' names nothing" in notes[1]


@pytest.mark.parametrize("cap, by", [({"mw": 200}, "mw"), ({"cost": 20e6}, "cost"), ({"mwh": 200 * ENERGY}, "mwh"), ({"mw": 300, "cost": 20e6, "mwh": 1e9}, "cost")])
def test_each_kind_of_limit_and_the_first_that_is_reached(cap: dict[str, float], by: str) -> None:
    """100 MW each, 100 000 per MW: two projects are 200 MW, 20 million and 200 x 1752 MWh."""
    tables = case_of(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, **cap),))
    built, out = settled(tables, *(ask(f"p{i}", SUBSIDY, price=p) for i, p in ((1, 8.0), (2, 6.0), (3, 7.0))))
    assert built == {"p2": 100, "p3": 100}
    row = result(out, SUBSIDY)
    assert (row["requests"], row["requested_mw"], row["selected"], row["selected_mw"], row["limited_by"]) == (3, 300, 2, 200, by)
    assert row["cost"] == pytest.approx(20e6) and row["mwh"] == pytest.approx(200 * ENERGY) and row[f"{by}_limit"] == pytest.approx(cap[by])
    refused = next(r for r in out["policy_requests"] if r["outcome"] == "refused")
    assert refused["project"] == "p1" and refused["why"] == f"{SUBSIDY}: {by} limit reached"


def test_priority_and_pro_rata_of_the_same_requests() -> None:
    three = [ask(f"p{i}", SUBSIDY) for i in (1, 2, 3)]  # priority 9, 8, 7
    cap = (limit(SUBSIDY, mw=150),)
    assert settled(case_of(said(SUBSIDY, **SHARE | {"allocation": "priority"}), limits=cap), *three)[0] == {"p3": 100}
    built, out = settled(case_of(said(SUBSIDY, **SHARE | {"allocation": "pro_rata"}), limits=cap), *three)
    assert built == pytest.approx({"p1": 50, "p2": 50, "p3": 50})
    assert result(out, SUBSIDY)["cost"] == pytest.approx(15e6) and result(out, SUBSIDY)["limited_by"] == "mw"


def test_a_budget_counts_what_is_spent_in_the_year_or_the_whole_commitment() -> None:
    """The subsidy of a decision in 2030 is paid in 2032. A budget for 2030 alone stops a commitment and not the spending; one for 2032 the other way round."""
    def built(counts: str, year: int) -> float:
        tables = case_of(said(SUBSIDY, **SHARE | {"budget_counts": counts}), limits=(limit(SUBSIDY, year, cost=10e6),))
        return sum(settled(tables, *(ask(f"p{i}", SUBSIDY, price=i) for i in (1, 2, 3)))[0].values())

    assert (built("commitment", 2030), built("commitment", 2032)) == (100, 300)
    assert (built("spending", 2030), built("spending", 2032)) == (300, 100)


def test_money_promised_before_is_kept_out_of_the_budget_of_a_later_decision() -> None:
    """20 million may be paid in 2032 and 2033 each. In 2030 p1 takes 10 of 2032. Asked in 2031, 2033 is untouched: two more fit."""
    tables = case_of(said(SUBSIDY, **SHARE | {"budget_counts": "spending"}), limits=(limit(SUBSIDY, cost=20e6),), projects=5)
    _, first = settled(tables, ask("p1", SUBSIDY, price=1))
    later = tables | {n: first[n] for n in ("state_awards", "state_award_costs", "state_policy_left")}
    assert settled(later, *(ask(f"p{i}", SUBSIDY, price=1) for i in (2, 3, 4)))[0] == {"p2": 100}  # still 2030: 10 of 20 are left
    built, out = settled(later, *(ask(f"p{i}", SUBSIDY, price=1) for i in (2, 3, 4)), year=2031)
    assert built == {"p2": 100, "p3": 100} and result(out, SUBSIDY)["limited_by"] == "cost of 2033" and result(out, SUBSIDY)["cost"] == 0
    _, in_2032 = settled(later | {n: out[n] for n in ("state_awards", "state_award_costs", "state_policy_left")}, year=2032)
    assert result(in_2032, SUBSIDY)["cost"] == pytest.approx(10e6) and result(in_2032, SUBSIDY)["selected"] == 0


@pytest.mark.parametrize("carry, in_2031, in_2033", [("no", 100, 100), ("yes", 200, 400)])
def test_what_is_left_goes_on_where_the_user_says_so(carry: str, in_2031: float, in_2033: float) -> None:
    """150 MW a year. One of 100 is taken in 2030 and leaves 50: 200 fit in 2031. If nobody was asked until 2033, there are 50 + 3 x 150 = 500: four of the four left."""
    tables = case_of(said(SUBSIDY, **SHARE | {"carry_over": carry}), limits=(limit(SUBSIDY, mw=150),), projects=5)
    _, first = settled(tables, ask("p1", SUBSIDY, price=1))
    assert first["state_policy_left"] == ([] if carry == "no" else [{"policy": "K", "block": SUBSIDY, "limit": "mw", "year": 2030, "left": 50}])
    later = tables | {n: first[n] for n in ("state_awards", "state_award_costs", "state_policy_left")}
    asked = [ask(f"p{i}", SUBSIDY, price=1) for i in (2, 3, 4, 5)]
    assert sum(settled(later, *asked, year=2031)[0].values()) == in_2031 and sum(settled(later, *asked, year=2033)[0].values()) == in_2033


def test_a_budget_of_yearly_spending_carries_over_into_the_year_the_money_goes_out() -> None:
    """5 million a year, 10 needed in 2032 for each: with carry-over 2030, 2031 and 2032 hold 15, so one fits; without, none."""
    for carry, wanted in (("yes", 100), ("no", 0)):
        tables = case_of(said(SUBSIDY, **SHARE | {"budget_counts": "spending", "carry_over": carry}), limits=(limit(SUBSIDY, cost=5e6),))
        assert sum(settled(tables, *(ask(f"p{i}", SUBSIDY, price=1) for i in (1, 2, 3)))[0].values()) == wanted


def test_what_a_policy_costs_by_year() -> None:
    """No tax, no loan limit by DSCR: 600 000 of the million is lent for 12 years at 5 % less support; half of it a policy loan where there is one."""
    tables = case_of(said(SUBSIDY), said(SUPPORT), said(LOANS), projects=1, tax_rate=0, dscr=1)
    _, out = settled(tables, ask("p1", SUPPORT))
    costs = {r["year"]: r["cost"] for r in out["state_award_costs"]}
    assert min(costs) == 2032 and max(costs) == 2043 and costs[2032] == pytest.approx(100 * 0.01 * 600_000)
    pay = 0.04 / (1 - 1.04**-12)
    assert costs[2033] == pytest.approx(100 * 0.01 * 600_000 * (1.04 - pay))
    _, out = settled(tables, ask("p1", LOANS))
    assert {r["year"]: r["cost"] for r in out["state_award_costs"]} == pytest.approx({2032: 100 * 300_000})


# ── a refused company ─────────────────────────────────────────────────────────


def test_a_refused_company_takes_its_second_choice_or_does_not_build() -> None:
    tables = case_of(said(SUBSIDY, **SHARE), said(SUPPORT), limits=(limit(SUBSIDY, mw=100),))
    first = ask("p1", SUBSIDY, price=2, rank=1)
    built, out = settled(tables, first, ask("p1", SUPPORT, rank=2), ask("p2", SUBSIDY, price=1), ask("p3", SUBSIDY, price=3))
    assert built == {"p1": 100, "p2": 100}
    assert {r["project"]: r["combination"] for r in out["state_awards"]} == {"p1": SUPPORT, "p2": SUBSIDY}
    assert [(r["project"], r["rank"], r["outcome"]) for r in out["policy_requests"]] == [("p1", 1, "refused"), ("p1", 2, "selected"), ("p2", 1, "selected"), ("p3", 1, "refused")]
    # it may ask again next year, when there is a new limit
    later = tables | {n: out[n] for n in ("state_awards", "state_award_costs", "state_policy_left")}
    assert settled(later, ask("p3", SUBSIDY, price=3), year=2031)[0] == {"p3": 100}


def test_a_smaller_second_choice_and_a_build_that_names_no_policy() -> None:
    tables = case_of(said(SUBSIDY, "automatic", **SHARE | {"allocation": "priority"}), limits=(limit(SUBSIDY, mw=150),))
    # p2 comes before p1 and takes 100; p1 has 50 left for its second choice
    assert settled(tables, ask("p1", SUBSIDY, rank=1), ask("p1", SUBSIDY, 50, rank=2), ask("p2", SUBSIDY))[0] == {"p1": 50, "p2": 100}
    build = {"step": "1", "actor": "Sun", "kind": "build", "quantity": 100, "unit": "MW"}
    built, out = settled(tables, build | {"subject": "p1"}, build | {"subject": "p2"})
    assert built == {"p1": 100, "p2": 100} and {r["project"]: r["combination"] for r in out["state_awards"]} == {"p1": "none", "p2": SUBSIDY}
    # going without an automatic policy is open only once it was refused
    built, out = settled(tables, ask("p1", "none"))
    assert not built and "open only once investment_subsidy is refused" in out["policy_requests"][0]["why"]


@pytest.mark.parametrize("decision, wanted", [
    (ask("p1", f"{SUBSIDY} + {SUPPORT}", price=1), "may not combine .*; it may have none, investment_subsidy, interest_support"),
    (ask("p1", SUBSIDY), "price is blank, and investment_subsidy is given to the lowest bids"), (ask("p9", SUBSIDY, price=1), "no row with project 'p9'"),
])
def test_an_application_that_cannot_be(decision: Row, wanted: str) -> None:
    tables = case_of(said(SUBSIDY, **SHARE), said(SUPPORT), limits=(limit(SUBSIDY, mw=100),), pairs=((SUBSIDY, SUPPORT),))
    with pytest.raises(ExchangeError, match=wanted):
        settled(tables, decision)


# ── what a selected project keeps, and who has a policy later on ──────────────


def test_a_selected_project_keeps_its_terms_when_its_building_begins_later() -> None:
    tables = case_of(*(said(b) for b in (SUBSIDY, SUPPORT, LOANS)), projects=2)
    tables["RAGNAROK_SimPolicies"][0] |= {"to_year": 2030}
    tables["RAGNAROK_SimBuildLimits"] = [{"applies_to": "all", "kind": "building", "mw": 100}]
    decided = [ask("p1", "none", rank=None), ask("p2", SUBSIDY)]
    got = settle(tables, step(2030, policy="K"), decided)
    first = run(tables | got.tables | {"decisions": got.decisions}, step(2030, policy="K"))
    assert [a["status"] for a in first["state_assets"]] == ["building", "waiting"]
    then = run(tables | got.tables | {k: v for k, v in first.items() if k != "seen"}, step(2031, "2", policy="K"))
    drawn = {r["loan"]: r["drawn"] for r in then["state_loan_payments"] if r["drawn"]}
    # 60 % of a million, and of a million less the subsidy that has ended for everyone else
    assert drawn == pytest.approx({"p1": 100 * 600_000, "p2": 100 * 540_000})


def test_certificates_and_a_carbon_price_reach_a_plant_only_where_it_has_the_policy() -> None:
    tables = case_of(said("rec_income"), said("carbon_price", "automatic"), projects=2)
    tables["RAGNAROK_SimPolicies"] = [rule("K", "rec_price", 40, "currency/MWh"), rule("K", "rec_weight", 1, "-"), rule("K", "rec_payer", "Bank", "actor"),
                                      rule("K", "carbon_price", 30, "currency/t")]
    tables["state_assets"] = [{"asset": p, "project": p, "actor": "Sun", "decided_year": 2030, "status": "running", "component": "generators", "mw": 100} for p in ("p1", "p2")]
    tables["state_awards"] = [{"project": p, "actor": "Sun", "year": 2030, "policy": "K", "combination": c, "mw": 100} for p, c in (("p1", "rec_income + carbon_price"), ("p2", "none"))]
    one, two = (Subject(p, p, "Sun", "entrant", "solar", "N") for p in ("p1", "p2"))
    stood = Subject("old", "", "Sun", "entrant", "solar", "N")
    paid = Certificates(tables, "K")
    assert paid.of(one, 2030) == (40, "Bank") and paid.of(two, 2030) is None and paid.of(stood, 2030) is None
    carbon = [(4, tables["RAGNAROK_SimPolicies"][3])]
    held = [Reach(tables).winner(carbon, s, 2032) is not None for s in (one, two, stood)]
    assert held == [True, False, True]  # a plant nobody asked gets what is automatic, and nothing that is chosen


# ── before a run, and in one ──────────────────────────────────────────────────


@pytest.mark.parametrize("rules, limits, wanted", [
    ([said(SUBSIDY)], [limit(SUBSIDY, cost=1)], "allocation, carry_over, budget_counts of investment_subsidy in K is blank"),
    ([said(SUBSIDY, allocation="bids", carry_over="no")], [limit(SUBSIDY, mw=1)], None),
    ([], [limit(SUBSIDY, mw=1)], "is mandatory, so nobody could be refused"),
    ([said("base_rate", **SHARE)], [limit("base_rate", cost=1)], "what it costs is not known"),
    ([said(SUBSIDY, **SHARE | {"allocation": "priority"})], [limit(SUBSIDY, mw=1)], "priority of p1 is blank"),
])
def test_what_is_missing_is_named_before_a_run(rules: list[Row], limits: list[Row], wanted: str | None) -> None:
    tables = case_of(*rules, limits=tuple(limits), projects=1)
    del tables["RAGNAROK_SimProjects"][0]["priority"]
    found, _ = problems(tables, "K", [2030])
    assert not found if wanted is None else any(wanted in p for p in found), found


@pytest.mark.parametrize("applies", ["automatic", "chosen"])
@pytest.mark.parametrize("block", ["grid_grant", "grid_loan"])
def test_public_money_for_lines_is_nobodys_choice(block: str, applies: str) -> None:
    found, _ = problems(case_of(said(block, applies)), "K", [2030])
    assert any("is for lines" in p and "only be mandatory" in p for p in found), found
    assert not any("is for lines" in p for p in problems(case_of(said(block, "mandatory")), "K", [2030])[0])


def stand_in(tables: Tables, step: Row) -> Tables:
    """A rule of a company: of the combinations it is shown for each project, those with a profit, the best first, with its needed price as the bid."""
    if step["stage"] != "LT" or "policy_options" not in tables:
        return actors(tables, step)
    out = []
    for project in dict.fromkeys(r["project"] for r in tables["policy_options"]):
        good = sorted((r for r in tables["policy_options"] if r["project"] == project and r["available"] == "yes" and r["equity_profit"] > 0), key=lambda r: -r["equity_profit"])
        out += [{"step": step["step"], "actor": r["actor"], "kind": "apply", "subject": project, "quantity": r["mw"], "unit": "MW", "combination": r["combination"], "rank": k,
                 "price": r["needed_price"] if r["needs_bid"] else None} for k, r in enumerate(good, start=1)]
    return {"decisions": out}


SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "example", "policy": "K"}


def example(*rules: Row, limits: tuple[Row, ...] = ()) -> Tables:
    return sheets("uniform", RAGNAROK_SimPolicies=[rule("K", SUBSIDY, 1_500_000, "currency/MW")], **{RULES: list(rules), LIMITS: list(limits)})


def go(tables: Tables, who: Any = stand_in) -> tuple[Simulation, Tables]:
    sim = Simulation(tables, SETTINGS, Parts(who, dispatch, market_ledger.run, run), "t")
    out: Tables = {}
    while not sim.finished:
        for name, rows in sim.advance().results.items():
            out.setdefault(name, []).extend(rows)
    return sim, out


def _full_north(**more: Any) -> Tables:
    """Wind in the north has no room beside the coal, and a subsidy for 50 MW goes to the lowest bid."""
    tables = example(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, mw=50),))
    coal = next(g["p_nom"] for g in tables["generators"] if g["name"] == "coal")
    tables["RAGNAROK_SimBuildLimits"] = [{"kind": "total", "applies_to": "all", "bus": "N", "mw": coal + 20}]
    return tables | more


def test_the_combinations_are_for_the_room_there_is() -> None:
    _, out = go(_full_north(), lambda t, s: {"decisions": []})
    assert {r["project"]: r["buildable_mw"] for r in out["policy_options"] if r["available"] == "yes"} == {"wind_n": 20, "wind_s": 50}
    full = _full_north(RAGNAROK_SimBuildLimits=[{"kind": "total", "applies_to": "all", "bus": "N", "mw": 100}])
    assert {r["project"] for r in go(full, lambda t, s: {"decisions": []})[1]["policy_options"]} == {"wind_s"}


def test_what_has_no_room_gives_its_policy_to_the_next() -> None:
    """The bid of wind_n is the lowest, and its 50 MW never begin: the subsidy is not kept for it, wind_s has it."""
    def who(tables: Tables, step: Row) -> Tables:
        rows = [ask("wind_n", SUBSIDY, price=1), ask("wind_s", SUBSIDY, price=2), ask("wind_s", "none", rank=2)] if step["stage"] == "LT" else []
        return {"decisions": [r | {"step": step["step"], "actor": "Entrant", "quantity": 50} for r in rows]}

    sim, out = go(_full_north(), who)
    assert [(r["project"], r["combination"]) for r in sim.state["tables"]["state_awards"]] == [("wind_s", SUBSIDY)]
    plants = {a["asset"]: a for a in sim.state["tables"]["state_assets"]}
    assert plants["wind_s"]["status"] == "building" and plants["wind_n"]["status"] == "retired" and "20 MW are left" in plants["wind_n"]["note"]
    refused = next(r for r in out["policy_requests"] if r["project"] == "wind_n")
    assert refused["outcome"] == "refused" and "20 MW are left" in refused["why"]
    assert {r["project"] for r in sim.state["tables"]["state_award_costs"]} == {"wind_s"}


def test_lines_are_answered_after_a_limit_was_shared_out() -> None:
    """A subsidy for one project of two and a planned line in the same year: the plants stay as they were shared out, and nothing is begun twice."""
    tables = example(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, mw=50),))
    line = tables["lines"][0]["name"]
    tables["RAGNAROK_SimLines"] = [{"line": line, "actor": "Kepco", "max_mw": 200, "capex": 10, "fixed_cost": 1, "rate": 0.05, "life_years": 20, "lead_years": 1}]
    tables["RAGNAROK_SimGridFinance"] = [{"line": "all", "source": "own", "kind": "own", "share": 1, "rate": 0.05}]
    without, _ = go(tables)
    tables["RAGNAROK_SimLinePlan"] = [{"line": line, "year": 2031, "mw": 30}]
    with_line, out = go(tables)
    built = [[(a["asset"], a["status"], a["mw"]) for a in s.state["tables"]["state_assets"] if a["component"] == "generators"] for s in (without, with_line)]
    assert built[0] == built[1] and any(status == "building" for _, status, _ in built[0])
    assert without.state["tables"]["state_awards"] == with_line.state["tables"]["state_awards"]
    assert [r["mw"] for r in with_line.state["tables"]["state_grid"]] == [30] and sum(d["kind"] == "expand_line" for d in out["decisions"]) == 1


def test_a_company_reads_the_combinations_applies_and_is_built() -> None:
    """Two wind projects of 50 MW, and a subsidy for 50 MW: the one with the lower needed price has it, and the other takes its second choice, which still pays."""
    tables = example(said(SUBSIDY, allocation="bids", carry_over="no"), limits=(limit(SUBSIDY, mw=50),))
    assert not [p for p in check_inputs(tables, SETTINGS)["problems"] if "olicy" in p]
    sim, out = go(tables)
    bids = {r["project"]: r["price"] for r in out["policy_requests"] if r["combination"] == SUBSIDY}
    assert bids["wind_n"] < bids["wind_s"]  # 0.45 against 0.4 of the year
    built = {a["asset"] for a in sim.state["tables"]["state_assets"] if a.get("decided_year") == 2030}
    assert built == {"wind_n", "wind_s"} and {r["project"]: r["combination"] for r in sim.state["tables"]["state_awards"]} == {"wind_n": SUBSIDY, "wind_s": "none"}
    assert result(out, SUBSIDY)["selected_mw"] == 50 and result(out, SUBSIDY)["requested_mw"] == 100
    assert {d["kind"] for d in out["decisions"] if d["step"] == 1} == {"apply"}  # what the company said stays as it said it
    json.dumps(sim.state)


def test_the_daily_market_and_the_ledger_get_what_was_awarded() -> None:
    """They settle certificates and carbon by :class:`Reach`, which reads the awards of the state."""
    got: dict[str, list[Row]] = {}

    def seen_by(name: str, work: Any) -> Any:
        def part(tables: Tables, step: Row) -> Tables:
            got[name] = tables.get("state_awards", [])
            assert tables[RULES]
            return work(tables, step)
        return part

    sim = Simulation(example(said(SUBSIDY)), SETTINGS, Parts(stand_in, seen_by("dispatch", dispatch), seen_by("ledger", market_ledger.run), run), "t")
    while not sim.finished:
        sim.advance()
    assert [{r["project"]: r["combination"] for r in got[n]} for n in ("dispatch", "ledger")] == [{"wind_n": SUBSIDY, "wind_s": SUBSIDY}] * 2


def test_without_these_sheets_or_with_every_policy_mandatory_nothing_changes() -> None:
    build = {"actor": "Entrant", "kind": "build", "subject": "wind_n", "quantity": 50, "unit": "MW"}

    def who(tables: Tables, step: Row) -> Tables:
        assert not {"policy_options", "state_awards", RULES} & set(tables)
        return {"decisions": [build | {"step": step["step"]}]} if step["stage"] == "LT" else actors(tables, step)

    plain = example()
    del plain[RULES], plain[LIMITS]
    a, b = go(plain, who), go(example(said(SUBSIDY, "mandatory"), said("all", "", max_policies=0)), who)
    assert a[1] == b[1] and a[0].state == b[0].state and not {"policy_options", "policy_years"} & set(a[1])


def test_an_application_without_anything_to_choose_is_a_build() -> None:
    """Every policy is mandatory, or none is on: ``apply`` for none gives the assets, loans and days of ``build``, and no award."""
    def who(kind: str) -> Any:
        one = {"actor": "Entrant", "kind": kind, "subject": "wind_n", "quantity": 50, "unit": "MW", **({"combination": "none"} if kind == "apply" else {})}
        return lambda tables, step: {"decisions": [{"step": step["step"], **one}]} if step["stage"] == "LT" else actors(tables, step)

    plain = example()
    off = plain | {"RAGNAROK_SimPolicies": [r | {"active": "no"} for r in plain["RAGNAROK_SimPolicies"]]}
    for tables in (plain, off):
        (applied, out), (built, before) = go(tables, who("apply")), go(tables, who("build"))
        assert applied.state == built.state and out["ledger"] == before["ledger"] and not applied.state["tables"]["state_awards"]
        assert [(r["project"], r["combination"], r["outcome"]) for r in out["policy_requests"]] == [("wind_n", "none", "selected")]


def test_a_company_with_a_rule_for_apply_is_always_shown_its_combinations() -> None:
    shown: list[Tables] = []

    def who(tables: Tables, step: Row) -> Tables:
        if step["stage"] == "LT":
            shown.append(tables)
        return stand_in(tables, step)

    tables = example()
    tables["RAGNAROK_SimRules"] = [r for r in tables["RAGNAROK_SimRules"] if (r["applies_to"], r["decision"]) != ("Entrant", "build")]
    go(tables, who)
    assert "policy_options" not in shown.pop()
    tables["RAGNAROK_SimRules"].append({"applies_to": "Entrant", "stage": "LT", "decision": "apply", "rule": "r"})
    sim, out = go(tables, who)
    assert {(r["project"], r["combination"]) for r in shown[0]["policy_options"]} == {("wind_n", "none"), ("wind_s", "none")}
    assert {a["asset"] for a in sim.state["tables"]["state_assets"] if a.get("decided_year") == 2030} == {"wind_n", "wind_s"} and len(out["policy_options"]) == 2


# ── stating the rules, and showing them ───────────────────────────────────────


def test_rules_are_stated_changed_and_cleared_as_edits_of_their_sheets() -> None:
    tables = case_of(projects=1)
    del tables[RULES], tables[PAIRS], tables[LIMITS]
    assert not view.policies(tables, "K", 2030)["rules"]["active"]
    tables = choose(tables, "rules", policy="K", block=SUBSIDY, applies="chosen")
    tables = choose(tables, "rules", policy="K", block="policy_loan_rate", applies="automatic", max_policies=2)
    assert tables[RULES] == [{"policy": "K", "block": SUBSIDY, "applies": "chosen"},
                             {"policy": "K", "block": "all", "max_policies": 2}, {"policy": "K", "block": LOANS, "applies": "automatic"}]
    tables = choose(tables, "pair", policy="K", first=SUBSIDY, second=LOANS, together="no")
    tables = choose(tables, "limit", policy="K", block=SUBSIDY, cost="5000000", mw=10)
    tables = choose(tables, "limit", policy="K", block=SUBSIDY, year=2031, mwh=7)
    shown = view.policies(tables, "K", 2030)["rules"]
    assert shown["active"] and shown["max_policies"] == 2 and [set(p) for p in shown["forbidden"]] == [{SUBSIDY, LOANS}]
    one = next(b for b in shown["blocks"] if b["block"] == SUBSIDY)
    assert one["limits"] == [{"year": None, "cost": 5e6, "mw": 10, "mwh": None, "projects": None}, {"year": 2031, "cost": None, "mw": None, "mwh": 7, "projects": None}]
    assert any("allocation, carry_over, budget_counts of investment_subsidy" in p for p in shown["problems"])
    for given in ({"allocation": "bids"}, {"carry_over": "yes"}, {"budget_counts": "spending"}):
        tables = choose(tables, "rules", policy="K", block=SUBSIDY, **given)
    assert not view.policies(tables, "K", 2030)["rules"]["problems"]
    tables = choose(tables, "order", policy="K", order=[LOANS])
    assert rules_of(tables, "K").order[:2] == [LOANS, SUBSIDY]
    # back to what holds without the sheets
    tables = choose(tables, "pair", policy="K", first=LOANS, second=SUBSIDY, together="yes")
    tables = choose(tables, "limit", policy="K", block=SUBSIDY, cost="")
    assert tables[LIMITS][0]["cost"] is None and tables[LIMITS][0]["mw"] == 10
    tables = choose(choose(tables, "limit", policy="K", block=SUBSIDY, remove=True), "limit", policy="K", block=SUBSIDY, year=2031, remove=True)
    assert tables[PAIRS] == [] and tables[LIMITS] == []


def test_a_set_takes_its_rules_along() -> None:
    tables = case_of(said(SUBSIDY), limits=(limit(SUBSIDY, mw=1),), pairs=((SUBSIDY, SUPPORT),))
    two = choose(tables, "copy", policy="K", new_name="L")
    assert all([r["policy"] for r in two[s]] == ["K", "L"] for s in (RULES, PAIRS, LIMITS))
    assert all([r["policy"] for r in choose(two, "rename", policy="L", new_name="M")[s]] == ["K", "M"] for s in (RULES, PAIRS, LIMITS))
    assert all(choose(two, "delete", policy="L")[s] == tables[s] for s in (RULES, PAIRS, LIMITS))


@pytest.mark.parametrize("kind, given, wanted", [
    ("rules", {"block": SUBSIDY, "applies": "maybe"}, "it can be mandatory, automatic, chosen"), ("rules", {"block": "x", "applies": "chosen"}, "'x' is no policy"),
    ("rules", {"max_policies": 1.5}, "must be a whole number"), ("rules", {"block": SUBSIDY}, "state applies"), ("pair", {"first": SUBSIDY, "second": SUBSIDY, "together": "no"}, "are both"),
    ("limit", {"block": SUBSIDY, "mw": -1}, "at least 0"), ("limit", {"block": SUBSIDY, "remove": True}, "to remove"), ("order", {"order": []}, "name the policies"),
    ("rules", {"policy": "Z", "block": SUBSIDY, "applies": "chosen"}, "there is no policy set 'Z'"),
])
def test_a_choice_that_does_not_fit_is_refused(kind: str, given: dict[str, Any], wanted: str) -> None:
    with pytest.raises(ExchangeError, match=wanted):
        edit.KIND[kind](case_of(projects=1), {"policy": "K"} | given)


def test_the_address_of_the_combinations() -> None:
    tables = case_of(said(SUBSIDY), projects=1)
    body = {"sessionId": "none", "sheets": tables, "project": "p1", "policy": "K", "year": 2030}
    api = TestClient(app)
    assert api.post("/api/market/policies/options", json=body).json() == json.loads(json.dumps(describe(tables, "p1", 2030, "K")))
    refused = api.post("/api/market/policies/options", json=body | {"project": "p9"})
    assert refused.status_code == 422 and "p9" in refused.json()["detail"]
    assert "state the year" in api.post("/api/market/policies/options", json=body | {"year": None}).json()["detail"]


def test_a_stored_run_gives_the_results_of_its_policies_and_an_older_file_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp.tools.policy import market_policies as tools

    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    tables = example(said(SUBSIDY, allocation="bids", carry_over="no"), limits=(limit(SUBSIDY, mw=50),))
    sim = Simulation(tables, SETTINGS, Parts(stand_in, dispatch, market_ledger.run, run), "t")
    store, before = RunStore.create("r", tables, {"title": "r", "session": "t", "settings": SETTINGS, "steps": 0}), sim.state
    store.save(sim.advance(), before, sim.state, 0.0)

    class Client:
        async def get_market_table(self, _run: str, table: str, where: dict[str, Any], since: Any, until: Any, offset: int, limit: int | None) -> Any:
            return store.page(table, offset=offset, limit=limit or 100, where={k: str(v) for k, v in where.items()})

    monkeypatch.setattr(tools, "get_client", Client)
    found = asyncio.run(tools.get_policy_results("r", 2030, SUBSIDY))
    assert [(r["requested_mw"], r["selected_mw"], r["limited_by"]) for r in found["years"]] == [(100, 50, "mw")] and found["requests"]["total"] == 4
    # a run of before: no such tables, and decisions without the new columns
    with closing(sqlite3.connect(run_path("r"))) as db, db:
        for name in ("policy_options", "policy_years", "policy_requests"):
            db.execute(f"DROP TABLE {name}")
        db.execute("ALTER TABLE decisions DROP COLUMN combination")
    assert asyncio.run(tools.get_policy_results("r"))["years"] == []
    assert store.page("decisions", 0, 9, {"combination": ""})["rows"][0]["combination"] is None and store.page("decisions", 0, 9, {"combination": "none"})["total"] == 0
    before = sim.state
    store.save(sim.advance(), before, sim.state, 0.0)  # and it goes on
    store.save(replace(sim.advance(), results={"policy_years": [{"step": 3, "year": 2030, "block": SUBSIDY}]}), sim.state, sim.state, 0.0)
    assert asyncio.run(tools.get_policy_results("r"))["years"][0]["block"] == SUBSIDY


def test_options_of_equal_terms_are_found_in_one_history() -> None:
    tables = case_of(said(SUBSIDY), projects=1)
    case = Case(tables, rows_of(tables, "RAGNAROK_SimProjects")[0], "Sun", "entrant", 2030, "K")
    found = options(rules_of(tables, "K"), case, History(tables), "2030-01-01")
    assert [o.combination for o in found] == [set(), {SUBSIDY}] and replace(found[0], finance=None).why is None
