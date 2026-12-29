r"""The network of a simulated year, made by the ordinary builder from the project's sheets, so a unit means the same here as in the daily dispatch.

Left out of an investment solve, and told in the notes: on/off decisions with their start costs and minimum outputs, ramps, and limits over a year that the days
do not hold either. Every candidate project is there as a generator that has no MW until the solve gives it some.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use
from backend.market.policy.support.policy_reach import Reach, Subject

from .assets import PLANTS, Fleet
from .demand import loads
from .hours import Hours, choose
from .inputs import FIXED, Settings, shortage_value, year_of_series

CarbonPriceConfig = use("emission_charges.CarbonPriceConfig")
adder_frame = use("emission_charges.adder_frame")
electric_buses = use("utils.electric_buses")
build_network = use("network_engine.build_network")
SUFFIX = use("utils.SUFFIX")
ExchangeError = use("exchange.ExchangeError")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")
Carbon = use("carbon.Carbon")
on_fuel = use("carbon.on_fuel")
acting = use("support.acting")
unit_of = use("support.unit_of")
is_expansion = use("build_limits.is_expansion")
line_of = use("build_limits.line_of")
ACTORS = use("project_finance.ACTORS")
LINES = use("project_finance.LINES")
POLICIES = use("project_finance.POLICIES")
PROJECTS = use("project_finance.PROJECTS")
in_years = use("project_finance.in_years")

#: Limits over more than a day, which the daily dispatch leaves to their owners. No way holds them, so the ways stay comparable.
LONG_LIMITS = (
    "global_constraints", "RAGNAROK_AnnualBudgets", "RAGNAROK_PeriodBudgets", "RAGNAROK_CarrierOutputCap", "RAGNAROK_CarrierOutputFloor",
    "RAGNAROK_FuelContracts", "RAGNAROK_Constraints", "RAGNAROK_CustomDSL", "RAGNAROK_FlexDemand", "RAGNAROK_FlexDemandMin", "RAGNAROK_FlexDemandMax",
)
_UNITS = ("committable", "ramp_limit", "min_up_time", "min_down_time", "start_up_cost", "shut_down_cost", "stand_by_cost", "up_time_before", "down_time_before", "p_init")
_BUILT = ("capital_cost", "overnight_cost", "fom_cost", "discount_rate", "e_sum_min", "e_sum_max", "lifetime", "build_year")
CANDIDATE = "candidate: "


@dataclass
class YearSystem:
    """The solved rows of one year: network with one row per label, and what the rows stand for."""

    year: int
    n: pypsa.Network
    hours: Hours
    peak: float  # highest demand of the year (MW)
    peak_solved: float
    carbon: pd.DataFrame  # charge of the policy (currency/MWh), rows of ``n``
    paid: pd.DataFrame  # the part of it that is paid (currency/MWh); less where free allowances count in the offered cost
    rate: pd.DataFrame  # t/MWh
    at: np.ndarray  # solved row -> row of ``n``
    notes: list[str]


def _yes(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "1", "1.0", "yes")


def _sheets(tables: Tables, series: Tables) -> dict[str, Any]:
    skip = {*definitions(), *LONG_LIMITS, "loads", "RAGNAROK_TimeUnits", FIXED}
    model = {k: v for k, v in (tables | series).items() if k not in skip and not k.startswith(("loads-", "RAGNAROK_Sim_")) and isinstance(v, list)}
    if curves := [k for k in model if k.endswith("-pw") and model[k]]:
        raise ExchangeError(f"{curves[0]}: a cost or efficiency curve is not possible in the baselines")
    return {k: v for k, v in model.items() if not any(k.endswith(f"-{u}") or f"-{u}" in k for u in (*_UNITS, *_BUILT))}


def _project_row(name: str, mw: float, c: Cells, model: dict[str, Any]) -> Row:
    """A project as a generator, with the availability it states or that of another generator."""
    row = {"name": name, "bus": c.row["bus"], "carrier": c.row["carrier"], "p_nom": mw, "marginal_cost": c.number_in("variable_cost"), "active": True}
    if c.has("availability") == c.has("availability_like"):
        raise c.stop("give availability or availability_like, one of them")
    if c.has("availability"):
        return {**row, "p_max_pu": c.number_in("availability", 0, 1)}
    like, series = str(c.row["availability_like"]), model.get("generators-p_max_pu") or []
    if series and like in series[0]:
        model["generators-p_max_pu"] = [{**r, name: r[like]} for r in series]
        return row
    other = next((g for g in model.get("generators") or [] if str(g.get("name")) == like), None)
    if other is None:
        raise c.stop(f"availability_like names {like}, which is not in generators")
    return {**row, "p_max_pu": 1.0 if is_blank(other.get("p_max_pu")) else float(other["p_max_pu"])}


def policy_charge(tables: Tables, policy: str, year: int) -> list[Cells]:
    """The carbon prices of the policy in a year of operation."""
    rows = [c for c in (Cells(POLICIES, i, r) for i, r in acting(tables, policy, "carbon_price")) if in_years(c, year)]
    for c in rows:
        if unit_of(c.text("unit")) != "currency/t":
            raise c.stop(f"unit of carbon_price is {c.row['unit']!r}; it must be currency/t")
    return rows


def charge_of(rows: list[Cells], reach: Reach, subject: Subject, year: int) -> float:
    """Currency/t for a plant or candidate: the narrowest row counts, as in the daily dispatch."""
    held = reach.winner([(c.number, c.row) for c in rows], subject, year)
    return 0.0 if held is None else Cells(POLICIES, held.number, held.row).number_in("value", 0)


def _plants(tables: Tables, series: Tables, fleet: Fleet, years: list[int],
            open_ones: bool) -> tuple[dict[str, Any], dict[str, Cells], dict[str, Row], dict[str, set[str]]]:
    """The sheets of the network builder with the plants of the fleet, and with room for what may be decided (``open_ones``).

    Returns the sheets, the projects and assets by name, and the units with on/off decisions by sheet.
    """
    model = _sheets(tables, series)

    projects = {str(p.row["project"]): p for p in rows_of(tables, PROJECTS)}
    named = {str(a["asset"]): a for a in fleet.rows if not is_expansion(a)}
    onoff: dict[str, set[str]] = {}
    for sheet, column in {**PLANTS, "lines": "s_nom", "stores": None}.items():
        out = []
        for row in model.get(sheet) or []:
            name = str(row.get("name"))
            if _yes(row.get("committable")):
                onoff.setdefault(sheet, set()).add(name)
            new = {k: v for k, v in row.items() if not k.startswith(_UNITS) and k not in _BUILT and not k.endswith("_nom_extendable")}
            if column:
                stated = 0.0 if is_blank(row.get(column)) else float(row[column])
                new[column] = max(fleet.mw(name, sheet, y, stated) for y in years)
            out.append(new)
        if out:
            model[sheet] = out
    have = {str(g.get("name")) for g in model.get("generators") or []}
    more = [_project_row(name, float(a["mw"]), projects[str(a["project"])], model) for name, a in named.items() if a["component"] == "generators" and name not in have
            and str(a.get("project")) in projects]
    if lost := [n for n, a in named.items() if a["component"] == "generators" and a["status"] != "retired" and n not in have and str(a.get("project")) not in projects]:
        raise ExchangeError(f"state_assets: {lost[0]} is neither in generators nor in {PROJECTS}")
    if open_ones:
        more += [_project_row(CANDIDATE + name, fleet.left(p), p, model) for name, p in projects.items()]
    model["generators"] = [*(model.get("generators") or []), *more]
    for spec in rows_of(tables, LINES) if open_ones else []:
        sheet, _ = line_of(tables, str(spec.row["line"]), f"{LINES}, row {spec.number}")
        row = next(r for r in model[sheet] if str(r["name"]) == str(spec.row["line"]))
        row["s_nom" if sheet == "lines" else "p_nom"] += spec.number_in("max_mw", 0)
    return model, projects, named, onoff


def build_year(tables: Tables, settings: Settings, fleet: Fleet, years: list[int], year: int, known: int, policy: str, builders: dict[str, str],
               every: bool) -> YearSystem:
    """The network of ``year`` as it is known in ``known``. ``builders``: project -> who would build it. Sizes are the largest of ``years``; :mod:`.solve` scales them year by year."""
    series = year_of_series(tables, settings, year)
    load = loads(tables, settings, year, known, series)
    total = sum(load.values())
    less = settings.names("peak_less_carriers")
    rank = np.nan_to_num(np.asarray(total)) - _available(tables, series, fleet, year, less) if less else None
    hours = choose(tables, settings, year, series, np.nan_to_num(np.asarray(total)), every, rank)
    if np.isnan(np.asarray(total)[hours.take]).any():
        label = series["snapshots"][int(hours.take[np.isnan(np.asarray(total)[hours.take])][0])]["snapshot"]
        raise ExchangeError(f"{FIXED}: no row at {label}, which the investment solve needs. Solve only periods that the run had")
    unique = np.unique(hours.take)
    series = {k: v if k == "snapshots" else _cut(k, v, [str(series["snapshots"][i]["snapshot"]) for i in unique]) for k, v in series.items() if v}
    series["snapshots"] = [series["snapshots"][i] for i in unique]
    model, projects, named, onoff = _plants(tables, series, fleet, years, True)
    labels = [r["snapshot"] for r in series["snapshots"]]
    model["loads"] = [{"name": f"load {b}", "bus": b} for b in load]
    model["loads-p_set"] = [{"snapshot": t, **{f"load {b}": float(mw[i]) for b, mw in load.items()}} for t, i in zip(labels, unique)]

    value = shortage_value(tables, year)
    options = {} if value is None else {"enableLoadShedding": True, "loadSheddingCost": value}
    n = _network(model, options, year)
    if "marginal_cost_quadratic" in n.generators and (n.generators["marginal_cost_quadratic"] != 0).any():
        raise ExchangeError("generators: marginal_cost_quadratic is not possible in the baselines")
    for sheet, names in onoff.items():
        n.components[sheet].static.loc[sorted(names), "p_min_pu"] = 0.0
        dynamic = n.components[sheet].dynamic["p_min_pu"]
        n.components[sheet].dynamic["p_min_pu"] = dynamic.drop(columns=[c for c in dynamic if c in names])
    for g in (g for g in n.generators.index if g.endswith(SUFFIX)):  # only load can be lost
        n.generators_t.p_max_pu[g] = np.maximum(load.get(n.generators.at[g, "bus"], np.zeros(len(total)))[unique], 0) / n.generators.at[g, "p_nom"]

    rate = _rates(n, projects, named)
    rows, kinds = policy_charge(tables, policy, year), {str(a["actor"]): str(a["type"]) for a in tables.get(ACTORS) or []}
    carbon, reach = pd.DataFrame(0.0, index=n.snapshots, columns=n.generators.index), Reach(tables)
    paid, own, yearly, places = carbon.copy(), Carbon(tables, policy), False, electric(n)
    for g in rate.columns if rows or own else ():
        project = g.removeprefix(CANDIDATE) if g.startswith(CANDIDATE) else str(named.get(g, {}).get("project", g))
        actor = str(named[g]["actor"]) if g in named else builders.get(project, "")
        plant = Subject("" if g.startswith(CANDIDATE) else g, project if project in projects else "", actor, kinds.get(actor, ""),
                        *(str(n.generators.at[g, c]) for c in ("carrier", "bus")))
        if own.on(plant):
            terms = own.terms(plant, year)
            if plant.bus not in places:
                on_fuel(terms, plant)
            carbon[g], paid[g] = terms.offered(rate[g].to_numpy(float)), terms.marginal(rate[g].to_numpy(float))
            yearly = yearly or terms.amount + terms.amount_per_mw > 0
            continue
        price = charge_of(rows, reach, plant, year)
        carbon[g] = paid[g] = price * rate[g]
    notes = list(hours.notes)
    if yearly:
        notes.append("The carbon payments do not hold the free allowances of a year (carbon_free_amount): they change no running cost")
    if onoff:
        notes.append(f"{sum(map(len, onoff.values()))} units with on/off decisions run freely between 0 and their size here; the daily dispatch holds their starts and minimum outputs")
    if held := [k for k in LONG_LIMITS if tables.get(k)]:
        notes.append(f"No way holds {', '.join(held)}: limits over a year belong to an actor in the simulation")
    peak = np.nan_to_num(np.asarray(total))
    return YearSystem(year, n, hours, float(peak.max()), float(peak[hours.take].max()), carbon, paid, rate, np.searchsorted(unique, hours.take), notes)


def _available(tables: Tables, series: Tables, fleet: Fleet, year: int, carriers: list[str]) -> np.ndarray:
    r"""What the generators of ``carriers`` that stand in ``year`` could give (MW), on every row of the year.

    Algorithm:
        $$ N_t = L_t - \sum_{g:\, k_g \in K} \bar p_{g,t} P_g $$
        ASCII: N[t] = L[t] - sum over the carriers of pmax[g,t]*P[g];  the ``peak_days`` are those of the highest N

        :math:`N`: net load, :math:`L`: load, :math:`P`: size (MW), :math:`\bar p`: available share, :math:`k_g`: carrier, :math:`K`: ``peak_less_carriers``.
    """
    varies = {str(r["snapshot"]): r for r in series.get("generators-p_max_pu") or []}
    labels = [str(r["snapshot"]) for r in series["snapshots"]]
    projects = {str(p.row["project"]): p for p in rows_of(tables, PROJECTS)}
    out = np.zeros(len(labels))
    known = {str(c.row.get("name")): c for c in rows_of(tables, "generators")}
    plants = [(name, c, c, "p_max_pu", "p_nom") for name, c in known.items()]
    for a in fleet.rows:
        if a["component"] == "generators" and str(a["asset"]) not in known and (p := projects.get(str(a.get("project")))):
            like = known.get(str(p.row.get("availability_like")))
            plants.append((str(a["asset"]), p, p if like is None else like, "availability" if like is None else "p_max_pu", ""))
    for name, plant, source, column, size in plants:
        if str(plant.row.get("carrier")) not in carriers:
            continue
        shape = str(source.row.get("name", ""))
        share = (np.array([Cells(f"generators-p_max_pu ({t})", i, varies.get(t, {})).number_in(shape) for i, t in enumerate(labels, start=1)])
                 if varies and shape in next(iter(varies.values())) else source.optional(column, 1.0))
        out += share * fleet.mw(name, "generators", year, plant.optional(size, 0.0) if size else None)
    return out


def _network(model: dict[str, Any], options: dict[str, Any], year: int) -> pypsa.Network:
    try:
        n, _ = build_network(model, {}, options)
    except HTTPException as exc:
        raise ExchangeError(f"{year}: {exc.detail}") from exc
    if len(n.snapshots) != len(model["snapshots"]):
        raise ExchangeError(f"snapshots: {len(model['snapshots'])} rows of {year} became {len(n.snapshots)} in the network")
    return n


def _part(fuel: np.ndarray, rule: str) -> np.ndarray:
    """The part of each supply (columns) in the fuel of a link, by row: all of the cheapest or dearest one, or the same of each."""
    if rule == "mean":
        return np.full(fuel.shape, 1 / fuel.shape[1])
    out = np.zeros(fuel.shape)
    out[np.arange(len(fuel)), fuel.argmin(axis=1) if rule == "cheapest" else fuel.argmax(axis=1)] = 1.0
    return out


def unit_values(tables: Tables, settings: Settings, year: int, assets: list[Row]) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, str]]:
    """What a MWh of every plant costs and emits in a year, without any charge of a policy: one yardstick for all ways.

    Returns:
        Running cost (currency/MWh) and emissions (t/MWh), rows by snapshot label and columns by asset, and the carrier of each plant (a link between two
        places is none). A plant that is a link
        from fuel to electricity counts per MWh it gives, with the cheapest fuel of its bus, or as ``fuel_of_links`` says: what each supply gave is no result of a run.
    """
    series = year_of_series(tables, settings, year)
    labels = [str(r["snapshot"]) for r in series["snapshots"]]
    model, projects, named, _ = _plants(tables, series, Fleet([a for a in assets if a["status"] != "retired"], {}), [year], False)
    n = _network(model, {}, year)
    rate = _rates(n, projects, named)
    grid, cost, out, carriers = electric(n), {}, {}, {}

    def dense(sheet: str, attr: str) -> pd.DataFrame:
        return n.get_switchable_as_dense(sheet, attr)

    fuel = dense("Generator", "marginal_cost")
    for g in n.generators.index:
        cost[g], out[g], carriers[g] = fuel[g].to_numpy(float), rate[g].to_numpy(float), str(n.generators.at[g, "carrier"])
    if len(n.links):
        own, eff = dense("Link", "marginal_cost"), dense("Link", "efficiency")
        for x, row in n.links.iterrows():
            behind = []
            if row["bus0"] not in grid and row["bus1"] in grid:
                carriers[x], behind = str(row["carrier"]), list(n.generators.index[n.generators["bus"] == row["bus0"]])
            each = eff[x].to_numpy(float) if behind else np.ones(len(labels))
            part = _part(fuel[behind].to_numpy(float), settings.chosen("fuel_of_links", "cheapest")) if behind else np.zeros((len(labels), 0))
            cost[x] = (own[x].to_numpy(float) + (part * fuel[behind].to_numpy(float)).sum(axis=1)) / each
            out[x] = (part * rate[behind].to_numpy(float)).sum(axis=1) / each
    if len(n.storage_units):
        own = dense("StorageUnit", "marginal_cost")
        for x in n.storage_units.index:
            cost[x], out[x], carriers[x] = own[x].to_numpy(float), np.zeros(len(labels)), str(n.storage_units.at[x, "carrier"])
    return pd.DataFrame(cost, index=labels), pd.DataFrame(out, index=labels), carriers


def _cut(name: str, rows: list[Row], labels: list[str]) -> list[Row]:
    at = {str(r["snapshot"]): r for r in rows}
    if gone := [t for t in labels if t not in at]:
        raise ExchangeError(f"{name}: no row for {gone[0]}")
    return [at[t] for t in labels]


def _rates(n: pypsa.Network, projects: dict[str, Cells], named: dict[str, Row]) -> pd.DataFrame:
    """t CO2 per MWh of every generator: ``co2`` of the project, else the carrier's factor over the efficiency."""
    out = pd.DataFrame(0.0, index=n.snapshots, columns=n.generators.index)
    found = adder_frame(n, CarbonPriceConfig(scalar=1.0, schedule=(), enabled=True))
    for g in found.columns:
        out[g] = found[g].to_numpy()
    for g in n.generators.index:
        project = g.removeprefix(CANDIDATE) if g.startswith(CANDIDATE) else str(named.get(g, {}).get("project", ""))
        if project in projects and projects[project].has("co2"):
            out[g] = projects[project].number_in("co2", 0)
    return out[[g for g in out.columns if not g.endswith(SUFFIX)]]


def electric(n: pypsa.Network) -> set[str]:
    return electric_buses(n)
