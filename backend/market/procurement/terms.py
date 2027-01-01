r"""What an offer and a tariff cost in each hour.

Algorithm:
    $$ P_t = \pi_t + h(\pi_t) + b, \qquad P_t = \pi_t + m \;(\text{index}), \qquad \tau_t = \sum_{l:\, t \in l} \tau_l $$
    ASCII: P = pi + h(pi) + b;  index: P = pi + m;  tau = sum of the prices of the lines that hold in the hour

    P: price of the energy taken [currency/MWh]; pi: market price; h: payment to the seller of the structure, the formula of a power purchase agreement
    (``results/analysis/contracts/ppa.py``): fixed K - pi, floor max(K - pi, 0), cap -max(pi - C, 0), collar both; so fixed gives K, floor max(pi, K), cap
    min(pi, C). b: premium, m: margin; K: ``price``, C: ``cap_price``; tau: energy price of the tariff.

    A settled offer delivers nothing: the buyer pays h(pi) + b for each MWh of its profile, and is paid where that is below 0. With ``side`` = sell the site is paid h(pi) + b.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .tables import ENERGY_PART, FIXED, FOLLOWS, Line, Offer, Program, year_spans

PpaTerms = use("contracts.PpaTerms")
seller_payment = use("contracts.seller_payment")


def payment(offer: Offer, market: np.ndarray) -> np.ndarray:
    """What the buyer pays on top of the market price for 1 MWh [currency/MWh]."""
    structure = "cfd" if offer.structure == FIXED else offer.structure
    return seller_payment(market, offer.price, PpaTerms(structure=structure, cap_price=offer.cap_price)) + offer.premium


def energy_price(offer: Offer, market: np.ndarray | None, count: int) -> np.ndarray:
    """Price of 1 MWh taken from a delivered offer, without its delivery charge [currency/MWh]."""
    if offer.structure == FIXED:
        return np.full(count, offer.price)
    assert market is not None  # resolve asks for it
    return market + (offer.margin if offer.structure == FOLLOWS else payment(offer, market))


def price_of(offer: Offer, market: np.ndarray | None, count: int) -> np.ndarray:
    """What 1 MWh of an offer costs the site [currency/MWh]: the price of energy that is delivered, or the payment of a settled contract, turned round where the site is its seller."""
    if not offer.settled:
        return energy_price(offer, market, count)
    assert market is not None  # resolve asks for it
    return -payment(offer, market) if offer.sold else payment(offer, market)


def holds(line: Line | Program, index: pd.Index) -> np.ndarray:
    """The snapshots in which an energy or demand line, or a program, holds."""
    if line.always:
        return np.ones(len(index), dtype=bool)
    if not isinstance(index, pd.DatetimeIndex):
        what = f"program {line.name!r}" if isinstance(line, Program) else f"tariff {line.tariff!r}, line {line.name!r}"
        raise ValueError(f"{what}: months, days and hours need snapshots with a date and time.")
    return index.month.isin(line.months) & index.dayofweek.isin(line.days) & index.hour.isin(line.hours)


def fixed_per_year(line: Line) -> float:
    """A fixed line over the twelve months of a year [currency/year]."""
    return line.price * len(line.months)


def by_hour(lines: list[Line]) -> list[dict[str, Any]]:
    """The energy price of a tariff by hour of the day, without levies; ``None`` = no line holds. Of tiers the lowest counts: the price of the first MWh of a month.

    Returns:
        One entry for each different day: ``months`` (1 to 12), ``days`` (0 = Monday), ``hours`` (24 prices, currency/MWh) and ``lines``
        (how many lines hold in each hour; their prices add up). Where lines state years also ``years``: the first and the last year of these prices, as they are in the first one
        (``None`` = no end; without a first year a price that changes is the one entered).
    """
    if any(x.dated for x in lines):
        return [{**day, "years": [first, last]} for first, last in year_spans(lines)
                for day in _days([x.in_year(first) for x in lines if x.holds_in(last if first is None else first)])]
    return _days(lines)


def _days(lines: list[Line]) -> list[dict[str, Any]]:
    """The days of :func:`by_hour` for lines that hold together."""
    energy = [x for x in lines if x.part == ENERGY_PART and x.from_mwh == 0]
    if not energy:
        return []
    found: dict[tuple[tuple[float | None, int], ...], dict[int, list[int]]] = {}
    for month in range(1, 13):
        for day in range(7):
            holding = [x for x in energy if month in x.months and day in x.days]
            hours = tuple((sum(at) if (at := [x.price for x in holding if h in x.hours]) else None, len(at)) for h in range(24))
            found.setdefault(hours, {}).setdefault(month, []).append(day)
    out: list[dict[str, Any]] = []
    for hours, months in found.items():
        groups: dict[tuple[int, ...], list[int]] = {}
        for month, days in months.items():
            groups.setdefault(tuple(days), []).append(month)
        out += [{"months": m, "days": list(d), "hours": [p for p, _ in hours], "lines": [k for _, k in hours]} for d, m in groups.items()]
    return out
