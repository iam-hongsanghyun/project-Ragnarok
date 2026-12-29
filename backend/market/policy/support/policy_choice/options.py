"""The combinations of policies a project may have, each worked out with the finance of the project.

``ppa`` is a policy like the others, but its contracts have to be found first (:mod:`.partners`). The finance then values them as any other contract, so one MWh is
sold once. What a company is shown is the first look: the contracts the project would sign if no other project of the year wanted the same buyers.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.market.companies.project_finance.cashflow import CashFlow
from backend.market.market.companies.project_finance.inputs import Case
from backend.market.market.companies.project_finance.outlook import History
from backend.market.market.companies.project_finance.project import Finance

from ..obligations import expected_price
from ..policy_bids import Paid, stated_value, with_paid
from ..policy_reach import Reach
from ..policy_rules import (
    MATCHED,
    STATED,
    PolicyRules,
    name_combination,
)
from .bid_profit import Point, bid_points
from .break_even import Bid, break_even
from .outlay import most_payable
from .partners import Match, Matcher, Want, find_partners

present_value = use("discounting.present_value")
ExchangeError = use("exchange.ExchangeError")
NoAnswer = use("project_finance.NoAnswer")
CONTRACTS = use("project_finance.CONTRACTS")
TooMuch = use("project_finance.TooMuch")
check_inputs = use("project_finance.check_inputs")
NoPrice = use("project_finance.NoPrice")
cases = use("project_finance.cases")
work_out = use("project_finance.work_out")
LoanTermsError = use("project_finance.LoanTermsError")


@dataclass(frozen=True)
class Option:
    """One combination and its finance; without one, why it cannot be had."""

    combination: frozenset[str]
    refused: frozenset[str] = frozenset()
    finance: Finance | None = None
    match: Match | None = None
    why: str | None = None
    #: For a combination that needs a bid: the one at which the equity earns just its required return.
    bid: Bid | None = None
    #: What the project earns when it is paid a bid, from that one upwards.
    points: tuple[Point, ...] = ()
    #: Why its expected price, and with it its profit, is not known; its needed price is.
    no_price: str | None = None


def allowed(rules: PolicyRules, case: Case) -> list[tuple[frozenset[str], frozenset[str]]]:
    """``(refused, combination)`` for every combination the project may have in the year: see :meth:`PolicyRules.after_refusals`."""
    return rules.after_refusals(Reach(case.tables).there(case.policy, case.subject(), case.year))


def _worth(option: Option) -> float | None:
    """Worth of the equity on the start-up day at the expected prices (currency/MW)."""
    f = option.finance
    return None if f is None or f.at_expected is None else f.at_expected.npv_equity


def without_partner(case: Case, history: History, date: str) -> float:
    """Worth of the equity in the best way to sell without a ppa that the project may have (currency/MW on the start-up day): what the seller gives up by signing one.

    The bid of a combination that is paid by one is not made yet, so it counts with ``fallback_worth`` of its policy where that is stated, and else for nothing: at the
    break-even bid the equity earns no more than its return. 0 where there is no other way.
    """
    case = replace(case, tables=history.tables, taken=None, selected=None)

    def best() -> float:
        rules = Reach(case.tables).rules(case.policy)
        ways = list(dict.fromkeys(c for refused, c in allowed(rules, case) if refused <= set(MATCHED) and not c & set(MATCHED)))
        bid = {c: next((rules.rules[b] for b in sorted(c) if rules.rules[b].pays != STATED), None) for c in ways}
        said = [r.fallback for r in bid.values() if r is not None and r.fallback is not None]
        return max([w for c in ways if bid[c] is None and (w := _worth(_plain(case, history, date, c))) is not None] + said, default=0.0)

    return history.once(("without ppa", case.name, case.actor, case.year, case.policy, case.size, date), best)


def _plain(case: Case, history: History, date: str, combination: frozenset[str]) -> Option:
    """A combination without a ppa at the stated values, worked out once for a size."""
    return history.once(("option", case.name, case.actor, case.year, case.policy, case.size, date, combination), lambda: evaluate(case, history, date, combination))


def evaluate(case: Case, history: History, date: str, combination: frozenset[str], matcher: Matcher | None = find_partners, paid: Paid | None = None,
             match: Match | None = None, signed: tuple[Row, ...] = ()) -> Option:
    """The finance of the project with the mandatory policies and these ones.

    Args:
        case: The project, its actor, size and policy set.
        history: Of the tables before the decisions of the year.
        date: Day of the decision.
        combination: The policies besides the mandatory ones.
        matcher: Finds the contracts of ``ppa``.
        paid: What one policy pays by a bid, in place of its stated value.
        match: The contracts that were found already; blank: they are looked for, for this project alone.
        signed: With ``match``: all contracts of the year in the order they were signed.

    Raises:
        ExchangeError: a value the finance needs is missing or does not fit.
    """
    case = replace(case, taken=combination, selected=case.year, tables=with_paid(case.tables, case.policy, paid))
    if found := [b for b in MATCHED if b in combination]:
        if matcher is None:
            return Option(combination, why=f"{found[0]}: no part is connected that finds its contracts")
        if match is None:
            match = matcher([Want(case, without_partner(case, history, date))], history, date)[0]
        if not match.contracts:
            return Option(combination, match=match, why=match.why or f"{found[0]}: no contract was found")
        case = replace(case, tables={**case.tables, CONTRACTS: [*(case.tables.get(CONTRACTS) or []), *(signed or match.contracts)]})
    try:
        try:
            return Option(combination, finance=work_out(case, history, date), match=match)
        except NoPrice as unknown:  # what the project needs is known all the same; a step that must have the price has stopped in the finance part
            return Option(combination, finance=work_out(case, history, date, expect=False), match=match, no_price=str(unknown))
    except NoAnswer as why:
        return Option(combination, match=match, why=str(why))
    except ExchangeError as why:
        if isinstance(why.__cause__, LoanTermsError):
            return Option(combination, match=match, why=str(why.__cause__))
        if isinstance(why, TooMuch) and paid is not None:
            return Option(combination, match=match, why=str(why))
        raise


def options(rules: PolicyRules, case: Case, history: History, date: str, matcher: Matcher | None = find_partners) -> list[Option]:
    """Every combination the project may have, worked out once each."""
    done: dict[frozenset[str], Option] = {}
    out = []
    for refused, combination in allowed(rules, case):
        if combination not in done:
            option = evaluate(case, history, date, combination, matcher) if combination & set(MATCHED) else _plain(case, history, date, combination)
            if option.finance is not None:
                def work(paid: Paid, c: frozenset[str] = combination) -> Finance | None:
                    return evaluate(case, history, date, c, matcher, paid).finance

                option = replace(option, bid=break_even(option.finance, needs_bid(rules, combination), work))
                option = replace(option, points=_when_paid(rules, option, work))
            done[combination] = option
        out.append(replace(done[combination], refused=refused))
    return out


def _when_paid(rules: PolicyRules, option: Option, work: Callable[[Paid], Finance | None]) -> tuple[Point, ...]:
    """What the project earns when it is paid a bid, from the break-even one up; nothing where it is paid the stated value.

    Up to the highest bid allowed, else the most the policy can pay, else the larger of the stated value and the break-even bid with its own size once more.
    """
    f, bid, blocks = option.finance, option.bid, needs_bid(rules, option.combination)
    if f is None or bid is None or bid.value is None or len(blocks) != 1 or rules.rules[blocks[0]].pays in (None, STATED):
        return ()
    block, first = blocks[0], bid.value
    ends = [x for x in (rules.rules[block].highest, most_payable(f, block)) if x is not None]
    last = min(ends) if ends else max(stated_value(f.case.tables, f.case.policy, block), first + abs(first))

    def at(x: float) -> Point:
        found = work(Paid(block, x, bid.unit))
        if found is None or found.at_expected is None:
            return Point(x)
        money = _invested(found.case, found.at_expected, found.setup.terms.equity_return)
        return Point(x, money["equity_profit_at_decision"], money["invested"], money["equity_invested"])

    return bid_points(first, last, at)


def points_of(rules: PolicyRules, case: Case, option: Option) -> list[Row]:
    """The points of an option as rows of ``policy_bid_points``."""
    return [{"year": case.year, "actor": case.actor, "project": case.name, "combination": name_combination(option.combination, rules.order), "bid": p.bid,
             "equity_profit_at_decision": p.profit, "invested": p.invested, "equity_invested": p.equity} for p in option.points]


def _invested(case: Case, flow: CashFlow, equity_return: float) -> Row:
    r"""The money invested as it is worth beside ``equity_profit``, and that profit on the day of the decision.

    Algorithm:
        $$ I = \sum_\tau s_\tau (1+r_e)^{-\tau}, \qquad I_E = (1 - d)\,I, \qquad NPV_0 = NPV_E\,(1+r_e)^{-(Y - y)} $$
        ASCII: I = sum of s * (1 + r_e)^-tau; I_E = (1 - d) * I; NPV_0 = NPV_E / (1 + r_e)^(Y - y)

        Symbols: s money spent on the project after grants [currency/MW] at the time tau <= 0 before the start-up day [yr]; r_e return of equity [1/yr]; d debt share [-];
        NPV_E equity_profit on the start-up day [currency/MW]; Y start-up year; y year of the decision.
    """
    worth = present_value(equity_return, flow.spend, flow.spend_times)
    return {"invested": worth, "equity_invested": worth * (1 - flow.debt_share), "equity_profit_at_decision": present_value(equity_return, [flow.npv_equity], [case.start - case.year])}


def row_of(rules: PolicyRules, case: Case, option: Option) -> Row:
    """An option as a row of ``policy_options``."""
    out: Row = {"year": case.year, "actor": case.actor, "project": case.name, "combination": name_combination(option.combination, rules.order),
                "if_refused": name_combination(option.refused, rules.order) if option.refused else None, "available": "no" if option.finance is None else "yes",
                "why": option.why or option.no_price, "mw": case.size, "buildable_mw": 0.0 if option.finance is None else case.size,
                "needs_bid": ", ".join(asked := needs_bid(rules, option.combination)) or None}
    if option.bid is not None:
        out |= {"break_even_bid": option.bid.value, "bid_unit": option.bid.unit or None, "bid_why": option.bid.why,
                "highest_bid": min((h for b in asked if (h := rules.rules[b].highest) is not None), default=None),
                "pays": next(iter(ways)) if len(ways := {rules.rules[b].pays or STATED for b in asked}) == 1 else None}
    if len(option.points) > 1 and option.points[0].profit is not None:
        a, b = option.points[:2]
        out |= {"break_even_profit": a.profit, "profit_per_bid_unit": None if b.profit is None else (b.profit - a.profit) / (b.bid - a.bid),
                "bid_profit_linear": "yes" if len(option.points) == 2 and b.profit is not None else "no"}
    if option.match is not None:
        out |= {"lowest_price": option.match.lowest, "highest_price": option.match.highest} | option.match.cells()
    f = option.finance
    if f is not None:
        if any(f.setup.certificates):
            out["certificate_price"] = expected_price(case.tables, case.year)
        flow, terms = f.at_expected, f.at_expected_terms
        lent = flow is not None and flow.drawn > 0
        out |= {"needed_price": f.needed, "expected_price": f.expected, "equity_profit": None if flow is None else flow.npv_equity, "energy": f.setup.terms.energy,
                "debt_share": None if flow is None else flow.debt_share, "loan_rate": sum(x.share * x.rate for x in terms.loans) if terms is not None and lent else None,
                **({} if flow is None else _invested(case, flow, f.setup.terms.equity_return)), "tenor": f.setup.items["tenor"][0] if lent else None, "dscr": flow.lowest_dscr if flow is not None and lent else None}
    return out


def needs_bid(rules: PolicyRules, combination: frozenset[str]) -> list[str]:
    """The policies of a combination that are given out by bids."""
    return [b for b in rules.by_bids if b in combination]


def describe(tables: Tables, project: str, year: int, policy: str, actor: str | None = None, mw: float | None = None,
             matcher: Matcher | None = find_partners) -> dict[str, Any]:
    """The combinations of one project with their finance, for the screen and the MCP tools.

    Args:
        tables: The exchanged tables.
        project: Name in ``RAGNAROK_SimProjects``.
        year: Year of the decision.
        policy: The policy set.
        actor: Who would build it, when more than one may.
        mw: Size; blank = ``max_mw``.
        matcher: Finds the contracts of ``ppa``.
    """
    check_inputs(tables)
    case = cases(tables, project, year, policy, actor, mw)
    rules = Reach(tables).rules(policy)
    found = options(rules, case, History(tables), f"{year}-01-01", matcher)
    return {"project": case.name, "actor": case.actor, "policy": policy, "year": year, "mw": case.size, "applies": {b: r.applies for b, r in rules.rules.items()},
            "options": [row_of(rules, case, o) for o in found], "bid_points": [r for o in {o.combination: o for o in found}.values() for r in points_of(rules, case, o)]}


__all__ = ["Option", "allowed", "describe", "evaluate", "needs_bid", "options", "points_of", "row_of", "without_partner"]
