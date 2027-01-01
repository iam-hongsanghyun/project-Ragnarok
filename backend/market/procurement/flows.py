r"""What goes in and out of a site, as terms of the problem: one list gives the expression of a constraint and, after the solve, its value.

Algorithm:
    Power the site uses, and its renewable part, at snapshot t:
    $$ D_t = d_t + \sum_{u} (p^{in}_{u,t} - p^{out}_{u,t}) + \sum_{l} \Big( [0 \in B]\, p_{l,t} - \sum_{j \in B} \eta_{l,j,t}\, p_{l,t} \Big) $$
    $$ R_t = \sum_{k\,\text{renewable}} q_{k,t} + \sum_{g\,\text{renewable}} p_{g,t} - e_t - \sum_c v_{c,t} $$
    ASCII: D = load + charging - discharging of storage + power that links take from the power buses - power they give back
           R = energy of renewable offers + output of renewable own equipment - power sold - power delivered to programs

    B: power buses of the site. A link out of a carrier that the site's power cannot reach (a CHP on bought gas) makes power; its output is no power given back and is
    not taken from D. So a heat pump raises D, and storage counts with its losses: energy counts in the hour it comes from outside, and not again when a battery gives it
    back. D is what the site buys and makes, less what it sells. [MW]
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

import numpy as np
import xarray as xr

#: What is added to the network: a generator with the name of its row behind one of these.
OFFER, TARIFF, EXPORT, PROGRAM = "Offer: ", "Tariff: ", "Export: ", "Program: "
#: Variable of the output of an offer that is sold on, followed by its number.
RESALE = "procurement_resale"


class Term(NamedTuple):
    """``factor`` x the variable ``variable`` of the component ``name``; blank = the variable is one of its own by snapshot."""

    variable: str
    name: str
    factor: Any = 1.0


class Problem:
    """The linopy model of a network with short names for what the module needs of it."""

    def __init__(self, network: Any) -> None:
        self.n, self.m, self.index = network, network.model, network.snapshots

    def over(self, values: np.ndarray) -> xr.DataArray:
        return xr.DataArray(np.broadcast_to(values, (len(self.index),)), coords={"snapshot": self.index}, dims="snapshot")

    def of(self, variable: str, name: str) -> Any:
        found = self.m[variable]
        if not name:
            return found
        return found.sel({next(d for d in found.dims if d != "snapshot"): name}, drop=True)

    def sum(self, terms: Iterable[Term]) -> Any | None:
        """The sum of the terms by snapshot; ``None`` where there is none."""
        parts = [self.of(t.variable, t.name) * self.over(t.factor) for t in terms]
        return sum(parts[1:], parts[0]) if parts else None

    def value(self, terms: Iterable[Term]) -> np.ndarray:
        """The same sum at the solution [MW by snapshot]; what does not stand in a year gives 0."""
        return sum((np.nan_to_num(np.asarray(self.of(t.variable, t.name).solution, dtype=float)) * t.factor for t in terms), np.zeros(len(self.index)))


class Solution:
    """The solution a model holds, to put back after it was solved for something else."""

    def __init__(self, m: Any) -> None:
        self.m, self.cost, self.least = m, m.objective.expression, float(m.objective.value)
        self.values = {name: v.solution.copy() for name, v in m.variables.items()}
        self.duals = {name: m.constraints[name].dual.copy() for name in m.constraints if _has_dual(m.constraints[name])}

    def objective(self) -> None:
        self.m.objective.expression = self.cost
        self.m.objective.set_value(self.least)

    def prices(self) -> None:
        for name, values in self.duals.items():
            self.m.constraints[name].dual = values

    def restore(self) -> None:
        self.objective()
        for name, values in self.values.items():
            self.m.variables[name].solution = values
        self.prices()


def _has_dual(constraint: Any) -> bool:
    try:
        return constraint.dual is not None
    except AttributeError:
        return False


def total(problem: Problem, expression: Any, weights: np.ndarray) -> Any:
    """Sum over the snapshots, weighted."""
    return (expression * problem.over(weights)).sum()


# ── the buses of a site ──────────────────────────────────────────────────────

def side_buses(named: Iterable[str], carriers: Mapping[str, str], power: set[str], connections: Iterable[Iterable[str]]) -> list[str]:
    """The buses of another carrier (a battery, heat, gas) that lead to the buses ``named`` and nowhere else.

    Args:
        carriers: carrier of each bus.
        power: carriers of the meters: a bus with one of them is part of a site only when it is named.
        connections: the buses each connection stands on.
    """
    named, beside = set(named), {}
    for ends in map(set, connections):
        for end in ends if len(ends) > 1 else ():
            beside.setdefault(end, set()).update(ends - {end})
    found: list[str] = []
    seen = set(named)
    for start in beside:
        if start in seen or carriers.get(start) in {None, *power}:
            continue
        group, todo, outside = [], [start], False
        seen.add(start)
        while todo:
            bus = todo.pop()
            group.append(bus)
            for other in beside[bus] - named:
                if carriers.get(other) in {None, *power}:
                    outside = True
                elif other not in seen:
                    seen.add(other)
                    todo.append(other)
        found += [] if outside else group
    return found


# ── power of the site ────────────────────────────────────────────────────────

def ports(links: Any) -> list[str]:
    """The bus columns of the links."""
    return [c for c in links.columns if c.startswith("bus") and c[3:].isdigit()]


def efficiency(n: Any, link: str, port: str) -> np.ndarray:
    """Output at ``port`` for each MW that goes in, by snapshot."""
    return n.get_switchable_as_dense("Link", "efficiency" if port == "bus1" else f"efficiency{port[3:]}")[link].to_numpy(dtype=float)


def _reached(n: Any, power: set[str]) -> set[str]:
    """Buses of other carriers that power of the site gets to (battery, heat, hydrogen)."""
    found: set[str] = set()
    outputs = [c for c in ports(n.links) if c != "bus0"]
    while new := {row[c] for _, row in n.links.iterrows() if row["bus0"] in power | found for c in outputs if row[c] and row[c] in n.buses.index} - found - power:
        found |= new
    return found


def makers(n: Any, power: set[str]) -> dict[str, np.ndarray]:
    """Links that make power from another carrier, a CHP for one, with their output for each MW that goes in. A battery behind links is none: it gives back."""
    back, out = _reached(n, power), {}
    for link, row in n.links.iterrows():
        if row["bus0"] in power or row["bus0"] in back:
            continue
        made = [np.maximum(efficiency(n, link, c), 0.0) for c in ports(n.links) if c != "bus0" and row[c] in power]
        if made:
            out[link] = sum(made)
    return out


def used(n: Any, power: set[str]) -> list[Term]:
    """D without the loads, which are no variables."""
    out: list[Term] = []
    for unit in n.storage_units.index[n.storage_units["bus"].isin(power)]:
        out += [Term("StorageUnit-p_store", unit), Term("StorageUnit-p_dispatch", unit, -1.0)]
    out += [Term("Store-p", s, -1.0) for s in n.stores.index[n.stores["bus"].isin(power)]]
    making = makers(n, power)
    for link, row in n.links.iterrows():
        taken = float(row["bus0"] in power) - sum((efficiency(n, link, c) for c in ports(n.links) if c != "bus0" and row[c] in power), np.zeros(len(n.snapshots)))
        taken = taken + making.get(link, 0.0)
        if np.any(taken):
            out.append(Term("Link-p", link, taken))
    return out


def load(n: Any, buses: set[str]) -> np.ndarray:
    """The loads on these buses [MW by snapshot]."""
    names = n.loads.index[n.loads["bus"].isin(buses)]
    return n.get_switchable_as_dense("Load", "p_set")[names].sum(axis=1).to_numpy(dtype=float)
