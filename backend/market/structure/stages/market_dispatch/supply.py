r"""The supply of the day as a PyPSA network: what runs, how big it is, what is out, what is offered, and the state the day before left.

The network is built by the ordinary builder from the project's sheets, so units, ramps in hours, fuel prices, outages and storage mean the same as in
any other run. This file only changes the sheets that go in and writes the state of the day before into the network.

Algorithm:
    The price that a unit is dispatched by, and the cost it is evaluated at:

    $$ c_{g,t} = m_{g,t} + \kappa_{g,t} + \pi\,r_{g,t}, \qquad \tilde c_{g,t} = \begin{cases} c_{g,t} & \text{offer\_rule} = \text{cost} \\ b_{g,t} & \text{offer\_rule} = \text{offer} \end{cases} $$
    ASCII: c[g,t] = m[g,t] + kappa[g,t] + pi*r[g,t];  the unit is dispatched by c (offer_rule = cost) or by its offer b (offer_rule = offer)

    What it can give: :math:`\bar P_{g,t} = \min(\bar p_{g,t} P_g,\ q_{g,t})`. ASCII: Pmax[g,t] = min(pmax[g,t]*P[g], q[g,t])

    With a floor, paid shares or free allowances the last term is :math:`c` of :mod:`backend.app.exchange.carbon`.

    :math:`m`: marginal cost with fuel and O&M, :math:`\kappa`: charges on pollutants, :math:`\pi`: carbon price of the policy (currency/t), :math:`r`: emission
    (t/MWh), :math:`b`: price of the offer (all in currency/MWh but :math:`\pi`), :math:`q`: offered quantity (MW), :math:`P`: size (MW), :math:`\bar p`: available share.

    An offer stands for the whole cost of a unit, so with ``offer_rule = offer`` its start and no-load costs do not count in the dispatch.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.exchange import Row, Tables
from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.market.policy.support.policy_reach import Subject
from backend.market.structure.stages.chain import paths
from backend.market.structure.stages.chain import settings as chain_settings

from . import limits
from .demand import Demand, mw_quantity, of_kind
from .settings import SHEET as MARKET
from .settings import Market, number, unknown
from .window import Window, of_step, rows_at

app_state = use("project_settings.app_state")
ExchangeError = use("exchange.ExchangeError")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
Carbon = use("carbon.Carbon")
on_fuel = use("carbon.on_fuel")
subject_of = use("carbon.subject_of")
step_year = use("exchange.step_year")
acting = use("support.acting")
Reach = use("support.Reach")
holds_in = use("support.holds_in")
Covered = use("market_ledger.Covered")
in_force = use("market_ledger.in_force")
CarbonPriceConfig = use("emission_charges.CarbonPriceConfig")
adder_frame = use("emission_charges.adder_frame")
charge_frame = use("emission_charges.charge_frame")
period_budgets = use("limits.period_budgets")
pollutants = use("emission_charges.pollutants")
electric_buses = use("utils.electric_buses")
store_link_pairs = use("utils.store_link_pairs")
maintenance_schedule = use("outages_app.maintenance_schedule")
outages = use("outages_app.samples")
build_network = use("network_engine.build_network")
step_hours = use("network_engine.step_hours")
parse_rolling_config = use("engine.parse_rolling_config")
rolling_cyclic_problem = use("engine.rolling_cyclic_problem")
rolling_maintenance_problem = use("engine.rolling_maintenance_problem")
REDUCTION_PREFIX = use("utils.REDUCTION_PREFIX")
SUFFIX = use("utils.SUFFIX")
read_time = use("utils.read_time")

#: Component sheets with a size, and the column that holds it. The size of a store is energy, so ``state_assets.mw`` does not set it.
SIZE = {"generators": "p_nom", "storage_units": "p_nom", "stores": None, "links": "p_nom", "lines": "s_nom", "transformers": "s_nom"}
#: Plants: every one that is on needs a row in ``state_assets``. The grid only where its size changed.
PLANTS = ("generators", "storage_units", "stores")
#: Limits over more than a day. Their share of a day is not known here, so a day holds only those that MT made a plan for (:mod:`.limits`).
LONG_LIMITS = (
    "global_constraints", "RAGNAROK_AnnualBudgets", "RAGNAROK_PeriodBudgets", "RAGNAROK_CarrierOutputCap", "RAGNAROK_CarrierOutputFloor",
    "RAGNAROK_FuelContracts", "RAGNAROK_Constraints", "RAGNAROK_CustomDSL",
)
#: Those of them that :mod:`.limits` reads.
LIMIT_SHEETS = ("global_constraints", "RAGNAROK_AnnualBudgets", "RAGNAROK_PeriodBudgets")
#: Demand that the model moves itself. Here the actors move it.
OTHER_DEMAND = ("RAGNAROK_FlexDemand", "RAGNAROK_FlexDemandMin", "RAGNAROK_FlexDemandMax")
#: Columns a dispatch does not use: what is built, and limits on the energy of the whole horizon.
_BUILD_COLUMNS = ("capital_cost", "overnight_cost", "fom_cost", "e_sum_min", "e_sum_max")
#: The offer of a sold reduction as a unit of the network.
REDUCTION_CARRIER = "demand reduction"
#: What a cost does not depend on.
_DECIDED = ("loads", "RAGNAROK_SimDemands", *LIMIT_SHEETS, *OTHER_DEMAND)
_DEMAND_SHEETS = ("loads", "snapshots", "demand", limits.RUN_DAYS, app_state.SHEET)


@dataclass
class Supply:
    """The network of the day and what the results need to know about it. Series have the solved rows: the day and its look-ahead."""

    n: pypsa.Network
    window: Window
    sns: pd.Index  # the solved rows of ``n.snapshots``
    model: dict[str, Any]
    ctx: mh.RunContext
    extra: Callable[[Any, Any], None]
    electric: set[str]
    #: Evaluated variable cost of every generator (currency/MWh). Dispatch uses ``n``'s ``marginal_cost``, which differs under ``offer_rule = offer``.
    cost: pd.DataFrame
    #: Unit in the network -> demand that sold the reduction.
    reductions: dict[str, str]
    notes: list[str] = field(default_factory=list)
    #: Generator -> MW it offered in each row of the day, NaN where it made no offer.
    offered: dict[str, np.ndarray] = field(default_factory=dict)
    #: What being on really costs a generator (``start_up_cost`` ...), also where an offer stands for it in the dispatch.
    on_cost: dict[str, pd.DataFrame] = field(default_factory=dict)
    #: Limits over more than the day that it holds by a plan.
    limits: list[limits.Limit] = field(default_factory=list)
    #: What was applied in the place of what is stated, or left as the user may not expect it. A run says each once.
    applied: list[str] = field(default_factory=list)
    #: How the fuel price of a link with several supplies is found (``fuel_price_rule``); ``None`` = not stated.
    fuel_price_rule: str | None = None
    #: How many of the notes are about the building of the network and not about the market.
    told: int = 0
    #: The part of ``cost`` that is carbon (currency/MWh) and the emissions (t/MWh) of the generators whose carbon is a payment of its own.
    carbon: pd.DataFrame = field(default_factory=pd.DataFrame)
    co2: pd.DataFrame = field(default_factory=pd.DataFrame)

    def dense(self, component: str, attr: str) -> pd.DataFrame:
        """An input of a component on the solved rows."""
        return self.n.get_switchable_as_dense(component, attr).loc[self.sns].astype(float)

    @property
    def generators(self) -> list[str]:
        """Generators that deliver electricity: no fuel supply, no lost load, no reduction."""
        g = self.n.generators
        real = g["active"].astype(bool) & g["bus"].isin(self.electric)
        return [x for x in g.index[real] if x not in self.reductions and not x.endswith(SUFFIX)]

    @property
    def shedding(self) -> list[str]:
        return [x for x in self.n.generators.index if x.endswith(SUFFIX)]

    def grid_links(self) -> list[str]:
        """Links between two electric buses that are neither a plant nor part of a storage: the grid."""
        links = self.n.links
        return [x for x in links.index if links.at[x, "bus0"] in self.electric and links.at[x, "bus1"] in self.electric]

    def plant_links(self) -> list[str]:
        """Links that turn a fuel into electricity. The links of a storage count with their store."""
        links = self.n.links
        of_stores = {x for pair in store_link_pairs(self.n).values() for x in (*pair.discharge, *pair.charge)}
        out = links["active"].astype(bool) & ~links["bus0"].isin(self.electric) & links["bus1"].isin(self.electric)
        return [x for x in links.index[out] if x not in of_stores]


def _own(tables: Tables) -> dict[str, Any]:
    """The project's sheets without those of the simulation."""
    skip = {*definitions(), *LONG_LIMITS, *OTHER_DEMAND, *_DEMAND_SHEETS}
    return {k: v for k, v in tables.items() if k not in skip and not k.startswith("loads-") and not k.removeprefix("RAGNAROK_").startswith("Sim") and isinstance(v, list)}


def _plans(rows: list[Row], window: Window) -> list[Row]:
    """Storage levels only: plans of yearly limits are of no use without the limits, which :mod:`.limits` adds.

    A plan that reaches the end of what is solved keeps its last level to the end of the network, which has a row more. After a gap between the days of
    a project that row is far away, and no plan was made for the time between.
    """
    out = [r for r in rows if str(r.get("kind")) == paths.STORAGE]
    solved, whole = (paths.end_instants(window.all_times[a])[-1] for a in (slice(window.end), window.taken))
    last: dict[str, tuple[pd.Timestamp, Row]] = {}
    for r in out:
        if not is_blank(r.get("time")) and (at := read_time(str(r["time"]), "time")) >= last.get(str(r.get("name")), (at, r))[0]:
            last[str(r.get("name"))] = (at, r)
    return out + [r | {"time": whole.isoformat()} for at, r in last.values() if solved <= at < whole]


def _assets(tables: Tables, model: dict[str, Any], window: Window) -> list[Row]:
    """Write sizes and the units that do not run into the sheets, and add what was built. Returns the rows of ``state_assets``."""
    state = tables.get("state_assets") or []
    projects = {str(r["project"]): r for r in tables.get("RAGNAROK_SimProjects") or []}
    by_sheet: dict[str, dict[str, tuple[int, Row]]] = {}
    for i, row in enumerate(state, start=1):
        if row["component"] not in SIZE:
            raise ExchangeError(f"state_assets, row {i} ({row['asset']}): component {row['component']!r} is none of {', '.join(SIZE)}")
        by_sheet.setdefault(str(row["component"]), {})[str(row["asset"])] = (i, row)
    for sheet, column in SIZE.items():
        known, out = by_sheet.get(sheet, {}), []
        for j, row in enumerate(model.get(sheet) or [], start=1):
            name = str(row.get("name"))
            new = {k: v for k, v in row.items() if k not in _BUILD_COLUMNS and not k.endswith("_nom_extendable")}
            if name in known:
                i, held = known[name]
                new["active"] = held["status"] == "running" and _on(row)
                if column:
                    new[column] = number(held["mw"], f"state_assets, row {i} ({name}): mw", least=0)
            elif sheet in PLANTS and _on(row):
                new["_unlisted"] = j  # an error only if it delivers electricity, which the network tells
            out.append(new)
        have = {str(r.get("name")) for r in out}
        for name, (i, held) in known.items():
            if name in have or held["status"] != "running":
                continue
            project = str(name if is_blank(held.get("project")) else held["project"])
            if project not in projects:
                raise ExchangeError(f"state_assets, row {i}: {name} is neither in {sheet} nor in RAGNAROK_SimProjects")
            if sheet != "generators":
                raise ExchangeError(f"state_assets, row {i}: {name} was built from a project, which is a generator, but component is {sheet}")
            out.append(_built(name, held, {**projects[project], "_mw": held["mw"]}, model, window, i))
        if out:
            model[sheet] = out
    return state


def _on(row: Row) -> bool:
    _as_bool = use("network_engine._as_bool")

    return _as_bool(row.get("active"), True)


def _built(name: str, held: Row, project: Row, model: dict[str, Any], window: Window, i: int) -> Row:
    """The generator of a finished project. Its availability is a number or the series of another generator."""
    where = f"RAGNAROK_SimProjects ({project['project']})"
    row = {
        "name": name, "bus": project["bus"], "carrier": project["carrier"], "active": True, "p_nom": number(held["mw"], f"state_assets, row {i} ({name}): mw", least=0),
        "marginal_cost": number(project["variable_cost"], f"{where}: variable_cost"),
    }
    row = _technical(name, project, model, where) | row
    like = project.get("availability_like")
    if is_blank(like):
        if is_blank(project.get("availability")):
            raise ExchangeError(f"{where}: state availability or availability_like")
        return {**row, "p_max_pu": number(project["availability"], f"{where}: availability", least=0, most=1)}
    series = model.get("generators-p_max_pu") or []
    if series and str(like) in series[0]:
        model["generators-p_max_pu"] = [{**r, name: r[str(like)]} for r in series]
        return row
    static = next((g for g in model.get("generators") or [] if str(g.get("name")) == str(like)), None)
    if static is None:
        raise ExchangeError(f"{where}: availability_like names {like}, which is not in generators")
    return {**row, "p_max_pu": 1.0 if is_blank(static.get("p_max_pu")) else number(static["p_max_pu"], f"generators ({like}): p_max_pu")}


#: Costs of a whole plant, not of a MWh: a copy of another size has them in proportion to its MW.
_BY_SIZE = ("start_up_cost", "shut_down_cost", "stand_by_cost")
#: What a project states itself, and what is about the plant it copies and not about its kind.
_OWN = ("name", "bus", "carrier", "active", "p_nom", "p_nom_min", "p_nom_max", "p_nom_set", "p_nom_mod", "marginal_cost", "owner", "build_year", "lifetime", "p_init",
        "up_time_before", "down_time_before", "retire_year", "maintainable", "p_set", "p_max_pu", "capacity_credit", "_unlisted")


def _technical(name: str, project: Row, model: dict[str, Any], where: str) -> Row:
    r"""Everything but the costs and the place of the generator ``technical_like`` names: ramps, minimum output, on/off, efficiency, outage rate and their series.

    Algorithm:
        $$ K_{new} = K_{like}\,\frac{P_{new}}{P_{like}} $$
        ASCII: K_new = K_like * P_new / P_like

        :math:`K`: cost of a start, of a stop (currency) or of an hour on (currency/h), :math:`P`: size (MW). All else is copied as it is.
    """
    like = project.get("technical_like")
    if is_blank(like):
        return {}
    static = next((g for g in model.get("generators") or [] if str(g.get("name")) == str(like)), None)
    if static is None:
        raise ExchangeError(f"{where}: technical_like names {like}, which is not in generators")
    share = 0.0
    if any(not is_blank(static.get(c)) for c in _BY_SIZE) or any(str(like) in (model.get(f"generators-{c}") or [{}])[0] for c in _BY_SIZE):
        size = 0.0 if is_blank(static.get("p_nom")) else number(static["p_nom"], f"generators ({like}): p_nom")
        if size <= 0:
            raise ExchangeError(f"{where}: technical_like names {like}, which has a cost of being on and no size (p_nom), so its cost per MW is not known")
        share = number(project["_mw"], f"{where}: mw") / size
    out = {k: v for k, v in static.items() if k not in _OWN and not is_blank(v)}
    for c in _BY_SIZE:
        if c in out:
            out[c] = number(out[c], f"generators ({like}): {c}") * share
    for sheet in [k for k in model if k.startswith("generators-") and not k.endswith("-pw")]:
        column = sheet.removeprefix("generators-")
        rows = model[sheet] or []
        if column in _OWN or not rows or str(like) not in rows[0]:
            continue
        factor = share if column in _BY_SIZE else None
        model[sheet] = [{**r, name: r[str(like)] if factor is None or is_blank(r[str(like)]) else number(r[str(like)], f"{sheet} ({like})") * factor} for r in rows]
    return out


def _dates(time: str, where: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """First and last day of an outage: those of a month such as 2030-04, or stated as 2030-04-05/2030-04-18."""
    begins, dash, ends = time.partition("/")
    try:
        if dash:
            first, last = pd.Timestamp(begins).normalize(), pd.Timestamp(ends).normalize()
        else:
            month = pd.Period(time, freq="M")
            first, last = month.start_time, month.end_time.normalize()
    except ValueError:
        raise ExchangeError(f"{where}: time {time!r} is not a month such as 2030-04, nor two days such as 2030-04-05/2030-04-18") from None
    if last < first:
        raise ExchangeError(f"{where}: time {time!r} ends before it begins")
    return first, last


def _outages(tables: Tables, window: Window, state: list[Row]) -> list[Row]:
    """The ``outage`` decisions as rows of the maintenance schedule: the asset gives that much less in the month, or on the days that are stated."""
    sizes = {str(r["asset"]): r for r in state}
    out = []
    for i, row in enumerate(tables.get("decisions") or [], start=1):
        if row["kind"] != "outage":
            continue
        where, name = f"decisions, row {i} (outage of {row['subject']})", str(row["subject"])
        if name not in sizes:
            raise ExchangeError(f"{where}: state_assets has no {name}")
        held = sizes[name]
        if held["status"] != "running" or held["component"] not in maintenance_schedule.COMPONENTS:
            continue
        if is_blank(row.get("time")):
            raise ExchangeError(f"{where}: time is blank (the month of the outage)")
        first, last = _dates(str(row["time"]), where)
        size, mw = float(held["mw"]), mw_quantity(row, where)
        if mw > size * (1 + 1e-9):
            raise ExchangeError(f"{where}: {mw:g} MW is more than its size of {size:g} MW")
        if mw and first <= window.times[-1] and last + pd.Timedelta(days=1) > window.all_times[window.taken][0]:
            out.append({
                "component": held["component"], "name": name, "start": f"{first:%Y-%m-%d}", "end": f"{last:%Y-%m-%d}", "share_out": min(1.0, mw / size), "source": "outage decision",
            })
        elif mw:  # its maintenance is decided, for other days: it has none here and none to place
            out.append({"component": held["component"], "name": name, "start": None, "end": None, "share_out": 1.0, "source": "outage decision"})
    return out


def _put(n: pypsa.Network, component: str, attr: str, name: str, values: np.ndarray, sns: pd.Index) -> None:
    """Write one unit's series on the solved rows; the other rows keep what they had."""
    c = n.components[component]
    series = c.dynamic[attr]
    whole = series[name].copy() if name in series.columns else pd.Series(float(c.static.at[name, attr]), index=n.snapshots)
    whole.loc[sns] = values
    series[name] = whole


def _within(market: Market, price: float, where: str, cost: np.ndarray | None = None) -> None:
    """Stop at a price outside the stated cap and floor; nothing is cut to fit. ``cost``: the unit's own (currency/MWh) in the hours of the offer."""
    if market.price_floor is not None and price < market.price_floor:
        raise ExchangeError(f"{where}: price {price:g} is below price_floor {market.price_floor:g}")
    if market.price_cap is None or price <= market.price_cap:
        return
    said = f"{where}: price {price:g} is above price_cap {market.price_cap:g}"
    if cost is None:
        raise ExchangeError(said)
    least = float(cost.min())
    if least <= market.price_cap or market.offer_above_cap == "refuse":
        raise ExchangeError(f"{said}; the unit's own cost is {least:g}")
    if market.offer_above_cap is None:
        raise ExchangeError(
            f"{said}, and so is the unit's own cost of {least:g}. State offer_above_cap in RAGNAROK_SimMarket: at_cost (it may offer up to its cost) or refuse"
        )
    if price > least + 1e-6 * max(1.0, abs(least)):
        raise ExchangeError(f"{said}; a unit dearer than the cap may offer up to its own cost, which is {least:g}")


def _at_cost(name: str, given: np.ndarray, s: Supply, market: Market) -> np.ndarray:
    """The price offers of a unit (currency/MWh), with its own cost in the hours without one, held to the limits of the market like any other offer."""
    own = s.cost[name].to_numpy()[: s.window.days]
    for t in np.flatnonzero(np.isnan(given)):
        _within(market, float(own[t]), f"{name} offers its cost, {s.window.day_labels[t]}", own[[t]])
    return np.where(np.isnan(given), own, given)


def _offers(tables: Tables, step: Row, s: Supply, market: Market, *, at_cost: bool = False) -> None:
    """Limit units to what they offer and, with ``offer_rule = offer``, dispatch them by its price.

    ``at_cost``: a unit without a price offers its own variable cost (also ``missing_price``); without it such a unit stops the day.
    """
    n, w = s.n, s.window
    looks_ahead, at_cost = at_cost, at_cost or market.missing_price == "at_cost"
    quantity: dict[str, np.ndarray] = {}
    price: dict[str, np.ndarray] = {}
    units = set(s.generators)
    for where, row in of_kind(tables, "offer", step):
        name = str(row["subject"])
        if name not in units:
            if name in s.plant_links() or name in n.storage_units.index or name in n.stores.index:
                raise ExchangeError(f"{where}: only a generator can make an offer; {name} is dispatched by its cost, because what it sells is worth what its fuel or its "
                                    "stored energy costs in that hour, which the dispatch finds")
            raise ExchangeError(f"{where}: {name} is no generator that runs and delivers electricity")
        at = rows_at(w, row.get("time"), f"{where}: time")
        q = quantity.setdefault(name, np.full(w.days, np.nan))
        if not np.isnan(q[at]).all():
            raise ExchangeError(f"{where}: this hour is offered twice, once for the whole day")
        q[at] = mw_quantity(row, where)
        if not is_blank(row.get("price")):
            price.setdefault(name, np.full(w.days, np.nan))[at] = number(row["price"], f"{where}: price")
            if market.offer_rule == "offer":
                _within(market, float(row["price"]), where, s.cost[name].to_numpy()[: w.days][at])
    s.offered = quantity
    s.on_cost = {c: s.dense("Generator", c) for c in ("start_up_cost", "shut_down_cost", "stand_by_cost")}
    if market.offer_rule == "offer":
        if plants := s.plant_links():
            raise ExchangeError(f"RAGNAROK_SimMarket (offer_rule): {plants[0]} is a link, which has no offer. Use offer_rule = cost, or model it as a generator")
        same_hour = _same_hour(w)
        for name in sorted(units):
            given = price.get(name, np.full(w.days, np.nan))
            if at_cost:
                given = _at_cost(name, given, s, market)
            if np.isnan(given).any():
                raise ExchangeError(f"decisions: {name} has no offer with a price for {w.day_labels[int(np.isnan(given).argmax())]}, and offer_rule is offer. "
                                    "missing_price = at_cost in RAGNAROK_SimMarket lets such a unit offer its cost")
            _put(n, "generators", "marginal_cost", name, given[same_hour], s.sns)
        costs = [c for c in ("start_up_cost", "shut_down_cost", "stand_by_cost") if c in n.generators]
        if any((s.on_cost[c][sorted(units)].to_numpy() > 0).any() for c in costs):
            market.chosen("offer_covers", "offer_rule is offer and a unit has a cost of starting or being on")
        columns = costs if market.offer_covers == "all" else []
        n.generators.loc[sorted(units), columns] = 0.0
        for c in columns:
            if c in n.generators_t:
                n.generators_t[c] = n.generators_t[c].drop(columns=[x for x in n.generators_t[c].columns if x in units])
    most, least = s.dense("Generator", "p_max_pu"), s.dense("Generator", "p_min_pu")
    asked = sorted(units) if market.offer_rule == "offer" else list(quantity)
    blank = next((x for x in asked if x not in quantity or np.isnan(quantity[x]).any()), None)
    if blank is not None and not looks_ahead:
        market.chosen("missing_offer", f"{blank} states no quantity for some hour")
    if market.missing_offer == "none":
        for name in asked:
            q = quantity.setdefault(name, np.full(w.days, np.nan))
            q[np.isnan(q)] = 0.0
    lifted = []
    for name, q in quantity.items():
        size = float(n.generators.at[name, "p_nom"])
        share = np.divide(np.concatenate([q, np.full(len(s.sns) - w.days, np.nan)]), size, out=np.zeros(len(s.sns)), where=size > 0)
        limit = np.fmin(most[name].to_numpy(), share)  # an hour without an offer keeps what the unit can give, if ``missing_offer`` is not ``none``
        if (limit >= most[name].to_numpy() - 1e-12).all():
            continue
        _put(n, "generators", "p_max_pu", name, limit, s.sns)
        out = limit <= 0  # nothing offered is an outage: no minimum output
        if out.any():
            _put(n, "generators", "p_min_pu", name, np.where(out, 0.0, least[name].to_numpy()), s.sns)
        last = float(n.generators.at[name, "p_init"])  # MW, NaN when nobody knows
        less = np.concatenate([[last > limit[0] * size + 1e-9], np.diff(limit / np.maximum(most[name].to_numpy(), 1e-12)) < -1e-12])
        if "ramp_limit_down" in n.generators and less.any():  # an owner may withdraw a unit faster than it ramps, as in an outage
            old = s.dense("Generator", "ramp_limit_down")[name].to_numpy()
            if not np.isnan(old).all():
                _put(n, "generators", "ramp_limit_down", name, np.where(less, np.nan, old), s.sns)
                lifted.append(name)
    if lifted:
        s.applied.append(f"the offers of {', '.join(lifted)} fall faster than ramp_limit_down, which is lifted in those hours: a withdrawn quantity acts like an outage")


def _same_hour(w: Window) -> np.ndarray:
    """For every solved row, the row of the day with the same clock time; else the last one before it. Prices of later days are not offered yet."""
    clock = w.day.hour * 60 + w.day.minute
    order = np.argsort(clock, kind="stable")
    later = w.times.hour * 60 + w.times.minute
    out = order[np.maximum(np.searchsorted(clock[order], later, side="right") - 1, 0)]
    out[: w.days] = np.arange(w.days)
    return out


def _reductions(tables: Tables, step: Row, w: Window, demand: Demand, market: Market) -> tuple[list[Row], dict[str, dict[str, np.ndarray]], dict[str, str]]:
    """Sold reductions as units: the rows of ``generators``, their hourly MW and price, and whose they are."""
    found: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
    for where, row in of_kind(tables, "sell_reduction", step):
        subject = str(row["subject"])
        place = demand.place(subject, row.get("place"), f"{where}: place")
        at, mw = rows_at(w, row.get("time"), f"{where}: time"), mw_quantity(row, where)
        if is_blank(row.get("price")):
            raise ExchangeError(f"{where}: price is blank")
        q, p = found.setdefault((subject, place), (np.zeros(len(w.times)), np.full(len(w.times), np.nan)))
        if not np.isnan(p[at]).all():
            raise ExchangeError(f"{where}: this hour is offered twice, once for the whole day")
        q[at], p[at] = mw, number(row["price"], f"{where}: price")
        _within(market, float(row["price"]), where)
        uses = demand.mw.get((subject, place), np.zeros(len(w.times)))
        if (short := [t for t in at if mw > uses[t] + 1e-6]):
            raise ExchangeError(f"{where}: it sells {mw:g} MW at {w.day_labels[short[0]]}, but {subject} uses {uses[short[0]]:g} MW at {place}")
    rows, series, whose = [], {}, {}
    for (subject, place), (q, p) in found.items():
        name = f"{REDUCTION_PREFIX}{subject}@{place}"
        size = float(q.max())
        rows.append({"name": name, "bus": demand.bus(place), "carrier": REDUCTION_CARRIER, "p_nom": size, "p_max_pu": 0.0, "marginal_cost": 0.0, "active": True})
        series[name] = {"p_max_pu": np.divide(q, size, out=np.zeros_like(q), where=size > 0), "marginal_cost": np.nan_to_num(p)}
        whose[name] = subject
    return rows, series, whose


def _emitters(n: pypsa.Network, tables: Tables, state: list[Row]) -> list[tuple[str, Subject, pd.Series | None]]:
    """Every generator as a row of a policy can name it, with its emissions (t/MWh, by row); ``None``: it has none."""
    held = {str(r["asset"]): r for r in state}
    projects = {str(r["project"]): r for r in tables.get("RAGNAROK_SimProjects") or []}
    sheet = {str(r.get("name")) for r in tables.get("generators") or []}
    rate = adder_frame(n, CarbonPriceConfig(scalar=1.0, schedule=(), enabled=True))  # at a price of 1: t/MWh
    out = []
    for g in n.generators.index:
        row = held.get(g, {})
        project = str(g if is_blank(row.get("project")) else row["project"])
        plant = subject_of(tables, g, *(n.generators.at[g, c] for c in ("carrier", "bus")), row, project if project in projects else "")
        own = projects.get(project) if g not in sheet else None
        if own is not None and not is_blank(own.get("co2")):
            out.append((g, plant, pd.Series(number(own["co2"], f"RAGNAROK_SimProjects ({project}): co2", least=0), index=n.snapshots)))
        else:
            out.append((g, plant, rate.get(g)))
    return out


def _own_carbon(n: pypsa.Network, tables: Tables, step: Row, state: list[Row], year: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The carbon in the cost (currency/MWh) and the emissions (t/MWh) of the generators whose carbon is a payment of its own (:mod:`backend.app.exchange.carbon`)."""
    carbon = Carbon(tables, step.get("policy"))
    cost, co2 = {}, {}
    electric = electric_buses(n) if carbon else set()
    for g, plant, rate in _emitters(n, tables, state) if carbon else ():
        if g.endswith(SUFFIX) or n.generators.at[g, "carrier"] == REDUCTION_CARRIER or not carbon.on(plant):
            continue
        terms = carbon.terms(plant, year, max(str(step["start"])[:10], f"{year:04d}-01-01"))
        if plant.bus not in electric:
            on_fuel(terms, plant)
        co2[g] = pd.Series(0.0, index=n.snapshots) if rate is None else rate
        cost[g] = pd.Series(terms.offered(co2[g].to_numpy(dtype=float)), index=n.snapshots)
    return pd.DataFrame(cost, index=n.snapshots, dtype=float), pd.DataFrame(co2, index=n.snapshots, dtype=float)


def _years(n: pypsa.Network, day: pd.DatetimeIndex, period: bool) -> np.ndarray:
    """The year whose carbon price holds in each row: that of the day, or with ``period`` that of the row."""
    return np.asarray(n.snapshots.year) if period else np.full(len(n.snapshots), day[0].year)


def _own_by_row(n: pypsa.Network, tables: Tables, step: Row, state: list[Row], day: pd.DatetimeIndex, period: bool) -> tuple[pd.DataFrame, pd.DataFrame]:
    """:func:`_own_carbon` with the terms of the year of each row (:func:`_years`)."""
    years = _years(n, day, period)
    parts = [[x.loc[years == y] for x in _own_carbon(n, tables, step, state, int(y))] for y in dict.fromkeys(years)]
    cost, co2 = (pd.concat(x).fillna(0.0) for x in zip(*parts, strict=True))
    return cost, co2


def _carbon(n: pypsa.Network, tables: Tables, step: Row, state: list[Row], year: int) -> pd.DataFrame:
    """Currency/MWh that the policy adds to each generator for carbon. The narrowest row counts (:mod:`backend.app.exchange.policy_reach`)."""
    empty = pd.DataFrame(index=n.snapshots, dtype=float)
    rows: list[tuple[int, Row]] = []
    prices: dict[int, float] = {}
    for i, row in acting(tables, step.get("policy"), "carbon_price"):
        where = f"RAGNAROK_SimPolicies, row {i} (carbon_price)"
        if not holds_in(i, row, year):
            continue
        if str(row["unit"]).split("/")[-1].strip().lower() not in ("t", "tco2"):
            raise ExchangeError(f"{where}: unit is {row['unit']!r}, not currency/t")
        rows.append((i, row))
        prices[i] = number(row["value"], f"{where}: value", least=0)
    own, _ = _own_carbon(n, tables, step, state, year)
    if not prices:
        return empty if own.empty else own
    out, reach = {g: own[g] for g in own}, Reach(tables)
    for g, plant, rate in _emitters(n, tables, state):
        if g in own:
            continue
        narrowest = reach.winner(rows, plant, year)
        price = prices[narrowest.number] if narrowest else 0.0
        if price and rate is not None:
            out[g] = price * rate
    return pd.DataFrame(out, index=n.snapshots, dtype=float)


def _start(n: pypsa.Network, tables: Tables, w: Window, said: list[str]) -> None:
    """The state the day before left. Without one the sheets' own start values hold (the first day). ``said`` gets what could not be kept as it is stated."""
    rows = {str(r["asset"]): (i, r) for i, r in enumerate(tables.get("state_operation") or [], start=1)}
    if not rows:
        return
    step = step_hours(n)[0]
    for component, size in (("generators", "p_nom"), ("links", "p_nom"), ("storage_units", None), ("stores", None)):
        static = n.components[component].static
        for name in static.index:
            i, held = rows.get(str(name), (0, {}))
            where = f"state_operation, row {i} ({name})"
            if component in ("storage_units", "stores"):
                if is_blank(held.get("mwh")):
                    continue  # new: it starts as its sheet says
                column = "state_of_charge_initial" if component == "storage_units" else "e_initial"
                room = float(static.at[name, "p_nom"] * static.at[name, "max_hours"]) if component == "storage_units" else float(static.at[name, "e_nom"])
                level = number(held["mwh"], f"{where}: mwh")
                if level > room + 1e-6 * max(1.0, room):
                    said.append(f"{name} held {level:g} MWh, which is more than it can hold now ({room:g} MWh): it begins the day full, and the rest is lost")
                static.at[name, column] = min(level, room)  # a storage that became smaller holds less
                continue
            if not static.at[name, "active"]:
                continue
            on = None if is_blank(held.get("on")) else bool(number(held["on"], f"{where}: on", least=0, most=1))
            if static.at[name, "committable"]:
                if on is None:  # new: off, and free to start
                    static.loc[[name], ["up_time_before", "down_time_before"]] = [0, int(max(static.at[name, "min_down_time"], 1))]
                    static.at[name, "p_init"] = 0.0
                    said.append(f"{name} has no row with on in state_operation: it begins switched off and may start at once")
                    continue
                if is_blank(held.get("hours")):
                    raise ExchangeError(f"{where}: hours is blank, so its minimum up and down times cannot be kept")
                rows_before = max(1, round(number(held["hours"], f"{where}: hours", least=0) / step))
                static.loc[[name], ["up_time_before", "down_time_before"]] = [rows_before, 0] if on else [0, rows_before]
            if not is_blank(held.get("mw")):
                before, most = number(held["mw"], f"{where}: mw"), float(static.at[name, size])
                if before > most + 1e-6 * max(1.0, most):
                    said.append(f"{name} gave {before:g} MW before the day, which is more than its size now ({most:g} MW): its ramps count from {most:g} MW")
                static.at[name, "p_init"] = min(before, most)
                if free := _free_first_ramp(n, component, str(name), w.first - w.taken.start):
                    said.append(f"{' and '.join(free)} of {name} is lifted in the first hour of a day that its last output cannot reach by it, as after an outage")


def _free_first_ramp(n: pypsa.Network, component: str, name: str, row: int) -> list[str]:
    """Lift a ramp limit in the first solved row where the unit cannot keep to it from its last output, as at the first and last row of an outage.

    An outage from the first row of the year has no row before it that would tell that it begins there. Returns the limits that were lifted.
    """
    static = n.components[component].static
    size, last = float(static.at[name, "p_nom"]), float(static.at[name, "p_init"])
    at = {a: float(n.get_switchable_as_dense(component, a)[name].iloc[row]) for a in ("p_max_pu", "p_min_pu", "ramp_limit_up", "ramp_limit_down") if a in static}
    least = 0.0 if bool(static.at[name, "committable"]) else at["p_min_pu"] * size  # a unit that may be off need not reach its minimum
    down, up = at.get("ramp_limit_down", np.nan), at.get("ramp_limit_up", np.nan)
    lifted = []
    for attr, held in (("ramp_limit_down", last - down * size > at["p_max_pu"] * size + 1e-9), ("ramp_limit_up", last + up * size < least - 1e-9)):
        if held:  # False without a limit, which is NaN
            values = n.get_switchable_as_dense(component, attr)[name].to_numpy(dtype=float).copy()
            values[row] = np.nan
            _put(n, component, attr, name, values, n.snapshots)
            lifted.append(attr)
    return lifted


def _refuse(n: pypsa.Network, tables: Tables) -> None:
    """What one day cannot do right."""
    if problem := rolling_cyclic_problem(n) or rolling_maintenance_problem(n):
        raise ExchangeError(f"One day of the market cannot be solved like this. {problem}")
    for component in ("generators", "links", "storage_units", "stores"):
        c = n.components[component]
        for column in ("marginal_cost_quadratic",):
            used = c.static.index[c.static[column].astype(float) != 0].tolist() if column in c.static else []
            used += list(c.dynamic[column].columns) if column in c.dynamic else []
            if used:
                raise ExchangeError(f"{component} ({used[0]}): {column} is not possible here, because the market price is the cost of a unit and must be one number")
    if curves := [k for k in tables if k.endswith("-pw") and tables[k]]:
        raise ExchangeError(f"{curves[0]}: a cost or efficiency curve is not possible here, because the market price is the cost of a unit and must be one number")


def sheets_of(tables: Tables, step: Row, window: Window) -> tuple[dict[str, Any], list[Row], Demand]:
    """The project's sheets for a stretch of time: sizes and what runs from ``state_assets``, planned outages and the load of each bus in them.

    A plant without a row in ``state_assets`` keeps the number of its row in ``_unlisted``. Also returns the rows of ``state_assets`` and the demand.
    """
    model = _own(tables)
    for sheet in [k for k in model if "-" in k and not k.startswith("RAGNAROK_") and not k.endswith("-pw")]:
        if model[sheet]:
            model[sheet] = window.cut(model[sheet], sheet)
    model["snapshots"] = tables["snapshots"][window.taken]
    if model.get(paths.SHEET):
        model[paths.SHEET] = _plans(model[paths.SHEET], window)
    demand = Demand(tables, step, window)
    state = _assets(tables, model, window)
    model[maintenance_schedule.SHEET] = [*(model.get(maintenance_schedule.SHEET) or []), *_outages(tables, window, state)]
    skip = window.first - window.taken.start
    behind = (window.taken.stop - window.taken.start) - skip - len(window.times)
    load = {f"load {bus}": (bus, np.pad(mw, (skip, behind), mode="edge")) for bus, mw in demand.by_bus().items()}
    labels = window.labels[window.taken]
    model["loads"] = [{"name": name, "bus": bus} for name, (bus, _) in load.items()]
    model["loads-p_set"] = [{"snapshot": t, **{name: float(mw[i]) for name, (_, mw) in load.items()}} for i, t in enumerate(labels)] if load else []
    return model, state, demand


def unheld(tables: Tables, planning: bool = False, years: tuple[int, int] | None = None) -> list[str]:
    """What the user stated and no simulated day holds: limits over a longer time without a plan, and sheets a day does not read.

    ``planning``: an optimised MT will make the plans, so limits it can plan are left out. ``years``: first and last year of the run. A limit that is dated
    outside of them holds nothing in it. Limits within one day are held by that day.
    """
    out: list[str] = []
    dated = limits.dates(tables)
    past = [k for k, (a, b) in dated.items() if years and ((b is not None and b <= pd.Timestamp(year=years[0], month=1, day=1)) or (a is not None and a.year > years[1]))]
    if past:
        more = f" and {len(past) - 1} more" if len(past) > 1 else ""
        out.append(f"{limits.budgets.SHEET}: {past[0]}{more} hold nothing in this run, because their dates are outside {years[0]} to {years[1]}. "
                   "The series of another year are moved to the simulated one, the dates of limits are not")
    if not planning:
        silent = limits.add_sheets(tables, {"generators": [dict(r) for r in tables.get("generators") or []]}, limits.planned(tables))
        silent = [k for k in silent if k not in past and not limits.in_a_day(*dated.get(k, (None, None)))]
        if silent:
            where = [k for k in LIMIT_SHEETS if tables.get(k)] or ["generators"]
            out.append(f"no simulated day holds {len(silent)} limit(s) over a longer time ({', '.join(where)}), because they have no plan. An optimised MT makes one, and the days follow it")
    if left := [k for k in (*LONG_LIMITS, *OTHER_DEMAND) if tables.get(k) and k not in LIMIT_SHEETS]:
        out.append(f"no simulated day holds what is stated in {', '.join(left)}")
    if names := unknown(tables.get(MARKET) or []):
        out.append(f"no part of the market reads {', '.join(names)} in {MARKET}: check the spelling")
    return out + blanks(tables)


def blanks(tables: Tables) -> list[str]:
    """Blank cells of series that count as something, as in PyPSA: said once in a run."""
    out = []
    rows = tables.get("snapshots") or []
    if empty := sum(all(is_blank(r.get(c)) for c in ("generators", "objective")) for r in rows):
        out.append(f"no length is stated for {empty} of {len(rows)} rows of snapshots (column generators or objective): each counts as 1 h")
    own = {str(r.get("name")): r.get("p_set") for r in tables.get("loads") or []}
    series = tables.get("loads-p_set") or []
    for name in [c for c in (series[0] if series else ()) if c in own]:
        if empty := sum(is_blank(r.get(name)) for r in series):
            out.append(f"no load is stated for {name} in {empty} of {len(series)} rows of loads-p_set: it has its p_set in loads there, "
                       f"{0.0 if is_blank(own[name]) else own[name]} MW")
    return out


def options_of(market: Market) -> dict[str, Any]:
    """What the market rules ask of a run: lost load at its price, the sample of outages that happens, the reserve."""
    options: dict[str, Any] = {}
    if market.shortage_value is not None:
        options |= {"enableLoadShedding": True, "loadSheddingCost": market.shortage_value}
    if market.outage_sample is not None:
        options[outages.OPTION_KEY] = market.outage_sample
    if market.reserve:
        options["reserveConfig"] = market.reserve
    return options


def build(tables: Tables, step: Row, market: Market, window: Window, *, period: bool = False, at_cost: bool = False) -> Supply:
    """The network of the day, ready to be written as a problem.

    ``period``: the step is optimised as a whole and may be long. Charges follow the year of each row, and limits over a longer time get their part also without a plan.
    ``at_cost``: a unit without an offer offers its variable cost.
    """
    model, state, demand = sheets_of(tables, step, window)
    unlisted = {(sheet, str(r["name"])): r.pop("_unlisted") for sheet in PLANTS for r in model.get(sheet) or [] if "_unlisted" in r}
    rows, series, whose = _reductions(tables, step, window, demand, market)
    model["generators"] = [*(model.get("generators") or []), *rows]
    of_day, apart = limits.of_the_step(tables, window)
    names = [*limits.planned(tables), *of_day]
    out = [x for x in limits.add_sheets(tables, model, None if period else names) if x not in apart] if names or period else []
    skip = window.first - window.taken.start
    size = window.end - window.first
    options: dict[str, Any] = {"rollingConfig": {"enabled": True, "horizonSnapshots": size, "overlapSnapshots": size - window.days}}
    options |= options_of(market)
    if names or period:  # how closely a plan is followed is the user's
        options[chain_settings.OPTION_KEY] = chain_settings.for_run(tables, {})
    ctx = mh.RunContext(model=model, options=options, rolling=parse_rolling_config(options["rollingConfig"]), snapshot_count=size)
    try:
        mh.run_guards(ctx)
        n, notes = build_network(model, {}, options)
    except HTTPException as exc:
        raise ExchangeError(str(exc.detail)) from exc
    ctx.network, ctx.notes, told = n, notes, len(notes)
    _refuse(n, tables)
    try:
        held = limits.follow(n, model, tables, step, window, notes, period=period)
    except HTTPException as exc:
        raise ExchangeError(str(exc.detail)) from exc
    maintenance_schedule.open_window(n, skip)
    sns = n.snapshots[skip : skip + size]
    electric = electric_buses(n)
    for name, parts in series.items():
        for attr, values in parts.items():
            _put(n, "generators", attr, name, values, sns)
    s = Supply(n, window, sns, model, ctx, lambda *_: None, electric, pd.DataFrame(), whose, notes, limits=held, told=told, fuel_price_rule=market.fuel_price_rule)
    listed = {("generators", g) for g in s.generators} | {(c, str(x)) for c in ("storage_units", "stores") for x in n.components[c].static.index}
    if missing := [k for k in unlisted if k in listed]:
        raise ExchangeError(f"state_assets: no row for {missing[0][1]} ({missing[0][0]}, row {unlisted[missing[0]]})")
    s.cost = charge(n, tables, step, state, window.day, period=period).loc[sns]
    s.carbon, s.co2 = (x.loc[sns] for x in _own_by_row(n, tables, step, state, window.day, period))
    _start(n, tables, window, s.applied)
    _offers(tables, step, s, market, at_cost=at_cost)
    _on_site(tables, step, s, state, demand)
    _limit_shedding(s, demand)
    n.meta["ragnarok_rolling_step"] = window.days
    if period and len(n.global_constraints):
        notes.append(f"These limits cannot be followed over windows and are not held: {', '.join(map(str, n.global_constraints.index))}.")
        n.remove("GlobalConstraint", list(n.global_constraints.index))
    if out:
        notes.append(f"A day does not hold these limits, because they have no plan in {paths.SHEET}: {', '.join(out)}.")
    left = [k for k in (*LONG_LIMITS, *OTHER_DEMAND) if tables.get(k) and not ((names or period) and k in LIMIT_SHEETS)]
    if left:
        notes.append(f"A day does not hold these sheets, which are about longer times or move demand by themselves: {', '.join(left)}.")
    return s


def prepare(s: Supply) -> None:
    """Let every module look at the finished network and keep what it adds to the problem."""
    try:
        s.extra = mh.compose_constraints(s.ctx)
    except HTTPException as exc:
        raise ExchangeError(str(exc.detail)) from exc
    if carried := s.ctx.state.get(paths.STATE_HAND_OVER):
        raise ExchangeError(f"{', '.join(map(str, carried))}: state_operation has no place for what this module carries from day to day")


def charge(n: pypsa.Network, tables: Tables, step: Row, state: list[Row], day: pd.DatetimeIndex, *, period: bool = False) -> pd.DataFrame:
    """Put every charge into ``marginal_cost``, so that one number is the cost of a unit for the dispatch, the price and the settlement alike.

    ``day``: the rows that are kept; a carbon price is that of their year. ``period``: that of the year of each row. Returns the cost on every row (currency/MWh).
    """
    years = _years(n, day, period)
    carbon = pd.concat([_carbon(n, tables, step, state, int(y)).loc[years == y] for y in dict.fromkeys(years)]).fillna(0.0)
    cost = n.get_switchable_as_dense("Generator", "marginal_cost").astype(float)
    charges = charge_frame(n).add(carbon, fill_value=0.0)
    if any(d.get("pollutant") for d in n.meta.get(period_budgets.META_KEY) or []):
        pollutants.without_charges(n)  # a limit still counts by the rates
    else:
        pollutants.clear(n)
    for g in charges.columns.intersection(cost.columns):
        if charges[g].any() and not g.endswith(SUFFIX):
            cost[g] = cost[g] + charges[g]
            n.generators_t.marginal_cost[g] = cost[g]
    return cost


def evaluated_costs(tables: Tables, step: Row) -> dict[str, dict[str, float]]:
    """The cost of every generator, storage unit and store on the snapshots of a day before anyone decided (currency/MWh): what :func:`build` finds for it.

    Without the load and the limits, which do not change a cost.
    """
    window = of_step(tables, step, 0.0)
    given = {k: v for k, v in tables.items() if k not in ("decisions", "demand", *_DECIDED)}
    model, state, _ = sheets_of(given, step, window)
    for sheet in PLANTS:
        for r in model.get(sheet) or []:
            r.pop("_unlisted", None)
    try:
        n, _ = build_network(model, {}, {})
    except HTTPException as exc:
        raise ExchangeError(str(exc.detail)) from exc
    skip = window.first - window.taken.start
    sns = n.snapshots[skip : skip + window.days]
    frames = [charge(n, tables, step, state, window.day), *(n.get_switchable_as_dense(c, "marginal_cost").astype(float) for c in ("StorageUnit", "Store"))]
    return {str(name): dict(zip(window.day_labels, map(float, x[name].loc[sns]), strict=True)) for x in frames for name in x}


def _on_site(tables: Tables, step: Row, s: Supply, state: list[Row], demand: Demand) -> None:
    """Keep what a site uses of its own plant (an on-site ppa) out of the order of prices: the plant gives at least that much.

    Plant and site are at one bus, so a floor under the output is the same as taking both the output and the use away before the dispatch: neither the
    grid nor the price sees them. A unit held up by a floor does not set the market price.
    """
    if not any(not is_blank(r.get("on_site")) for r in tables.get("RAGNAROK_SimContracts") or []):
        return
    w, g = s.window, s.n.generators
    weight = 1.0 if is_blank(step.get("weight")) else float(step["weight"])
    whose = Covered(tables, step)
    most, least = s.dense("Generator", "p_max_pu"), s.dense("Generator", "p_min_pu")
    left = {site: sum((mw for (_, place), mw in demand.mw.items() if place == site), np.zeros(len(s.sns))) for site in demand.sites}
    floor: dict[str, np.ndarray] = {}
    for c in in_force(tables, step_year(step), step.get("policy")):
        site = c.terms.on_site
        if c.kind != "ppa" or site is None:
            continue
        where, bus = f"RAGNAROK_SimContracts, row {c.index}", demand.bus(site)
        plants = whose.plants_of(c, [(str(r["asset"]), str(r["actor"])) for r in state if r["status"] == "running"])
        for name in plants:
            if name not in s.generators:
                raise ExchangeError(f"{where}: {name} is no generator, so it cannot serve the site {site} first")
            if str(g.at[name, "bus"]) != bus:
                raise ExchangeError(f"{where}: {name} is at {g.at[name, 'bus']}, not at the site {site} ({bus})")
            if bool(g.at[name, "committable"]):
                raise ExchangeError(f"{where}: {name} is switched on and off (committable), so its supply of the site {site} is not certain. Use a plant without on/off")
        can = {name: np.maximum(most[name].to_numpy() * float(g.at[name, "p_nom"]) - floor.get(name, 0.0), 0.0) for name in plants}
        takes = c.take(np.minimum(sum(can.values(), np.zeros(len(s.sns))), left[site]), w.hours, weight)
        left[site] = left[site] - takes
        for name, mw in can.items():
            part = np.minimum(mw, takes)
            takes = takes - part
            floor[name] = floor.get(name, 0.0) + part
    for name, mw in floor.items():
        size = float(g.at[name, "p_nom"])
        if size > 0 and mw.any():
            _put(s.n, "generators", "p_min_pu", name, np.clip(mw / size, least[name].to_numpy(), most[name].to_numpy()), s.sns)


def _limit_shedding(s: Supply, demand: Demand) -> None:
    """Only load can be lost: at most what a bus uses, less what is offered there as a reduction."""
    if not s.shedding:
        return
    load = {bus: mw.copy() for bus, mw in demand.by_bus().items()}
    most = s.dense("Generator", "p_max_pu")
    for g in s.reductions:
        load[s.n.generators.at[g, "bus"]] -= most[g].to_numpy() * float(s.n.generators.at[g, "p_nom"])
    for g in s.shedding:
        size = float(s.n.generators.at[g, "p_nom"])
        _put(s.n, "generators", "p_max_pu", g, np.maximum(load.get(s.n.generators.at[g, "bus"], np.zeros(len(s.sns))), 0.0) / size, s.sns)
