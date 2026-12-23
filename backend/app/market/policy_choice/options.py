"""The combinations of policies a project may have, each worked out with the finance of the project.

``ppa`` is a policy like the others, but its contracts have to be found first: a :data:`Matcher` does that, given from outside. It gets the project with
all other policies of the combination and answers with the seller's lowest price, the buyer's highest price and the contracts that were matched, as rows of
``RAGNAROK_SimContracts``. The finance then values them as any other contract, so one MWh is sold once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from ..exchange import ExchangeError, Row, Tables
from ..exchange.policy_bids import Paid, with_paid
from ..exchange.policy_reach import Reach
from ..exchange.policy_rules import PolicyRules, name_combination
from ..project_finance.cashflow import CashFlow, NoAnswer
from ..project_finance.inputs import CONTRACTS, Case, TooMuch, check_inputs
from ..project_finance.outlook import History
from ..project_finance.project import Finance, cases, work_out
from ..project_finance.risk import LoanTermsError
from .break_even import Bid, break_even

#: Policies whose contracts are found by a matcher.
MATCHED = ("ppa",)


@dataclass(frozen=True)
class Match:
    """What was found for one project: prices in currency/MWh in money of the start-up day, and the contracts; none: ``why``."""

    lowest: float | None = None
    highest: float | None = None
    contracts: tuple[Row, ...] = ()
    why: str | None = None


#: ``matcher(case, history, date) -> Match``: ``case`` has the other policies of the combination and the size asked for.
Matcher = Callable[[Case, History, str], Match]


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


def allowed(rules: PolicyRules, case: Case) -> list[tuple[frozenset[str], frozenset[str]]]:
    """``(refused, combination)`` for every combination the project may have in the year: see :meth:`PolicyRules.after_refusals`."""
    return rules.after_refusals(Reach(case.tables).there(case.policy, case.subject(), case.year))


def evaluate(case: Case, history: History, date: str, combination: frozenset[str], matcher: Matcher | None = None, paid: Paid | None = None) -> Option:
    """The finance of the project with the mandatory policies and these ones. ``paid``: what one of them pays by a bid, in place of its stated value.

    Raises:
        ExchangeError: a value the finance needs is missing or does not fit.
    """
    case, match = replace(case, taken=combination, selected=case.year, tables=with_paid(case.tables, case.policy, paid)), None
    if found := [b for b in MATCHED if b in combination]:
        if matcher is None:
            return Option(combination, why=f"{found[0]}: no part is connected that finds its contracts")
        match = matcher(replace(case, taken=combination - set(found)), history, date)
        if not match.contracts:
            return Option(combination, match=match, why=match.why or f"{found[0]}: no contract was found")
        case = replace(case, tables={**case.tables, CONTRACTS: [*(case.tables.get(CONTRACTS) or []), *match.contracts]})
    try:
        return Option(combination, finance=work_out(case, history, date), match=match)
    except NoAnswer as why:
        return Option(combination, match=match, why=str(why))
    except ExchangeError as why:
        if isinstance(why.__cause__, LoanTermsError):
            return Option(combination, match=match, why=str(why.__cause__))
        if isinstance(why, TooMuch) and paid is not None:
            return Option(combination, match=match, why=str(why))
        raise



def options(rules: PolicyRules, case: Case, history: History, date: str, matcher: Matcher | None = None) -> list[Option]:
    """Every combination the project may have, worked out once each."""
    done: dict[frozenset[str], Option] = {}
    out = []
    for refused, combination in allowed(rules, case):
        if combination not in done:
            option = evaluate(case, history, date, combination, matcher)
            bid = None if option.finance is None else break_even(option.finance, needs_bid(rules, combination),
                                                                 lambda paid, c=combination: evaluate(case, history, date, c, matcher, paid).finance)  # type: ignore[misc]
            done[combination] = replace(option, bid=bid)
        out.append(replace(done[combination], refused=refused))
    return out


def _invested(case: Case, flow: CashFlow, equity_return: float) -> Row:
    r"""The money invested as it is worth beside ``equity_profit``, and that profit on the day of the decision.

    Algorithm:
        $$ I = \sum_\tau s_\tau (1+r_e)^{-\tau}, \qquad I_E = (1 - d)\,I, \qquad NPV_0 = NPV_E\,(1+r_e)^{-(Y - y)} $$
        ASCII: I = sum of s * (1 + r_e)^-tau; I_E = (1 - d) * I; NPV_0 = NPV_E / (1 + r_e)^(Y - y)

        Symbols: s money spent on the project after grants [currency/MW] at the time tau <= 0 before the start-up day [yr]; r_e return of equity [1/yr]; d debt share [-];
        NPV_E equity_profit on the start-up day [currency/MW]; Y start-up year; y year of the decision.
    """
    worth = float((flow.spend * (1 + equity_return) ** -flow.spend_times).sum())
    return {"invested": worth, "equity_invested": worth * (1 - flow.debt_share), "equity_profit_at_decision": flow.npv_equity * (1 + equity_return) ** -(case.start - case.year)}


def row_of(rules: PolicyRules, case: Case, option: Option) -> Row:
    """An option as a row of ``policy_options``."""
    out: Row = {"year": case.year, "actor": case.actor, "project": case.name, "combination": name_combination(option.combination, rules.order),
                "if_refused": name_combination(option.refused, rules.order) if option.refused else None, "available": "no" if option.finance is None else "yes",
                "why": option.why, "mw": case.size, "buildable_mw": 0.0 if option.finance is None else case.size,
                "needs_bid": ", ".join(asked := needs_bid(rules, option.combination)) or None}
    if option.bid is not None:
        out |= {"break_even_bid": option.bid.value, "bid_unit": option.bid.unit or None, "bid_why": option.bid.why,
                "highest_bid": min((h for b in asked if (h := rules.rules[b].highest) is not None), default=None)}
    if option.match is not None:
        out |= {"lowest_price": option.match.lowest, "highest_price": option.match.highest}
    f = option.finance
    if f is not None:
        flow, terms = f.at_expected, f.at_expected_terms
        lent = flow is not None and flow.drawn > 0
        out |= {"needed_price": f.needed, "expected_price": f.expected, "equity_profit": None if flow is None else flow.npv_equity, "energy": f.setup.terms.energy,
                "debt_share": None if flow is None else flow.debt_share, "loan_rate": sum(x.share * x.rate for x in terms.loans) if terms is not None and lent else None,
                **({} if flow is None else _invested(case, flow, f.setup.terms.equity_return)), "tenor": f.setup.items["tenor"][0] if lent else None, "dscr": flow.lowest_dscr if flow is not None and lent else None}
    return out


def needs_bid(rules: PolicyRules, combination: frozenset[str]) -> list[str]:
    """The policies of a combination that are given out by bids."""
    return [b for b in rules.by_bids if b in combination]


def describe(tables: Tables, project: str, year: int, policy: str, actor: str | None = None, mw: float | None = None, matcher: Matcher | None = None) -> dict[str, Any]:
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
            "options": [row_of(rules, case, o) for o in found]}


__all__ = ["MATCHED", "Match", "Matcher", "Option", "allowed", "describe", "evaluate", "needs_bid", "options", "row_of"]
