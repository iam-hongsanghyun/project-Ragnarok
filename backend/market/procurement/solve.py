r"""Offers, tariff and export of the sites in the problem of a run.

An offer that is delivered is a generator on the meter bus: its size is the power signed, its output the energy taken. The tariff is a generator without a
limit, the export one that takes power. They are added to the built network, never to the sheets of the user.

Demand charge, tiers and levies: :mod:`.tariff`. The choice between tariffs: :mod:`.choice`.

Algorithm:
    $$ \min \sum_t w_t \Big( \tau_t i_t + \sum_k \big[(P_{k,t} + c_k)\, q_{k,t} + (P_{k,t} - \epsilon_k \pi_t)\, s_{k,t}\big] - \pi^x_t e_t \Big)
       + \sum_k \big( n f_k x_k + \bar P_k u_k \big) + \sum_j x_j \sum_t w_t g_{j,t} h_{j,t} + n F $$
    $$ q_{k,t} + s_{k,t} \le g_{k,t} x_k, \qquad u_k \ge \theta_k \sum_t w_t g_{k,t} x_k - \sum_t w_t (q_{k,t} + s_{k,t}), \qquad
       \underline{x}_k z_k \le x_k \le \overline{x}_k z_k, \qquad \sum_{k \in G} z_k \le 1, \qquad e_t \le \sum_{own} p_t $$
    ASCII: min sum_t w*( tau*i + sum_k [(P + c)*q + (P - eps*pi)*s] - px*e ) + sum_k ( n*f*x + Pm*u ) + sum_j x*sum_t(w*g*h) + n*F
           q + s <= g*x;  u >= theta*sum(w*g*x) - sum(w*(q + s));  xmin*z <= x <= xmax*z;  sum over a group of z <= 1;  e <= own output;  q, s, u, i, e >= 0

    q: energy of offer k that the site takes, s: its output that the site does not use and that is sold on, i: power bought under the tariff, e: power sold
    [MW]; x: power signed [MW]; z: signed or not; u: energy paid for and not taken [MWh]; P: price of the offer, c: its charges, tau: tariff, pi: market
    price, px: export price [currency/MWh]; Pm: mean of P over the profile, not below 0; eps, theta: excess_share, take_share; f: fixed cost
    [currency/MW/year]; F: fixed part of the tariff [currency/year]; h: payment of a settled offer j; g: profile; w: hours of a snapshot; n: hours of the
    run / 8760.

    Several years: the sum runs over the modelled years p with the weight omega_p (:mod:`.years`), prices, n, u and F are those of each year, and an offer that can begin in several
    years is there once for each start s, as equipment with build_year = s and lifetime = its term:
    $$ \sum_s z_{k,s} \le 1, \qquad \kappa_k = \frac{\sum_{p \in A} \omega_p\, \kappa_{k,p}}{\sum_{p \in A} \omega_p} $$
    ASCII: sum over s of z[k,s] <= 1;  kappa[k] = sum over A of omega*kappa[k,p] / sum over A of omega
    kappa_p: cost of 1 MW in the year p (fixed cost, settlement) [currency/MW]; A: the years in which it is in force. PyPSA charges one capital_cost in each active year with omega_p, so kappa
    gives the present value of the yearly costs.

    Variables exist only where a value asks for them: s with ``excess_share``, u with ``take_share``, the binary z with ``min_mw``,
    ``choose_one`` or several years to begin in, whole lots with ``lot_mw``. Without these, and without tiers whose price falls, the problem stays linear.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .flows import EXPORT, OFFER, PROGRAM, RESALE, TARIFF, Problem, Term, efficiency, ports, side_buses
from .programs import Programs
from .resolve import OfferRun, SiteRun
from .tables import ENERGIES, POWER, TARIFFS
from .target import Targets
from .tariff import Drawn, TariffRun
from .years import Axis, Year

emission_charges = use("emission_charges.package")
shedding_names = use("utils.shedding_names")

#: (site, energy).
Key = tuple[str, str]
CARRIERS = {OFFER: "offer", TARIFF: "tariff", EXPORT: "export", PROGRAM: "program"}
_UNUSED, _SIGNED = "procurement_unused", "procurement_signed"


class ProcurementRun:
    """The sites of one run: what was added to the network, and its solution."""

    def __init__(self, network: Any, sites: list[SiteRun], axis: Axis) -> None:
        self.n, self.sites = network, sites
        self.axis = axis
        weights = network.snapshot_weightings
        #: Hours of each snapshot in the cost, and in quantities of energy.
        self.cost_hours, self.hours = weights["objective"].to_numpy(dtype=float), weights["generators"].to_numpy(dtype=float)
        #: What 1 of a cost or of energy at each snapshot counts in the objective, and its inverse for dual values (0 where nothing counts).
        self.money = self.cost_hours * self.axis.discount
        self.per_money = np.divide(1.0, self.money, out=np.zeros(len(self.money)), where=self.money > 0)
        self.resold: dict[str, np.ndarray] = {}  # offer -> MW by snapshot
        self.unused: dict[str, np.ndarray] = {}  # offer -> MWh by year
        self.whole_numbers = False
        self.choices_of_year: set[str] = set()  # the yes or no of offers that can begin in several years
        #: Site and energy -> the tariff its problem is built with; :mod:`.choice` changes it from one solve to the next.
        self.chosen: dict[Key, TariffRun] = {(s.site.name, e): found[0] for s in sites for e in ENERGIES if (found := s.sold(e))}
        #: The own equipment of sites with gas keeps its present size: the reference :mod:`.choice` compares the plan with.
        self.as_today = False
        self.today: dict[str, dict[str, Any]] = {}  # site -> its summary in that reference, or why there is none
        #: Site -> tariff -> what a solve with it gave: ``cost`` [currency], up to a constant that is the same for all, and ``drawn`` (:class:`.tariff.Drawn`).
        self.compared: dict[str, dict[str, dict[str, Any]]] = {}
        self.asked: Any = None  # (row of the table of risk, stated scenarios), when there is one
        self.risk_found: dict[str, Any] | None = None  # the block of :mod:`.risk`
        self.grid: Any = None  # (the grid run whose price it has, what was done with it), in the loop of :mod:`.grid`
        self.off: list[str] = []  # names of the rows with active = no
        self.solver: dict[str, Any] = {}  # what the run was solved with
        self.unused_variables: list[tuple[str, str]] = []  # (variable, offer and year) of energy that is paid for and not taken
        self._most: dict[Key, np.ndarray] = {}
        self._peak_worth: dict[Key, np.ndarray] = {}  # site and energy -> what 1 MW through the meter adds to the demand charge by snapshot [currency/MWh]
        self._on_meter: dict[Key, list[tuple[str, np.ndarray]]] = {}  # site and energy -> the constraints of a peak that counts all power through the meter
        self._side = {s.site.name: self._side_buses(s) for s in sites}
        self.targets, self.programs = Targets(self), Programs(self)
        for site in sites:
            self._add(site)

    # ── the network ──────────────────────────────────────────────────────────

    def _add(self, run: SiteRun) -> None:
        for offer in run.offers:
            self._add_offer(run, offer)
        for tariff in run.tariffs:
            if tariff.sells:
                self.add_generator(TARIFF, tariff.name, run, tariff.energy, marginal_cost=tariff.energy_price(len(self.hours)))
        for program in run.programs:
            self.programs.add(run, program)
        if run.export is not None:
            # p is at most 0: the price is paid for each MWh that leaves
            self.add_generator(EXPORT, run.site.name, run, POWER, marginal_cost=run.export, p_min_pu=-1.0, p_max_pu=0.0)

    def add_generator(self, kind: str, name: str, run: SiteRun, energy: str, **values: Any) -> None:
        n, name, bus = self.n, kind + name, run.site.bus(energy)
        # gas is burnt at the site, so it has the carrier of its bus, and with it the emissions and the carbon price of the fuel
        carrier = CARRIERS[kind] if energy == POWER else n.buses.at[bus, "carrier"]
        if name in n.generators.index:
            raise ValueError(f"The model has a generator {name!r}, and the run needs this name for procurement. Rename the generator.")
        if carrier not in n.carriers.index:
            n.add("Carrier", carrier)
        series = {k: pd.Series(v, index=n.snapshots) if isinstance(v, np.ndarray) and k in ("marginal_cost", "p_max_pu", "p_min_pu") else v for k, v in values.items()}
        n.add("Generator", name, bus=bus, carrier=carrier, p_nom_extendable=True, **series)

    def _add_offer(self, run: SiteRun, x: OfferRun) -> None:
        o = x.offer
        size = {"p_nom_min": o.max_mw, "p_nom_max": o.max_mw} if o.signed else {"p_nom_max": o.max_mw, **({"p_nom_mod": o.lot_mw} if o.lot_mw else {})}
        if self.axis.several:
            size |= {"build_year": x.start, "lifetime": np.inf if o.term_years is None else o.term_years}
        fixed = self._level(x, self.fixed_cost)
        if o.delivered:
            self.add_generator(OFFER, x.label, run, o.energy, **size, p_max_pu=x.profile, marginal_cost=x.price + o.delivery_charge, capital_cost=fixed)
        elif o.settled:
            self.add_generator(OFFER, x.label, run, o.energy, **size, p_max_pu=0.0, capital_cost=fixed + self._level(x, self.settlement))

    def fixed_cost(self, x: OfferRun, year: Year) -> float:
        """Fixed cost of 1 MW of an offer in a year [currency/MW]."""
        return year.share * x.offer.fixed_cost if any(y is year for y in x.years) else 0.0

    def settlement(self, x: OfferRun, year: Year) -> float:
        """What 1 MW of a settled offer costs in a year [currency/MW]."""
        return float((self.cost_hours * year.at) @ (x.profile * x.price))

    @staticmethod
    def _level(x: OfferRun, of: Any) -> float:
        """One amount for each year in force whose present value is that of the yearly amounts ``of(x, year)``."""
        weight = sum(y.weight for y in x.years)
        return sum(y.weight * of(x, y) for y in x.years) / weight if weight > 0 else sum(of(x, y) for y in x.years) / len(x.years)

    def stands(self, component: str, name: str) -> np.ndarray:
        """1 at the snapshots in which own equipment stands, else 0: its years of build_year and lifetime in a run of several."""
        if not self.axis.several:
            return np.ones(len(self.hours))
        row = self.n.components[component].static.loc[name]
        return sum((y.at for y in self.axis.years if row["active"] and row["build_year"] <= y.number < row["build_year"] + row["lifetime"]), np.zeros(len(self.hours)))

    def cohorts(self, run: SiteRun) -> list[list[OfferRun]]:
        """The offers of a site, each with all the years in which it could begin."""
        found: dict[str, list[OfferRun]] = {}
        for x in run.offers:
            found.setdefault(x.offer.name, []).append(x)
        return list(found.values())

    def offers(self, *, resale: bool = False, take: bool = False) -> list[OfferRun]:
        found = [x for s in self.sites for x in s.offers if x.offer.delivered]
        return [x for x in found if (not resale or x.resale is not None) and (not take or x.offer.take_share > 0)]

    def size_is_free(self, x: OfferRun) -> bool:
        """Whether a larger size of an offer would cost the same: it is chosen, and nothing is paid for its size."""
        o = x.offer
        if o.signed or o.certificate or (o.delivered and o.take_share and any(self.mean_price(x, y) for y in x.years)):
            return False
        return self.cost_of_size("Generator", OFFER + x.label) == 0

    def cost_of_size(self, component: str, name: str) -> float:
        """Investment and fixed cost of 1 MW (a store: 1 MWh) in a modelled year, as the problem charges it [currency]."""
        return float(self.n.components[component].periodized_cost.sel(name=name))

    def mean_price(self, x: OfferRun, year: Year) -> float:
        """The price of energy that is paid for and not taken in a year [currency/MWh]: the mean over the profile; a price below 0 is not paid out for it."""
        made = self.cost_hours * x.profile * year.at
        return max(0.0, float(made @ x.price) / float(made.sum())) if made.any() else 0.0

    # ── the problem ──────────────────────────────────────────────────────────

    def contribute(self, n: Any, snapshots: Any) -> None:
        problem = Problem(n)
        m, index, of, over_time = problem.m, problem.index, problem.of, problem.over
        p, size = "Generator-p", "Generator-p_nom"

        extra: list[Any] = []
        self.unused_variables = []
        sold: dict[str, Any] = {}
        for i, x in enumerate(self.offers(resale=True)):
            name = OFFER + x.label
            s = sold[x.label] = m.add_variables(lower=0.0, coords=[index], name=f"{RESALE}_{i}")
            m.add_constraints(of(p, name) + s - over_time(x.profile) * of(size, name) <= 0, name=f"{RESALE}_limit_{i}")
            extra.append((s * over_time(self.money * (x.price - x.resale))).sum())
        for i, x in enumerate(self.offers(take=True)):
            name = OFFER + x.label
            for year in x.years:
                tag, hours = f"{i}{self.axis.tag(year)}", self.hours * year.at
                u = m.add_variables(lower=0.0, name=f"{_UNUSED}_{tag}")
                self.unused_variables.append((f"{_UNUSED}_{tag}", f"{x.label}{self.axis.tag(year)}"))
                paid = (of(p, name) * over_time(hours)).sum()
                if x.label in sold:
                    paid = paid + (sold[x.label] * over_time(hours)).sum()
                m.add_constraints(u + paid - x.offer.take_share * float(hours @ x.profile) * of(size, name) >= 0, name=f"{_UNUSED}_duty_{tag}")
                extra.append(year.weight * self.mean_price(x, year) * u)
        groups: dict[tuple[str, str], list[Any]] = {}
        chosen = [(x, len(xs) > 1) for s in self.sites for xs in self.cohorts(s) for x in xs if not x.offer.signed and not x.offer.certificate]
        for i, (x, several) in enumerate((x, several) for x, several in chosen if x.offer.min_mw > 0 or x.offer.choose_one or several):
            z = m.add_variables(binary=True, name=f"{_SIGNED}_{i}")
            self.choices_of_year |= {f"{_SIGNED}_{i}"} if several else set()
            if x.offer.choose_one:
                groups.setdefault(("group", x.offer.choose_one), []).append(z)
            elif several:  # an offer is signed once, in one of the years
                groups.setdefault(("offer", x.offer.name), []).append(z)
            m.add_constraints(of(size, OFFER + x.label) - x.offer.min_mw * z >= 0, name=f"{_SIGNED}_least_{i}")
            m.add_constraints(of(size, OFFER + x.label) - x.offer.max_mw * z <= 0, name=f"{_SIGNED}_most_{i}")
        for i, ((kind, group), members) in enumerate(groups.items()):
            in_force = sum(x.offer.signed for s in self.sites for x in s.offers if kind == "group" and x.offer.choose_one == group)
            m.add_constraints(sum(members[1:], 1.0 * members[0]) <= 1 - in_force, name=f"{_SIGNED}_one_of_{i}")
        for i, run in enumerate(self.sites):
            for tariff in run.tariffs:
                name, key = TARIFF + tariff.name, (run.site.name, tariff.energy)
                if tariff is not self.chosen[key]:
                    if tariff.sells:
                        m.add_constraints(1.0 * of(size, name) <= 0, name=f"procurement_not_chosen_{tariff.name}")
                elif tariff.charged:
                    bought = [of(p, name)] if tariff.sells else []
                    meter = [*bought, *(of(p, OFFER + x.label) for x in run.offers if x.offer.delivered and x.offer.energy == tariff.energy)]
                    use = Drawn(bought[0] if bought else None, sum(meter[1:], 1.0 * meter[0]) if meter else None)
                    extra += tariff.contribute(m, use, over_time, self.cost_hours, self._most.get(key), f"procurement_tariff_{i}{'' if tariff.energy == POWER else '_gas'}", self.axis)
                    self._on_meter[key] = tariff.peaks
        for run in self.sites:
            if run.export is not None:
                own = problem.sum([*self.own_output(run), *self.programs.sold(run)])
                m.add_constraints(of(p, EXPORT + run.site.name) + (0 if own is None else own) >= 0, name=f"procurement_export_{run.site.name}")
        if self.as_today:
            for run in (s for s in self.sites if s.site.gas_bus):
                for variable, name, size in self.chosen_sizes(run):
                    m.add_constraints(1.0 * of(variable, name) == size, name=f"procurement_today_{variable}_{name}")
        extra += self.targets.contribute(problem)
        extra += self.programs.contribute(problem)
        for term in extra:
            m.objective.expression = m.objective.expression + term

    def prepare(self) -> None:
        """What the problem needs to know of the whole network. Raises ``ValueError`` naming what has no greatest size where one is needed."""
        for run in self.sites:
            for energy in ENERGIES:
                if any(t.falling() for t in run.sold(energy)):
                    self._most[run.site.name, energy] = self._most_drawn(run, energy)

    def chosen_sizes(self, run: SiteRun) -> list[tuple[str, str, float]]:
        """``(variable, name, its size today)`` of the own equipment whose size the run chooses."""
        n, buses = self.n, self.buses(run)
        out = []
        for component, table, size in (("Generator", n.generators, "p_nom"), ("StorageUnit", n.storage_units, "p_nom"), ("Store", n.stores, "e_nom"), ("Link", n.links, "p_nom")):
            ends = ports(table) if component == "Link" else ["bus"]
            out += [(f"{component}-{size}", str(name), float(row[size])) for name, row in table.iterrows()
                    if row[f"{size}_extendable"] and any(row[c] in buses for c in ends) and not str(name).startswith(tuple(CARRIERS))]
        return out

    def _side_buses(self, run: SiteRun) -> set[str]:
        n = self.n
        ends = [tuple(row) for table in (n.links[ports(n.links)], n.lines[["bus0", "bus1"]], n.transformers[["bus0", "bus1"]]) for row in table.to_numpy()]
        carriers = n.buses["carrier"].replace("", "AC").to_dict()
        return set(side_buses(run.site.named, carriers, {carriers[s.site.meter] for s in self.sites}, ([b for b in e if b in carriers] for e in ends)))

    def buses(self, run: SiteRun) -> set[str]:
        """The buses of the site, and those of a battery, heat or gas that lead to it only."""
        return {*run.site.named, *self._side[run.site.name]}

    def power_buses(self, run: SiteRun) -> set[str]:
        """The buses of the site with the carrier of its meter."""
        carriers = self.n.buses["carrier"].replace("", "AC")
        return {b for b in run.site.buses if carriers[b] == carriers[run.site.meter]}

    def _most_drawn(self, run: SiteRun, energy: str) -> np.ndarray:
        """The most the site can take of an energy at each snapshot [MW]: its loads, and everything on these buses that can use it at its greatest size."""
        n, buses = self.n, self.power_buses(run) if energy == POWER else {run.site.gas_bus}
        loads = n.loads.index[n.loads["bus"].isin(buses)]
        out = np.maximum(n.get_switchable_as_dense("Load", "p_set")[loads].to_numpy(dtype=float), 0.0).sum(axis=1)
        endless = []
        ends = [c for c in n.links.columns if c.startswith("bus") and c[3:].isdigit()]
        for component, table, column in (("StorageUnit", n.storage_units, "bus"), ("Generator", n.generators, "bus"), *(("Link", n.links, c) for c in ends)):
            names = [x for x in table.index[table[column].isin(buses)] if not x.startswith(tuple(CARRIERS))]
            if not names:
                continue
            # what 1 MW of p takes from the bus: a link takes p at bus0 and gives p times its efficiency at the others
            takes: Any = 1.0 if column == "bus0" else -1.0
            if component == "Link" and column != "bus0":
                takes = -n.get_switchable_as_dense("Link", "efficiency" if column == "bus1" else f"efficiency{column[3:]}")[names].to_numpy(dtype=float)
            at = [takes * n.get_switchable_as_dense(component, a)[names].to_numpy(dtype=float) for a in ("p_min_pu", "p_max_pu")]
            most = np.maximum(np.maximum(*at), 0.0)
            size = table["p_nom_max"].where(table["p_nom_extendable"], table["p_nom"])[names].to_numpy(dtype=float)
            uses = most.max(axis=0) > 0
            endless += [x for x, s, u in zip(names, size, uses, strict=True) if u and not math.isfinite(s)]
            out = out + (most[:, uses] * size[uses]).sum(axis=1)
        endless += list(n.stores.index[n.stores["bus"].isin(buses)])
        if endless:
            raise ValueError(f"{TARIFFS}: a price that falls from one tier to the next needs the most the site can draw, and {', '.join(dict.fromkeys(endless))} has no greatest power. "
                             "Enter its p_nom_max (a store: put it behind a link).")
        return out

    def own_output(self, run: SiteRun) -> list[Term]:
        """Power that the site's own equipment puts on its power buses: generators, discharge of storage units, and links from another carrier (a battery, a CHP)."""
        n = self.n
        carriers, power = n.buses["carrier"].replace("", "AC"), self.power_buses(run)
        parts = [Term("Generator-p", g) for g in self.own_generators(run) if n.generators.at[g, "bus"] in power]
        parts += [Term("StorageUnit-p_dispatch", u) for u in n.storage_units.index[n.storage_units["bus"].isin(power)]]
        for link, row in n.links.iterrows():
            if carriers.get(row["bus0"]) == carriers[run.site.meter]:
                continue
            parts += [Term("Link-p", link, efficiency(n, link, c)) for c in ports(n.links) if c != "bus0" and row[c] in power]
        return parts

    def own_generators(self, run: SiteRun) -> list[str]:
        """The generators of the site that the user entered."""
        gens = self.n.generators
        ours = set(shedding_names(gens))
        return [g for g in gens.index[gens["bus"].isin(self.buses(run))] if g not in ours and not g.startswith(tuple(CARRIERS))]

    # ── the solution ─────────────────────────────────────────────────────────

    def collect(self) -> None:
        """Keep the variables of this module, and give the tariff and the export, which have no size of their own, the highest power they had."""
        n, m = self.n, self.n.model
        self.whole_numbers = bool(len(m.binaries) or len(m.integers))
        self.targets.collect(Problem(n))
        self.programs.collect(Problem(n))
        for key, peaks in self._on_meter.items():
            worth = self._peak_worth[key] = np.zeros(len(self.hours))
            for name, at in peaks if not self.whole_numbers else ():
                worth[at] += np.asarray(m.constraints[name].dual, dtype=float).reshape(-1) * self.per_money[at]
        for i, x in enumerate(self.offers(resale=True)):
            self.resold[x.label] = np.maximum(np.asarray(m.variables[f"{RESALE}_{i}"].solution, dtype=float), 0.0)
        for x in self.offers():
            if self.size_is_free(x):  # the solver keeps to its tolerance: take the noise off
                n.generators.loc[OFFER + x.label, "p_nom_opt"] = self.least_size(x, self.power(OFFER + x.label) + self.resold.get(x.label, 0.0))
        for x in self.offers(take=True):
            used = self.power(OFFER + x.label) + self.resold.get(x.label, 0.0)
            due = np.array([x.offer.take_share * float((self.hours * y.at) @ x.profile) * self.size(x) for y in self.axis.years])
            left = due - [float((self.hours * y.at) @ used) for y in self.axis.years]
            self.unused[x.label] = np.where(left > 1e-6 * due, left, 0.0)
        for name in n.generators.index[n.generators.index.str.startswith((TARIFF, EXPORT))]:
            n.generators.loc[name, "p_nom_opt"] = float(self.power(name).max(initial=0.0))

    def least_size(self, x: OfferRun, used: np.ndarray) -> float:
        """The smallest power that carries what was taken, within the least power and the lots of the offer [MW]."""
        o = x.offer
        on = x.profile > 0
        need = float((used[on] / x.profile[on]).max(initial=0.0))
        if need <= 1e-6 * o.max_mw:
            return 0.0
        need = max(need, o.min_mw)
        return math.ceil(need / o.lot_mw - 1e-6) * o.lot_mw if o.lot_mw else need

    def power(self, name: str) -> np.ndarray:
        """Output by snapshot [MW], and power sold for an export."""
        p = self.n.generators_t.p
        found = p[name].to_numpy(dtype=float) if name in p.columns else np.zeros(len(self.hours))
        return -found if name.startswith(EXPORT) else found

    def size(self, x: OfferRun) -> float:
        found = float(self.n.generators.at[OFFER + x.label, "p_nom_opt"])
        return 0.0 if abs(found) <= 1e-6 * x.offer.max_mw else found

    def resale_cost(self, x: OfferRun, year: Year) -> tuple[float, float]:
        """``(what the output that is sold on costs, what it brings)`` in a year [currency]."""
        s, w = self.resold.get(x.label), self.cost_hours * year.at
        return (0.0, 0.0) if s is None or x.resale is None else (float(w @ (s * x.price)), float(w @ (s * x.resale)))

    def unused_cost(self, x: OfferRun, year: Year) -> float:
        """What energy that is paid for and not taken costs in a year [currency]."""
        left = float(self.unused[x.label][year.place]) if x.label in self.unused else 0.0
        return self.mean_price(x, year) * left if left else 0.0

    def present(self, of: Any) -> float:
        """The present value of yearly amounts ``of(year)``."""
        return sum(y.weight * of(y) for y in self.axis.years)

    def objective_terms(self) -> list[dict[str, Any]]:
        """What the cost breakdown of the engine does not see, with its present value at the solution."""
        resale = sum(self.present(lambda y, x=x: np.subtract(*self.resale_cost(x, y))) for x in self.offers(resale=True))
        unused = sum(self.present(lambda y, x=x: self.unused_cost(x, y)) for x in self.offers(take=True))
        tariff: dict[str, float] = {}
        for run in self.sites:
            for t in self.in_force(run):
                for year in self.axis.years:
                    for label, value in t.in_year(year).beyond_energy(self.tariff_bill(t, year)).items():
                        tariff[label] = tariff.get(label, 0.0) + year.weight * value
        return [{"label": "Procurement: output sold on", "value": float(resale)}, {"label": "Procurement: paid and not taken", "value": unused},
                {"label": "Procurement: certificates", "value": sum(self.present(lambda y, x=x: self.certificate_cost(x, y)) for x in self.targets.offers)},
                {"label": "Procurement: shortfall of a target", "value": sum(t.year.weight * t.shortfall * (t.target.shortfall_price or 0.0) for t in self.targets.all)},
                {"label": "Procurement: penalty of a program", "value": sum(x.year.weight * self.programs.penalty(x) for _, x in self.programs.all)},
                *({"label": f"Procurement: {label}", "value": value} for label, value in tariff.items())]

    def in_force(self, run: SiteRun) -> list[TariffRun]:
        """The tariffs of the site in this problem, at most one for each energy."""
        return [self.chosen[key] for e in ENERGIES if (key := (run.site.name, e)) in self.chosen]

    def carbon_price(self, name: str) -> np.ndarray:
        """Carbon price on 1 MWh of a generator of this module [currency/MWh by snapshot]; 0 but for gas whose carrier states its emissions."""
        adder = emission_charges.adder_frame(self.n, emission_charges.plan_of(self.n))
        return adder[name].to_numpy(dtype=float) if name in adder.columns else np.zeros(len(self.hours))

    def certificates(self, x: OfferRun, year: Year) -> float:
        """Certificates of an offer that are bought in a year [MWh]."""
        return float(sum(q for m, q in zip(self.targets.months, self.targets.bought[x.offer.name], strict=True) if m.year == year.place))

    def certificate_cost(self, x: OfferRun, year: Year) -> float:
        """What the certificates of an offer cost in a year [currency]."""
        return x.offer.price * x.factor(year) * self.certificates(x, year)

    def drawn(self, tariff: TariffRun) -> Drawn:
        """The power drawn in this solution, with ``tariff`` in force."""
        bought = self.power(TARIFF + tariff.name)
        site = next(s for s in self.sites if tariff in s.tariffs)
        return Drawn(bought, sum((self.power(OFFER + x.label) for x in site.offers if x.offer.delivered and x.offer.energy == tariff.energy), bought))

    def tariff_bill(self, tariff: TariffRun, year: Year, drawn: Drawn | None = None) -> list[dict[str, Any]]:
        """The bill of a tariff in a year, for the power drawn in this solution or for ``drawn``."""
        return tariff.in_year(year).bill(self.drawn(tariff) if drawn is None else drawn, self.cost_hours, self.hours)

    # ── the price at which an offer would be taken ───────────────────────────

    def break_even(self, run: SiteRun, x: OfferRun) -> float | None:
        r"""The change of price at which an offer that is not taken would begin to be [currency/MWh, at most 0; at least 0 for a contract the site sells]; ``None`` = its profile is 0.

        Algorithm:
            $$ \delta^* = \max_{Y} \frac{\sum_{t \le Y} w_t g_t m_t - (\theta G - Y)^+ \bar P - n f}{\max(Y, \theta G)}, \qquad m_t = \max(\lambda_t - P_t - c,\; \epsilon \pi_t - P_t) $$
            ASCII: d = max over Y of ( sum of w*g*m over the best hours up to Y - max(theta*G - Y, 0)*Pm - n*f ) / max(Y, theta*G)

            The value of 1 MW at a price changed by d: the best hours are taken first. lambda: marginal price at the meter, plus what renewable energy is worth to the
            targets for a renewable offer, less what it adds to a demand charge that counts all power through the meter; G: energy of 1 MW of the
            profile [MWh]; Y: energy taken, at the end of each hour in the order of m, or theta*G. Settled: d = -(cost of 1 MW) / G.

            Several years: d is the change of the price of price_year, and the one at which the present value of 1 MW over the years in force is 0,
            $$ \sum_p \omega_p \max_Y \big( v_p(Y) - \delta f_p \max(Y, \theta G_p) \big) = 0 $$
            ASCII: sum over p of omega[p] * max over Y of ( v[p](Y) - d*f[p]*max(Y, theta*G[p]) ) = 0
            with v_p the numerator above and f_p what indexation makes of 1 in the year p. The sum is convex and falls with d, so Newton from a d that is too low finds the root.
        """
        found = [(y.weight * value, y.weight * per) for y in x.years for value, per in [self._worth_of(run, x, y)]]
        found = [(value, per) for value, per in found if (per > 0).any()]
        if not found:
            return None
        if x.offer.sold:  # a higher price is worth more: it is taken when the price rises to this
            return -min(0.0, sum(float(v[0]) for v, _ in found) / sum(float(p[0]) for _, p in found))
        shift = min(float(np.max(value[per > 0] / per[per > 0])) for value, per in found)
        for _ in range(sum(len(v) for v, _ in found) + 1 if len(found) > 1 else 0):
            best = [int(np.argmax(value - shift * per)) for value, per in found]
            value, per = (sum(pair[k][i] for pair, i in zip(found, best, strict=True)) for k in (0, 1))
            if per <= 0 or value / per <= shift:  # from here on it is used in no year
                break
            shift = value / per
        return min(0.0, float(shift)) if math.isfinite(shift) else None

    def _worth_of(self, run: SiteRun, x: OfferRun, year: Year) -> tuple[np.ndarray, np.ndarray]:
        """What 1 MW of an offer is worth in a year at its price, for each quantity that may be best [currency], and by how much a price that is 1 higher lowers it [MWh]."""
        o, made = x.offer, self.cost_hours * x.profile * year.at
        total, fixed = float(made.sum()), self.fixed_cost(x, year)
        if total <= 0:
            return np.zeros(1), np.zeros(1)
        factor = x.factor(year)
        if not o.delivered:
            return np.array([-(self.settlement(x, year) + fixed)]), np.array([total * factor])
        marginal = self.n.buses_t.marginal_price[run.site.bus(o.energy)].to_numpy(dtype=float)
        worth = marginal - x.price - o.delivery_charge - self._peak_worth.get((run.site.name, o.energy), 0.0) - self.carbon_price(OFFER + x.label)
        worth = worth + (self.targets.worth(run) if o.renewable and o.energy == POWER else 0.0)
        if x.resale is not None:
            worth = np.maximum(worth, x.resale - x.price)
        order = [t for t in np.argsort(-worth) if made[t] > 0]
        energy = np.concatenate([[0.0], np.cumsum(made[order])])
        value = np.concatenate([[0.0], np.cumsum((made * worth)[order])])
        duty = o.take_share * total
        at = np.unique(np.append(energy, duty))
        return np.interp(at, energy, value) - np.maximum(duty - at, 0.0) * (self.mean_price(x, year) if duty else 0.0) - fixed, np.maximum(at, duty) * factor
