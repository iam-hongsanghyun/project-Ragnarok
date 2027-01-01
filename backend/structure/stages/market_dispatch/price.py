r"""The market price under ``price_rule = uniform``: a rule on the schedule without the grid, not a dual of the solver.

Algorithm:
    The units that may set the price are :math:`S` (``price_setters``). A unit sets it when it runs and could have given less:

    $$ M_t = \{ g \in S :\ p_{g,t} > \max(\underline P_{g,t} u_{g,t},\ p_{g,t-1} - \rho^-_g,\ p_{g,t+1} - \rho^+_g,\ 0) \}, \qquad SMP_t = \max_{g \in M_t} \pi_{g,t} $$
    ASCII: SMP[t] = max of pi[g,t] over the setters with p[g,t] > max(Pmin[g,t]*u[g,t], p[g,t-1] - rampdown[g], p[g,t+1] - rampup[g], 0)

    A unit at its full output counts: without it a dearer one would have been needed. One that is held up by its minimum load or a ramp does not: the
    market did not ask for that output. Units of the same price give the same number; the first name is noted. When no unit is left, the price is that of
    the cheapest setter that runs and can give one MW more, then of the cheapest one that can be used at all. An hour with lost load has the price of lost
    load (``shortage_sets_price``).

    ``price_setting`` = ``dearest`` takes the dearest unit of :math:`S` that runs, held up or not: :math:`SMP_t = \max_{g \in S:\, p_{g,t} > 0} \pi_{g,t}`
    (ASCII: max of pi[g,t] over the setters with p[g,t] > 0), and goes on as above when none runs.

    ``price_setting`` = ``balance`` takes what one MWh more of load would cost the schedule without the grid, with on/off as solved, so storage, imports and the
    shortage value set the price too and ``price_setters`` has no part in it:

    $$ SMP_t = \frac{1}{w_t}\,\frac{\partial C^M}{\partial L_t} $$
    ASCII: SMP[t] = (dC/dL[t]) / w[t], the dual of the balance of the hub

    The price of a unit is its offer, or its cost with a stated part of what it costs to be on (``commitment_in_price``):

    $$ \pi_{g,t} = c_{g,t} + \frac{z_g}{p_{g,t}} + \frac{K_g}{\sum_{\tau \in B} w_\tau p_{g,\tau}} $$
    ASCII: pi = c (none);  + z/p (no_load);  + K / (MWh of the run B that the start began) (no_load_and_start)

    :math:`p`: output (MW), :math:`\underline P`: minimum load (MW), :math:`u`: on, :math:`\rho^\pm`: ramp limits (MW per row), :math:`c`: variable cost or offer
    (currency/MWh), :math:`z`: no-load cost (currency/h), :math:`K`: start cost (currency), :math:`B`: the solved rows from the start to the next stop,
    :math:`w`: length of a row (h), :math:`C^M`: cost of the schedule without the grid (currency), :math:`L`: load (MW). A run that began before the day has no start cost
    left in it. Under offers a start and no-load cost is in the price only where the offer does not cover it (``offer_covers`` = ``energy``).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .settings import SHEET, Market
from .units import Fleet

ExchangeError = use("exchange.ExchangeError")
REDUCTION_PREFIX = use("utils.REDUCTION_PREFIX")

#: MW below which an output is a rounding of the solver.
_EPS = 1e-5


def held(f: Fleet, p: pd.DataFrame, on: pd.DataFrame) -> pd.DataFrame:
    """MW below which a unit could not have gone, by its minimum load and its ramps to the rows around it."""
    before = p.shift(1)
    before.iloc[0] = f.before.reindex(p.columns).to_numpy(dtype=float)
    floor = np.maximum((f.least * on).to_numpy(), 0.0)
    # a unit that starts or stops in the row is not on its ramp
    running = on.gt(0.5)
    was = running.shift(1, fill_value=True)
    after = running.shift(-1, fill_value=True)
    down = (before - f.ramp_down).where(was).fillna(-np.inf)
    up = (p.shift(-1) - f.ramp_up.shift(-1)).where(after).fillna(-np.inf)
    return pd.DataFrame(np.maximum.reduce([floor, down.to_numpy(), up.to_numpy()]), index=p.index, columns=p.columns)


def on_cost(f: Fleet, p: pd.DataFrame, on: pd.DataFrame, starts: pd.DataFrame, hours: np.ndarray, how: str) -> pd.DataFrame:
    """Currency/MWh that being on adds to the price of a unit (``commitment_in_price``)."""
    add = pd.DataFrame(0.0, index=p.index, columns=p.columns)
    if how == "none":
        return add
    giving = p.where(p > _EPS)
    add = (f.no_load / giving).fillna(0.0)
    if how == "no_load_and_start":
        for g in p.columns[(starts > 0.5).any().to_numpy() & (f.start_cost > 0).any().to_numpy()]:
            begins, runs = starts[g].to_numpy() > 0.5, on[g].to_numpy() > 0.5
            run = np.where(runs, np.cumsum(begins | (runs & ~np.concatenate([[True], runs[:-1]]))), -1)
            for k in np.unique(run[begins]):
                rows = run == k
                energy = float((p[g].to_numpy() * hours)[rows].sum())
                if energy > 0:
                    add.loc[rows, g] += float(f.start_cost[g].to_numpy()[rows][0]) / energy
    return add


def smp(f: Fleet, p: pd.DataFrame, on: pd.DataFrame, starts: pd.DataFrame, lost: np.ndarray, hours: np.ndarray, market: Market) -> tuple[np.ndarray, list[str]]:
    """``(price, who set it)`` for every solved row of the schedule without the grid."""
    may = [
        g for g in f.names
        if market.price_setters is None or f.carrier[g] in market.price_setters
    ]
    if not may:
        raise ExchangeError(f"{SHEET} (price_setters): no running unit has one of the carriers {', '.join(market.price_setters or ())}")
    how = market.commitment_in_price
    covered = market.offer_rule == "offer" and market.offer_covers == "all"
    if how is None or covered:
        costly = [g for g in may if (f.no_load[g] > 0).any() or (f.start_cost[g] > 0).any()]
        if costly and not covered:
            raise ExchangeError(f"{SHEET}: state commitment_in_price (none, no_load or no_load_and_start), because {costly[0]} has a start or no-load cost")
        how = "none"
    price = (f.price + on_cost(f, p, on, starts, hours, how))[may]
    if (blank := price.isna().any()).any():
        raise ExchangeError(f"{blank.idxmax()}: the price of its fuel is not known, so it cannot set the market price. Leave its carrier out of price_setters")
    floor = held(f, p, on)[may]
    give, most = p[may], f.most[may]
    reach = give.shift(1) + f.ramp_up[may]
    reach.iloc[0] = f.before.reindex(may).to_numpy(dtype=float) + f.ramp_up[may].iloc[0]
    room = np.fmin(most, reach) - give
    runs = give > _EPS
    choices = (
        (price.where(runs & (give > (0.0 if market.price_setting == "dearest" else floor) + _EPS)), "max"),
        (price.where(runs & (room > _EPS)), "min"),
        (price.where(most > _EPS), "min"),
    )
    value, who = np.full(len(p), np.nan), [""] * len(p)
    for frame, side in choices:
        open_rows = np.isnan(value) & frame.notna().any(axis=1).to_numpy()
        for t in np.flatnonzero(open_rows):
            row = frame.iloc[t]
            name = row.idxmax() if side == "max" else row.idxmin()
            value[t], who[t] = float(row[name]), str(name)
    short = np.flatnonzero(lost > _EPS)
    if len(short) and market.shortage_value is not None and market.chosen("shortage_sets_price", "load is not met in an hour"):
        for t in short:
            value[t], who[t] = market.shortage_value, "shortage"
    if np.isnan(value).any():
        raise ExchangeError(f"no unit can set the market price at {p.index[int(np.isnan(value).argmax())]}: none that may set it is available")
    return value, [w.removeprefix(REDUCTION_PREFIX).rpartition("@")[0] if w.startswith(REDUCTION_PREFIX) else w for w in who]
