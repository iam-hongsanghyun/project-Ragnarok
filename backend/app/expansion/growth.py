r"""The growth limit of a carrier inside a solve: it counts what is new in an investment period, not what already stands.

PyPSA's row ``Carrier-growth_limit`` (``pypsa.optimization.global_constraints.define_growth_limit``) counts the whole size of an extendable unit in the first period in
which the unit is there. Where a unit of a limited carrier stands before the first period, :func:`limit_new_capacity` puts the row below in its place. Every other
model keeps PyPSA's row.

Algorithm:
    Before (PyPSA):

    $$ \sum_{i:\ a_i = p} P_i \;-\; r_c \sum_{i:\ a_i = p-1} P_i \;\le\; \bar G_c $$
    ASCII: sum of P[i] with a[i] = p  -  r[c] * sum of P[i] with a[i] = p-1  <=  G[c]

    After:

    $$ \sum_{i:\ a_i = p} N_i \;-\; r_c \sum_{i:\ a_i = p-1} N'_i \;\le\; \bar G_c, \qquad N_i = \max(P_i - S_i,\ 0), \qquad N'_i = P_i - S_i $$
    ASCII: sum of N[i] with a[i] = p  -  r[c] * sum of N'[i] with a[i] = p-1  <=  G[c];  N[i] = max(P[i] - S[i], 0);  N'[i] = P[i] - S[i]

    $$ S_i = \bar P_i \ \text{ if } b_i < p_0, \text{ else } 0 $$
    ASCII: S[i] = p_nom[i] if b[i] < p0, else 0

    A unit that cannot exceed what stands (:math:`P_i^{max} \le S_i`, so every unit that the run may only retire) has :math:`N_i = N'_i = 0`.

    :math:`P_i`: capacity of unit i that the run chooses (MW; MWh for a store, MVA for a line); :math:`S_i`: what of it stands before the first period (MW); :math:`\bar P_i`:
    its size in the sheet, ``p_nom`` / ``e_nom`` / ``s_nom`` (MW); :math:`P_i^{max}`: its upper bound (MW); :math:`b_i`: ``build_year``, blank = 0; :math:`p_0`: the first
    investment period (year); :math:`a_i`: the first period in which the unit is there; :math:`c`: the carrier of the units summed; :math:`\bar G_c`: ``max_growth`` (MW per
    period); :math:`r_c`: ``max_relative_growth``, at least 0 (MW per MW of the period before).

What stands is ``p_nom``, as in the results of an expansion (new = ``p_nom_opt - p_nom``), the room by part and the retirement; ``p_nom_min`` is only a bound. A unit
whose ``build_year`` is the first period or later stands nowhere yet, so its whole size is new. A unit of a fixed size is in no sum.

:math:`N_i` is a variable of its own (``N >= P - S``, ``N >= 0``) where the run may make a standing unit smaller as well as larger: what one unit loses then gives no
room to another. :math:`N'_i` has no such floor, because ``r * max(P - S, 0)`` on the side of the limit is not convex and would need integers, with which a run has no
prices. The two differ only where a standing unit is made smaller; the next period may then have less than the ratio allows, never more. :func:`notes` says so.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

import pandas as pd
import xarray as xr
from linopy import merge
from pypsa.descriptors import nominal_attrs

ROW = "Carrier-growth_limit"  # PyPSA's name


class _Units(NamedTuple):
    """The extendable units of one component whose carrier has a growth limit; every table is by unit."""

    component: str
    size: str  # p_nom, e_nom or s_nom
    carrier: pd.Series
    first: pd.DataFrame  # period x unit: 1 in the first period in which the unit is there
    stands: pd.Series  # MW that stand before the first period
    may_grow: pd.Series
    may_shrink: pd.Series


def _by_name(n: Any, table: Any) -> Any:
    """One row per asset: the scenarios of a stochastic run share the sizes."""
    return table.groupby(level="name").first() if n.has_scenarios else table


def _limits(n: Any) -> tuple[pd.Series, pd.Series]:
    """``(max_growth, max_relative_growth)`` of the carriers with a limit, read as PyPSA reads them."""
    found = n.components["carriers"].static[["max_growth", "max_relative_growth"]].astype(float)
    if n.has_scenarios:
        found = found.groupby(level="name").min()
    found = found[found["max_growth"] != math.inf]
    return found["max_growth"], found["max_relative_growth"].clip(lower=0.0)


def _units(n: Any, limited: pd.Index) -> Iterator[_Units]:
    periods = list(n.investment_periods)
    for component, size in nominal_attrs.items():
        c = n.components[component]
        if c.static.empty or "carrier" not in c.static:
            continue
        static = _by_name(n, c.static)
        there = pd.DataFrame({p: _by_name(n, c.get_active_assets(p)) for p in periods}).reindex(static.index)
        static = static[static["carrier"].isin(limited) & static[f"{size}_extendable"].astype(bool) & there.any(axis=1)]
        if static.empty:
            continue
        there = there.loc[static.index].T.astype(bool)
        stands = static[size].astype(float).fillna(0.0).where(static["build_year"] < periods[0], 0.0)
        yield _Units(component, size, static["carrier"], (there & (there.cumsum() == 1)).astype(float), stands,
                     may_grow=(stands == 0) | (static[f"{size}_max"] > stands), may_shrink=(stands > 0) & (static[f"{size}_min"] < stands))


def limit_new_capacity(n: Any, _snapshots: Any = None) -> None:
    """Hold ``n.model`` to the growth limits by what is new (an ``extra_functionality`` step). Nothing changes where no unit of a limited carrier stands."""
    m = n.model
    if ROW not in m.constraints:
        return
    most, ratio = _limits(n)
    found = list(_units(n, most.index))
    if not any((u.stands > 0).any() for u in found):
        return
    sums, right = [], pd.DataFrame(0.0, index=pd.Index(list(n.investment_periods), name="periods"), columns=most.index.rename("Carrier"))
    for u in found:
        names, carriers = u.carrier.index, u.carrier.rename("Carrier")
        both = u.may_grow & u.may_shrink
        counted = u.first * u.may_grow.astype(float)
        now = counted * (~both).astype(float)  # N = P - S, without a variable of its own
        before = counted.shift(periods=1, fill_value=0.0) * u.carrier.map(ratio)
        size = m[f"{u.component}-{u.size}"]
        parts = [(size.sel(name=names), now - before)]
        if both.any():
            own = names[both]
            new = m.add_variables(lower=0.0, coords=[own], name=f"growth_new_{u.component}")
            m.add_constraints(new - size.sel(name=own) >= -xr.DataArray(u.stands[own]), name=f"growth_new_{u.component}_floor")
            parts.append((new, u.first[own]))
        for variable, share in parts:
            share = xr.DataArray(share.rename_axis(index="periods", columns="name"))
            sums.append((variable * share).groupby(carriers.loc[share.indexes["name"]].to_xarray()).sum())
        right = right.add(((now - before) * u.stands).T.groupby(carriers).sum().T, fill_value=0.0)
    left = merge(sums) if len(sums) > 1 else sums[0]
    right = (right + most.rename_axis("Carrier")).rename_axis(index="periods", columns="Carrier")
    m.remove_constraints(ROW)
    m.add_constraints(left, "<=", xr.DataArray(right).reindex(left.indexes), name=ROW)


def then(extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
    """:func:`limit_new_capacity`, then ``extra_functionality``."""

    def both(n: Any, snapshots: Any) -> None:
        limit_new_capacity(n, snapshots)
        extra_functionality(n, snapshots)

    return both


def notes(n: Any) -> list[str]:
    """What the user must know of the ratio: the standing units whose loss it would count (see the module docstring)."""
    if len(n.investment_periods) < 2:
        return []
    most, ratio = _limits(n)
    names = [str(x) for u in _units(n, most.index) for x in u.carrier.index[u.may_grow & u.may_shrink & (u.carrier.map(ratio) > 0)]]
    if not names:
        return []
    return [f"max_relative_growth: if the run makes a unit that stands already smaller, what it loses is taken off what was new in that period, and the next period may add "
            f"less. It concerns {', '.join(names[:4])}{f' and {len(names) - 4} more' if len(names) > 4 else ''}. A lower bound equal to the size that stands (p_nom_min = p_nom) rules it out."]
