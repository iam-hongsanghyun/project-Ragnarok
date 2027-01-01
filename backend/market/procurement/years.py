r"""The years of a run: each investment period is one modelled year; a run without periods is one year.

Algorithm:
    $$ C = \sum_p \omega_p\, C_p, \qquad U = \sum_p Y_p\, C_p $$
    ASCII: C = sum of omega[p]*C[p];  U = sum of Y[p]*C[p]

    C_p: what contracts, tariffs and equipment cost in the modelled year p [currency]; omega: objective weight of the period, as the run has it (:mod:`backend.run.engine.pathway`:
    typed, or from the social discount rate) [years]; Y: years the period stands for [years]; C: present value, what the run minimises; U: the same undiscounted.

A period of several years counts as its first year, repeated: prices, tariff lines and targets are those of this year, and a contract that is in force in it counts for the whole
period, also where its term ends inside. PyPSA treats equipment with ``build_year`` and ``lifetime`` the same way. Months are counted through: the months before January of a later
period are the last ones of the period before it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import zip_longest
from typing import Any

import numpy as np
import pandas as pd

from .months import Month, broken, months_of

HOURS_OF_YEAR = 8760.0
#: Hours of the longest year, with room for rounding.
_LONGEST = 8784.0 * (1 + 1e-9)


@dataclass(frozen=True)
class Year:
    """A modelled year.

    Attributes:
        number: the calendar year; ``None`` = the snapshots have no dates.
        place: its place among the years of the run, from 0.
        at: its snapshots.
        weight: omega, what 1 of its money counts in the present value [years].
        stands: Y, the years it stands for.
        share: the part of a year that its hours are [-].
        after: the number of the next modelled year; ``None`` = it is the last.
    """

    number: int | None
    place: int
    at: np.ndarray
    weight: float
    stands: float
    share: float
    after: int | None = None

    @property
    def last(self) -> int | None:
        """The last calendar year it stands for."""
        return None if self.number is None else self.number + max(math.ceil(self.stands - 1e-9), 1) - 1


class Axis:
    """The snapshots of a run with their times, hours and years.

    Args:
        index: as the network has them: times, or (period, time).
        hours: of each snapshot in the cost [h].
        periods: period -> (objective weight, years), for an index with periods.
    """

    def __init__(self, index: pd.Index, hours: np.ndarray, periods: dict[int, tuple[float, float]] | None = None) -> None:
        self.index, self.hours = index, np.asarray(hours, dtype=float)
        self.several = isinstance(index, pd.MultiIndex)
        self.times: pd.Index = index.get_level_values(-1) if self.several else index
        self.dated = isinstance(self.times, pd.DatetimeIndex)
        if self.several:
            of = np.asarray(index.get_level_values(0), dtype=int)
            numbers = [int(p) for p in dict.fromkeys(of)]
            self.years = [
                Year(p, i, of == p, *(periods or {}).get(p, (1.0, 1.0)), float(self.hours[of == p].sum()) / HOURS_OF_YEAR, after)
                for i, (p, after) in enumerate(zip_longest(numbers, numbers[1:]))]
        else:
            first = int(self.times[0].year) if self.dated and len(self.times) else None
            self.years = [Year(first, 0, np.ones(len(index), dtype=bool), 1.0, 1.0, float(self.hours.sum()) / HOURS_OF_YEAR)]
        #: What 1 of money at each snapshot counts in the present value.
        self.discount = sum((y.weight * y.at for y in self.years), np.zeros(len(index)))

    @classmethod
    def of_network(cls, n: Any) -> Axis:
        hours = n.snapshot_weightings["objective"].to_numpy(dtype=float)
        if not isinstance(n.snapshots, pd.MultiIndex):
            return cls(n.snapshots, hours)
        weights = n.investment_period_weightings
        return cls(n.snapshots, hours, {int(p): (float(row["objective"]), float(row["years"])) for p, row in weights.iterrows()})

    @property
    def numbers(self) -> list[int]:
        return [y.number for y in self.years if y.number is not None]

    def said(self) -> str:
        """The modelled years in words."""
        return ", ".join(map(str, self.numbers)) or "no year, for its snapshots have no dates"

    def tag(self, year: Year) -> str:
        """What tells the names of two years apart; blank in a run of one year."""
        return f"_{year.number}" if self.several else ""

    def label(self, i: int) -> str:
        """The snapshot in words."""
        return f"{self.index[i][0]}, {self.times[i]}" if self.several else str(self.times[i])

    def too_long(self) -> str:
        """Why the years cannot be told apart; blank = they can."""
        long = [y for y in self.years if self.several and float(self.hours[y.at].sum()) > _LONGEST]
        return f"the snapshots of the investment period {long[0].number} stand for {float(self.hours[long[0].at].sum()):g} h, which is more than a year" if long else ""

    def months(self) -> list[Month]:
        """The months of the run in order, with the year of their period. Raises ``ValueError`` when the snapshots have no dates."""
        if not self.several:
            return months_of(self.times, self.hours)
        out = []
        for y in self.years:
            at = np.flatnonzero(y.at)
            times = self.times[at]
            found = months_of(times, self.hours[at])
            zero = int(times[0].year) * 12  # a period may run from July to June: the year of its first snapshot is the year of the period
            for m in found:
                whole = np.zeros(len(self.index), dtype=bool)
                whole[at[m.at]] = True
                after = m.count - zero
                out.append(replace(m, label=f"{y.number + after // 12}-{m.number:02d}", count=(self.years[0].number + y.place) * 12 + after, at=whole, year=y.place))
        return out

    def parts(self) -> list[Month]:
        """The months, or each year as one part where the snapshots have no dates."""
        return self.months() if self.dated else [Month(str(y.number) if self.several else "run", 0, y.place, y.at, 1.0, y.place) for y in self.years]

    def broken(self) -> str:
        """Why the snapshots cannot show the highest power; see :func:`.months.broken`."""
        return next((why for y in self.years if (why := broken(self.times[y.at], self.hours[y.at]))), "")
