r"""The lowest price at which a project gains nothing and loses nothing by a ppa.

Algorithm:
    $$ p^{low}: \quad NPV_E\big(p^{low};\ \text{contract, its loan terms}\big) = \max\big(NPV_E^{other},\ 0\big) $$
    ASCII: find p so that equity_value(with the contract at p, with the loan terms the contract brings) = max(equity_value(best other way to sell), 0)

    :math:`NPV_E`: worth of the equity on the start-up day at its required return (currency/MW), at the expected prices for what the contract does not cover;
    :math:`p`: contract price (currency/MWh). With an other way that loses money the right side is 0, so :math:`p^{low}` is the required price under the contract.

What the contract covers does not depend on its price, and what it pays is linear in the price, so the hours of the year are laid out twice and no more.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from backend.app.exchange import Row

from .cashflow import NoAnswer, root
from .inputs import CONTRACTS, OUTLOOKS, Case, Setup
from .outlook import History
from .project import equity_value, prepare


@dataclass(frozen=True)
class Lowest:
    """The price and the two worths behind it."""

    price: float  # currency/MWh
    other: float  # worth of the best other way (currency/MW)
    market_price: float  # expected price of what the contract does not cover (currency/MWh)

    @property
    def other_loses(self) -> bool:
        """Whether the price is the required one, because the other way does not pay."""
        return self.other < 0


def with_contract(case: Case, contract: Row, price: float) -> Case:
    """The project with one more contract, after those in the table."""
    return replace(case, tables={**case.tables, CONTRACTS: [*(case.tables.get(CONTRACTS) or []), {**contract, "price": price}]})


def _at(none: Setup, one: Setup, price: float) -> Setup:
    """The setup at a price, from those at 0 and 1."""
    def line(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
        return tuple(x + price * (y - x) for x, y in zip(a, b, strict=True))

    capacity = line(none.sale.capacity, one.sale.capacity)
    return replace(none, sale=replace(none.sale, price=line(none.sale.price, one.sale.price), capacity=capacity), terms=replace(none.terms, capacity_income=capacity))


def lowest_price(case: Case, history: History, date: str, contract: Row, other: float | None = None) -> Lowest:
    """The seller's lowest price of a contract row (its ``price`` is not read).

    Args:
        case: The project, its actor, size, year and policy.
        history: Past prices and hours, of the same tables.
        date: Day of the decision.
        contract: The row as it would stand in ``RAGNAROK_SimContracts``.
        other: Worth of the best other way to sell, when it is not the market with the contracts in force (currency/MW on the start-up day).

    Raises:
        ExchangeError: a value is missing.
        NoAnswer: no price is enough.
    """
    base, outlook = prepare(case, history, date)
    if outlook is None:
        raise case.project.stop(f"{OUTLOOKS} has no row for {case.name}, so what it earns without the contract is not known")
    none, one = (prepare(with_contract(case, contract, p), history, date)[0] for p in (0.0, 1.0))
    if str(contract["contract"]) not in none.sale.names:
        raise NoAnswer("the contract covers nothing of the project")
    worth = equity_value(base, outlook) if other is None else other
    aim = max(worth, 0.0)
    found = root(lambda p: equity_value(_at(none, one, p), outlook) - aim, outlook.price, abs(outlook.price) + 1.0)
    if found is None:
        raise NoAnswer("no price of the contract gives the equity what the other way gives")
    return Lowest(found, worth, outlook.price)
