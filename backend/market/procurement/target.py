r"""Targets for the renewable share of the power a site uses, and certificates.

Algorithm:
    Year or month, for each period m of the target:
    $$ \sum_{t \in m} w_t R_t + N_m + s_m \ge \sigma \sum_{t \in m} w_t D_t $$
    Hour, only energy of the same hour counts:
    $$ m_t \le R_t, \qquad m_t \le D_t, \qquad \sum_t w_t m_t + s \ge \sigma \sum_t w_t D_t $$
    ASCII: year, month: sum(w*R) + N + s >= sigma*sum(w*D);  hour: m <= R, m <= D, sum(w*m) + s >= sigma*sum(w*D)

    R, D: renewable power and power used (:mod:`.flows`) [MW]; sigma: share; N: certificates [MWh], at their price; s: shortfall [MWh], at ``shortfall_price``, and 0 where no
    price is entered; m: power matched in its hour [MW]; w: hours of a snapshot. The year is the hours that are modelled of it. Certificates of an offer are at most max_mwh x n
    (n: hours of the year / 8760).

    Several years: a target holds in each modelled year it is entered for, and counts the energy of that year alone. Certificates are bought by year as well, at most max_mwh in each.

    Energy is not counted twice: what is sold, or delivered to a program, is taken off R; what an offer makes and the site does not use is not in R. Sold power is
    taken to be renewable as far as it goes, for the other reading would let the same energy be sold and counted. ``counts`` with ``sold`` is for a buyer that sells the
    energy and keeps its certificates: then it stays in R. All energy reaches the site in the hour it is made, so without certificates and ``sold`` a target by year and one
    by hour ask for the same. m may be below 0 in an hour in which a battery sells.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

from .flows import EXPORT, OFFER, RESALE, Problem, Term, load, makers, total, used
from .resolve import OfferRun, SiteRun
from .tables import CERTIFICATES, COUNT_OFFERS, COUNT_OWN, COUNT_SOLD, HOUR, MONTH, POWER, Target
from .years import Year

PREFIX = "procurement_target"


@dataclass
class TargetRun:
    """A target of a site in one year of a run, and after the solve what was reached [MW by snapshot, MWh by month of the run]."""

    target: Target
    site: SiteRun
    year: Year
    used: np.ndarray | None = None
    counted: np.ndarray | None = None
    certificates: np.ndarray | None = None
    shortfall: float = 0.0


class Targets:
    """The targets and the certificates of a run."""

    def __init__(self, run: Any) -> None:
        self.run = run
        self.all = [TargetRun(t, s, y) for s in run.sites for t, y in s.targets]
        self.offers: list[OfferRun] = [x for s in run.sites for x in s.offers if x.offer.certificate]
        self.months = run.axis.parts() if self.all or self.offers else []
        self.bought: dict[str, np.ndarray] = {}  # offer -> MWh by month
        self._worth: dict[str, np.ndarray] = {}  # site -> what 1 MWh more of renewable power saves by snapshot [currency/MWh]

    # ── what counts ──────────────────────────────────────────────────────────

    def _renewable(self, t: TargetRun) -> list[Term]:
        n, run, out = self.run.n, t.site, []
        if COUNT_OFFERS in t.target.counts:
            out += [Term("Generator-p", OFFER + x.label) for x in run.offers if x.offer.delivered and x.offer.energy == POWER and x.offer.renewable]
            if COUNT_SOLD in t.target.counts:
                out += [Term(f"{RESALE}_{i}", "") for i, x in enumerate(self.run.offers(resale=True)) if any(x is y for y in run.offers) and x.offer.energy == POWER and x.offer.renewable]
        if COUNT_OWN in t.target.counts:
            power = self.run.power_buses(run)
            own = [Term("Generator-p", g) for g in self.run.own_generators(run) if n.generators.at[g, "bus"] in power and run.renewable.get(("generators", g))]
            own += [Term("Link-p", link, made) for link, made in makers(n, power).items() if run.renewable.get(("links", link))]
            out += own
            stores = any(np.any(np.asarray(x.factor) < 0) for x in used(n, power))
            # where all own output is from plants that are not renewable, what is sold is theirs
            if COUNT_SOLD not in t.target.counts and (own or stores):
                out += [Term("Generator-p", EXPORT + run.site.name)] if run.export is not None else []  # power that leaves: the variables are below 0
                out += self.run.programs.sold(run)
        return out

    def certificate_price(self, x: OfferRun) -> np.ndarray:
        """Price of the certificates of an offer in each month of the run [currency/MWh]."""
        return np.array([x.offer.price * x.factor(self.run.axis.years[m.year]) for m in self.months])

    def _certificates(self, t: TargetRun) -> list[OfferRun]:
        return [x for x in t.site.offers if x.offer.certificate] if CERTIFICATES in t.target.counts else []

    # ── the problem ──────────────────────────────────────────────────────────

    def contribute(self, problem: Problem) -> list[Any]:
        """Add the targets and the certificates; returns their terms of the objective."""
        m, extra = problem.m, []
        months = pd.RangeIndex(len(self.months), name="month")
        certificates: dict[str, Any] = {}
        for i, x in enumerate(self.offers):
            bought = certificates[x.offer.name] = m.add_variables(lower=0.0, coords=[months], name=f"{PREFIX}_certificates_{i}")
            for year in self.run.axis.years:
                mine, here = bought.sel(month=[j for j, x_ in enumerate(self.months) if x_.year == year.place]).sum(), any(y is year for y in x.years)
                tag = f"{PREFIX}_certificates_most_{i}{self.run.axis.tag(year)}"
                if not here:
                    m.add_constraints(mine <= 0, name=tag)
                elif x.offer.max_mwh is not None:
                    most = year.share * x.offer.max_mwh
                    m.add_constraints(mine == most if x.offer.signed else mine <= most, name=tag)
            worth = self.certificate_price(x) * [self.run.axis.years[month.year].weight for month in self.months]
            extra.append((bought * xr.DataArray(worth, coords=[months])).sum())
        hours = self.run.hours
        for i, t in enumerate(self.all):
            target, power = t.target, self.run.power_buses(t.site)
            due = target.share * load(problem.n, power)
            demand, counted = problem.sum(used(problem.n, power)), problem.sum(self._renewable(t))
            matched = None
            if target.matching == HOUR:
                matched = m.add_variables(lower=-np.inf, coords=[problem.index], name=f"{PREFIX}_matched_{i}")
                m.add_constraints(matched - (0 if counted is None else counted) <= 0, name=f"{PREFIX}_renewable_{i}")
                m.add_constraints(matched - (0 if demand is None else demand) <= problem.over(load(problem.n, power)), name=f"{PREFIX}_used_{i}")
            for j, at in self._parts(t):
                short = m.add_variables(lower=0.0, upper=0.0 if target.shortfall_price is None and not self.run.as_today else np.inf, name=f"{PREFIX}_short_{i}_{j}")
                reached = 1.0 * short
                part = counted if matched is None else 1.0 * matched
                if part is not None:
                    reached = reached + total(problem, part, hours * at)
                if demand is not None:
                    reached = reached - target.share * total(problem, demand, hours * at)
                for x in self._certificates(t):
                    bought = certificates[x.offer.name]
                    reached = reached + (bought.sel(month=j) if target.matching == MONTH else bought.sel(month=[k for k, x_ in enumerate(self.months) if x_.year == t.year.place]).sum())
                m.add_constraints(reached >= float((hours * at) @ due), name=f"{PREFIX}_{i}_{j}")
                extra.append(t.year.weight * (target.shortfall_price or 0.0) * short)
        return extra

    def _parts(self, t: TargetRun) -> list[tuple[int, np.ndarray]]:
        """The parts of its year in which a target must be met, each with its number: that of the month in the run, or 0 for the year."""
        return [(j, x.at) for j, x in enumerate(self.months) if x.year == t.year.place] if t.target.matching == MONTH else [(0, t.year.at)]

    def _short(self, m: Any, i: int) -> list[str]:
        return [name for name in m.variables if name.startswith(f"{PREFIX}_short_{i}_")]

    # ── the solution ─────────────────────────────────────────────────────────

    def collect(self, problem: Problem) -> None:
        m = problem.m
        for i, x in enumerate(self.offers):
            self.bought[x.offer.name] = np.maximum(np.asarray(m.variables[f"{PREFIX}_certificates_{i}"].solution, dtype=float).reshape(-1), 0.0)
        self._worth = {}
        for i, t in enumerate(self.all):
            power = self.run.power_buses(t.site)
            t.used = problem.value(used(problem.n, power)) + load(problem.n, power)
            t.counted = problem.value(self._renewable(t))
            own = np.array([m_.year == t.year.place for m_ in self.months])
            t.certificates = own * sum((self.bought[x.offer.name] for x in self._certificates(t)), np.zeros(len(self.months)))
            short = sum(float(m.variables[name].solution) for name in self._short(m, i))
            t.shortfall = short if short > 1e-6 * max(float((self.run.hours * t.year.at) @ np.abs(t.used)), 1.0) else 0.0
            if not (len(m.binaries) or len(m.integers)) and COUNT_OFFERS in t.target.counts:
                worth = self._worth.setdefault(t.site.site.name, np.zeros(len(problem.index)))
                if t.target.matching == HOUR:
                    worth -= np.asarray(m.constraints[f"{PREFIX}_renewable_{i}"].dual, dtype=float) * self.run.per_money
                else:
                    for j, at in self._parts(t):
                        worth += at * float(m.constraints[f"{PREFIX}_{i}_{j}"].dual) * self.run.hours * self.run.per_money

    def worth(self, site: SiteRun) -> np.ndarray:
        """What 1 MWh more of a renewable offer saves beyond its energy, for it helps the targets [currency/MWh by snapshot]."""
        return self._worth.get(site.site.name, np.zeros(len(self.run.hours)))

    # ── a target that cannot be met ──────────────────────────────────────────

    def reach(self, **solver: Any) -> str:
        """After a solve without a solution: how much of the targets can be reached when nothing else counts. Blank when they are not what keeps the run from a plan."""
        must = [(i, t) for i, t in enumerate(self.all) if t.target.shortfall_price is None]
        problem = Problem(self.run.n)
        m = problem.m
        if not must or not all(self._short(m, i) for i, _ in must):
            return ""
        missing = []
        for i, _ in must:
            for name in self._short(m, i):
                m.variables[name].update(upper=np.inf)
                missing.append(1.0 * m.variables[name])
        m.objective.expression = sum(missing[1:], missing[0])
        status, _ = m.solve(**solver)
        if str(status) != "ok":
            return ""
        self.collect(problem)
        said = []
        for _, t in must:
            if t.shortfall > 0:
                shares = self.shares(t)
                said.append(f"The target {t.target.name!r} of the site {t.site.site.name!r} asks for {t.target.share * 100:g} % by {t.target.matching}, and the plan that misses it least "
                            f"reaches {(shares[t.target.matching] or 0.0) * 100:.4g} %{f' in {t.year.number}' if self.run.axis.several else ''} with what is entered ({t.shortfall:,.1f} MWh are missing).")
        return " ".join([*said, "Lower share, add renewable offers, own renewable equipment or certificates (not for an hour target), or enter shortfall_price."]) if said else ""

    # ── what was reached ─────────────────────────────────────────────────────

    def shares(self, t: TargetRun) -> dict[str, float | None]:
        """The share reached, counted each way: over the year, in the worst month, and hour by hour."""
        hours = self.run.hours * t.year.at
        assert t.used is not None and t.counted is not None and t.certificates is not None
        needed = float(hours @ t.used)
        by_month = [x["share"] for x in self.by_month(t) if x["share"] is not None]
        matched = float(hours @ np.minimum(t.counted, t.used))
        return {"year": (float(hours @ t.counted) + float(t.certificates.sum())) / needed if needed > 0 else None, MONTH: min(by_month, default=None), HOUR: matched / needed if needed > 0 else None}

    def by_month(self, t: TargetRun) -> list[dict[str, Any]]:
        out = []
        for j, x in ((j, x) for j, x in enumerate(self.months) if x.year == t.year.place):
            w = self.run.hours * x.at
            needed, got, papers = float(w @ t.used), float(w @ t.counted), float(t.certificates[j])
            out.append({"month": x.label, "usedMwh": needed, "renewableMwh": got, "certificatesMwh": papers, "share": (got + papers) / needed if needed > 0 else None,
                        "hourShare": float(w @ np.minimum(t.counted, t.used)) / needed if needed > 0 else None})
        return out

    def by_hour_of_day(self, t: TargetRun) -> list[dict[str, Any]]:
        """The share of each hour of the day, matched in its own hour."""
        if not self.run.axis.dated:
            return []
        out, clock = [], np.asarray(self.run.axis.times.hour)
        for hour in sorted(set(clock[t.year.at])):
            w = self.run.hours * t.year.at * (clock == hour)
            needed = float(w @ t.used)
            out.append({"hour": int(hour), "usedMwh": needed, "share": float(w @ np.minimum(t.counted, t.used)) / needed if needed > 0 else None})
        return out

    def result(self, t: TargetRun) -> dict[str, Any]:
        """The block of one target."""
        x, shares = t.target, self.shares(t)
        needed = float((self.run.hours * t.year.at) @ t.used)
        return {
            "target": x.name, "year": t.year.number, "share": x.share, "matching": x.matching, "counts": list(x.counts), "shortfallPrice": x.shortfall_price, "usedMwh": needed, "dueMwh": x.share * needed,
            "renewableMwh": float((self.run.hours * t.year.at) @ t.counted), "certificatesMwh": float(t.certificates.sum()), "shortfallMwh": t.shortfall, "shortfallCost": t.shortfall * (x.shortfall_price or 0.0),
            "reached": shares[x.matching], "shareYear": shares["year"], "shareMonth": shares[MONTH], "shareHour": shares[HOUR], "months": self.by_month(t), "hoursOfDay": self.by_hour_of_day(t),
        }
