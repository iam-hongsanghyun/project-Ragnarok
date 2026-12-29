r"""What a policy pays for one project, year by year as paid, and the energy it reaches. Per MW.

Algorithm:
    $$ o^{sub}_y = \sum_{\tau \in y} \frac{s\,\pi(\tau)}{n}, \quad o^{support}_y = s_u\,(1-h)\,b_y, \quad o^{guarantee}_y = \phi\,PD\,LGD\,(1-h)\,b_y, \quad
       o^{loan}_y = \sum_{\tau \in y} L_\tau, \quad o^{contract}_y = \max(R_y - R^0_y, 0), \quad o^{REC}_y = w\,P^{REC}_y\,Q^m_y $$
    ASCII: subsidy and connection where the investment is spent; support = s_u*(1-h)*b; guarantee = phi*PD*LGD*(1-h)*b; policy loan = money lent;
    contract = max(income with it - income without it, 0); REC = w*P_REC*Q_market

    Symbols: s amount, L money lent, R and R^0 income with and without the contract [currency/MW]; pi price index [-]; n parts of the investment; s_u support [1/yr];
    h foreign share, phi guaranteed share, LGD loss share [-]; PD default rate [1/yr]; b balance of the market loan at the start of the year [currency/MW];
    w weight [-]; P_REC [currency/MWh]; Q_market energy without a contract [MWh/MW]; y calendar year.

The loan is the one the project takes, sized at its expected price. A budget counts money that goes out (``cost_basis`` = ``gross``), or that less what comes back
(``net``): what a contract pays back, the repayments of a policy loan and the guarantee fee,

    $$ o^{contract}_y = R_y - R^0_y, \quad o^{loan}_y = \sum_{\tau \in y} L_\tau - S_y, \quad o^{guarantee}_y = (\phi\,PD\,LGD\,(1-h) - f\,(1-h))\,b_y $$
    ASCII: contract = income with it - income without it; policy loan = money lent - repayment and interest S; guarantee = (phi*PD*LGD - f)*(1-h)*b, f the fee [1/yr]

Support for the interest of the building years is paid on the start-up day.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from backend.app.hook_registry.table import use
from backend.market.market.companies.project_finance.cashflow import Array
from backend.market.market.companies.project_finance.project import Finance

present_value = use("discounting.present_value")
price_path = use("project_finance.price_path")
basis = use("project_finance.basis")
contracts_of = use("project_finance.contracts_of")
finance_row = use("project_finance.finance_row")
policy_rows = use("project_finance.policy_rows")

ByYear = dict[int, float]


def _spent(f: Finance, amounts: Array) -> ByYear:
    """Amounts at the times the investment is paid, by calendar year."""
    out: ByYear = {}
    for time, amount in zip(f.flow.spend_times, amounts, strict=True):
        year = f.case.start + int(np.floor(time))
        out[year] = out.get(year, 0.0) + float(amount)
    return out


def _running(f: Finance, amounts: Array) -> ByYear:
    return {f.case.start + t: float(x) for t, x in enumerate(amounts)}


def _grant(f: Finance, amount: float) -> ByYear:
    times = f.flow.spend_times
    return _spent(f, amount * f.setup.terms.index(times) / len(times))


def _subsidy(f: Finance) -> ByYear:
    return _grant(f, f.setup.terms.subsidy)


def _connection(f: Finance) -> ByYear:
    return _grant(f, f.setup.public_connection)


def _market_balance(f: Finance) -> Array:
    """Balance of the domestic part of the market loan at the start of each operating year."""
    flow = f.at_expected
    if flow is None or "market" not in flow.balances:
        return np.zeros(f.setup.terms.life)
    return flow.balances["market"][:-1] * (1 - f.setup.foreign_share)


def _on_interest(f: Finance, extra: float) -> ByYear:
    """A rate on the domestic part of the market loan, paid by another than the project; that of the building years on the start-up day."""
    out, flow, terms = _running(f, extra * _market_balance(f)), f.at_expected, f.at_expected_terms
    if flow is None or terms is None or flow.drawn <= 0:
        return out
    loan = next((x for x in terms.loans if x.name == "market"), None)
    if loan is not None:
        lent = flow.drawn * loan.share / float(flow.spend.sum()) * flow.spend
        more = (1 - f.setup.foreign_share) * extra
        out[f.case.start] += present_value(loan.rate + more, lent, flow.spend_times) - present_value(loan.rate, lent, flow.spend_times)
    return out


def _support(f: Finance) -> ByYear:
    return _on_interest(f, f.setup.support)


def _guarantee(f: Finance) -> ByYear:
    chance = f.expected_loan.default_rate if f.expected_loan is not None else f.setup.default_rate
    return _running(f, f.setup.guaranteed * chance * f.setup.loss_share * _market_balance(f))


def _loan(f: Finance) -> ByYear:
    flow, terms = f.at_expected, f.at_expected_terms
    share = 0.0 if terms is None else sum(x.share for x in terms.loans if x.name == "policy")
    if flow is None or flow.drawn <= 0 or not share:
        return {}
    return _spent(f, flow.drawn * share / float(flow.spend.sum()) * flow.spend)


def _contract(f: Finance, net: bool = False) -> ByYear:
    if f.outlook is None:
        return {}
    s = f.setup
    rows = {i: c for i, c in policy_rows(f.case).items() if i != "long_contract"}
    without = contracts_of(f.case, s.terms.energy, s.terms.life, basis(finance_row(f.case))[0], rows, f.held)
    market = price_path(s.terms, f.outlook.price)

    def income(sale: object) -> Array:
        covered = np.asarray(sale.covered)  # type: ignore[attr-defined]
        return s.terms.energy * (covered * np.asarray(sale.price) + (1 - covered) * market) + np.asarray(sale.capacity)  # type: ignore[attr-defined]

    gap = income(s.sale) - income(without)
    return _running(f, gap if net else np.maximum(gap, 0.0))


def _certificates(f: Finance) -> ByYear:
    s = f.setup
    return _running(f, s.terms.energy * (1 - np.asarray(s.sale.covered)) * price_path(s.terms, s.rec))


#: The policies whose outlay is known. The others move a rate or a price and pay nobody, so a limit on their cost has nothing to count.
COSTED: dict[str, Callable[[Finance], ByYear]] = {
    "investment_subsidy": _subsidy, "public_connection": _connection, "interest_support": _support, "guarantee": _guarantee, "policy_loan": _loan,
    "long_contract": _contract, "rec_income": _certificates,
}


def _less(a: ByYear, b: ByYear) -> ByYear:
    return {y: a.get(y, 0.0) - b.get(y, 0.0) for y in sorted({*a, *b})}


def _net(f: Finance, block: str) -> ByYear:
    """What a policy pays less what comes back to who pays it."""
    if block == "long_contract":
        return _contract(f, net=True)
    found, flow = COSTED[block](f), f.at_expected
    if block == "policy_loan" and found and flow is not None:
        return _less(found, _running(f, flow.services["policy"]))
    if block == "guarantee" and f.setup.fee:
        return _less(found, _on_interest(f, f.setup.fee))
    return found


def outlay(f: Finance, block: str, net: bool = False) -> ByYear | None:
    """What a policy pays for the project by calendar year (currency/MW, as paid); ``None``: nobody pays anything that is known here. ``net``: less what comes back."""
    if block not in COSTED:
        return None
    found = _net(f, block) if net else COSTED[block](f)
    least = 1e-9 * max(map(abs, found.values()), default=0.0)  # a loan that is paid back leaves a rest of rounding
    return {y: x for y, x in found.items() if abs(x) > least}


def energy(f: Finance, block: str) -> float:
    """Energy of the first operating year that a policy reaches (MWh/MW): under the contract, with certificates, or all of it."""
    s, all_of_it = f.setup, f.setup.terms.energy
    if block == "rec_income":
        return all_of_it * (1 - s.sale.covered[0])
    if block == "ppa":
        return s.sale.ppa[0]
    if block == "long_contract":
        rows = {i: c for i, c in policy_rows(f.case).items() if i != block}
        without = contracts_of(f.case, all_of_it, s.terms.life, basis(finance_row(f.case))[0], rows, f.held)
        return all_of_it * (s.sale.covered[0] - without.covered[0])
    return all_of_it


def most_payable(f: Finance, block: str) -> float | None:
    """The highest grant that can be paid: what it is for (currency/MW); ``None``: a price has no such bound."""
    terms = f.setup.terms
    if block == "investment_subsidy":
        return terms.capex + terms.connection
    if block == "public_connection":
        return terms.connection + f.setup.public_connection
    return None


__all__ = ["COSTED", "ByYear", "energy", "most_payable", "outlay"]
