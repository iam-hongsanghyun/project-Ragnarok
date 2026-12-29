r"""The optional terms of a ppa in ``RAGNAROK_SimContracts`` and what they charge at the end of a period: the one place that the ledger, the finance of a
project and the search for partners take them from, so that no payment is counted twice.

Algorithm:
    A period (hour, month or year) adds up only the hours that were simulated, each with the days it stands for:

    $$ Q^{st} = \sum_t w h_t \bar q_t, \quad Q^{of} = \sum_t w h_t s_t, \quad Q^{tk} = \sum_t w h_t \min(s_t, d_t), \quad Q^{c} = \begin{cases} \min(Q^{of}, Q^{st}) & \text{as produced} \\ Q^{st} & \text{fixed} \end{cases} $$
    ASCII: Q_st = sum w*h*q;  Q_of = sum w*h*s;  Q_tk = sum w*h*min(s, d);  Q_c = min(Q_of, Q_st) (as_produced; Q_of without a quantity) or Q_st (fixed)

    Take-or-pay: the buyer pays at least for :math:`M`, but never for what the seller did not offer. Credit :math:`K` is energy paid for in earlier periods and not taken:

    $$ M = \min(\alpha Q^{c}, Q^{of}), \quad X = \max(M - Q^{tk}, 0), \quad Y = \min(K, \max(Q^{tk} - M, 0)), \quad B = p\,(Q^{tk} + X - Y) $$
    ASCII: M = min(top*Q_c, Q_of);  X = max(M - Q_tk, 0);  Y = min(K, max(Q_tk - M, 0));  bill = p*(Q_tk + X - Y);  K' = K + X - Y (only with carry_over)

    Minimum supply, with :math:`G` the energy that the grid held back where it counts as supplied:

    $$ S = \max(\beta Q^{st} - Q^{of} - G, 0), \quad \text{penalty: } p^{pen} S, \qquad \text{replacement: the seller pays } \bar\pi S,\ \text{the buyer } p\,S $$
    ASCII: S = max(least*Q_st - Q_of - G, 0);  penalty = p_pen*S;  replacement: seller pays mean(price of the short hours)*S, buyer pays p*S

    :math:`w`: days a day stands for (-), :math:`h`: hours (h), :math:`\bar q`: stated quantity (MW), :math:`s`: output offered under the contract (MW), :math:`d`: use of the
    buyer (MW), :math:`\alpha`: ``take_or_pay`` (-), :math:`\beta`: ``min_supply`` (-), :math:`p`: contract price, :math:`p^{pen}`: ``shortfall_price``,
    :math:`\bar\pi`: market price (all in currency/MWh), energy in MWh.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, fields, replace

import numpy as np

from backend.app.exchange import Row
from backend.app.hook_registry.table import use

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")
NO = use("exchange.NO")
YES = use("exchange.YES")

TABLE = "RAGNAROK_SimContracts"
#: The columns of the terms. A contract with none of them is settled hour by hour on what is used, as if they did not exist.
COLUMNS = ("take_or_pay", "min_supply", "shortfall_rule", "shortfall_price", "settlement", "untaken", "curtailment_counts", "quantity_form", "min_mw",
           "grid_charge", "grid_charge_to", "other_charge", "other_charge_to", "on_site")
SETTLEMENTS = ("hour", "month", "year")
SHORTFALLS = ("penalty", "replace")
UNTAKEN = ("seller", "buyer", "carry_over")
FORMS = ("as_produced", "fixed")
#: Below this many MWh there is only rounding.
_NOTHING = 1e-9


@dataclass(frozen=True)
class Terms:
    """The terms of one contract. ``None`` = not stated."""

    take_or_pay: float | None = None  # share of the contracted energy of a period
    min_supply: float | None = None  # share of the stated quantity
    shortfall_rule: str | None = None
    shortfall_price: float | None = None  # currency/MWh
    settlement: str | None = None
    untaken: str | None = None
    curtailment_counts: bool | None = None
    fixed: bool = False
    min_mw: float | None = None
    grid_charge: float = 0.0  # currency/MWh of energy through the grid
    grid_charge_to: str | None = None
    other_charge: float = 0.0  # currency/MWh of all energy taken
    other_charge_to: str | None = None
    on_site: str | None = None
    #: Whether any of the columns is stated.
    stated: bool = False

    @property
    def periodic(self) -> bool:
        """Whether a period has something to charge at its end."""
        return self.take_or_pay is not None or self.min_supply is not None


NONE = Terms()


def _word(where: str, row: Row, column: str, allowed: tuple[str, ...], why: str = "") -> str | None:
    if is_blank(row.get(column)):
        if why:
            raise ExchangeError(f"{where}: {column} is blank ({why}): {', '.join(allowed)}")
        return None
    value = str(row[column]).strip()
    if value not in allowed:
        raise ExchangeError(f"{where}: {column} is {value!r}, not one of {', '.join(allowed)}")
    return value


def yes_or_no(where: str, row: Row, column: str, why: str = "") -> bool | None:
    """What a yes or no cell says; ``why``: it is needed, and for what."""
    if is_blank(row.get(column)):
        if why:
            raise ExchangeError(f"{where}: {column} is blank ({why}): yes or no")
        return None
    value = str(row[column]).strip().lower()
    if value not in (*YES, *NO):
        raise ExchangeError(f"{where}: {column} is {row[column]!r}, not yes or no")
    return value in YES


def _share(table: str, i: int, row: Row, column: str) -> float | None:
    if is_blank(row.get(column)):
        return None
    value = number(table, i, row, column)
    if not 0 <= value <= 1:
        raise ExchangeError(f"{table}, row {i}: {column} is {value:g}; it must be between 0 and 1")
    return value


def _charge(table: str, i: int, row: Row, column: str, known: Iterable[str] | None) -> tuple[float, str | None]:
    """A charge (currency/MWh) and who gets it."""
    to = f"{column}_to"
    if is_blank(row.get(column)):
        if not is_blank(row.get(to)):
            raise ExchangeError(f"{table}, row {i}: {to} is {row[to]}, but {column} is blank")
        return 0.0, None
    value = number(table, i, row, column)
    if value < 0:
        raise ExchangeError(f"{table}, row {i}: {column} is {value:g}; it must be 0 or more")
    if is_blank(row.get(to)):
        raise ExchangeError(f"{table}, row {i}: {to} is blank (who gets the {column}: an actor, or {OUTSIDE})")
    if known is not None and row[to] not in (*known, OUTSIDE):
        raise ExchangeError(f"{table}, row {i}: {to} {row[to]!r} is not in RAGNAROK_SimActors, and is not {OUTSIDE}")
    return value, str(row[to])


def read(row: Row, i: int, actors: Iterable[str] | None = None, table: str = TABLE) -> Terms:
    """The terms of a row, checked. What one term needs of another is named when it is missing.

    Args:
        row: A row of ``RAGNAROK_SimContracts``, or of a table with the same columns.
        i: Its number, from 1.
        actors: The actors of the project, to check who gets a charge; ``None`` = not checked.
        table: The table the messages name.
    """
    given = [c for c in COLUMNS if not is_blank(row.get(c))]
    if not given:
        return NONE
    where = f"{table}, row {i}"
    if "kind" in row and row["kind"] != "ppa":
        raise ExchangeError(f"{where}: {', '.join(given)} are terms of a ppa, not of a {row['kind']}")
    top, least = _share(table, i, row, "take_or_pay"), _share(table, i, row, "min_supply")
    fixed = _word(where, row, "quantity_form", FORMS, "take_or_pay is a share of it" if top is not None else "") == "fixed"
    periodic = " and ".join(c for c in ("take_or_pay", "min_supply") if not is_blank(row.get(c)))
    if table == TABLE and (least is not None or fixed):  # who only offers has no quantity yet
        why = "min_supply is a share of it" if least is not None else "quantity_form is fixed"
        if is_blank(row.get("quantity")):
            raise ExchangeError(f"{where}: quantity is blank ({why})")
    rule = _word(where, row, "shortfall_rule", SHORTFALLS, "min_supply is stated" if least is not None else "")
    price = None
    if rule == "penalty":
        price = number(table, i, row, "shortfall_price", why="shortfall_rule is penalty")
        if price < 0:
            raise ExchangeError(f"{where}: shortfall_price is {price:g}; it must be 0 or more")
    grid, grid_to = _charge(table, i, row, "grid_charge", actors)
    other, other_to = _charge(table, i, row, "other_charge", actors)
    smallest = None if is_blank(row.get("min_mw")) else number(table, i, row, "min_mw")
    if smallest is not None and smallest < 0:
        raise ExchangeError(f"{where}: min_mw is {smallest:g}; it must be 0 or more")
    if smallest is not None and str(row.get("quantity_unit")).strip() == "MW" and not is_blank(row.get("quantity")) and number(table, i, row, "quantity") < smallest:
        raise ExchangeError(f"{where}: quantity is {row['quantity']:g} MW, below min_mw of {smallest:g}")
    return Terms(
        take_or_pay=top, min_supply=least, shortfall_rule=rule, shortfall_price=price,
        settlement=_word(where, row, "settlement", SETTLEMENTS, f"{periodic} is settled over a period" if periodic else ""),
        untaken=_word(where, row, "untaken", UNTAKEN, "take_or_pay is stated" if top is not None else ""),
        curtailment_counts=yes_or_no(where, row, "curtailment_counts", "min_supply is stated" if least is not None else ""),
        fixed=fixed, min_mw=smallest, grid_charge=grid, grid_charge_to=grid_to, other_charge=other, other_charge_to=other_to,
        on_site=None if is_blank(row.get("on_site")) else str(row["on_site"]), stated=True,
    )


@dataclass
class Sums:
    """What a period has so far (MWh, and currency for the two values)."""

    stated: float = 0.0  # the stated quantity over the simulated hours; 0 = none
    offered: float = 0.0  # output offered under the contract
    curtailed: float = 0.0  # energy the grid held back
    taken: float = 0.0
    untaken_value: float = 0.0  # offered and not taken, at the price it was sold at
    short: float = 0.0  # hours below the stated quantity: what is missing in them
    short_value: float = 0.0  # the same at the market price

    @property
    def untaken(self) -> float:
        return self.offered - self.taken

    def add(self, more: Sums) -> None:
        for f in fields(self):
            setattr(self, f.name, getattr(self, f.name) + getattr(more, f.name))


@dataclass(frozen=True)
class Due:
    """What a period charges beside the energy taken, which is paid at the contract price as it is taken."""

    unused: float = 0.0  # X: MWh paid for and not taken
    made_up: float = 0.0  # Y: MWh taken now that were paid for earlier
    credit: float = 0.0  # K': MWh left for later periods
    resale: float = 0.0  # currency the seller hands to the buyer for X
    shortfall: float = 0.0  # S: MWh
    penalty: float = 0.0  # currency
    replaced: float = 0.0  # MWh bought in the market in place of the plant
    replacement_cost: float = 0.0  # currency the seller pays for them

    def bill(self, price: float, taken: float) -> float:
        """B: what the buyer pays at the contract price (currency)."""
        return price * (taken + self.unused - self.made_up)


def hours_of(terms: Terms, *, hours: np.ndarray, stated: np.ndarray, offered: np.ndarray, curtailed: np.ndarray, taken: np.ndarray, sold_at: np.ndarray,
             bought_at: np.ndarray, cap: float | None = None) -> list[Sums]:
    """Every hour as :class:`Sums`; add them up over a period.

    Args:
        terms: The terms of the contract.
        hours: Hours each row stands for (h), with the days it stands for in it.
        stated: The stated quantity (MW), 0 where there is none.
        offered: Output offered under the contract (MW).
        curtailed: Output that the grid held back (MW).
        taken: What the buyer took of the offered output (MW).
        sold_at: Price at which energy that is not taken is sold (currency/MWh).
        bought_at: Price at which missing energy is bought (currency/MWh).
        cap: Most power of the contract (MW); curtailed output beyond it does not count.
    """
    held = np.maximum(curtailed, 0.0) if terms.curtailment_counts else np.zeros_like(offered)
    if cap is not None:
        held = np.minimum(held, np.maximum(cap - offered, 0.0))
    short = np.maximum(stated - offered - held, 0.0)
    return [
        Sums(*(float(v) for v in row)) for row in zip(
            stated * hours, offered * hours, held * hours, taken * hours, np.maximum(offered - taken, 0.0) * hours * np.nan_to_num(sold_at),
            short * hours, short * hours * np.nan_to_num(bought_at), strict=True)
    ]


#: The turn of a kind of contract in a day where ``priority`` is blank.
TURNS = {"ppa": 2.0, "reduction": 3.0, "tariff": 4.0, "cfd": 5.0, "capacity": 6.0}


def rank(row: Row, i: int) -> float:
    """The turn of a contract row: its ``priority``, else that of its kind."""
    return TURNS.get(str(row.get("kind")), len(TURNS) + 2.0) if is_blank(row.get("priority")) else float(number(TABLE, i, row, "priority"))


def price_in(row: Row, i: int, price: float, year: int) -> float:
    r"""``price`` of a contract row in a calendar year, in the unit of the row.

    Algorithm:
        $$ p_y = p_{y_0} \,(1 + e)^{\,y - y_0} $$
        ASCII: p[y] = p[y0] * (1 + e)^(y - y0)

        :math:`e`: ``escalation`` (1/year), :math:`y_0`: ``price_year``, else ``from_year``. Without ``escalation`` it is ``price`` in every year.
    """
    if is_blank(row.get("escalation")):
        return price
    rise = float(number(TABLE, i, row, "escalation"))
    column = "from_year" if is_blank(row.get("price_year")) else "price_year"
    if is_blank(row.get(column)):
        raise ExchangeError(f"{TABLE}, row {i}: escalation is stated, so price_year is needed: the year the price is stated for")
    if rise <= -1:
        raise ExchangeError(f"{TABLE}, row {i}: escalation is {rise:g}; it must be above -1, because a price that falls by all of itself has no next year")
    return price * (1 + rise) ** (year - int(number(TABLE, i, row, column)))


def total(rows: Iterable[Sums]) -> Sums:
    """Sums over several hours."""
    out = Sums()
    for r in rows:
        out.add(r)
    return out


def charge(terms: Terms, sums: Sums, credit: float = 0.0) -> Due:
    """What the terms charge for a period that is over (see the module text). ``credit``: MWh paid for in earlier periods."""
    out = Due(credit=credit)
    if terms.take_or_pay is not None:
        contracted = sums.stated if terms.fixed else min(sums.offered, sums.stated) if sums.stated else sums.offered
        least = min(terms.take_or_pay * contracted, sums.offered)
        unused, spare = max(least - sums.taken, 0.0), max(sums.taken - least, 0.0)
        unused = unused if unused > _NOTHING else 0.0
        carries = terms.untaken == "carry_over"
        used = min(credit, spare) if carries else 0.0
        resale = sums.untaken_value * unused / sums.untaken if terms.untaken == "buyer" and unused else 0.0
        out = replace(out, unused=unused, made_up=used, credit=credit + unused - used if carries else 0.0, resale=resale)
    if terms.min_supply is not None:
        missing = max(terms.min_supply * sums.stated - sums.offered - sums.curtailed, 0.0)
        if missing > _NOTHING:
            if terms.shortfall_rule == "penalty":
                assert terms.shortfall_price is not None
                out = replace(out, shortfall=missing, penalty=missing * terms.shortfall_price)
            else:  # what is missing over the period is bought at the mean price of the hours in which it was missing
                out = replace(out, shortfall=missing, replaced=missing, replacement_cost=missing * sums.short_value / sums.short if sums.short else 0.0)
    return out


def period_of(terms: Terms, label: object) -> str:
    """The month or year a snapshot belongs to: ``2030-01`` or ``2030``."""
    return str(label)[:7] if terms.settlement == "month" else str(label)[:4]
