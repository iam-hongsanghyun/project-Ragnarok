r"""Flexible demand in a run with a day-ahead stage: its limits with the forecast load and with the actual load.

What a resource may do depends on the load it belongs to: a reduction cannot exceed it, a buffer counts from it, a level can be a share of it.
Day-ahead knows only the forecast load (:mod:`backend.run.engine.day_ahead`), so the resources are built twice, and every solve takes each row from the
version it knows:

Algorithm:
    $$ x_t = \begin{cases} x_t(D^{act}) & t < \kappa \\ x_t(\hat D) & t \ge \kappa \end{cases} $$
    ASCII: x[t] = x[t](actual load) for t < kappa, x[t](forecast load) from kappa on

    :math:`x_t`: a limit of the resource in snapshot t (MW or MWh), :math:`\kappa`: first row that holds a forecast in this solve
    (:data:`backend.run.engine.rolling.META_FORECAST_FROM`), :math:`D`: load (MW).

A load that comes in away from its forecast can leave a ``shift`` without a schedule, although each version has one: the buffer was filled or emptied
for the forecast. With load shedding in the run, two things then give way in the rows with actual values, each at the price of lost load: demand
above what the draw can cover is lost, and the draw may fall below its lower limit (:attr:`.flex_windows.Move.under`).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use
from backend.run.engine.day_ahead import Versions

from . import flex_network, flex_windows
from .flex import SHIFT, FlexResource
from .flex_network import LOAD_LINK
from .flex_windows import Move

META_FORECAST_FROM = use("engine.META_FORECAST_FROM")
SUFFIX = use("utils.SUFFIX")

_LIMITS = ("p_min_pu", "p_max_pu", "ramp_limit_up", "ramp_limit_down")


@dataclass
class Both:
    """The resources of a run as the solve sees them. ``planned``: by name, those that differ with the forecast load."""

    actual: list[Move]
    planned: dict[str, Move] = field(default_factory=dict)
    _seen: tuple[int, list[Move]] | None = None

    def now(self, n: pypsa.Network) -> list[Move]:
        """The resources with the values that the solve in hand knows."""
        first = (n.meta or {}).get(META_FORECAST_FROM)
        if not self.planned or first is None:
            return self.actual
        if self._seen is None or self._seen[0] != first:
            later = np.arange(len(n.snapshots)) >= int(first)
            self._seen = int(first), [_mixed(m, self.planned[m.name], later) if m.name in self.planned else m for m in self.actual]
        return self._seen[1]


def _mixed(a: Move, f: Move, later: np.ndarray) -> Move:
    def pick(x: np.ndarray | None, y: np.ndarray | None) -> np.ndarray | None:
        if x is None and y is None:
            return None
        blank = np.zeros(len(later))
        return np.where(later, blank if y is None else y, blank if x is None else x)

    calls = a.calls
    if a.calls is not None and f.calls is not None:
        calls = replace(a.calls, **{k: pick(getattr(a.calls, k), getattr(f.calls, k)) for k in ("low", "high", "levels")})
    return replace(a, low=pick(a.low, f.low), high=pick(a.high, f.high), demand=pick(a.demand, f.demand) if len(a.demand) else a.demand,
                   ramp=pick(a.ramp, f.ramp), relief=pick(a.relief, f.relief), calls=calls, under=None if a.under is None else a.under & ~later)


def _rows(n: pypsa.Network, values: np.ndarray, name: str) -> pd.DataFrame:
    return pd.DataFrame({name: values}, index=n.snapshots)


def apply(network: pypsa.Network, resources: list[FlexResource], notes: list[str], load: pd.DataFrame | None, **how: Any) -> tuple[Both, list[Versions]]:
    """:func:`.flex_network.apply` for both versions of the load. ``load``: the forecast (MW), ``None`` without a day-ahead stage.

    Returns the resources and the limits in ``network`` that have two versions. Raises ``ValueError`` when either version contradicts itself.
    """
    if load is None:
        return Both(flex_network.apply(network, resources, notes, **how)), []
    actual = network.get_switchable_as_dense("Load", "p_set")
    away = [str(x) for x in actual.columns if x in load and not np.array_equal(actual[x].to_numpy(float), load[x].to_numpy(float))]
    inputs = _old_links(network, actual, load, away)
    mine = [x for x in dict.fromkeys(r.load for r in resources) if x in away]
    if not mine:
        return Both(flex_network.apply(network, resources, notes, **how)), inputs

    other, before = network.copy(), {c: set(network.components[c].static.index) for c in ("links", "generators")}
    for x in mine:
        other.loads_t.p_set[x] = load[x].to_numpy(float)
    try:
        planned = {m.name: m for m in flex_network.apply(other, resources, [], **how)}
    except ValueError as exc:
        raise ValueError(f"With the day-ahead forecast of the load: {exc}") from exc
    home = {x: str(network.loads.at[x, "bus"]) for x in mine}
    moves = flex_network.apply(network, resources, notes, **how)
    if missing := {m.name for m in moves} ^ set(planned):
        raise ValueError(f"Flexible demand {', '.join(sorted(missing))}: it has something to do with the actual load and nothing with the forecast load, "
                         "or the other way round. Check the forecast of its load (0 in every hour of its window?), or its limits.")
    gives_way = {x: _shed_behind(network, x, home[x]) for x in mine}
    by_name = {r.name: r for r in resources}
    for m in moves:
        r = by_name.get(m.name)
        if r is not None and r.kind == SHIFT and gives_way.get(r.load):
            m.under = m.low > 0
    soft = {m.link for m in moves if m.under is not None}
    for component, class_name in (("links", "Link"), ("generators", "Generator")):
        static = network.components[component].static
        for name in [x for x in static.index if x not in before[component] and x in other.components[component].static.index]:
            sizes = float(static.at[name, "p_nom"]), float(other.components[component].static.at[name, "p_nom"])
            inputs += _two(network, component, name, sizes, {
                a: tuple(x.get_switchable_as_dense(class_name, a)[name].to_numpy(float) for x in (network, other)) for a in _LIMITS
            } | ({"p_min_pu": (np.zeros(len(network.snapshots)), other.links_t.p_min_pu[name].to_numpy(float))} if name in soft else {}))
    differ = {m.name: planned[m.name] for m in moves if m.link.removeprefix(LOAD_LINK) in mine or m.name in mine}
    return Both(moves, differ), inputs


def _two(network: pypsa.Network, component: str, name: str, sizes: tuple[float, float], limits: dict[str, tuple[np.ndarray, np.ndarray]]) -> list[Versions]:
    """Write the actual limits of one component for a size that holds both versions, and return the limits that differ."""
    size, out = max(sizes), []
    c = network.components[component]
    c.static.loc[name, "p_nom"] = size
    for attr, (now, planned) in limits.items():
        now, planned = now * sizes[0] / size, planned * sizes[1] / size
        if np.isnan(now).all() and np.isnan(planned).all():
            continue
        c.dynamic[attr][name] = pd.Series(now, index=network.snapshots)
        if not np.array_equal(now, planned, equal_nan=True):
            out.append(Versions(component, attr, _rows(network, now, name), _rows(network, planned, name)))
    return out


def _old_links(network: pypsa.Network, actual: pd.DataFrame, load: pd.DataFrame, away: list[str]) -> list[Versions]:
    """The links of the old settings are as large as the actual peak needs. A forecast peak above it widens them for the forecast rows."""
    out = []
    ones = np.ones(len(network.snapshots))
    for x in away:
        more = float(load[x].max() - actual[x].max())
        if LOAD_LINK + x in network.links.index and more > 0:
            size = float(network.links.at[LOAD_LINK + x, "p_nom"])
            out += _two(network, "links", LOAD_LINK + x, (size, size + more), {"p_max_pu": (ones, ones)})
    return out


def _shed_behind(network: pypsa.Network, load: str, home: str) -> bool:
    """Load shedding on the bus the load was moved to, as at its own bus ``home``. False when the run sheds no load."""
    bus = str(network.loads.at[load, "bus"])
    if home + SUFFIX not in network.generators.index:
        return False
    if bus + SUFFIX not in network.generators.index:
        network.add("Generator", bus + SUFFIX, **{**network.generators.loc[home + SUFFIX, ["carrier", "p_nom", "marginal_cost", "sign"]].to_dict(), "bus": bus})
    return True


def contribute(both: Both) -> Callable[[Any, Any], None]:
    """The rows of the resources for the solve in hand."""
    return lambda n, snapshots: flex_windows.contribute(n, snapshots, both.now(n))


def drawn_less(n: pypsa.Network, moves: list[Move]) -> dict[str, float]:
    """MWh by which the draw fell below its lower limit, by resource."""
    hours, out = n.snapshot_weightings["generators"].to_numpy(float), {}
    for m in moves:
        if m.under is not None and m.link in n.links_t.p0:
            short = np.where(m.under, m.low - n.links_t.p0[m.link].to_numpy(float), 0.0)
            if (mwh := float(np.where(short > 1e-3, short, 0.0) @ hours)) > 0:
                out[m.name] = mwh
    return out
