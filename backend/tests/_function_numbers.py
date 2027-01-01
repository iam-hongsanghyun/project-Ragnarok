"""Numbers go in and come back: the third step of :mod:`backend.tests._function_check`.

A line of :data:`NUMBERS` writes a number with the MCP tool of a function (which writes through the function's own route) and looks for it in the
answer of the route, in the answer of the reading tool, in the stored project (``project.db``) and, where the function changes the model, in the
problem that a run would solve (``/api/optimise/export-lp`` builds it and solves nothing). The numbers are odd on purpose, and each is looked for
before it is written too: one that was there already proves nothing and is reported.

Every run setting of the registry goes the same way (:func:`check_settings`), and into the input of a queued run.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from backend.tests import _base_model as base
from backend.tests import _function_inputs as inputs

if TYPE_CHECKING:
    from backend.tests._function_check import Part

NUMBER = re.compile(r"(?<![\w.])[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w])")
TIME = re.compile(r"\d{4}-\d\d-\d\d(?:[T ][\d:.+]*)?")
#: The run of the tests that build the model: the costs as they are stated.
BUILT = {"objectiveAutoScale": False}
#: A cost of the problem is for the energy of a snapshot, a step between two snapshots takes as long as one: both have its hours.
W = base.WEIGHT


@dataclass(frozen=True)
class Number:
    """One number of a function: how it is written, where it must be found again."""

    function: str
    item: str
    tool: str
    arguments: dict[str, Any]
    #: The number that must come back; the written one unless the function works something out from it.
    value: float
    #: Reading tools and routes (``GET /api/...``), each with its arguments.
    read: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The number in the project file; ``None`` = the function keeps nothing in the project.
    stored: float | None = math.nan
    #: Numbers that the written one brings into the problem of a run; ``()`` = it does not change the model.
    built: tuple[float, ...] = ()
    #: What the session needs before, and run settings beside it.
    before: Callable[[Part, str], Any] | None = None
    settings: dict[str, Any] = field(default_factory=dict)
    session: Callable[[Part], str] = inputs.grid


def sheet(name: str) -> dict[str, dict[str, Any]]:
    """A sheet of the project, read by the route and by the tool."""
    return {f"GET /api/session/sheet/{name}": {}, "get_sheet_page": {"name": name}}


def an_extendable_unit(part: Part, session: str) -> None:
    part.tool_with(session, "set_component", component="Generator", name="gas", attributes={"p_nom_extendable": True, "lifetime": 20})


def a_cable(part: Part, session: str) -> None:
    """A link between two electric buses, which belongs to the network."""
    part.tool_with(session, "add_component", component="Link", name="cable", attributes={"bus0": "grid", "bus1": "coast", "p_nom": 100, "efficiency": 1, "carrier": "AC"})


def may_retire(component: str, name: str) -> Callable[[Part, str], Any]:
    """A unit with a fixed cost, so that the number written later changes the cost and nothing else."""
    return lambda part, session: part.tool_with(session, "set_component", component=component, name=name, attributes={"retirement_fixed_cost": 1000.0})


def a_working_plan(part: Part, session: str) -> str:
    return inputs.a_planned_potential(part, session)


def an_annuity(rate: float, years: int) -> float:
    return rate / (1 - (1 + rate) ** -years)


GAS = ("gas", base.COST["gas"], base.SIZE["gas"])
#: A day in the window of :data:`BUILT` on which a share of a unit is out; what is left of it comes into the built model.
OUT = {"start": "2030-06-01", "end": "2030-06-01", "share_out": 0.373}


def an_outage(part_of_system: str, component: str, name: str, size: float, **more: Any) -> tuple[Number, Number]:
    """The rate of a part that can fail (its maintenance where it cannot) and the dates of its maintenance."""
    row = {"component": component, "name": name}
    column = {"maintenance_pu": 0.731} if part_of_system == "renewables" else {"forced_outage_rate": 0.0137}
    mine = {"part": part_of_system}
    return (
        Number(f"{part_of_system}/outages", next(iter(column)).replace("_", " "), "set_outages", mine | {"rows": [row | column]}, next(iter(column.values())),
               {"get_outages": mine, "GET /api/outages": mine, **sheet(component)}, **more),
        Number(f"{part_of_system}/outages", "share that is out on a day", "set_maintenance_schedule", mine | {"schedule": [row | OUT]}, 0.373,
               {"get_outages": mine, "GET /api/outages": mine, "GET /api/chain/maintenance": mine}, built=((1 - 0.373) * size,), **more),
    )


def an_expansion(part_of_system: str, component: str, name: str, most: float) -> Number:
    """The greatest size an asset may grow to."""
    of = {"part": part_of_system}
    return Number(f"{part_of_system}/expansion", "greatest size of an asset that may grow", "set_component",
                  {"component": component, "name": name, "attributes": {"p_nom_extendable": True, "p_nom_max": most, "capital_cost": 1234.5}}, most,
                  {"list_expansion_room": of, "POST /api/expansion/room": of}, built=(most, 1234.5))


def a_retirement(part_of_system: str, component: str, name: str, column: str) -> Number:
    """The yearly cost that a unit saves when it closes, with retirement on for its part only."""
    of = {"part": part_of_system}
    return Number(f"{part_of_system}/retirement", "fixed cost of a unit that may retire", "set_component", {"component": component, "name": name, "attributes": {"retirement_fixed_cost": 12345.0}}, 12345.0,
                  {"list_retirement_units": of, "POST /api/retirement/units": of, **sheet(column)}, built=(12345.0 * base.YEARS,), before=may_retire(component, name),
                  settings={"retirementConfig": {"parts": {part_of_system: {"enabled": True, "units": "all"}}}})


FLEET = {"name": "cars", "bus": "grid", "vehicles": 1013, "batteryKWh": 40, "chargerKW": 10, "dailyKWh": 4, "cyclic": True, "driving": [1] * 24}

NUMBERS: tuple[Number, ...] = (
    Number("app/session", "capacity of a unit", "set_component", {"component": "Generator", "name": "gas", "attributes": {"p_nom": 211.5}}, 211.5, sheet("generators"), built=(211.5,)),
    Number("app/composites", "power of a battery plant", "add_plant", {"type": "bess", "spec": {"plantId": "b", "bus": "grid", "pNom": 23.7, "maxHours": 2, "cyclicSoc": True}}, 23.7,
           {"list_plants": {}, "GET /api/build/plants": {}, **sheet("storage_units")}, built=(23.7,)),
    Number("app/expansion", "limit of new capacity", "set_capacity_limit", {"mw": 57.3, "kind": "total"}, 57.3, {"get_capacity_limits": {}, "POST /api/market/capacity-limits": {}}, session=inputs.market),
    Number("app/discounting", "cost of a unit spread over its years", "set_component", {"component": "Generator", "name": "gas", "attributes": {"overnight_cost": 123457.0, "discount_rate": 0.0731}},
           123457.0, sheet("generators"), before=an_extendable_unit),
    Number("model/editor", "point of a cost curve", "set_piecewise_curve", {"component": "Generator", "name": "gas", "attribute": "marginal_cost", "breakpoints": [[0, 41.3], [1, 63.7]]}, 63.7,
           {"get_piecewise_curve": {"component": "Generator", "name": "gas", "attribute": "marginal_cost"}, **sheet("generators-marginal_cost-pw")}),
    Number("model/build", "capacity of a conversion", "add_conversion", {"template_id": "electrolyser", "anchor_bus": "grid", "p_nom": 31.7}, 31.7, sheet("links"), built=(31.7,)),
    Number("model/time", "ramp limit stated per minute", "set_time_units", {"rows": [{"component": "generators", "name": "gas", "attribute": "ramp_limit_up", "value": 0.0051, "unit": "per_minute"}]}, 0.0051,
           {"get_time_units": {}, "GET /api/time-units": {}, "preview_time_units": {}}, built=(0.0051 * 60 * W * GAS[2],)),
    Number("model/check", "discount rate filled in", "fill_discount_rate", {"discount_rate": 0.0713, "overwrite": True}, 0.0713, sheet("generators"),
           before=lambda part, session: part.tool_with(session, "set_component", component="Generator", name="gas", attributes={"overnight_cost": 123457.0, "lifetime": 20})),
    Number("network/line_rating", "summer rating of a line", "apply_seasonal_rating", {"ratings": {"tie": {"summer": 0.873 * 25, "winter": 25}}, "summer_months": [6]}, 0.873, {"GET /api/session/series/lines-s_max_pu": {}, "get_series_window": {"name": "lines-s_max_pu"}},
           built=(0.873 * 25,)),
    Number("network/reduction", "number of areas", "cluster_network", {"n_clusters": 1}, 1, stored=None),
    Number("network/expansion", "cost of a line that may grow", "set_component", {"component": "Line", "name": "tie", "attributes": {"s_nom_extendable": True, "capital_cost": 1234.5}}, 1234.5, sheet("lines"),
           built=(1234.5,)),
    Number("generation/plants", "smallest output of a unit that starts and stops", "set_component",
           {"component": "Generator", "name": "gas", "attributes": {"committable": True, "p_min_pu": 0.317, "start_up_cost": 4321.5}}, 0.317, sheet("generators"), built=(0.317 * GAS[2], 4321.5)),
    Number("generation/outages", "hours of maintenance", "set_maintenance", {"component": "Generator", "name": "gas", "maintainable": True, "maintenance_duration": 3, "maintenance_events": 1, "maintenance_pu": 0.731}, 0.731,
           sheet("generators")),
    Number("app/outages", "share of time in a third state", "set_partial_outages",
           {"rows": [{"component": "generators", "name": "gas", "partial_outage_rate": 0.0137, "partial_outage_capacity_pu": 0.517}]}, 0.0137, {"get_partial_outages": {}, "GET /api/chain/partial-outages": {}}),
    Number("generation/retirement", "fixed cost of a unit that may retire", "set_component", {"component": "Generator", "name": "gas", "attributes": {"retirement_fixed_cost": 12345.0}}, 12345.0, sheet("generators"),
           built=(12345.0 * base.YEARS,), before=may_retire("Generator", "gas"),
           settings={"retirementConfig": {"enabled": True, "rules": [{"component": "generators", "column": "name", "values": ["gas"]}]}}),
    a_retirement("renewables", "Generator", "park", "generators"),
    a_retirement("storage", "StorageUnit", "cell", "storage_units"),
    Number("app/retirement_view", "yearly fixed cost of a unit in the list of units", "set_component", {"component": "Generator", "name": "gas", "attributes": {"retirement_fixed_cost": 12345.0}}, 12345.0,
           {"list_retirement_units": {}, "POST /api/retirement/units": {}}),
    an_expansion("generation", "Generator", "gas", 987.5),
    an_expansion("renewables", "Generator", "park", 876.5),
    an_expansion("storage", "StorageUnit", "cell", 654.5),
    Number("app/expansion_view", "room between the size now and the greatest one", "set_component", {"component": "Generator", "name": "gas", "attributes": {"p_nom_extendable": True, "p_nom_max": 987.5}},
           987.5 - GAS[2], {"list_expansion_room": {}, "POST /api/expansion/room": {}}, stored=987.5),
    *an_outage("generation", "generators", "gas", GAS[2]),
    *an_outage("renewables", "generators", "park", 30 * 0.35),  # its size and availability in the first hour
    *an_outage("network", "links", "cable", 100, before=a_cable),
    *an_outage("storage", "links", "charge", 50, session=inputs.a_store),
    Number("storage/plants", "hours of a battery", "set_component", {"component": "StorageUnit", "name": "cell", "attributes": {"max_hours": 5.7}}, 5.7, sheet("storage_units"), built=(5.7 * 12,)),
    Number("renewables/siting", "potential at the places", "apply_siting_potential", {"potential_id": a_working_plan}, 121.7, sheet("generators"), stored=None, built=(121.7 * 0.4,)),
    Number("demand/forecast", "growth of the demand", "forecast_demand", {"from_year": 2030, "to_year": 2031, "growth_pct": 3.7, "method": "cagr"}, 1.037, stored=None),
    Number("demand/flexible", "power of a demand that moves in time", "set_flex_demand", {**inputs.SHIFT, "p_max_mw": 431.7, "energy_mwh": 21.3}, 431.7, {"list_flex_demand": {}, "GET /api/flex-demand": {}}, built=(431.7, 21.3)),
    Number("demand/ev", "vehicles of a fleet", "apply_ev_fleets", {"config": {"fleets": [FLEET]}}, 10.13, sheet("storage_units"), built=(40.52,)),
    Number("demand/p2x", "power of an electrolyser", "build_p2x_chain", {"spec": {"anchorBus": "grid", "products": ["H2"], "storage": {"type": "none"}, "electrolyser": {"tech": "aec", "extendable": False, "applyAvailability": False, "pNom": 41.3}}}, 41.3, sheet("links"), built=(41.3,)),
    Number("demand/p2x", "share of green hydrogen settings", "set_rfnbo_config", {"config": {"enabled": True, "temporal": "monthly", "additionalityMonths": 1379}}, 1379, {"get_rfnbo_config": {}, "GET /api/p2x/rfnbo/config": {}}),
    Number("market/fuel", "price of a fuel", "set_fuel_price", {"carrier": "gas", "price": 21.7, "unit": "MWh_th"}, 21.7, {"get_fuel_inputs": {}, "GET /api/fuel-costs/inputs": {}}, built=(W * 21.7 / base.EFFICIENCY["gas"],)),
    Number("market/fuel", "variable cost of a unit", "set_vom", {"component": "Generator", "name": "gas", "vom": 3.3}, 3.3, {"get_fuel_inputs": {}, "GET /api/fuel-costs/inputs": {}}, built=(W * 3.3,)),
    Number("market/fuel", "price of a fuel contract", "set_fuel_contracts", {"contracts": [{"name": "pipe", "carrier": "gas", "price": 9.7}]}, 9.7, {"get_fuel_contracts": {}, "GET /api/fuel-costs/contracts": {}}),
    Number("market/rules", "price of an offer", "set_auction_inputs", {"offers": [{"generator": "gas", "price": 55.7, "quantity": 101}]}, 55.7, {"get_auction_inputs": {}, "GET /api/market/auction-inputs": {}}),
    Number("market/companies", "saving that moves a demand", "set_company_rule_values", {"applies_to": "Compute", "decision": "demand", "values": {"least_saving": 3.71}}, 3.71, {"list_company_rules": {}, "POST /api/market/rules/companies": {}},
           session=inputs.market),
    Number("market/contracts", "price of a contract", "set_market_contract", {"sheet": "contracts", "values": {"contract": "deal", "kind": "ppa", "seller": "North", "buyer": "Compute", "price": 71.3}}, 71.3,
           {"list_market_contracts": {}, "POST /api/market/contracts": {}}, session=inputs.market),
    Number("market/contracts", "limit of the debt of a grid company", "set_market_tariff", {"sheet": "debt_limits", "values": {"actor": "Wires", "debt_limit": 813.5}}, 813.5, {"list_market_tariffs": {}, "POST /api/market/tariffs": {}},
           session=inputs.market),
    Number("policy/carbon", "price of a pollutant", "set_pollutants", {"pollutants": [{"name": "NOx", "price": 1370}], "factors": [{"pollutant": "NOx", "carrier": "gas", "factor": 1.7, "unit": "kg/MWh_electric"}]}, 1370,
           {"get_pollutants": {}, "GET /api/pollutants": {}}, built=(W * (GAS[1] + 1.7 / 1000 * 1370),)),
    Number("policy/carbon", "carbon price of a scenario", "set_carbon_price", {"scenario_id": "high", "price": 41.7}, 41.7, {"describe_scenario": {"scenario_id": "high"}, "GET /api/scenarios/high": {}}, before=inputs.a_scenario),
    Number("policy/limits", "energy of a unit in a year", "set_annual_budget", {"component": "generators", "name": "gas", "attribute": "e_sum_max", "annual": 87600 * 1.37}, 87600 * 1.37,
           {"get_annual_budgets": {}, "GET /api/annual-budgets": {}}, built=(87600 * 1.37 * base.YEARS,)),
    Number("policy/support", "carbon price of a policy", "set_policy_values", {"policy": "p", "applies_to": "wind_grid", "values": {"carbon_price": 12.7}}, 12.7, {"list_policy_sets": {"policy": "p"}, "POST /api/market/policies": {"policy": "p"}},
           session=inputs.market),
    Number("policy/constraints", "limit written as a line of text", "set_custom_dsl", {"text": "gen(gas) <= 1371.5"}, 1371.5, {"list_scenarios": {}, "GET /api/scenarios/dsl": {}}, built=(1371.5,)),
    Number("structure/stages", "band of a plan", "set_chain_settings", {"values": {"band": 0.213}}, 0.213, {"get_chain_paths": {}, "GET /api/chain/paths": {}}),
    Number("structure/stages", "point of a plan", "set_chain_path", {"kind": "yearly_limits", "name": inputs.a_limit, "rows": [{"time": "2030-06-01 00:00", "value": 0, "price": 0}, {"time": "2030-06-01 06:00", "value": 51377, "price": 7}]}, 51377,
           {"get_chain_paths": {"kind": "yearly_limits", "name": "co2"}, "GET /api/chain/paths": {"rows": True}}),
    Number("structure/stages", "seed of a market run", "set_market_settings", {"settings": {**inputs.MARKET_SETTINGS, "seed": 913}}, 913, {"get_market_settings": {}, "GET /api/market/settings": {}}, session=inputs.market),
    Number("run/scenarios", "carbon price of a saved scenario", "save_scenario", {"scenario_id": "low", "fields": {"label": "Low", "carbonPrice": 17.3}}, 17.3, {"describe_scenario": {"scenario_id": "low"}, "GET /api/scenarios/low": {}}),
    Number("analysis/climate_risk", "value of the plants", "physical_risk_seed", {"default_value_per_mw": 1370000}, 1370000 * GAS[2], {"physical_risk_get_portfolio": {"session_id": lambda part, _session: part.last["sessionId"]}}, stored=None),
    Number("tools/forge", "capacity of a unit in percent", "adjust_values", {"adjustments": [{**inputs.ADJUST, "amount": 113.7}]}, 1.137 * GAS[2], sheet("generators"), built=(1.137 * GAS[2],)),
    Number("tools/forge", "growth limit of a carrier", "set_carrier_growth_limit", {"carrier": "gas", "max_growth": 137.5}, 137.5, sheet("carriers")),
    Number("settings", "a setting of a screen", "set_app_state", {"state": {"ragnarok:check": "13.57"}}, 13.57, {"get_app_state": {}, "GET /api/session/app-state": {}}),
)

#: Functions without a number check, each with the reason.
_SHARED = "shared helper without an input of its own; it works inside the checks of the functions that call it"
NO_NUMBERS: dict[str, str] = {
    "file/log": "a screen only: the logs of the parts and the journal; the numbers are checked under app/log and app/journal",
    "component/composites": "a screen only: the composite builder of app/composites without a filter; its numbers are the ones checked there",
    **{f"{part}/log": "it says which rows are its own; the numbers are checked under app/log" for part in ("model", "network", "generation", "renewables", "storage", "demand", "policy")},
    "app/events": "it sends notes of changes and takes no number",
    "app/server": "its inputs are folders and ports of this machine",
    "app/hook_registry": "it takes no number; the hooks are listed, and they bring the numbers into the built model",
    "app/exchange": "it takes no number; the market run and the game of the first part pass their tables through it",
    "app/selectors": _SHARED, "app/units": _SHARED, "app/upstream": _SHARED, "app/utils": _SHARED,
    "market": "the frame of the tab; its numbers are under the functions of the market", "training": "it is text", "outside the tree": "package files, scripts and paths; they take no number",
    "analysis": "the list of the studies; it takes no number", "results": "the list of the results; it takes no number", "mcp": "the list of the tools; it takes no number",
    "results/history": "verified against the stored run in check_results rather than by a standalone NUMBERS entry",
    "results/reporting": "verified against the stored run in check_results rather than by a standalone NUMBERS entry",
}


# ── looking for a number ─────────────────────────────────────────────────────

def numbers_in(value: Any) -> Iterable[float]:
    """Every number of an answer; one inside a text counts too."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, str):
        yield from (float(x) for x in NUMBER.findall(TIME.sub(" ", value)))
    elif isinstance(value, dict):
        for v in value.values():
            yield from numbers_in(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from numbers_in(v)


def holds(value: Any, number: float) -> bool:
    return any(math.isclose(x, number, rel_tol=1e-6) for x in numbers_in(value))


def project_file(part: Part, session: str) -> list[Any]:
    """Every cell of the stored project."""
    from urllib.parse import quote

    path = part.folder / "data" / "session" / quote(session) / "project.db"
    out: list[Any] = []
    with closing(sqlite3.connect(path)) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            for row in db.execute(f'SELECT * FROM "{table}"'):
                out += [c for c in row if not isinstance(c, bytes)]
    return out


def built_model(part: Part, session: str) -> Counter[float]:
    """Every number of the problem that a run of this project would solve, without a sign: a limit may stand on either side."""
    name = f"{session}.lp"
    part.api("POST", "/api/optimise/export-lp", {"sessionId": session, "fileName": name})
    text = part.api("GET", "/api/optimise/export-lp/file", params={"fileName": name})
    text = text.decode() if isinstance(text, bytes) else str(text)
    return Counter(float(f"{abs(float(x)):.6g}") for x in NUMBER.findall(text))


def arrives(before: Counter[float], after: Counter[float], number: float) -> bool:
    return any(math.isclose(x, number, rel_tol=1e-5) for x in after - before)


# ── one number ───────────────────────────────────────────────────────────────

def read_from(part: Part, session: str, place: str, arguments: dict[str, Any]) -> Any:
    if " " not in place:
        return part.call_tool(session, place, arguments)[0]
    method, path = place.split(" ", 1)
    if method == "GET":
        return part.api("GET", path, params={"session_id": session, **arguments})
    return part.api(method, path, {"sessionId": session, **arguments})


def check_number(part: Part, number: Number) -> None:
    def say(where: str, status: str, detail: str = "") -> None:
        part.add(number.function, "numbers", "number", f"{number.item}: {where}", status, detail)

    from backend.tests._function_check import outcome

    try:
        session = number.session(part)
        if number.before:
            number.before(part, session)
        if number.built:
            part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": BUILT | number.settings})
        arguments = inputs.resolved(number.arguments, part, session)
        empty = {}
        for place, how in number.read.items():
            try:
                empty[place] = holds(read_from(part, session, place, inputs.resolved(how, part, session)), number.value)
            except Exception:  # noqa: BLE001 - a sheet that is not there yet does not hold the number
                empty[place] = False
        keeps = number.value if number.stored is not None and math.isnan(number.stored) else number.stored
        was_stored = keeps is not None and holds(project_file(part, session), keeps)
        plain = built_model(part, session) if number.built else Counter()
        answer = part.tool_with(session, number.tool, **arguments)
    except Exception as exc:  # noqa: BLE001
        status, detail, where = outcome(part, exc)
        part.add(number.function, "numbers", "number", f"{number.item}: written by {number.tool}", "bug", f"{status}: {detail}", where)
        return
    refused = isinstance(answer, dict) and answer.get("error")
    say(f"written by {number.tool}", "bug" if refused else "ok", str(refused or ""))
    if not number.read:
        say("in the answer", "ok" if holds(answer, number.value) else "bug", "" if holds(answer, number.value) else f"{number.value} is not in {str(answer)[:300]}")
    for place, how in number.read.items():
        try:
            found = read_from(part, session, place, inputs.resolved(how, part, session))
        except Exception as exc:  # noqa: BLE001
            status, detail, _where = outcome(part, exc)
            say(f"read by {place}", "bug", f"{status}: {detail}")
            continue
        ok = holds(found, number.value) and not empty[place]
        say(f"read by {place}", "ok" if ok else "bug", "" if ok else (f"{number.value:g} was there before it was written" if empty[place] else f"{number.value:g} is not in {str(found)[:300]}"))
    if keeps is not None:
        ok = holds(project_file(part, session), keeps) and not was_stored
        say("in the stored project", "ok" if ok else "bug", "" if ok else (f"{keeps:g} was there before" if was_stored else f"{keeps:g} is not in project.db"))
    if number.built:
        try:
            model = built_model(part, session)
        except Exception as exc:  # noqa: BLE001
            say("in the built model", "bug", outcome(part, exc)[1])
            return
        lost = [x for x in number.built if not arrives(plain, model, x)]
        say("in the built model", "bug" if lost else "ok", f"{lost} not among the new numbers {sorted(model - plain)[:20]}" if lost else ", ".join(f"{x:g}" for x in number.built))


# ── numbers that need more than one line ─────────────────────────────────────

def one(part: Part, function: str, item: str, right: bool, detail: str = "") -> None:
    part.add(function, "numbers", "number", item, "ok" if right else "bug", detail)


def check_journal(part: Part) -> None:
    session = inputs.grid(part)
    first = part.tool_with(session, "get_sheet_page", name="generators")
    part.tool_with(session, "set_component", component="Generator", name="gas", attributes={"p_nom": 217.3})
    entry = part.api("GET", "/api/session/journal", params={"session_id": session})["entries"][0]
    one(part, "app/journal", "the change is written down with its number", holds(part.tool_with(session, "get_journal_diff", entry_id=entry["id"]), 217.3))
    part.tool_with(session, "undo_journal_entry", entry_id=entry["id"])
    one(part, "app/journal", "an undone change gives the number of before", part.tool_with(session, "get_sheet_page", name="generators")["rows"] == first["rows"])


def check_log(part: Part) -> None:
    session = inputs.grid(part)
    for percent in (113.7, 127.3):
        part.tool_with(session, "adjust_values", adjustments=[{**inputs.ADJUST, "amount": percent}])
    entry = part.tool_with(session, "get_function_log", function="generation")["entries"][0]
    one(part, "app/log", "the second factor on the original", holds(entry, 1.273 * GAS[2]) and holds(part.tool_with(session, "get_sheet_page", name="generators"), 1.273 * GAS[2]))
    one(part, "app/log", "the log in the stored project", holds(project_file(part, session), 1.273))
    part.tool_with(session, "go_back_in_log", function="generation")
    one(part, "app/log", "back to the original", holds(part.tool_with(session, "get_sheet_page", name="generators"), GAS[2]))


def check_discounting(part: Part) -> None:
    session = inputs.grid(part)
    part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": BUILT})
    an_extendable_unit(part, session)
    plain = built_model(part, session)
    part.tool_with(session, "set_component", component="Generator", name="gas", attributes={"overnight_cost": 1234567.0, "discount_rate": 0.0731, "lifetime": 20})
    want = 1234567.0 * an_annuity(0.0731, 20)
    new = built_model(part, session) - plain
    share = [x / want for x in new if math.isclose(x, want, rel_tol=1e-5) or math.isclose(x, want * base.YEARS, rel_tol=1e-5)]
    one(part, "app/discounting", "a cost of today is a yearly cost in the built model", bool(share), f"yearly cost {want:.6g}" if share else f"neither {want:.6g} nor its share of 8 hours is among {sorted(new)[:20]}")


def check_files(part: Part) -> None:
    session = inputs.grid(part)
    part.tool_with(session, "set_component", component="Generator", name="gas", attributes={"p_nom": 219.7})
    body = {"sessionId": session, "scenario": {}, "options": {}}
    for item, out, back, name, asks in (
        ("the project file", "GET /api/project-file", "/api/project-file", "p.db", {}), ("the project package", "/api/export/project", "/api/import/project/load", "p.zip", {}),
        ("a workbook", "/api/export/workbook", "/api/session/master/import", "p.xlsx", {}),  # kept beside the model, then taken over ("a netCDF file", "/api/export/netcdf", "/api/import/netcdf", "p.nc", {}),
        ("an HDF5 file", "/api/export/hdf5", "/api/import/hdf5", "p.h5", {}), ("a PyPSA workbook", "/api/export/pypsa-excel", "/api/import/pypsa-excel", "p2.xlsx", {}),
        ("PyPSA CSV files", "/api/export/pypsa-csv", "/api/import/pypsa-csv", "p2.zip", {}),
    ):
        try:
            made = part.api("GET", out[4:], params={"session_id": session}) if out.startswith("GET ") else part.api("POST", out, body)
            target = part.new_session("back")
            found = part.api("POST", back, files={"file": (name, made)}, params={"session_id": target, **asks})
            if "master" in back:
                part.api("POST", "/api/session/master/derive", {"sessionId": target, "mode": "remove"})
            if not holds(found, 219.7):  # some put it in the session and answer in short
                found = part.api("GET", "/api/session/sheet/generators", params={"session_id": target})
            one(part, "file/files", f"a number goes out and comes back in {item}", holds(found, 219.7), "" if holds(found, 219.7) else str(found)[:300])
        except Exception as exc:  # noqa: BLE001
            one(part, "file/files", f"a number goes out and comes back in {item}", False, f"{type(exc).__name__}: {exc}")
    part.guard.take()


def check_master(part: Part) -> None:
    session = inputs.grid(part)
    inputs.a_master(part, session)
    part.tool_with(session, "derive_from_master", mode="remove")
    rows = part.api("GET", "/api/session/sheet/generators", params={"session_id": session})["rows"]
    one(part, "tools/master", "the working model has the numbers of the large one", next(r for r in rows if r["name"] == "gas")["p_nom"] == GAS[2], f"{len(rows)} generators")


def check_plugin(part: Part) -> None:
    session = inputs.grid(part)
    inputs.a_plugin(part, session)
    one(part, "plugins", "a plug-in gets the number of its form", holds(part.tool_with(session, "run_plugin_analysis", plugin_id="check", config={"value": 73.1}), 73.1))
    one(part, "plugins", "a button of a plug-in gives a number back", holds(part.tool_with(session, "run_plugin_action", plugin_id="check", hook="fill", config={"value": 73.1}), 8))


def check_data(part: Part) -> None:
    session = inputs.grid(part)
    part.tool_with(session, "set_import_secret", name="eia_key", value="1234567")
    said = part.tool_with(session, "list_import_secrets")
    one(part, "tools/data", "a key is kept and never shown", "eia_key" in json.dumps(said) and "1234567" not in json.dumps(said), "" if "eia_key" in json.dumps(said) else str(said)[:200])
    part.tool_with(session, "delete_import_secret", name="eia_key")


def check_results(part: Part) -> None:
    """The stored run of the first part: what went in is in it, and the readings agree with each other."""
    session = inputs.shared_session(part)
    ran = part.api("GET", f"/api/runs/{inputs.RUN}")
    one(part, "results/history", "the stored run keeps the carbon price it was made with", holds(ran, inputs.FIRST_RUN["carbonPrice"]))
    rows = part.tool_with(session, "get_run_model_sheet", run_name=inputs.RUN, sheet="generators")
    one(part, "results/history", "the stored run keeps the capacity of a unit", holds(rows, GAS[2]))
    kpis = part.tool_with(session, "get_kpis", run_name=inputs.RUN)["kpis"]
    totals = part.tool_with(session, "get_run_totals", run_name=inputs.RUN)["items"]
    energy = sum(v["energyMwh"] for v in totals.values())
    one(part, "results/analytics", "the energy of the units is the energy of the totals", math.isclose(energy, kpis["dispatchMwh"], rel_tol=1e-3), f"{energy:.6g} and {kpis['dispatchMwh']:.6g} MWh")
    one(part, "results/analytics", "the hours of the window are the hours of the result", kpis["snapshotCount"] == 4, str(kpis["snapshotCount"]))
    report = part.tool_with(session, "get_report", run_name=inputs.RUN, perspective="policy-maker")
    one(part, "results/reporting", "a report shows the highest price of the run", any(math.isclose(x, kpis["maxPrice"], rel_tol=1e-2) for x in numbers_in(report)), f"{kpis['maxPrice']:.6g}")
    for study, function in (("outage-mc", "analysis/reliability"), ("lmp-decomposition", "analysis/prices"), ("reserves", "market/reserves")):
        found = part.tool_with(session, "get_study_result", run_name=inputs.RUN, study=study)
        one(part, function, f"the study {study} of the run has a result", bool(found.get("ran")), "" if found.get("ran") else str(found)[:300])
        part.answer(f"study {study}", found)


MORE: tuple[Callable[[Part], None], ...] = (check_journal, check_log, check_discounting, check_files, check_master, check_plugin, check_data, check_results)


# ── the run settings ─────────────────────────────────────────────────────────

#: Whose setting each one is; one that is not here belongs to the project settings.
SETTING_OF: dict[str, str] = {name: function for function, names in {
    "policy/carbon": "carbonPrice carbonPriceSchedule", "app/discounting": "discountRate", "run/engine": "backend forceLp dryRun solverType solverName crossover solverThreads solveAcceptance objectiveAutoScale "
    "fixedLimitsAsBounds computeInfeasibilities mgaConfig powerFlowConfig limitMgaCarriers", "structure/horizon": "windowStart windowEnd rolling rollingWindowHours rollingOverlapHours rollingTerminalSoc "
    "rollingTerminalSocPenalty rollingWindowMode rollingLookaheadDays pathwayConfig twoStage stochasticConfig riskPreference", "model/time": "samplingConfig",
    "model/check": "limitMatrixBranches cycleBasisMethod", "network/expansion": "transmissionLosses iterativeExpansion", "network/security": "securityConstrainedConfig contingencyConfig networkConfig",
    "generation/plants": "linearizedUnitCommitment committableBigM rampConfig cofiringConfig", "model/editor": "piecewiseOptions", "analysis/reliability": "adequacyReadout outageMcConfig correlatedSamplingConfig "
    "elccConfig convergenceConfig", "app/outages": "", "demand/flexible": "flexDemandFixed demandResponseConfig", "market/reserves": "reserveConfig", "market/day_ahead": "dayAheadConfig",
    "app/retirement": "retirementConfig", "market/capacity": "capacityMarketConfig", "market/rules": "marketSimConfig", "analysis/company": "essConfig assetSwapConfig limitEssSteps ownerColumn",
    "app/finance": "financeConfig limitFinanceYears", "analysis/prices": "lmpDecompositionConfig", "analysis/bidding": "merchantConfig bidStrategyConfig limitBidSteps", "analysis/contracts": "ppaConfig", "procurement": "procurementConfig",
    "policy/constraints": "constraints", "run/queue": "queuePollSeconds", "run/scenarios": "loadShedding loadSheddingCost", "app/journal": "limitJournalEntries limitJournalMb limitUndoSteps",
    "renewables/siting": "limitSitingCandidates limitDatasetSites limitMatrixSites limitStructureSites limitLagHours sitingScreeningConfig", "tools/data": "limitDemandYears",
    "results/analytics": "limitCompareRuns limitResultRows limitStatisticsTimes limitChartSeries limitRunFileMb",
}.items() for name in names.split()}

#: Values of the settings that are more than one number. All others get one that is not their default.
SETTING_VALUES: dict[str, Any] = {
    "windowStart": "2030-06-01T02:00:00", "windowEnd": "2030-06-01T04:00:00", "rollingWindowAnchor": "2030-06-01T02:00:00", "currencyCode": "KRW", "currencySymbol": "W", "solverName": "highs", "ownerColumn": "company", "backend": "pypsa",
    "riskPreference": {"alpha": 0.913, "omega": 0.37}, "iterativeExpansion": {"enabled": True, "maxIterations": 7}, "cofiringConfig": {"enabled": True, "maxShare": 0.317},
    "piecewiseOptions": [{"component": "Generator", "attribute": "marginal_cost", "method": "lp"}],
    "pathwayConfig": {"enabled": True, "planningMode": "pathway", "snapshotMappingMode": "repeat_all_snapshots", "periods": [{"period": 2030, "objectiveWeight": 1, "yearsWeight": 7}]},
    "networkConfig": {"kmeansSeed": 7, "xTol": 0.00012}, "sitingScreeningConfig": {"lowThreshold": 0.137, "worstN": 73},
    "stochasticConfig": {"enabled": True, "scenarios": [{"name": "a", "weight": 0.37}, {"name": "b", "weight": 0.63}]},
    "retirementConfig": {"enabled": True, "units": "all"}, "capacityMarketConfig": {"enabled": True, "mode": "clearing", "requirement": "mw", "requirementMw": 37.5, "credits": [{"carrier": "coal", "credit": 0.917}, {"carrier": "gas", "credit": 0.813}]},
    "dayAheadConfig": {"enabled": True, "loadErrorPct": 3.7, "errorPersistence": 0.83, "errorCorrelation": 0.47},
    "outageMcConfig": {"enabled": True, "nMembers": 201} | inputs.OUTAGES, "elccConfig": {"enabled": True, "nMembers": 201} | inputs.OUTAGES,
    "correlatedSamplingConfig": {"enabled": True, "nMembers": 201} | inputs.FACTORS, "convergenceConfig": {"enabled": True, "tolerance": 0.045} | inputs.OUTAGES,
    "reserveConfig": {"enabled": True, "fraction": 0.073}, "rampConfig": {"enabled": True, "rampLimitUp": 0.45, "rampLimitDown": 0.55}, "mgaConfig": {"enabled": True, "slack": 0.045},
    "bidStrategyConfig": {"enabled": True, "owner": "South", "markup": 0.18, "steps": 9}, "essConfig": {"enabled": True, "steps": 7, "maxHours": 4, "capitalCostPerMW": 30000, "minSizeMW": 10, "maxSizeMW": 90, "lifetimeYears": 14},
    "ppaConfig": {"enabled": True, "owner": "South", "strikePrice": 61.7}, "procurementConfig": {"enabled": True}, "samplingConfig": {"enabled": True, "mode": "count", "blockSize": 1, "blockCount": 2, "gapSnapshots": 1},
    "merchantConfig": {"enabled": True, "owner": "South", "priceSource": "series", "flatPrice": 53.7}, "demandResponseConfig": {"enabled": True, "shiftFraction": 0.137, "maxShiftHours": 3},
    "assetSwapConfig": {"enabled": True, "removeCarrier": "gas", "addCarrier": "coal", "replaceRatio": 2, "addCapitalCost": 1234, "addMarginalCost": 23.7}, "rollingOverlapHours": 5,  # shorter than the window
    "constraints": [{"enabled": True, "metric": "carrier_max_gen", "carrier": "gas", "value": 1375.5, "label": "check"}], "carbonPriceSchedule": [{"year": 2030, "price": 37.7}],
}

#: Settings that change the problem: their value and what it brings into the grid.
SETTING_BUILT: dict[str, tuple[Any, tuple[float, ...]]] = {
    "carbonPrice": (37, tuple(W * (base.COST[g] + 37 * base.CO2[g] / base.EFFICIENCY[g]) for g in base.COST)), "carbonPriceSchedule": ([{"year": 2030, "price": 37}], (W * (20 + 37 * 0.2 / 0.5),)),
    "loadSheddingCost": (4321, (W * 4321,)), "rampConfig": ({"enabled": True, "rampLimitUp": 0.137, "rampLimitDown": 0.5, "appliesTo": "all"}, (0.137 * GAS[2],)),
    "reserveConfig": ({"enabled": True, "requirementType": "fixed", "requirementMw": 43.7}, (43.7,)), "demandResponseConfig": ({"enabled": True, "loads": ["town"], "shiftFraction": 0.137, "maxShiftHours": 3}, ((1 + 0.137) * 170, 0.137 * 170 * 3)),
    "transmissionLosses": (True, (0.00526316 / 10,)), "securityConstrainedConfig": ({"enabled": True}, (25, 35)),
    "constraints": ([{"enabled": True, "metric": "carrier_max_gen", "carrier": "gas", "value": 1375.5}], (1375.5,)),
    "capacityMarketConfig": (SETTING_VALUES["capacityMarketConfig"], (0.917 * 100 - 37.5, 0.813)), "samplingConfig": (SETTING_VALUES["samplingConfig"], (W * 4 / 2 * base.COST["gas"], W * 4 / 2 * base.COST["oil"])),
}


def other_value(row: dict[str, Any]) -> Any:
    """A value that is allowed and is not the default."""
    name, default = row["setting"], row["default"]
    if name in SETTING_VALUES:
        return SETTING_VALUES[name]
    if row["choices"]:
        return next((c for c in reversed(row["choices"]) if c != default), default)
    if row["unit"] == "true/false":
        return not default
    if isinstance(default, dict):
        number = next((k for k, v in default.items() if isinstance(v, float) and v), next((k for k, v in default.items() if isinstance(v, int) and not isinstance(v, bool) and v), None))
        value = {"enabled": True} if "enabled" in default else {}
        return value | ({} if number is None else {number: round(default[number] * 0.9, 6) if isinstance(default[number], float) else default[number] + 1})
    if isinstance(default, float) and row["unit"] == "fraction":
        return 0.0731
    return (default or 0) + 13


def covers(found: Any, want: Any) -> bool:
    """Whether ``found`` has everything ``want`` states."""
    if isinstance(want, dict):
        return isinstance(found, dict) and all(k in found and covers(found[k], v) for k, v in want.items())
    if isinstance(want, list):
        return isinstance(found, list) and len(found) == len(want) and all(covers(a, b) for a, b in zip(found, want, strict=True))
    if isinstance(want, (int, float)) and not isinstance(want, bool) and isinstance(found, (int, float)):
        return math.isclose(found, want, rel_tol=1e-9)
    return bool(found == want)


#: What a setting needs beside it to be accepted.
SETTING_NEEDS: dict[str, dict[str, Any]] = {
    "rolling": {"rollingWindowHours": 2, "rollingOverlapHours": 0}, "dayAheadConfig": {"rolling": True, "rollingWindowHours": 2, "rollingOverlapHours": 0}, "riskPreference": {"stochasticConfig": SETTING_VALUES["stochasticConfig"]}, "loadSheddingCost": {"loadShedding": True},
}


#: The name of a setting in the input of a run, where it is another one.
RUN_NAME = {
    "loadShedding": "enableLoadShedding", "windowStart": "snapshotStart", "windowEnd": "snapshotEnd", "rollingWindowHours": "horizonHours", "rollingOverlapHours": "overlapHours",
    "rollingTerminalSoc": "terminalSoc", "rollingTerminalSocPenalty": "terminalSocPenalty", "rollingWindowMode": "window", "rollingLookaheadDays": "lookaheadDays", "rollingWindowAnchor": "windowAnchor", "rollingMonthStartDay": "monthStartDay",
}
#: The value there, where it is another one: a time is the number of its snapshot, rolling is a switch of its own block.
RUN_VALUE: dict[str, Any] = {"windowStart": 1, "windowEnd": 3, "twoStage": {"enabled": True}}


def named(value: Any, name: str) -> Iterable[Any]:
    """Every value under a name, at any depth."""
    for key, inner in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        if key == name:
            yield inner
        yield from named(inner, name)


def check_settings(part: Part) -> None:
    """Every run setting: written, read by the route and the tool, in a copy of the stored project, in the input of a queued run.

    Those of more than one number go one at a time, because many of them exclude each other; the others go together.
    """
    session = inputs.grid(part)
    rows = part.api("GET", "/api/session/run-settings", params={"session_id": session})["settings"]
    alone = [r["setting"] for r in rows if isinstance(r["default"], dict) or r["setting"] in SETTING_VALUES or r["setting"] in SETTING_NEEDS or r["setting"] in ("rolling", "twoStage", "dryRun", "carbonPrice")]
    together = {r["setting"]: other_value(r) for r in rows if r["setting"] not in alone}
    settings_go(part, together, {})
    for row in rows:
        if row["setting"] in alone:
            settings_go(part, {row["setting"]: other_value(row)}, SETTING_NEEDS.get(row["setting"], {}))


def settings_go(part: Part, values: dict[str, Any], beside: dict[str, Any]) -> None:
    session, again = inputs.grid(part), part.new_session("copy")

    def say(name: str, where: str, status: str, detail: str = "") -> None:
        part.add(SETTING_OF.get(name, "app/project_settings"), "numbers", "setting", f"{name}: {where}", status, detail)

    try:
        part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": beside | values})
        file = part.api("GET", "/api/project-file", params={"session_id": session})
        part.api("POST", "/api/project-file", files={"file": ("p.db", file)}, params={"session_id": again})
        answer = part.api("POST", "/api/queue", {"sessionId": session}, params={"staged": True})
        if values == {"dryRun": True}:  # nothing is queued: the answer says what was built
            say("dryRun", "in the input of a run", "ok" if answer.get("dryRun") and "built" in answer else "bug", ", ".join(sorted(answer)))
            return
        item = answer["id"]
        queued = json.loads((part.folder / "data" / "queue" / item / "payload.json").read_text(encoding="utf-8"))
    except RuntimeError as exc:
        for name, value in values.items():
            say(name, "written", "bug", f"{value!r}: {exc}")
        return
    read = {
        "read by the route": part.api("GET", "/api/session/run-settings", params={"session_id": session}), "read by the tool": part.tool_with(session, "get_run_settings"),
        "in a copy of the stored project": part.api("GET", "/api/session/run-settings", params={"session_id": again}),
    }
    for name, value in values.items():
        for where, answer in read.items():
            found = next(r["value"] for r in answer["settings"] if r["setting"] == name)
            say(name, where, "ok" if covers(found, value) else "bug", "" if covers(found, value) else f"{value!r} -> {found!r}")
        if name == "rolling":
            found = [v.get("enabled") for v in named(queued, "rollingConfig")]
        else:
            found = list(named({k: v for k, v in queued.items() if k != "model"}, RUN_NAME.get(name, name)))
        ok = any(covers(v, RUN_VALUE.get(name, value)) for v in found)
        say(name, "in the input of a run", "ok" if ok else "bug" if found else "none", "" if ok else f"it goes in as {found}" if found else "not an input of a run")


def check_built(part: Part, name: str) -> None:
    value, wants = SETTING_BUILT[name]
    session = inputs.grid(part)
    beside = {"loadShedding": True} if name == "loadSheddingCost" else {}
    part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": BUILT | beside})
    try:
        if name == "capacityMarketConfig":  # it clears only where a size is to be chosen
            an_extendable_unit(part, session)
        plain = built_model(part, session)
        part.api("PUT", "/api/session/run-settings", {"sessionId": session, "values": {name: value}})
        model = built_model(part, session)
    except RuntimeError as exc:
        part.add(SETTING_OF[name], "numbers", "setting", f"{name}: in the built model", "bug", str(exc))
        return
    lost = [w for w in wants if not arrives(plain, model, w)]
    part.add(SETTING_OF[name], "numbers", "setting", f"{name}: in the built model", "bug" if lost else "ok",
             f"{lost} not among the new numbers {sorted(model - plain)[:20]}" if lost else ", ".join(f"{w:.6g}" for w in wants))


# ── all of them, cut into pieces that run beside each other ──────────────────

def tasks() -> dict[str, Callable[[Part], None]]:
    out: dict[str, Callable[[Part], None]] = {f"number {n.function} {n.item}": (lambda part, n=n: check_number(part, n)) for n in NUMBERS}
    out |= {f"more {fn.__name__}": fn for fn in MORE}
    out |= {f"built {name}": (lambda part, name=name: check_built(part, name)) for name in SETTING_BUILT}
    return out | {"settings": check_settings}


def function_of(task: str) -> str:
    """The function of a task that broke before it could say so itself."""
    if task.startswith("number "):
        return task.split(" ")[1]
    of = {"check_journal": "app/journal", "check_discounting": "app/discounting", "check_files": "file/files", "check_master": "tools/master", "check_plugin": "plugins", "check_data": "tools/data",
          "check_results": "results/analytics"}
    return SETTING_OF.get(task.removeprefix("built "), of.get(task.removeprefix("more "), "app/project_settings"))
