"""Procurement tools: the site of a buyer, its offers and its tariff.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The run is an ordinary ``submit_solve``; its result is read with
``get_study_result(study='procurement')``. ``optimize_procurement`` is another tool: a hedging mix over one price series, without a model.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> Any:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "Read the procurement of a buyer (a factory, a data centre): its sites, the offers made to it, its retail tariffs, its renewable targets, the programs that pay its equipment, the price series, and the energy price of each tariff by month, day and hour (tariffByHour; without levies, and of tiers the lowest). "
    "problems = what is missing or wrong in the rows; columns = every column with its meaning and unit; enabled = whether a run solves the site (options.procurementConfig.enabled). "
    "check=true also reads the tables as a run would: the site taken out of the model, every price and profile on the snapshots of the run window; check.ready says whether submit_solve will accept it."))
async def get_procurement(check: bool = False) -> Any:
    client = get_client()
    return await client._get("/api/procurement/tables", {"session_id": client.session_id, "check": str(check).lower()})


@mcp.tool(annotations=_EDIT, description=(
    "Make the site of a buyer: its row in RAGNAROK_BuySites and, unless buses names buses of the model, a bus with its load. Give the load once: load_mw (the same every hour), load_series (MW, one for each snapshot) "
    "or yearly_mwh (with load_shape = the name of a series or a load for its shape; blank = flat). buses = bus names of the model separated by a comma, the first with the meter; their own loads, generators, storage and links are the site. "
    "market_price [currency/MWh] is a number or the name of a series (set_procurement_series), or price_run with price_bus takes the price of a stored run; only index, floor, cap, collar and settled offers need one. "
    "export_price: surplus of own output is sold at it; blank = nothing is sold. gas_bus = the bus of its gas (add_procurement_heat makes one), gas_market_price = a number or a series for gas offers that follow the market. Own equipment (solar, battery, CHP) is added on the site bus with add_generator, add_plant or add_component. "
    "The numbers come from the user; never invent one. The model needs snapshots first."))
async def make_procurement_site(
    site: str,
    buses: str = "",
    load_mw: float | None = None,
    load_series: list[float] | None = None,
    yearly_mwh: float | None = None,
    load_shape: str = "",
    market_price: float | str | None = None,
    price_run: str | None = None,
    price_bus: str | None = None,
    export_price: float | str | None = None,
    gas_bus: str | None = None,
    gas_market_price: float | str | None = None,
    confirm: bool = False,
) -> Any:
    body = {"site": site, "buses": buses, "load_mw": load_mw, "load_series": load_series, "yearly_mwh": yearly_mwh, "load_shape": load_shape, "market_price": market_price,
            "price_run": price_run, "price_bus": price_bus, "export_price": export_price, "gas_bus": gas_bus, "gas_market_price": gas_market_price}
    given = {k: v for k, v in body.items() if v not in (None, "")}
    shown = {**given, **({"load_series": f"{len(load_series)} values"} if load_series is not None else {})}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Make the site {site!r}.", shown)
    return await _post("/api/procurement/site", given)


@mcp.tool(annotations=_EDIT, description=(
    "Give a site its heat demand and its present gas boiler: a heat bus with a load, a gas bus and the boiler between them. use = heat (the heat demand is stated) or gas (the gas the boiler uses today is stated; needs boiler_efficiency). "
    "State it once: mw (the same every hour), series (MW, one for each snapshot) or yearly_mwh (with shape = a generator, a series or 24 factors; blank = even). boiler_efficiency = heat for each MWh of gas, blank = no boiler; boiler_mw = its most heat [MW], blank = the highest heat demand. "
    "Then buy the gas with set_procurement_rows (energy = gas), and add candidates on the heat bus: add_conversion (heat_pump, resistive_heater, chp; extendable=true lets the run size it; fuel_supply=false for a CHP on bought gas) and a heat store as a store on the heat bus (add_component). "
    "The result then shows what the plan changes against the equipment of today: gas, power, both bills, and CO2 when carriers.co2_emissions is stated. Every efficiency, COP and price comes from the user; never invent one."))
async def add_procurement_heat(
    site: str,
    use: str = "heat",
    mw: float | None = None,
    series: list[float] | None = None,
    yearly_mwh: float | None = None,
    shape: str = "",
    boiler_efficiency: float | None = None,
    boiler_mw: float | None = None,
    confirm: bool = False,
) -> Any:
    body = {"site": site, "use": use, "mw": mw, "series": series, "yearly_mwh": yearly_mwh, "shape": shape, "boiler_efficiency": boiler_efficiency, "boiler_mw": boiler_mw}
    given = {k: v for k, v in body.items() if v not in (None, "")}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Give the site {site!r} its heat.", {**given, **({"series": f"{len(series)} values"} if series is not None else {})})
    return await _post("/api/procurement/heat", given)


@mcp.tool(annotations=_EDIT, description=(
    "Set or delete rows of the procurement tables. table = sites | offers | tariffs | targets | programs. A row changes the one with the same name (offers: offer; sites: site; tariffs: tariff and line; targets: target; programs: program) and keeps the columns it does not state; "
    "remove: true deletes it; replace=true makes the list the whole table.\n"
    "offers: {offer, kind: delivered (energy arrives) | settled (money only, against the market price) | certificate (proof of renewable energy for a target: price, optional max_mwh a year, no structure or max_mw), structure, max_mw [MW]} and what the structure needs, fixed: price; index: the market price plus margin; floor: price; cap: cap_price; collar: price and cap_price; premium on top of the last three [currency/MWh]. Optional: "
    "signed yes (in force with max_mw), min_mw, lot_mw, profile (a generator, a series or 24 factors; blank = every hour the same), "
    "take_share (share paid for even if not taken, 0 to 1), excess_share (share of the market price for output the site does not use), delivery_charge [currency/MWh], fixed_cost [currency/MW/year], seller, renewable (yes = counts in a target), energy (power or gas), site, choose_one (name of a group: at most one of its offers is signed, such as two terms of one seller). "
    "Years of an offer: start_from (first year in which it can begin; signed = the year it began, also before the run; blank = the first year of the run), start_to (last year in which it can begin; the run picks one modelled year and signs it once), "
    "term_years (blank = no end), indexation (change a year of price, cap_price, margin and premium, 0.02 = 2 %) with price_year = the year the prices are entered for (blank = the year it begins).\n"
    "tariffs: one row for each price line: {tariff, part, price}, optional line (its name), site and energy (power or gas; the same for all lines of a tariff). part = energy [currency/MWh], demand [currency/MW/month], fixed [currency/month] or levy (a share, 0.1 = 10 %). "
    "energy and demand: months (1-3, 11), days (mon-fri), hours (9-17 = 9:00 to 18:00, 22-6); fixed: months. Energy lines that hold in the same hour add up; an hour that no line covers is refused. "
    "Tiers: energy lines with from_mwh and to_mwh of the quantity of a month; lines of the same months, days and hours are one set, without gap or overlap, the last without to_mwh. "
    "demand needs demand_basis: month (highest power bought under the tariff in each month), last_months (the same, and at least floor_share of the highest power of the look_back_months before; earlier_peaks [MW] = these months before the run, the oldest first, or one number for all), "
    "or contracted (one power for the whole year, which the run chooses); demand_of = tariff (blank: only power bought under the tariff counts) or meter (all power through the meter, offers too). levy_on = parts or line names, blank = every line that is no levy. "
    "Years of a line: from_year, to_year (blank = always) and change (a year, 0.02 = 2 %) with price_year = the year the price is entered for (blank = from_year). A modelled year without an energy line is refused by its name. "
    "Several tariffs of one energy for one site need the same choose_one: the site is solved once with each, and the cheapest is kept. A demand charge needs every hour of the run: sampled or averaged hours are refused.\n"
    "targets: {target, share [0 to 1] of all power the site uses, matching: year (the hours of the run) | month | hour (only energy of the same hour)}, optional counts (offers, own, certificates, sold; certificates and sold not by hour), "
    "shortfall_price [currency/MWh missing] (blank = it must be met, and a run that cannot says how much can be reached), site, year (the modelled year it holds in, so a share can rise by rows; blank = every year). Own equipment counts when the column renewable of its row or of its carrier says yes.\n"
    "programs: {program, call_hours [h] = the longest call}, and available_price with available_per (hour | month | year) [currency/MW kept ready] and / or delivered_price [currency/MWh]. Optional: max_mw, months, days, hours (when it can be called), "
    "calls (a series: share of the promised power called in each hour; blank = only kept ready, nothing is delivered), most_calls, rest_hours, penalty [currency/MWh not delivered] (blank = every call must be met), equipment (names; blank = all), site. Promised power is not used in the same hour to lower the peak or move energy.\n"
    "Read the result with get_study_result(study='procurement'): offers, bill, bills (power, gas), demand (by month), targets (share by year, month and hour), programs, tariffs (the bill and the total under each), equipment, compared (against today's equipment, for a site with gas), notes. "
    "Several years: give the run investment periods (pathwayConfig); each period is its first year, repeated, and a contract in force at its start counts for all of it. Costs are then present values with the objective weights of the periods "
    "(undiscounted beside them), and sites[].years has offers in force, bill, equipment and targets by year; offers state start, end and countedTo. Own equipment by year: build_year, lifetime and capital_cost of its row. The answer lists in problems what a stored row still lacks. Prices and quantities come from the user; never invent one."))
async def set_procurement_rows(table: str, rows: list[dict[str, Any]], replace: bool = False, confirm: bool = False) -> Any:
    body = {"table": table, "rows": rows, "replace": replace}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Replace the procurement {table}." if replace else f"Change rows of the procurement {table}.", body)
    return await _post("/api/procurement/rows", body)


@mcp.tool(annotations=_EDIT, description=(
    "Set or delete a series of procurement (sheet RAGNAROK_BuySeries): hourly market or export prices [currency/MWh], or the output of an offer for each MW [0 to 1]. Name it in market_price or export_price of a site, or in profile of an offer. "
    "Give values (one number for each snapshot, in their order) or points [{snapshot, value}] that cover every snapshot (with period, where the model has the same time in several investment periods); remove=true deletes the series."))
async def set_procurement_series(
    name: str, values: list[float] | None = None, points: list[dict[str, Any]] | None = None, remove: bool = False, confirm: bool = False,
) -> Any:
    body = {"name": name, **({"remove": True} if remove else {"values": values, "points": points})}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Delete the series {name!r}." if remove else f"Set the series {name!r}.", {"name": name, "remove": remove, "count": len(values or points or [])})
    return await _post("/api/procurement/series", body)


# Tool areas (see catalogue.py).
declare_areas({
    "get_procurement": "procurement",
    "make_procurement_site": "procurement",
    "add_procurement_heat": "procurement",
    "set_procurement_rows": "procurement",
    "set_procurement_series": "procurement",
})
