"""The units that sell electricity, as frames on the solved rows: what they give at the electric bus, what they could give, and what it costs."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .problem import Values
from .supply import Supply

store_link_pairs = use("utils.store_link_pairs")


@dataclass
class Fleet:
    """Generators, sold reductions and fuel-to-power links. Frames are rows by unit; MW are what reaches the electric bus."""

    names: list[str]
    carrier: pd.Series
    size: pd.Series  # MW
    most: pd.DataFrame  # MW it can give
    least: pd.DataFrame  # MW it must give while it is on
    price: pd.DataFrame  # currency/MWh the dispatch uses: the cost, or the offer
    cost: pd.DataFrame  # currency/MWh, evaluated
    ramp_up: pd.DataFrame  # MW per row, inf without a limit
    ramp_down: pd.DataFrame
    before: pd.Series  # MW before the first row, NaN when nobody knows
    committable: pd.Series
    start_cost: pd.DataFrame  # currency per start; this and the next two are evaluated, like ``cost``
    stop_cost: pd.DataFrame
    no_load: pd.DataFrame  # currency per hour while it is on
    bus: pd.Series  # the electric bus it sells at
    share: pd.DataFrame  # MW at the electric bus per MW of the problem's variable: the efficiency of a link, else 1
    carbon: pd.DataFrame = field(default_factory=pd.DataFrame)  # part of ``cost`` that is carbon, of the units whose carbon is a payment of its own
    co2: pd.DataFrame = field(default_factory=pd.DataFrame)  # t/MWh of the same units


def _join(parts: list[pd.DataFrame], sns: pd.Index) -> pd.DataFrame:
    return pd.concat(parts, axis=1) if parts else pd.DataFrame(index=sns, dtype=float)


def fleet(s: Supply, market: Values) -> Fleet:
    """What every unit is and can do. ``market`` gives the output of the fuel supplies, whose price a link passes on."""
    generators, links = [*s.generators, *s.reductions], s.plant_links()
    fuel = _fuel_prices(s, market, links)
    frames: dict[str, list[pd.DataFrame]] = {k: [] for k in ("most", "least", "price", "cost", "up", "down", "start", "stop", "idle", "share")}
    series: dict[str, list[pd.Series]] = {k: [] for k in ("carrier", "size", "before", "committable", "bus")}
    for component, names in (("Generator", generators), ("Link", links)):
        if not names:
            continue
        static = s.n.components[f"{component.lower()}s"].static.loc[names]
        size = static["p_nom"].astype(float)
        share = s.dense("Link", "efficiency")[names] if component == "Link" else pd.DataFrame(1.0, index=s.sns, columns=names)
        real = share.where(share > 0)
        own = s.dense(component, "marginal_cost")[names]
        price = (own + fuel) / real if component == "Link" else own
        frames["share"].append(share)
        frames["most"].append(s.dense(component, "p_max_pu")[names] * size * share)
        frames["least"].append(s.dense(component, "p_min_pu")[names] * size * share)
        frames["price"].append(price)
        frames["cost"].append(price if component == "Link" else own.assign(**{g: s.cost[g] for g in s.generators}))
        for key, attr in (("up", "ramp_limit_up"), ("down", "ramp_limit_down")):
            frames[key].append((s.dense(component, attr)[names] * size).fillna(np.inf) * share)
        for key, attr in (("start", "start_up_cost"), ("stop", "shut_down_cost"), ("idle", "stand_by_cost")):
            frames[key].append((s.on_cost[attr] if component == "Generator" else s.dense(component, attr))[names])
        series["carrier"].append(static["carrier"].astype(str))
        series["size"].append(size * share.iloc[0])
        series["before"].append(static["p_init"].astype(float) * share.iloc[0])
        series["bus"].append(static["bus1" if component == "Link" else "bus"].astype(str))
        series["committable"].append(static["committable"].astype(bool))
    f = {k: _join(v, s.sns) for k, v in frames.items()}
    c = {k: pd.concat(v) if v else pd.Series(dtype=object) for k, v in series.items()}
    return Fleet(
        [*generators, *links], c["carrier"], c["size"], f["most"], f["least"], f["price"], f["cost"], f["up"], f["down"], c["before"], c["committable"],
        f["start"], f["stop"], f["idle"], c["bus"], f["share"], *_carbon(s, market, links),
    )


def _carbon(s: Supply, market: Values, links: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The carbon in the cost (currency/MWh) and the emissions (t/MWh) at the electric bus; a link takes both from the supply that sets its fuel price."""
    if s.carbon.columns.empty:
        return pd.DataFrame(index=s.sns), pd.DataFrame(index=s.sns)
    mine = [g for g in s.generators if g in s.carbon]
    out = [{g: x[g] for g in mine} for x in (s.carbon, s.co2)]
    share, price = s.dense("Link", "efficiency"), s.dense("Generator", "marginal_cost")
    for link in links:
        here = _supplies(s, link)
        if not any(g in s.carbon for g in here):
            continue
        used = price[here].where(market["Generator-p"][here] > 1e-6)
        first = np.where(used.notna().any(axis=1), used.fillna(-np.inf).to_numpy().argmax(axis=1), price[here].to_numpy().argmin(axis=1))
        for frame, x in zip(out, (s.carbon, s.co2), strict=True):
            frame[link] = pd.Series(x.reindex(columns=here).to_numpy()[np.arange(len(first)), first], index=s.sns) / share[link].where(share[link] > 0)
    return pd.DataFrame(out[0], index=s.sns), pd.DataFrame(out[1], index=s.sns)


def _supplies(s: Supply, link: str) -> list[str]:
    """What supplies the fuel bus of a link."""
    g = s.n.generators
    return [x for x in g.index[(g["bus"] == s.n.links.at[link, "bus0"]) & g["active"].astype(bool)] if x not in s.shedding]


def _fuel_prices(s: Supply, market: Values, links: list[str]) -> pd.DataFrame:
    """Currency per MWh of fuel at each link: the dearest supply in use on its fuel bus, else the cheapest one there. NaN where nothing is supplied."""
    out = pd.DataFrame(np.nan, index=s.sns, columns=links)
    cost = s.dense("Generator", "marginal_cost")
    for link in links:
        here = _supplies(s, link)
        if here:
            used = cost[here].where(market["Generator-p"][here] > 1e-6).max(axis=1)
            out[link] = used.fillna(cost[here].min(axis=1))
    return out


def output(s: Supply, f: Fleet, values: Values) -> pd.DataFrame:
    """MW at the electric bus by unit."""
    parts = [values[v] for v in ("Generator-p", "Link-p") if v in values]
    return _join(parts, s.sns).reindex(columns=f.names, fill_value=0.0) * f.share


def switches(s: Supply, f: Fleet, values: Values, what: str) -> pd.DataFrame:
    """``status``, ``start_up`` or ``shut_down`` by unit; a unit without on/off is always on and never starts."""
    parts = [values[f"{c}-{what}"] for c in ("Generator", "Link") if f"{c}-{what}" in values]
    return _join(parts, s.sns).reindex(columns=f.names, fill_value=1.0 if what == "status" else 0.0)


def storage(s: Supply, values: Values) -> dict[str, tuple[pd.Series, pd.Series, pd.Series, pd.Series]]:
    """``name -> (MW given at the electric bus, MW it could give, cost, MWh stored at the end of the row)``; charging is below 0."""
    n, out = s.n, {}
    units = [x for x in n.storage_units.index if n.storage_units.at[x, "active"]]
    if units:
        most, cost = s.dense("StorageUnit", "p_max_pu"), s.dense("StorageUnit", "marginal_cost")
        net = values["StorageUnit-p_dispatch"] - values["StorageUnit-p_store"]
        for x in units:
            out[x] = (net[x], most[x] * float(n.storage_units.at[x, "p_nom"]), cost[x], values["StorageUnit-state_of_charge"][x])
    pairs = store_link_pairs(n)
    hours = pd.Series(s.window.hours, index=s.sns)
    for x in n.stores.index:
        if not n.stores.at[x, "active"]:
            continue
        level = values["Store-e"][x]
        cost = s.dense("Store", "marginal_cost")[x]
        if x in pairs:  # behind its links: what crosses to the electric side
            pair = pairs[x]
            eff, size = s.dense("Link", "efficiency"), s.dense("Link", "p_max_pu") * n.links["p_nom"].astype(float)
            net = pair.share * (sum(values["Link-p"][k] * eff[k] for k in pair.discharge) - sum(values["Link-p"][k] for k in pair.charge))
            most = pair.share * sum(size[k] * eff[k] for k in pair.discharge)
        elif n.stores.at[x, "bus"] in s.electric:
            net, most = values["Store-p"][x], (level + values["Store-p"][x] * hours) / hours
        else:
            net = most = None  # a tank of fuel or heat: it has a level, but sells no electricity
        out[x] = (net, most, cost, level)
    return out
