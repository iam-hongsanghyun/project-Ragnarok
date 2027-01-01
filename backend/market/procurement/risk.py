r"""What the plan of a site costs in many scenarios, and the mix of contracts at each level of risk.

The plan is solved for the prices that are entered. Then the market price moves, and with it every price that follows it: each offer as its structure says, the tariff as its lines
say (not at all). Own equipment keeps its size and its operation; the contracts and how much is taken from each are chosen once, for all scenarios.

Algorithm:
    Price of scenario s, with the day-keeping draws tau of :mod:`.scenarios` and a level a for the whole scenario:
    $$ \pi_{s,t} = a_s\, \pi_{\tau_s(t)} + b_s, \qquad a_s = e^{\sigma z_s - \sigma^2/2}, \quad \sigma^2 = \ln(1 + v^2), \quad z_s \sim N(0, 1) $$
    ASCII: pi[s,t] = a[s]*pi[tau[s,t]] + b[s];  a = exp(sig*z - sig^2/2), sig^2 = ln(1 + v^2): mean 1, standard deviation v

    Cost of a scenario, C(x) the cost of the run and y its purchases:
    $$ c_s = C + \sum_{j,t} \big(W_{s,t} P_j(\pi_{s,t}) - w_t P_j(\pi_t)\big)\, y_{j,t} $$
    ASCII: c[s] = C + sum of (W[s,t]*P(pi[s,t]) - w[t]*P(pi[t]))*y[t]

    Mix for the weight lambda of risk (R. T. Rockafellar and S. Uryasev, "Optimization of conditional value-at-risk", Journal of Risk 2 (2000) 21-41):
    $$ \min \; (1-\lambda)\, \tfrac{1}{S} \sum_s c_s + \lambda\, R, \qquad R = \zeta + \tfrac{1}{(1-\alpha) S} \sum_s u_s, \qquad u_s \ge c_s - \zeta, \; u_s \ge 0 $$
    ASCII: min (1 - lam)*mean(c) + lam*R;  R = zeta + sum(u)/((1 - alpha)*S);  u >= c - zeta;  or min mean(c) with R <= B

    w: what 1 of money in the hour counts (hours times objective weight of the year); W: the same in the scenario: w, or with ``draws`` = all the sum of w over the places where the
    day of t is drawn; P: price of the energy of offer j by its terms; v: ``price_spread``; b: ``price_adder`` of a stated scenario; alpha: ``cvar_level``; B: ``cvar_most``;
    S: number of scenarios, all equally likely; u, zeta: excess over, and value at risk [currency].

    Load and output (``load_spread``, ``volume_spread`` and the factors of stated scenarios): the difference to the plan is bought, or not bought, at the energy price of the tariff,
    and where there is none at the market price. Under a tariff no more can be left out than is bought; the rest is lost.

These are rows of the problem of the run itself, so least sizes, lots, groups, contracts in force, targets and take-or-pay hold in every mix as they do in the plan.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import xarray as xr

from backend.app.hook_registry.table import use

from . import terms
from .flows import EXPORT, OFFER, PROGRAM, RESALE, TARIFF, Problem, Solution, load
from .resolve import OfferRun, SiteRun
from .scenarios import generate_scenarios
from .tables import CASES, GAS, POWER, RISK, WHOLE_DAY, Case, Risk

shedding_names = use("utils.shedding_names")
_log = logging.getLogger(__name__)
_PREFIX = "procurement_risk"
#: How far an operation that is held may move, as a part of it: the tolerance of the solver.
_HELD = 1e-6

METHOD = (
    "The scenarios are equally likely. Each keeps the plan's operation: the battery, the heat pump and the other own equipment do not react to the prices of a scenario, and what is taken from each contract is "
    "chosen once for all of them. A stochastic run would let them react; a run of a site cannot be stochastic yet.",
    "The peaks and with them the demand charge, take-or-pay, certificates, targets and the income from programs are those of the plan in every scenario.",
    "Every market-linked contract follows the price of the scenario by its own terms. The tariff does not follow the market. Sold surplus does where export_price names the same series as market_price.",
)
DRAWN = {
    False: "Drawn days bring their market price only, at the same hour of the day; load and output stay as planned.",
    True: "Drawn days bring their price, load, output and operation together, so a scenario is another sequence of the days of the run.",
}


def empirical_cvar(costs: np.ndarray, alpha: float) -> float:
    """CVaR of equally likely scenario costs, by the same definition as the rows of the problem (:meth:`Risks.contribute`).

    Reference: R. T. Rockafellar and S. Uryasev, "Conditional value-at-risk for general loss distributions",
    Journal of Banking & Finance 26 (2002) 1443-1471: the minimum over zeta below, which for scenarios is the mean of the worst
    (1 - alpha) S of them, where the scenario at the edge of the tail counts with the part of it that lies inside.

    Algorithm:
        $$ \\mathrm{CVaR}_\\alpha = \\min_\\zeta \\Big[ \\zeta + \\tfrac{1}{n} \\sum_s (c_s - \\zeta)^+ \\Big]
           = \\tfrac{1}{n} \\Big[ \\sum_{i \\le \\lfloor n \\rfloor} c_{(i)} + (n - \\lfloor n \\rfloor)\\, c_{(\\lfloor n \\rfloor + 1)} \\Big], \\quad n = (1-\\alpha) S $$
        ASCII: ``CVaR = (sum of the floor(n) largest costs + (n - floor(n)) * the next) / n, n = (1 - alpha) * S``

        Symbols: $c_s$ cost of scenario s and $c_{(i)}$ the i-th largest [currency], $S$ number of scenarios [-], $\\alpha$ tail level [-],
        $\\zeta$ value at risk [currency], $n$ scenarios in the tail [-]. A tail of less than one scenario is the worst one.
    """
    if len(costs) == 0:
        return 0.0
    n = (1.0 - alpha) * len(costs)
    inside = np.clip(n - np.arange(len(costs)), 0.0, 1.0)  # part of each scenario, from the worst, that lies in the tail
    return float(inside @ np.sort(costs)[::-1] / n)


def clock_hours(times: Any, hours: np.ndarray) -> np.ndarray:
    """How long each snapshot lasts on the clock [h], which is not what it stands for when days of a year were picked: the time to the next one.

    Where more than a day is missing after a snapshot, and for the last one, it is the length of the one before. Snapshots without a time last what they stand for.
    """
    if len(times) < 2 or not hasattr(times[0], "timestamp"):
        return hours
    steps = np.diff(np.asarray(times, dtype="datetime64[s]")).astype(float) / 3600
    steps = np.append(steps, steps[-1])
    usual = steps[steps <= 24]
    for i in np.flatnonzero(steps > 24):
        steps[i] = steps[i - 1] if i and steps[i - 1] <= 24 else (usual[0] if len(usual) else steps[i])
    return steps if (steps > 0).all() else hours


@dataclass
class Balance:
    """Where a difference of load and output is bought: at ``price`` by hour, and under a tariff not below 0."""

    tariff: str
    need: np.ndarray  #: (S, T) more load than planned [MW]
    less: list[tuple[str, np.ndarray]]  #: (offer, (S,) part of its output that is missing)
    worth: np.ndarray  #: (S, T) cost of 1 MW that is bought and not used


@dataclass
class Exposure:
    """The cost of each scenario less that of the run, as factors on variables of the problem."""

    fixed: np.ndarray  #: (S,)
    by: dict[tuple[str, str], np.ndarray] = field(default_factory=dict)  #: (variable, name) -> (S, T), or (S,) for a size
    source: dict[tuple[str, str], str] = field(default_factory=dict)  #: -> the offer it belongs to
    balance: list[Balance] = field(default_factory=list)

    def add(self, variable: str, name: str, factor: np.ndarray, offer: str = "") -> None:
        if np.any(factor):
            key = (variable, name)
            self.by[key] = self.by[key] + factor if key in self.by else factor
            self.source[key] = offer


class Risks:
    """The scenarios of a run."""

    def __init__(self, run: Any, risk: Risk, cases: list[Case]) -> None:
        self.run, self.risk, self.cases = run, risk, cases
        self.notes: list[str] = []
        count, hours = len(run.hours), run.hours
        drawn = []
        if risk.scenarios:
            for y in run.axis.years:
                at = np.flatnonzero(y.at)
                found = generate_scenarios(np.zeros(len(at)), n_bootstrap=risk.scenarios, block_hours=risk.block_hours, hours=clock_hours(run.axis.times[at], hours[at]),
                                           seed=[risk.seed, y.place] if run.axis.several else risk.seed)
                drawn.append(at[found.source[1:]])
                self.notes += [f"{y.number}: {n}" if run.axis.several else n for n in found.notes]
        #: (S, T) the snapshot whose price stands at each place.
        self.places = np.vstack([*([np.hstack(drawn)] if drawn else []), np.tile(np.arange(count), (len(cases), 1))]).astype(int)
        self.names = [f"drawn {i + 1}" for i in range(risk.scenarios)] + [c.name for c in cases]
        levels = self._levels()
        self.level = {k: np.concatenate([levels[k], [getattr(c, f"{k}_factor") for c in cases]]) for k in ("price", "gas_price", "load", "volume")}
        self.adder = {k: np.concatenate([np.zeros(risk.scenarios), [getattr(c, f"{k}_adder") for c in cases]]) for k in ("price", "gas_price")}
        #: (S, T) what 1 of money at each planned hour counts in each scenario.
        self.money = np.tile(run.money, (len(self.names), 1))
        if self.whole:
            for s, places in enumerate(self.places):
                self.money[s] = np.bincount(places, weights=run.money, minlength=count)
        self.exposure = self._exposure()

    @property
    def whole(self) -> bool:
        return self.risk.draws == WHOLE_DAY

    def _levels(self) -> dict[str, np.ndarray]:
        """A level of mean 1 for each drawn scenario; 1 where no spread is entered. More scenarios leave the first ones as they are."""
        normal = np.random.default_rng([self.risk.seed, 2**31]).standard_normal((self.risk.scenarios, 4))
        out = {}
        for i, key in enumerate(("price", "gas_price", "load", "volume")):
            variance = np.log1p(getattr(self.risk, f"{key}_spread") ** 2)
            out[key] = np.exp(np.sqrt(variance) * normal[:, i] - variance / 2)
        return out

    def _market(self, prices: np.ndarray, energy: str) -> np.ndarray:
        """The market price of each scenario at each planned hour (S, T)."""
        key = "gas_price" if energy == GAS else "price"
        return (np.tile(prices, (len(self.names), 1)) if self.whole else prices[self.places]) * self.level[key][:, None] + self.adder[key][:, None]

    # ── the cost of a scenario ───────────────────────────────────────────────

    def _exposure(self) -> Exposure:
        out = Exposure(np.zeros(len(self.names)))
        for site in self.run.sites:
            self._of_site(site, out)
        if self.whole:
            self._running(out)
        return out

    def _of_site(self, site: SiteRun, out: Exposure) -> None:
        run, money = self.run, self.run.money
        market = {POWER: site.market, GAS: site.gas_market}
        moved = {e: None if p is None else self._market(p, e) for e, p in market.items()}
        for x in site.offers:
            if x.offer.certificate:
                continue
            name, o, price = OFFER + x.label, x.offer, self._price(x, moved[x.offer.energy])
            volume = self._volume(x)[:, None]
            if o.settled:
                out.add("Generator-p_nom", name, (self.money * volume * x.profile * price - money * x.profile * x.price).sum(axis=1), o.name)
                continue
            beside = o.delivery_charge + run.carbon_price(name)
            out.add("Generator-p", name, self.money * volume * (price + beside) - money * (x.price + beside), o.name)
            if x.resale is not None:
                resale = o.excess_share * moved[o.energy]
                out.add(RESALE, x.label, self.money * volume * (price - resale) - money * (x.price - x.resale), o.name)
            if o.take_share:
                for y in x.years:
                    made = self.money * x.profile * y.at
                    total = made.sum(axis=1)
                    mean = np.maximum(np.divide((made * price).sum(axis=1), total, out=np.zeros(len(total)), where=total > 0), 0.0)
                    out.add("unused", f"{x.label}{run.axis.tag(y)}", y.weight * (mean - run.mean_price(x, y)), o.name)
        for tariff in run.in_force(site):
            if tariff.sells and self.whole:
                out.add("Generator-p", TARIFF + tariff.name, (self.money - money) * (tariff.energy_price(len(money)) + run.carbon_price(TARIFF + tariff.name)))
        if site.export is not None:
            follows = isinstance(site.site.export_price, str) and site.site.export_price == site.site.market_price
            out.add("Generator-p", EXPORT + site.site.name, self.money * (moved[POWER] if follows else site.export) - money * site.export)
        if (self.level["load"] != 1).any() or (self.level["volume"] != 1).any():
            self._differences(site, moved[POWER], out)

    def _price(self, x: OfferRun, market: np.ndarray | None) -> np.ndarray:
        """The price of an offer in each scenario (S, T) as in :func:`.resolve._begun`."""
        out = np.zeros(self.money.shape)
        for y in x.years:
            paid = None if market is None else market[:, y.at]
            out[:, y.at] = terms.price_of(x.offer.at_prices_of(x.factor(y)), paid, int(y.at.sum()))
        return out

    def _volume(self, x: OfferRun) -> np.ndarray:
        return self.level["volume"] if x.offer.profile else np.ones(len(self.names))

    def _differences(self, site: SiteRun, market: np.ndarray | None, out: Exposure) -> None:
        """What load and output that are not as planned cost."""
        run = self.run
        tariff = next((t for t in run.in_force(site) if t.energy == POWER and t.sells), None)
        need = (self.level["load"] - 1)[:, None] * load(run.n, run.power_buses(site))
        less = [(OFFER + x.label, 1 - self._volume(x)) for x in site.offers if x.offer.delivered and x.offer.energy == POWER and x.offer.profile]
        if tariff is not None:
            price = self.money * tariff.energy_price(len(run.money))
            out.balance.append(Balance(TARIFF + tariff.name, need, less, np.maximum(price, 0.0)))
        elif market is not None:
            price = self.money * market
        else:
            raise ValueError(f"{RISK}: load and output that differ from the plan are bought at the energy price of the tariff or at the market price, and the site {site.site.name!r} has neither. "
                             f"Enter one, or clear load_spread and volume_spread (in {CASES}: load_factor and volume_factor).")
        out.fixed += (price * need).sum(axis=1)
        for name, missing in less:
            out.add("Generator-p", name, price * missing[:, None])

    def _running(self, out: Exposure) -> None:
        """What own equipment costs to run, where the days of a scenario are others than those of the run."""
        n = self.run.n
        ours = (OFFER, TARIFF, EXPORT, PROGRAM)
        for component, variable, table in (("Generator", "Generator-p", n.generators), ("Link", "Link-p", n.links), ("StorageUnit", "StorageUnit-p_dispatch", n.storage_units), ("Store", "Store-p", n.stores)):
            names = [x for x in table.index if not str(x).startswith(ours) and not (component == "Generator" and x in shedding_names(n.generators))]
            if names:
                cost = n.get_switchable_as_dense(component, "marginal_cost")[names].to_numpy(dtype=float)
                for i, name in enumerate(names):
                    out.add(variable, str(name), (self.money - self.run.money) * cost[:, i])

    def _named(self, problem: Problem, variable: str, name: str) -> Any:
        """A variable of the problem, by snapshot or one number."""
        run = self.run
        if variable == RESALE:
            return problem.m[f"{RESALE}_{[x.label for x in run.offers(resale=True)].index(name)}"]
        if variable == "unused":
            return problem.m[next(v for v, label in run.unused_variables if label == name)]
        return problem.of(variable, name)

    def costs(self, problem: Problem, cost: float) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """``(cost of each scenario, what each offer costs more than in the run)`` at the solution the problem holds [currency]. ``cost``: that of the run."""
        offers: dict[str, np.ndarray] = {}
        out = cost + self.exposure.fixed
        values = {key: np.nan_to_num(np.asarray(self._named(problem, *key).solution, dtype=float)) for key in self.exposure.by}
        for key, factor in self.exposure.by.items():
            part = factor @ values[key] if factor.ndim == 2 else factor * float(values[key])
            out = out + part
            if offer := self.exposure.source[key]:
                offers[offer] = offers.get(offer, np.zeros(len(out))) + part
        for b in self.exposure.balance:
            left = -(b.need + sum(np.outer(missing, self._value(problem, name)) for name, missing in b.less)) - self._value(problem, b.tariff)
            out = out + (b.worth * np.maximum(left, 0.0)).sum(axis=1)
        return out, offers

    @staticmethod
    def _value(problem: Problem, name: str) -> np.ndarray:
        return np.nan_to_num(np.asarray(problem.of("Generator-p", name).solution, dtype=float))

    # ── the mix at a level of risk ───────────────────────────────────────────

    def _rows(self, problem: Problem) -> tuple[Any, Any]:
        """Add the scenarios to the problem; returns ``(mean, R)`` of what they cost more than the run."""
        m, e = problem.m, self.exposure
        numbers = np.arange(len(self.names))
        over = {"scenario": numbers, "snapshot": problem.index}

        def by_hour(values: np.ndarray) -> xr.DataArray:
            return xr.DataArray(values, coords=over, dims=("scenario", "snapshot"))

        def each(values: np.ndarray) -> xr.DataArray:
            return xr.DataArray(values, coords={"scenario": numbers}, dims="scenario")

        zeta = m.add_variables(name=f"{_PREFIX}_at")
        excess = m.add_variables(lower=0.0, coords={"scenario": numbers}, name=f"{_PREFIX}_excess")
        more: list[Any] = []
        mean: list[Any] = []
        for key, factor in e.by.items():
            variable = self._named(problem, *key)
            if factor.ndim == 2:
                more.append((variable * by_hour(factor)).sum("snapshot"))
                mean.append((variable * problem.over(factor.mean(axis=0))).sum())
            else:
                more.append(variable * each(factor))
                mean.append(float(factor.mean()) * variable)
        for i, b in enumerate(e.balance):
            lost = m.add_variables(lower=0.0, coords=over, name=f"{_PREFIX}_lost_{i}")
            left = lost + problem.of("Generator-p", b.tariff)
            for name, missing in b.less:
                left = left + problem.of("Generator-p", name) * by_hour(np.tile(missing[:, None], (1, len(problem.index))))
            m.add_constraints(left >= by_hour(-b.need), name=f"{_PREFIX}_lost_{i}")
            more.append((lost * by_hour(b.worth)).sum("snapshot"))
            mean.append((lost * by_hour(b.worth / len(numbers))).sum())
        rows = zeta + excess
        for part in more:
            rows = rows - part
        m.add_constraints(rows >= each(e.fixed), name=f"{_PREFIX}_over")
        tail = 1.0 * zeta + (1.0 / ((1.0 - self.risk.cvar_level) * len(numbers))) * excess.sum()
        return sum(mean[1:], mean[0]) if mean else 0.0 * zeta, tail

    def _hold(self, m: Any) -> dict[str, tuple[Any, Any]]:
        """Keep the size and the operation of everything that is no contract. Returns the limits that stood there."""
        free = (OFFER, TARIFF, EXPORT, *shedding_names(self.run.n.generators))
        stood = {}
        for name in [v for v in m.variables if v.split("-")[0] in ("Generator", "StorageUnit", "Store", "Link", "Line", "Transformer") and "-" in v]:
            variable = m.variables[name]
            items = next((d for d in variable.dims if d != "snapshot"), None)
            if items is None:
                continue
            at = variable.solution
            held = xr.DataArray([not str(x).startswith(free) for x in variable.coords[items].values], coords={items: variable.coords[items]}, dims=items) & at.notnull()
            if not bool(held.any()):
                continue
            stood[name] = (variable.lower.copy(), variable.upper.copy())
            room = 0.0 if name in m.binaries or name in m.integers else _HELD * np.maximum(np.abs(at), 1.0)
            at = np.round(at) if name in m.binaries or name in m.integers else at
            variable.update(lower=(at - room).where(held, variable.lower), upper=(at + room).where(held, variable.upper))
        return stood

    def mixes(self, total: float, **solver: Any) -> dict[str, Any]:
        """The plan in the scenarios, and the mix for each weight and each most CVaR.

        Args:
            total: what the plan costs [currency], with what the problem does not know (fixed parts, equipment that stands).
        """
        run = self.run
        problem = Problem(run.n)
        m = problem.m
        kept = Solution(m)
        costs, offers = self.costs(problem, total)
        out = {"plan": self._told(problem, costs), "mixes": [], "scenarios": [{"scenario": n, "cost": float(c)} for n, c in zip(self.names, costs, strict=True)], "offers": offers}
        if not (self.risk.weights or self.risk.most):
            return out
        before = {"variables": set(m.variables), "constraints": set(m.constraints)}
        stood = self._hold(m)
        try:
            mean, tail = self._rows(problem)
            steps = [("weight", w) for w in self.risk.weights] + [("most", b) for b in self.risk.most]
            lowest: float | None = None
            for kind, value in steps:
                found = self._solve(problem, kept, mean, tail, total, kind, value, solver)
                if found["reason"] and kind == "most":
                    if lowest is None:
                        least = self._solve(problem, kept, mean, tail, total, "weight", 1.0, solver)
                        lowest = least["cvar"]
                    if lowest is not None and lowest > value:
                        found["reason"] = f"No mix has a CVaR of {value:g} or less. The lowest that can be reached is {lowest:,.6g}."
                out["mixes"].append({"weight": value if kind == "weight" else None, "most": value if kind == "most" else None, **found})
        finally:
            m.remove_constraints([c for c in m.constraints if c not in before["constraints"]])
            kept.objective()
            for name in [v for v in m.variables if v not in before["variables"]]:
                m.remove_variables(name)
            for name, (lower, upper) in stood.items():
                m.variables[name].update(lower=lower, upper=upper)
            kept.restore()
        return out

    def _solve(self, problem: Problem, kept: Solution, mean: Any, tail: Any, total: float, kind: str, value: float, solver: dict[str, Any]) -> dict[str, Any]:
        m, limit = problem.m, f"{_PREFIX}_most"
        if kind == "most":
            m.add_constraints(kept.cost + tail <= value - total + kept.least, name=limit)
            m.objective.expression = kept.cost + mean
        else:
            m.objective.expression = kept.cost + (1.0 - value) * mean + value * tail
        try:
            status, condition = m.solve(solver_name=solver["solver_name"], **({"io_api": solver["io_api"]} if solver.get("io_api") else {}), **(solver.get("solver_options") or {}))
        except Exception as exc:  # noqa: BLE001 - the plan is never lost to this step
            _log.exception("procurement: a mix under risk failed")
            status, condition = "error", str(exc)
        finally:
            if kind == "most":
                m.remove_constraints(limit)
        _log.info("procurement: mix with %s=%g - status=%s condition=%s", kind, value, status, condition)
        if str(status) != "ok":
            return {"offers": [], "expected": None, "cvar": None, "best": None, "worst": None, "planned": None, "reason": f"No mix was found: the solver said {condition}."}
        planned = total + float(kept.cost.solution) - kept.least
        return self._told(problem, self.costs(problem, planned)[0], planned)

    def _told(self, problem: Problem, costs: np.ndarray, planned: float | None = None) -> dict[str, Any]:
        """A mix: what is signed, and the spread of its cost [currency]."""
        run, hours, rows = self.run, self.run.hours * sum(y.stands * y.at for y in self.run.axis.years), []
        for site in run.sites:
            for xs in run.cohorts(site):
                if xs[0].offer.certificate:
                    continue
                signed = [(x, self._size(problem, x)) for x in xs]
                x, mw = max(signed, key=lambda pair: pair[1])
                rows.append({"offer": x.offer.name, "mw": mw, "start": x.start if mw > 0 and run.axis.several else None,
                             "energyMwh": float(hours @ self._value(problem, OFFER + x.label)) if x.offer.delivered else None})
        return {"offers": rows, "expected": float(costs.mean()), "cvar": empirical_cvar(costs, self.risk.cvar_level), "best": float(costs.min()), "worst": float(costs.max()), "planned": planned, "reason": ""}

    def _size(self, problem: Problem, x: OfferRun) -> float:
        run, name = self.run, OFFER + x.label
        size = float(problem.of("Generator-p_nom", name).solution)
        if x.offer.delivered and run.size_is_free(x):
            resold = np.asarray(self._named(problem, RESALE, x.label).solution, dtype=float) if x.resale is not None else 0.0
            return run.least_size(x, self._value(problem, name) + resold)
        return 0.0 if abs(size) <= 1e-6 * x.offer.max_mw else size

    # ── the result ───────────────────────────────────────────────────────────

    def result(self, found: dict[str, Any], planned: dict[str, float]) -> dict[str, Any]:
        """The block ``risk``. ``planned``: cost of each offer in the plan [currency]."""
        r, level = self.risk, self.risk.cvar_level
        offers = []
        for name, cost in planned.items():
            of = cost + found["offers"].get(name, np.zeros(len(self.names)))
            offers.append({"offer": name, "planned": cost, "expected": float(of.mean()), "cvar": empirical_cvar(of, level), "best": float(of.min()), "worst": float(of.max())})
        used = {"cvarLevel": level, "drawn": r.scenarios, "stated": [c.name for c in self.cases], "seed": r.seed if r.scenarios else None, "blockHours": r.block_hours if r.scenarios else None,
                "draws": r.draws if r.scenarios else None, "priceSpread": r.price_spread, "gasPriceSpread": r.gas_price_spread, "loadSpread": r.load_spread, "volumeSpread": r.volume_spread}
        notes = [*METHOD, *([DRAWN[self.whole]] if r.scenarios else []), *self.notes]
        if (self.level["load"] != 1).any() or (self.level["volume"] != 1).any():
            notes.append("Load or output that is not as planned is bought or left out at the energy price of the tariff, and without one at the market price. A higher peak is not charged.")
        if self.run.compared:
            notes.append("Every mix is under the tariff of the plan.")
        return {"name": r.name, **used, "plan": {**found["plan"], "planned": None}, "mixes": found["mixes"], "scenarios": found["scenarios"], "offers": offers, "notes": notes}


def refuse(risk: Risks) -> None:
    """Raises ``ValueError`` for what the scenarios cannot hold."""
    run = risk.run
    moving = [c for c, on in (("draws = all", risk.whole), ("load_spread, volume_spread, load_factor or volume_factor", (risk.level["load"] != 1).any() or (risk.level["volume"] != 1).any())) if on]
    tiered = [t.name for s in run.sites for t in s.tariffs if t.tiered]
    if moving and tiered:
        raise ValueError(f"{RISK}: {' and '.join(moving)} changes the quantity of a month, and the tariff {', '.join(tiered)} has tiers, whose price depends on it. "
                         "Clear that, or take a tariff without tiers; the market price may still move.")
