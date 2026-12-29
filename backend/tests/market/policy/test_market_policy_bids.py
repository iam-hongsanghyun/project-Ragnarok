"""What a project selected by an auction is paid: the stated value, its own bid or the bid of the last one, the same number everywhere. Every number is worked out by hand beside it."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.market.market.companies import market_ledger
from backend.market.market.companies.project_finance import run
from backend.market.policy.support.market_policies import edit, view
from backend.market.policy.support.policy_choice import describe, problems, settle
from backend.market.policy.support.policy_choice.allocate import Request, Wish, allocate
from backend.tests._market_example import day_step, day_tables, sheets
from backend.tests.market.market.test_market_project_finance import rule, step
from backend.tests.market.policy import test_market_policy_choice as choice
from backend.tests.market.policy.test_market_policies import choose
from backend.tests.market.policy.test_market_policy_choice import (
    LIMITS,
    LOANS,
    RULES,
    SHARE,
    SUBSIDY,
    SUPPORT,
    ask,
    case_of,
    limit,
    result,
    said,
    settled,
)

CONTRACT, REC = "long_contract", "rec_income"
#: What a contract at one currency/MWh above the market costs for 100 MW over 20 years: 0.2 x 8760 h x 100 MW x 20.
PER_PRICE = 0.2 * 8760 * 100 * 20


def grants(pays: str | None, budget: float, *bids: float, **more: Any) -> tuple[dict[str, float], Tables]:
    """Projects of 100 MW that bid for a grant per MW; 100 000 is stated. The budget counts the whole commitment."""
    tables = case_of(said(SUBSIDY, **SHARE, pays=pays, **more), limits=(limit(SUBSIDY, cost=budget),))
    return settled(tables, *(ask(f"p{i}", SUBSIDY, price=b) for i, b in enumerate(bids, start=1)))


def auction(*rules: Row, limits: tuple[Row, ...] = (), stated: float = 95, **finance: Any) -> Tables:
    """A contract for difference of 20 years for whoever is selected, beside a market at 70 currency/MWh."""
    tables = case_of(*rules, limits=limits, **finance)
    tables["RAGNAROK_SimPolicies"].append(rule("K", CONTRACT, "auction", "contract"))
    tables["RAGNAROK_SimContracts"] = [{"contract": "auction", "kind": "cfd", "seller": "entrant", "buyer": "Bank", "price": stated, "price_unit": "currency/MWh", "years": 20}]
    return tables


def paid(out: Tables) -> dict[str, float | None]:
    return {r["project"]: r.get("paid") for r in out["state_awards"]}


# ── who is selected, and what it is paid ──────────────────────────────────────


@pytest.mark.parametrize("pays, budget, wanted, cost", [
    # 100 000 for each: 10 million a project
    (None, 15e6, {"p1": None}, 10e6), ("stated", 20e6, {"p1": None, "p2": None}, 20e6),
    # 6 + 8 = 14, and 9 more do not fit; with 23 all do
    ("own_bid", 15e6, {"p1": 60_000, "p2": 80_000}, 14e6), ("own_bid", 23e6, {"p1": 60_000, "p2": 80_000, "p3": 90_000}, 23e6),
    # the second raises the price of the first: 2 x 8 = 16 does not fit in 15 and fits in 16; the third makes 3 x 9 = 27 of it
    ("last_bid", 15e6, {"p1": 60_000}, 6e6), ("last_bid", 16e6, {"p1": 80_000, "p2": 80_000}, 16e6), ("last_bid", 26e6, {"p1": 80_000, "p2": 80_000}, 16e6),
    ("last_bid", 27e6, {"p1": 90_000, "p2": 90_000, "p3": 90_000}, 27e6),
])
def test_a_budget_is_shared_out_at_what_is_paid(pays: str | None, budget: float, wanted: dict[str, float], cost: float) -> None:
    built, out = grants(pays, budget, 60_000, 80_000, 90_000)
    assert set(built) == set(wanted) and paid(out) == pytest.approx(wanted)
    row = result(out, SUBSIDY)
    assert row["cost"] == pytest.approx(cost) and sum(r["cost"] for r in out["state_award_costs"] if r["block"] == SUBSIDY) == pytest.approx(cost)
    if pays in (None, "stated"):
        assert "paid" not in row and all("paid" not in r for r in out["policy_requests"])
    else:
        assert row["paid"] == pytest.approx(cost / 100 / len(built)) and row["paid_unit"] == "currency/MW"  # the mean by MW
        assert {r["project"]: r["paid"] for r in out["policy_requests"] if r["outcome"] == "selected"} == pytest.approx(wanted)


@pytest.mark.parametrize("pays, budget, wanted", [
    # a contract at 80, 90, 100 pays 10, 20, 30 above the market of 70, the stated one at 95 pays 25
    ("stated", 30, {"p1": None}), ("own_bid", 30, {"p1": 80, "p2": 90}), ("last_bid", 30, {"p1": 80}), ("last_bid", 40, {"p1": 90, "p2": 90}), ("last_bid", 90, {"p1": 100, "p2": 100, "p3": 100}),
])
def test_a_contract_price_by_auction_and_its_cost_above_the_market(pays: str, budget: float, wanted: dict[str, float]) -> None:
    tables = auction(said(CONTRACT, **SHARE, pays=pays), limits=(limit(CONTRACT, cost=budget * PER_PRICE),))
    built, out = settled(tables, *(ask(f"p{i}", CONTRACT, price=b) for i, b in ((1, 80), (2, 90), (3, 100))))
    assert set(built) == set(wanted) and paid(out) == pytest.approx(wanted)
    above = sum((95 if p is None else p) - 70 for p in wanted.values())
    assert result(out, CONTRACT)["cost"] == pytest.approx(above * PER_PRICE)


def test_the_price_of_all_under_a_limit_in_mw_and_one_that_does_not_fit() -> None:
    tables = auction(said(CONTRACT, **SHARE, pays="last_bid"), limits=(limit(CONTRACT, mw=150),))
    # 80 takes 100 MW, 85 wants 100 and does not fit, 90 wants 50 and fits: it is the last, so both are paid 90
    built, out = settled(tables, ask("p1", CONTRACT, price=80), ask("p2", CONTRACT, price=85), ask("p3", CONTRACT, 50, price=90))
    assert built == {"p1": 100, "p3": 50} and paid(out) == {"p1": 90, "p3": 90}


def test_the_highest_bid_allowed_refuses_whatever_is_left() -> None:
    built, out = grants("own_bid", 1e9, 60_000, 80_000, 90_000, highest_bid=80_000)
    assert built == {"p1": 100, "p2": 100}
    assert [r["why"] for r in out["policy_requests"] if r["outcome"] == "refused"] == [f"{SUBSIDY}: the bid of 90000 is above the highest allowed, 80000"]
    # it holds as well where bids only set the order, and the company goes on to its next choice
    tables = case_of(said(SUBSIDY, **SHARE, highest_bid=50), said(SUPPORT), limits=(limit(SUBSIDY, mw=300),))
    _, out = settled(tables, ask("p1", SUBSIDY, price=51, rank=1), ask("p1", SUPPORT, rank=2), ask("p2", SUBSIDY, price=50))
    assert {r["project"]: r["combination"] for r in out["state_awards"]} == {"p1": SUPPORT, "p2": SUBSIDY}


def test_a_grant_is_never_more_than_what_it_is_for() -> None:
    """Investment and connection are a million per MW. A bid above that cannot be paid, and with one price it cannot be the price of a cheaper project either."""
    built, out = grants("own_bid", 1e9, 60_000, 1_200_000)
    assert built == {"p1": 100} and "more than the investment of 1e+06" in next(r["why"] for r in out["policy_requests"] if r["outcome"] == "refused")
    tables = case_of(said(SUBSIDY, **SHARE, pays="last_bid"), limits=(limit(SUBSIDY, mw=300),), projects=2)
    tables["RAGNAROK_SimProjects"][1]["capex"] = 1_900_000
    built, out = settled(tables, ask("p1", SUBSIDY, price=60_000), ask("p2", SUBSIDY, price=1_200_000))
    assert built == {"p1": 100} and paid(out) == {"p1": 60_000}
    assert "would be the price of all" in next(r["why"] for r in out["policy_requests"] if r["outcome"] == "refused")


def test_one_price_goes_down_again_when_the_last_one_leaves() -> None:
    """Numbers only. The bid of 9 fits in a, but b refuses it; so 5 stays the price, at which the first uses 5 of the cap."""
    cost, other = ("a", "cost", 2030), ("b", "mw", 2030)

    def wish(blocks: str, bid: float) -> Wish:
        more = {other: 1.0} if "b" in blocks else {}
        return Wish(frozenset(blocks), 1, {cost: bid, **more}, price=bid, at=lambda p: {cost: p, **more})

    first, second = Request([wish("a", 5)]), Request([wish("ab", 9)])
    for room, wanted in ((0, [[("selected", 5)], [("refused", None)]]), (1, [[("selected", 9)], [("selected", 9)]])):
        out = allocate([first, second], {cost: 18, other: room}, {"a": "bids", "b": "pro_rata"}, 2030, ["a"])
        assert [[(t.outcome, t.paid) for t in tried] for tried in out] == wanted
    # 17 does not hold two at 9
    assert [t[0].outcome for t in allocate([first, second], {cost: 17, other: 1}, {"a": "bids", "b": "pro_rata"}, 2030, ["a"])] == ["selected", "refused"]


# ── the same number everywhere, for the whole term ────────────────────────────


def test_the_finance_is_that_of_a_policy_that_states_what_is_paid() -> None:
    """p1 bids 80 and is paid 90. The loan, the profit and the cost are those of a contract that states 90."""
    tables = auction(said(CONTRACT, **SHARE, pays="last_bid"), limits=(limit(CONTRACT, mw=200),), dscr=1.6)
    stating = auction(said(CONTRACT), stated=90, dscr=1.6)
    got = settle(tables, step(2030, policy="K"), [ask("p1", CONTRACT, price=80), ask("p2", CONTRACT, price=90)])
    want = settle(stating, step(2030, policy="K"), [ask("p1", CONTRACT), ask("p2", CONTRACT)])
    assert got.tables["state_award_costs"] == want.tables["state_award_costs"]
    built = [run(t | s.tables | {"decisions": s.decisions}, step(2030, policy="K")) for t, s in ((tables, got), (stating, want))]
    assert built[0]["state_loans"] and built[0]["state_loans"] == built[1]["state_loans"] and built[0]["state_loan_payments"] == built[1]["state_loan_payments"]
    # at the bid of 80 the loan would be smaller, so it is not the bid that was used
    at_80 = run(auction(said(CONTRACT), stated=80, dscr=1.6) | want.tables | {"decisions": want.decisions}, step(2030, policy="K"))
    assert at_80["state_loan_payments"] != built[0]["state_loan_payments"]


def test_a_grant_that_was_bid_is_what_the_project_need_not_invest_also_when_it_begins_later() -> None:
    """60 % of a million less the grant is lent. The rule is changed after the award, and the award stays."""
    tables = case_of(said(SUBSIDY, **SHARE, pays="own_bid"), said(SUPPORT), said(LOANS), limits=(limit(SUBSIDY, mw=200),), projects=2)
    tables["RAGNAROK_SimBuildLimits"] = [{"applies_to": "all", "kind": "building", "mw": 100}]
    got = settle(tables, step(2030, policy="K"), [ask("p1", SUBSIDY, price=50_000), ask("p2", SUBSIDY, price=80_000)])
    first = run(tables | got.tables | {"decisions": got.decisions}, step(2030, policy="K"))
    tables[RULES][0]["pays"] = "stated"
    then = run(tables | got.tables | {k: v for k, v in first.items() if k != "seen"}, step(2031, "2", policy="K"))
    drawn = {r["loan"]: r["drawn"] for r in then["state_loan_payments"] if r["drawn"]}
    assert drawn == pytest.approx({"p1": 100 * 0.6 * 950_000, "p2": 100 * 0.6 * 920_000})


def coal(block: str, value: float, unit: str) -> Tables:
    """A day on which coal sells 200 MW for 24 hours at 40 and 80, built by a decision of 2028 that won ``value``."""
    tables = day_tables("uniform", 1)
    tables["state_assets"][0].update(project="coal_project", decided_year=2028, online_year=2029)
    tables["RAGNAROK_SimProjects"].append({**tables["RAGNAROK_SimProjects"][0], "project": "coal_project"})
    tables[RULES] = [{"policy": "p", "block": block, "applies": "chosen"}]
    tables["state_awards"] = [{"project": "coal_project", "actor": "GenA", "year": 2028, "policy": "p", "combination": block, "mw": 300, "paid_policy": block, "paid": value, "paid_unit": unit}]
    return tables


def amounts(tables: Tables, reason: str) -> dict[str, float]:
    """What the seller gets."""
    rows = run_part("market_ledger", market_ledger.run, tables, day_step(1, policy="p"))["ledger"]
    return {r["subject"]: r["amount"] * (1 if r["receiver"] == "GenA" else -1) for r in rows if r["reason"] == reason}


@pytest.mark.parametrize("kind, wanted", [("cfd", 200 * 12 * ((55 - 40) + (55 - 80))), ("ppa", 200 * 24 * 55)])
def test_the_day_is_settled_at_the_price_of_the_award(kind: str, wanted: float) -> None:
    tables = coal(CONTRACT, 55, "currency/MWh")
    tables["RAGNAROK_SimContracts"].append({"contract": "c", "kind": kind, "seller": "generator", "buyer": "Kepco", "price": 50, "price_unit": "currency/MWh"})
    tables["RAGNAROK_SimPolicies"] = [{"policy": "p", "instrument": CONTRACT, "applies_to": "coal_project", "value": "c", "unit": "contract"}]
    assert amounts(tables, kind) == pytest.approx({"c": wanted})


def test_a_ppa_that_is_settled_by_month_has_the_price_of_the_award() -> None:
    tables = coal(CONTRACT, 55, "currency/MWh")
    tables["RAGNAROK_SimContracts"].append({"contract": "c", "kind": "ppa", "seller": "GenA", "buyer": "Kepco", "price": 50, "price_unit": "currency/MWh",
                                            "settlement": "month", "quantity": 200, "quantity_unit": "MW", "quantity_form": "as_produced", "take_or_pay": 0.9, "untaken": "seller"})
    tables["RAGNAROK_SimPolicies"] = [{"policy": "p", "instrument": CONTRACT, "applies_to": "coal_project", "value": "c", "unit": "contract"}]
    out = run_part("market_ledger", market_ledger.run, tables, day_step(1, policy="p"))
    assert {round(r["amount"] / r["quantity"], 9) for r in out["ledger"] if r["reason"] == "ppa"} == {55}


def test_the_certificates_of_the_day_have_the_price_of_the_award() -> None:
    tables = coal(REC, 25, "currency/MWh")
    tables["RAGNAROK_SimPolicies"] = [{"policy": "p", "instrument": i, "applies_to": "coal_project", "value": v, "unit": u}
                                      for i, v, u in (("rec_price", 20, "currency/MWh"), ("rec_weight", 1.5, "-"), ("rec_payer", "Kepco", "actor"))]
    assert amounts(tables, "certificates") == pytest.approx({"coal": 200 * 24 * 25 * 1.5})


def test_two_plants_of_one_contract_each_have_their_own_price() -> None:
    tables = coal(CONTRACT, 55, "currency/MWh")
    tables["RAGNAROK_SimContracts"].append({"contract": "c", "kind": "ppa", "seller": "generator", "buyer": "Kepco", "price": 50, "price_unit": "currency/MWh"})
    tables["RAGNAROK_SimPolicies"] = [{"policy": "p", "instrument": CONTRACT, "applies_to": "all", "value": "c", "unit": "contract"}]
    other = next(a for a in tables["state_assets"] if a["asset"] != "coal" and a["actor"] == "GenA")
    other.update(decided_year=2027, online_year=2028)
    tables["state_awards"].append(tables["state_awards"][0] | {"project": other["asset"], "year": 2027, "paid": 90})
    for r in tables["dispatch"]:  # it sells 30 MW in the dear hours
        if r["asset"] == other["asset"]:
            r["mw"] = r["market_mw"] = 30 if float(r["mw"]) or "12:00" in str(r["snapshot"]) else 0
    sold = sum(12 * r["mw"] for r in tables["dispatch"] if r["asset"] == other["asset"])
    assert sold and amounts(tables, "ppa") == pytest.approx({"c": 200 * 24 * 55 + sold * 90})


def test_a_run_pays_the_winners_one_price_from_the_award_to_the_day() -> None:
    """Two wind projects bid their needed price for a contract. Both have the higher one, and what they earn in the day is that times what they sell."""
    contracts = [*sheets()["RAGNAROK_SimContracts"], {"contract": "auction", "kind": "cfd", "seller": "all", "buyer": "Kepco", "price": 1, "price_unit": "currency/MWh"}]
    tables = sheets("uniform", RAGNAROK_SimPolicies=[rule("K", CONTRACT, "auction", "contract")], RAGNAROK_SimContracts=contracts,
                    **{RULES: [said(CONTRACT, allocation="bids", carry_over="no", pays="last_bid")], LIMITS: [limit(CONTRACT, 2030, mw=100)]})
    tables["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    shown: dict[str, float] = {}

    def who(given: Tables, now: Row) -> Tables:
        first = now["stage"] == "LT" and str(now["start"]).startswith("2030")
        rows = [r for r in given["policy_options"] if r["combination"] == CONTRACT] if first else []
        shown.update({r["project"]: r["needed_price"] for r in rows})
        # nobody else decides anything
        return {"decisions": [ask(r["project"], CONTRACT, r["mw"], price=r["needed_price"]) | {"step": now["step"], "actor": r["actor"]} for r in rows]}

    done: list[Any] = []

    def history(first: int, last: int) -> Tables:
        days = [d for d in done if d.entry.stage == "ST" and first <= d.entry.year <= last]
        return {t: [r for d in days for r in d.results[t]] for t in ("prices", "dispatch")} | {
            "step": [{"step": d.entry.number, "stage": "ST", "start": d.entry.start, "end": d.entry.end, "weight": d.entry.weight, "run": "t", "seed": 1} for d in days]}

    settings = choice.SETTINGS | {"toYear": 2032, "seriesYear": 2030, "actors": "table"}
    sim = choice.Simulation(tables, settings, choice.Parts(who, choice.dispatch, market_ledger.run, run), "t", history=history)
    while not sim.finished:
        done.append(sim.advance())
    ledger = [r for d in done for r in d.results.get("ledger", [])]
    price = max(shown.values())
    assert len(shown) == 2 and paid({"state_awards": sim.state["tables"]["state_awards"]}) == {p: price for p in shown}
    mwh = sum(r["quantity"] for r in ledger if r["reason"] == "cfd")
    earned = sum(r["amount"] * (1 if r["payer"] == "Kepco" else -1) for r in ledger if r["reason"] == "cfd") + sum(
        r["amount"] for r in ledger if r["reason"] == "energy" and r["subject"] in shown)
    assert mwh > 0 and earned == pytest.approx(price * mwh)


# ── what the setting is for ───────────────────────────────────────────────────


def share_of_cost(tables: Tables) -> None:
    tables["RAGNAROK_SimPolicies"][0] |= {"value": 0.1, "unit": "0-1"}


@pytest.mark.parametrize("rules, change, wanted", [
    ([said(SUPPORT, **SHARE, pays="own_bid")], None, "a bid has no meaning for it: it states a rate, a share or terms of a loan"),
    ([said(LOANS, **SHARE, pays="last_bid")], None, "What can be paid by a bid: investment_subsidy, public_connection, long_contract, rec_income"),
    ([said(SUBSIDY, **SHARE | {"allocation": "pro_rata"}, pays="own_bid")], None, "nobody bids for it"),
    ([said(SUBSIDY, "mandatory", **SHARE, pays="own_bid")], None, "nobody bids for it"),
    ([said(SUBSIDY, **SHARE | {"allocation": "priority"}, highest_bid=5)], None, "has a highest bid, but nobody bids for it"),
    ([said(SUBSIDY, **SHARE, pays="own_bid")], share_of_cost, "unit of investment_subsidy is 0-1, and investment_subsidy is paid by a bid. A bid is an amount of money, in currency/MW"),
    ([said(SUBSIDY, **SHARE, pays="own_bid"), said(SUPPORT, **SHARE)], None, "both take bids"),
    ([said(SUBSIDY, **SHARE, pays="own_bid"), said(SUPPORT, **SHARE), said("all", "", max_policies=1)], None, None),
    # where bids only set the order, one that is money and one that is a needed price are not one number; two needed prices are
    ([said(SUBSIDY, **SHARE), said(SUPPORT, **SHARE)], None, "both take bids, in currency/MW and currency/MWh"), ([said(LOANS, **SHARE), said(SUPPORT, **SHARE)], None, None), ([said(SUBSIDY, **SHARE, pays="own_bid")], None, None),
])
def test_where_a_bid_has_no_meaning_the_setting_is_refused(rules: list[Row], change: Any, wanted: str | None) -> None:
    tables = case_of(*rules, limits=tuple(limit(r["block"], mw=100) for r in rules if r["block"] != "all"), projects=1)
    if change:
        change(tables)
    found, _ = problems(tables, "K", [2030])
    assert not found if wanted is None else any(wanted in p for p in found), found
    if wanted and rules[0]["applies"] != "mandatory":
        with pytest.raises(ExchangeError):
            settle(tables, step(2030, policy="K"), [])


def test_contracts_in_different_units_cannot_be_compared_and_a_bid_is_no_less_than_the_least() -> None:
    tables = auction(said(CONTRACT, **SHARE, pays="own_bid"), limits=(limit(CONTRACT, mw=100),), projects=1)
    tables["RAGNAROK_SimContracts"].append({**tables["RAGNAROK_SimContracts"][0], "contract": "ready", "kind": "capacity", "price_unit": "currency/MW/year"})
    tables["RAGNAROK_SimPolicies"].append(rule("K", CONTRACT, "ready", "contract", "solar"))
    assert any("cannot be compared" in p for p in problems(tables, "K", [2030])[0])
    with pytest.raises(ExchangeError, match="price is -1, the bid of Sun for investment_subsidy; it must be at least 0 currency/MW"):
        grants("own_bid", 1e9, -1)


def test_a_payment_is_stated_and_cleared_and_shown() -> None:
    tables = case_of(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, cost=1),), projects=1)

    def shown() -> Row:
        return next(b for b in view.policies(tables, "K", 2030)["rules"]["blocks"] if b["block"] == SUBSIDY)

    assert (shown()["pays"], shown()["highest_bid"], shown()["can_bid"], shown()["bid_unit"]) == ("stated", None, True, "currency/MW")
    tables = choose(tables, "rules", policy="K", block=SUBSIDY, pays="last_bid", highest_bid="80000")
    assert (tables[RULES][0]["pays"], tables[RULES][0]["highest_bid"]) == ("last_bid", 80_000) and shown()["pays"] == "last_bid"
    tables = choose(tables, "rules", policy="K", block=SUBSIDY, pays="", highest_bid="")
    assert (shown()["pays"], shown()["highest_bid"]) == ("stated", None)
    for given, wanted in (({"block": SUPPORT, "pays": "own_bid"}, "a bid has no meaning for interest_support"), ({"block": SUBSIDY, "pays": "x"}, "stated, own_bid, last_bid"),
                          ({"block": SUBSIDY, "highest_bid": "y"}, "highest_bid is 'y'")):
        with pytest.raises(ExchangeError, match=wanted):
            edit.KIND["rules"](tables, {"policy": "K"} | given)


def test_what_a_company_is_shown_has_the_stated_value_and_says_where_a_bid_is_needed() -> None:
    tables = case_of(said(SUBSIDY, **SHARE), limits=(limit(SUBSIDY, mw=1),), projects=1)
    before = describe(tables, "p1", 2030, "K")
    tables[RULES][0]["pays"] = "last_bid"
    now = describe(tables, "p1", 2030, "K")
    told = ("pays", "break_even_profit", "profit_per_bid_unit", "bid_profit_linear")  # what is paid is said beside it
    assert [{k: v for k, v in r.items() if k not in told} for r in now["options"]] == [{k: v for k, v in r.items() if k not in told} for r in before["options"]]
    assert before["bid_points"] == [] and now["bid_points"] and [r["needs_bid"] for r in before["options"]] == [None, SUBSIDY]
