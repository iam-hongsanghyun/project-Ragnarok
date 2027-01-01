r"""A tariff on the snapshots of a run: what it costs for a given use, and the same rules in the problem.

Algorithm:
    Demand line, P_m the power that is paid in month m (with demand_of = meter, i + sum of q of the offers takes the place of i):
    $$ M_m = \max_{t \in m \cap l} i_t, \qquad P_m = M_m \;(\text{month}), \qquad P_m = \max\big(M_m,\; \rho \max_{m-n \le m' < m} M_{m'}\big) \;(\text{last months}), \qquad
       P_m = \max_{t \in l} i_t \;(\text{contracted, in each year}) $$
    $$ C = \kappa \sum_m s_m P_m $$
    ASCII: M[m] = max of i[t] in the hours of the line in month m;  P = M | max(M[m], rho * max(M of the n months before)) | max of i over the run;  C = kappa * sum(s*P)

    Tiers, Q_m the quantity of month m in the hours of the lines, a_j to b_j the tier j:
    $$ Q_{m,j} = \min(\max(Q_m - s_m a_j, 0),\, s_m (b_j - a_j)), \qquad C = \sum_{m,j} \tau_j Q_{m,j} $$
    ASCII: Q[m,j] = min(max(Q[m] - s*a, 0), s*(b - a));  C = sum of tau[j]*Q[m,j]

    Levy, a share r of the lines L it is taken on:
    $$ C = r \sum_{l \in L} C_l $$
    ASCII: C = r * sum of the cost of the lines

    i: power bought under the tariff, q: power taken from an offer [MW]; kappa: price [currency/MW/month]; rho: floor_share; n: look_back_months; s: part of the month in the run
    (:mod:`.months`); tau: price of a tier [currency/MWh]. Peaks of months before the run are ``earlier_peaks``.

    Several years: each year has the lines that hold in it at their prices of that year, and its own contracted power. The months are counted through, so the months before January of a
    year are those of the year before it, and a peak of December still counts in January, whatever line is paid then.

    The share rho counts the power that was drawn, not the power that was paid, so a peak falls out after n months.

    In the problem M, P and Q are variables with P >= M, M >= i. The price of a tier may rise: cheap tiers fill first by themselves, and the problem stays
    linear. Where a price falls, a binary for each tier keeps the order: $Q_j \le \bar Q_j y_j,\; Q_{j-1} \ge s (b_{j-1} - a_{j-1}) y_j$
    (ASCII: Q[j] <= Qmax*y[j]; Q[j-1] >= width[j-1]*y[j]), with Qmax from the most the site can draw.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, NamedTuple

import numpy as np

from . import terms
from .months import Month
from .tables import (
    CONTRACTED,
    DEMAND_PART,
    ENERGY_PART,
    FIXED_PART,
    LAST_MONTHS,
    LEVY_PART,
    OF_METER,
    Line,
    tier_stacks,
)
from .years import Axis, Year


class Drawn(NamedTuple):
    """Power that is drawn [MW by snapshot], as numbers or as expressions of the problem."""

    tariff: Any  #: bought under the tariff
    meter: Any  #: all power through the meter: the tariff and what offers deliver

    def of(self, line: Line) -> Any:
        """The power a demand line counts."""
        return self.meter if line.demand_of == OF_METER else self.tariff


@dataclass
class TariffYear:
    """A tariff in one modelled year.

    Attributes:
        lines: those that hold in the year, at their prices of it.
        holds: the snapshots of each energy and demand line by month, day and hour, in every year of the run: the months before look at them too.
        months: all months of the run; filled where a line is counted by month.
        peaks: the constraints of the problem that hold a peak of all power through the meter, and the snapshots of each.
    """

    name: str
    energy: str
    year: Year
    lines: list[Line]
    holds: dict[str, np.ndarray] = field(default_factory=dict)
    months: list[Month] = field(default_factory=list)
    peaks: list[tuple[str, np.ndarray]] = field(default_factory=list)

    @property
    def own_months(self) -> list[Month]:
        return [m for m in self.months if m.year == self.year.place]

    def part(self, part: str) -> list[Line]:
        return [x for x in self.lines if x.part == part]

    @property
    def plain(self) -> list[Line]:
        """Energy lines without tiers."""
        return [x for x in self.part(ENERGY_PART) if not x.tier]

    @property
    def sells(self) -> bool:
        """Whether power can be bought under it."""
        return bool(self.part(ENERGY_PART))

    @property
    def charged(self) -> bool:
        """Whether it costs anything beyond its price by hour and its fixed part."""
        return self.sells or bool(self.part(DEMAND_PART))

    # ── levies ───────────────────────────────────────────────────────────────

    @staticmethod
    def levied(levy: Line, line: Line) -> bool:
        return line.part != LEVY_PART and (not levy.levy_on or line.part in levy.levy_on or line.name in levy.levy_on)

    def factor(self, line: Line) -> float:
        """What 1 of the line costs with its levies [-]."""
        return 1.0 + sum(x.price for x in self.part(LEVY_PART) if self.levied(x, line))

    def energy_price(self, count: int) -> np.ndarray:
        """The sum of the energy lines without tiers, levies included [currency/MWh]."""
        return sum((x.price * self.factor(x) * (self.holds[x.name] & self.year.at) for x in self.plain), np.zeros(count))

    # ── what a use costs ─────────────────────────────────────────────────────

    def stacks(self) -> list[tuple[Month, list[Line], np.ndarray]]:
        """``(month, its tiers, the snapshots they hold in)``."""
        return [(m, s, m.at & self.holds[s[0].name]) for m in self.own_months for s in tier_stacks(self.lines, m.number)]

    def tier_quantities(self, drawn: np.ndarray, hours: np.ndarray) -> dict[str, float]:
        """Energy in each tier over the run [MWh]."""
        out = {x.name: 0.0 for x in self.part(ENERGY_PART) if x.tier}
        for month, stack, at in self.stacks():
            total = float((hours * at) @ drawn)
            for x in stack:
                end = np.inf if x.to_mwh is None else x.to_mwh
                out[x.name] += min(max(total - month.share * x.from_mwh, 0.0), month.share * (end - x.from_mwh))
        return out

    def billed(self, line: Line, drawn: np.ndarray) -> list[dict[str, Any]]:
        """The power of a demand line that is paid, by month: ``peakMw`` and ``peakAt`` (number of the snapshot, ``None`` when the line has no hour there),
        ``billedMw`` and ``because`` (the month or hour that sets it)."""
        months = [m for m in self.own_months if m.number in line.months]
        peaks: dict[int, tuple[float, int | None]] = {}
        for m in self._counted(line):
            at = np.flatnonzero(m.at & self.holds[line.name])
            if len(at):
                top = int(at[np.argmax(drawn[at])])
                peaks[m.count] = (float(drawn[top]), top)
        most = max((p for p, _ in peaks.values()), default=0.0)
        out = []
        for m in months:
            peak, when = peaks.get(m.count, (0.0, None))
            paid, because = peak, ""
            if line.demand_basis == CONTRACTED and most > peak:
                paid, because = most, "the highest power of the year"
            if line.demand_basis == LAST_MONTHS:
                before = [(p, name) for p, name in self._before(line, m, {k: v[0] for k, v in peaks.items()})]
                floor, of = max(before, default=(0.0, ""))
                if line.floor_share * floor > peak:
                    paid, because = line.floor_share * floor, f"{line.floor_share:g} of {of}"
            out.append({"line": line.name, "basis": line.demand_basis, "of": line.demand_of, "month": m.label, "share": m.share, "peakMw": peak, "peakAt": when, "billedMw": paid, "because": because,
                        "cost": line.price * m.share * paid})
        return out

    def _counted(self, line: Line) -> list[Month]:
        """The months whose highest power a demand line looks at: those of the year, and for last_months also the ones before it."""
        own = self.own_months
        return [m for m in self.months if own and own[0].count - line.look_back_months <= m.count <= own[-1].count]

    def _earlier(self, line: Line, month: Month) -> list[tuple[float, int]]:
        """``(peak, count of its month)`` of the months before the run that the look-back of ``month`` reaches."""
        n, first = line.look_back_months, self.months[0].count
        peaks = line.earlier_peaks if len(line.earlier_peaks) == n else line.earlier_peaks * n
        return [(p, first - n + i) for i, p in enumerate(peaks) if first - n + i >= month.count - n]

    def _before(self, line: Line, month: Month, peaks: dict[int, float]) -> list[tuple[float, str]]:
        inside = [(peaks[c], c) for c in peaks if month.count - line.look_back_months <= c < month.count]
        labels = {m.count: m.label for m in self.months}
        return [(p, f"{p:g} MW in {labels.get(c, f'{c // 12}-{c % 12 + 1:02d}')}") for p, c in [*self._earlier(line, month), *inside]]

    def bill(self, use: Drawn, cost_hours: np.ndarray, hours: np.ndarray) -> list[dict[str, Any]]:
        """The bill of the year line by line for the power ``use`` [MW by snapshot]."""
        drawn, years = use.tariff, self.year.share
        out: list[dict[str, Any]] = []
        costs: dict[str, float] = {}

        def add(line: Line, quantity: float | None, unit: str, cost: float, note: str = "") -> None:
            costs[line.name] = cost
            out.append({"source": "tariff", "energy": self.energy, "name": self.name, "line": line.name, "part": line.part, "quantity": quantity, "unit": unit, "cost": cost, "note": note})

        tiers, paid = self.tier_quantities(drawn, hours), self.tier_quantities(drawn, cost_hours)
        for x in self.lines:
            if x.part == ENERGY_PART:
                if x.tier:
                    add(x, tiers[x.name], "MWh", x.price * paid[x.name], f"tier from {x.from_mwh:g}{'' if x.to_mwh is None else f' to {x.to_mwh:g}'} MWh a month")
                else:
                    add(x, float((hours * self.holds[x.name] * self.year.at) @ drawn), "MWh", x.price * float((cost_hours * self.holds[x.name] * self.year.at) @ drawn))
            elif x.part == DEMAND_PART:
                rows = self.billed(x, use.of(x))
                add(x, sum(r["billedMw"] * r["share"] for r in rows), "MW month", sum(r["cost"] for r in rows))
            elif x.part == FIXED_PART:
                add(x, years * len(x.months), "month", years * terms.fixed_per_year(x))
        for x in self.part(LEVY_PART):
            on = [y for y in self.lines if self.levied(x, y)]
            add(x, None, "", x.price * sum(costs[y.name] for y in on), f"{x.price * 100:g} % of {', '.join(y.name for y in on) or 'no line'}")
        return out

    def beyond_energy(self, bill: list[dict[str, Any]]) -> dict[str, float]:
        """What the price by hour of the problem does not hold, with its levies: the cost of tiers, demand and the fixed part [currency]."""
        by_name = {x.name: x for x in self.lines}
        out = {"tiers of the tariff": 0.0, "demand charge": 0.0, "fixed part of the tariff": 0.0}
        for row in bill:
            x = by_name[row["line"]]
            label = {DEMAND_PART: "demand charge", FIXED_PART: "fixed part of the tariff"}.get(x.part, "tiers of the tariff" if x.tier else "")
            if label:
                out[label] += row["cost"] * self.factor(x)
        return out

    # ── the problem ──────────────────────────────────────────────────────────

    def falling(self) -> bool:
        """Whether a tier is cheaper than the one below it, which needs whole numbers."""
        return any(b.price * self.factor(b) < a.price * self.factor(a) for _, stack, _ in self.stacks() for a, b in pairwise(stack))

    def contribute(self, m: Any, use: Drawn, over_time: Callable[[np.ndarray], Any], cost_hours: np.ndarray, most_drawn: np.ndarray | None, prefix: str) -> list[Any]:
        """Add the tiers and the demand charge to the model ``m``; returns their terms of the objective.

        Args:
            use: the power drawn, as expressions of the problem.
            most_drawn: the most it can be [MW by snapshot]; needed where the price of a tier falls.
        """
        extra: list[Any] = []
        self.peaks = []
        drawn = use.tariff
        for i, (month, stack, at) in enumerate(self.stacks()):
            prices = [x.price * self.factor(x) for x in stack]
            falls = any(b < a for a, b in pairwise(prices))
            most = float((cost_hours * at) @ most_drawn) if falls and most_drawn is not None else np.inf
            quantities, below = [], None
            for j, x in enumerate(stack):
                width = np.inf if x.to_mwh is None else month.share * (x.to_mwh - x.from_mwh)
                q = m.add_variables(lower=0.0, upper=width, name=f"{prefix}_tier_{i}_{j}")
                if falls and j:
                    y = m.add_variables(binary=True, name=f"{prefix}_tier_on_{i}_{j}")
                    m.add_constraints(q - min(width, max(most - month.share * x.from_mwh, 0.0)) * y <= 0, name=f"{prefix}_tier_most_{i}_{j}")
                    m.add_constraints(below[0] - below[1] * y >= 0, name=f"{prefix}_tier_order_{i}_{j}")
                below = (q, width)
                quantities.append(q)
                extra.append(prices[j] * q)
            m.add_constraints((drawn * over_time(cost_hours * at)).sum() - sum(quantities[1:], 1.0 * quantities[0]) == 0, name=f"{prefix}_tiers_{i}")
        for i, x in enumerate(self.part(DEMAND_PART)):
            extra += self._demand(m, x, use.of(x), f"{prefix}_demand_{i}")
        return extra

    def _demand(self, m: Any, line: Line, drawn: Any, prefix: str) -> list[Any]:
        price, paid_in = line.price * self.factor(line), [x for x in self.own_months if x.number in line.months]
        if not paid_in or drawn is None:  # nothing comes through the meter
            return []

        def not_below(variable: Any, at: np.ndarray, name: str) -> None:
            m.add_constraints(variable - drawn.isel(snapshot=np.flatnonzero(at)) >= 0, name=name)
            if line.demand_of == OF_METER:
                self.peaks.append((name, np.flatnonzero(at)))

        holds = self.holds[line.name]
        if line.demand_basis == CONTRACTED:
            power = m.add_variables(lower=0.0, name=f"{prefix}_power")
            not_below(power, holds & self.year.at, f"{prefix}_peak")
            return [price * sum(x.share for x in paid_in) * power]
        peaks: dict[int, Any] = {}
        for x in self._counted(line):
            if (holds & x.at).any():
                peaks[x.count] = m.add_variables(lower=0.0, name=f"{prefix}_power_{x.label}")
                not_below(peaks[x.count], holds & x.at, f"{prefix}_peak_{x.label}")
        if line.demand_basis != LAST_MONTHS:
            return [price * x.share * peaks[x.count] for x in paid_in if x.count in peaks]
        extra = []
        for x in paid_in:
            floor = line.floor_share * max((p for p, _ in self._earlier(line, x)), default=0.0)
            paid = m.add_variables(lower=floor, name=f"{prefix}_paid_{x.label}")
            for count, peak in peaks.items():
                if x.count - line.look_back_months <= count <= x.count:
                    m.add_constraints(paid - (1.0 if count == x.count else line.floor_share) * peak >= 0, name=f"{prefix}_paid_{x.label}_{count}")
            extra.append(price * x.share * paid)
        return extra


@dataclass
class TariffRun:
    """One tariff of a site over the run: its rows, and what they are in each modelled year."""

    name: str
    lines: list[Line]
    years: list[TariffYear] = field(default_factory=list)

    @property
    def energy(self) -> str:
        return self.lines[0].energy

    def part(self, part: str) -> list[Line]:
        """The lines of a part that hold in a year of the run; one line that holds in several is there once."""
        names = {x.name for y in self.years for x in y.lines}
        return [x for x in self.lines if x.part == part and x.name in names]

    @property
    def idle(self) -> list[Line]:
        """The lines that hold in no year of the run."""
        names = {x.name for y in self.years for x in y.lines}
        return [x for x in self.lines if x.name not in names]

    @property
    def sells(self) -> bool:
        return any(y.sells for y in self.years)

    @property
    def charged(self) -> bool:
        return any(y.charged for y in self.years)

    @property
    def tiered(self) -> bool:
        return any(y.stacks() for y in self.years)

    def energy_price(self, count: int) -> np.ndarray:
        return sum((y.energy_price(count) for y in self.years), np.zeros(count))

    def falling(self) -> bool:
        return any(y.falling() for y in self.years)

    def in_year(self, year: Year) -> TariffYear:
        return self.years[year.place]

    def contribute(self, m: Any, use: Drawn, over_time: Callable[[np.ndarray], Any], cost_hours: np.ndarray, most_drawn: np.ndarray | None, prefix: str, axis: Axis) -> list[Any]:
        """The terms of every year, in the present value."""
        return [y.year.weight * term for y in self.years for term in y.contribute(m, use, over_time, cost_hours, most_drawn, f"{prefix}{axis.tag(y.year)}")]

    @property
    def peaks(self) -> list[tuple[str, np.ndarray]]:
        return [p for y in self.years for p in y.peaks]
