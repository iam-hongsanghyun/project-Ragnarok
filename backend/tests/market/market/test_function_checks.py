"""Function checks 1 to 5 of the market functions of a run: fuel prices, variable O&M, fuel contracts, reserves, capacity market and market simulation.

The checks are those of ``docs/plan-values-cleanup.md``. A new function is one more row of :data:`FUNCTIONS`, with its formula in :data:`GIVEN` and what it takes
from elsewhere in the tests of check 5. Contracts, companies and the ledger are in ``test_function_checks_companies.py``.
"""
from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from backend.app.project_settings import app_state
from backend.app.session import model_store
from backend.app.utils.currency import symbols
from backend.tests._market_checks import (  # noqa: F401 - no_solve is a fixture
    CO2,
    COST,
    ETA,
    HOURS,
    LOAD,
    SIZE,
    STAMPS,
    VOLL,
    Function,
    Run,
    check_stops,
    dry_run,
    made,
    model,
    no_solve,
    price,
    rows,
    run,
    series,
    without_module,
)

RTOL = 1e-6
YEAR = HOURS / 8760
FUEL, VOM, LOCAL, TRANSPORT = 30.0, 4.0, 10.0, 2.0
CAPEX = 50_000.0  # currency per MW and year
#: The fuel prices put the unit at FUEL / ETA; its own marginal cost has no part in it.
GAS = {"carriers": [{"name": "gas", "co2_emissions": CO2, "fuel_cost_thermal": FUEL}]}
FUEL_CONTRACT = {"name": "c", "carrier": "gas", "price": LOCAL}
BUILDS = {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": CAPEX}
CREDIT = [{"carrier": "gas", "credit": 0.8}]
STORE = {"storage_units": [{"name": "s", "bus": "b", "p_nom": 10.0, "max_hours": 1.0}]}
#: The load is at ``c``; the line from the generator carries less than its peak.
TWO_ZONES = {"buses": [{"name": "b"}, {"name": "c"}], "loads": [{"name": "L", "bus": "c"}], "links": [{"name": "k", "bus0": "b", "bus1": "c", "p_nom": 50.0}]}
BLOCK = {"name": "k", "generator": "g", "price": 5.0, "quantity": 30.0, "from": STAMPS[0], "to": STAMPS[-1]}


def reserve(**more: Any) -> dict[str, Any]:
    return {"reserveConfig": {"enabled": True, **more}}


def capacity(**more: Any) -> dict[str, Any]:
    return {"capacityMarketConfig": {"enabled": True, "credits": CREDIT, **more}}


def market(**more: Any) -> dict[str, Any]:
    return {"marketSimConfig": {"enabled": True, **more}}


_RESERVE, _CAPACITY, _SIMULATION = "Market > Reserves > Operating reserve", "Market > Capacity > Capacity market", "Market > Rules > Market simulation"
_OPTIONAL_RESERVE = ["reserveCost", "shortfallPrice", "windError", "solarError", "carrierErrors", "largestUnitCount", "responseMinutes", "providers", "providerSelector",
                     "minStableLoad", "reserveDurationHours", "regionColumn", "products"]
_OPTIONAL_MARKET = ["engine", "pricing", "clearingModel", "voll", "chargeQuantile", "dischargeQuantile", "bids", "markups", "withheldMw", "busCarriers", "demandBids"]

FUNCTIONS = [
    Function("fuel price", sheets=GAS, blank={"sheets.carriers.0": ["is_electricity", "fuel_unit", "fuel_unit_mwh"]},
             unit={"efficiency": ETA}),
    Function("variable O&M", sheets={"RAGNAROK_VariableOM": [{"component": "Generator", "name": "g", "vom": VOM}]}, blank={"sheets.RAGNAROK_VariableOM.0": ["carrier"]},
             missing={"sheets.RAGNAROK_VariableOM.0.vom": "row 1: vom", "sheets.RAGNAROK_VariableOM.0.component": "row 1: component",
                      "sheets.RAGNAROK_VariableOM.0.name": "row 1: give a name or a carrier"}, where="RAGNAROK_VariableOM"),
    Function("fuel contract", sheets={**GAS, "RAGNAROK_FuelContracts": [FUEL_CONTRACT]},
             blank={"sheets.RAGNAROK_FuelContracts.0": ["from_year", "to_year", "transport", "quantity", "take_or_pay", "unused_price", "beyond"]},
             missing={"sheets.RAGNAROK_FuelContracts.0.price": "row 1: no price", "sheets.RAGNAROK_FuelContracts.0.carrier": "row 1: no carrier",
                      "sheets.RAGNAROK_FuelContracts.0.name": "row 1: no name", "sheets.carriers.0.fuel_cost_thermal": "state it in RAGNAROK_FuelPrices or carriers.fuel_cost_thermal"},
             where="RAGNAROK_FuelContracts"),
    Function("reserve, share of the load", options=reserve(requirementType="fraction", fraction=0.1), blank={"options.reserveConfig": _OPTIONAL_RESERVE},
             missing={"options.reserveConfig.requirementType": "reserveConfig.requirementType", "options.reserveConfig.fraction": "reserveConfig.fraction"}, where=_RESERVE),
    Function("reserve, fixed", options=reserve(requirementType="fixed", requirementMw=5.0), blank={"options.reserveConfig": [*_OPTIONAL_RESERVE, "fraction"]},
             missing={"options.reserveConfig.requirementMw": "reserveConfig.requirementMw"}, where=_RESERVE),
    Function("reserve, spinning", options=reserve(requirementType="fixed", requirementMw=5.0, spinning=True, minStableLoad=0.4),
             blank={"options.reserveConfig": ["reserveCost", "shortfallPrice", "providers", "providerSelector", "products"]},
             missing={"options.reserveConfig.minStableLoad": "reserveConfig.minStableLoad"}, where=_RESERVE),
    Function("reserve from storage", sheets=STORE, options=reserve(requirementType="fixed", requirementMw=5.0, includeStorageUnits=True, reserveDurationHours=1.0),
             blank={"options.reserveConfig": ["reserveCost", "shortfallPrice", "providers", "providerSelector", "products"]},
             missing={"options.reserveConfig.reserveDurationHours": "reserveConfig.reserveDurationHours"}, where=_RESERVE),
    Function("capacity market, peak", unit=BUILDS, options=capacity(mode="clearing", requirement="peak", marginPct=10.0), blank={"options.capacityMarketConfig": ["shortfallPrice", "payment", "requirementMw"]},
             missing={"options.capacityMarketConfig.mode": "capacityMarketConfig.mode", "options.capacityMarketConfig.requirement": "capacityMarketConfig.requirement",
                      "options.capacityMarketConfig.marginPct": "capacityMarketConfig.marginPct"}, where=_CAPACITY),
    Function("capacity market, MW", unit=BUILDS, options=capacity(mode="clearing", requirement="mw", requirementMw=80.0), blank={"options.capacityMarketConfig": ["shortfallPrice", "payment", "marginPct"]},
             missing={"options.capacityMarketConfig.requirementMw": "capacityMarketConfig.requirementMw"}, where=_CAPACITY),
    Function("capacity market, fixed payment", unit=BUILDS, options=capacity(mode="fixed", payment=20_000.0), blank={"options.capacityMarketConfig": ["shortfallPrice", "requirement", "marginPct"]},
             missing={"options.capacityMarketConfig.payment": "capacityMarketConfig.payment"}, where=_CAPACITY),
    Function("market simulation, short of supply", unit={"p_nom": 50.0}, options=market(voll=VOLL), blank={"options.marketSimConfig": [k for k in _OPTIONAL_MARKET if k != "voll"]},
             missing={"options.marketSimConfig.voll": "marketSimConfig.voll"}, where=_SIMULATION),
    Function("market simulation, storage", sheets=STORE, options=market(chargeQuantile=0.25, dischargeQuantile=0.75),
             blank={"options.marketSimConfig": [k for k in _OPTIONAL_MARKET if "Quantile" not in k]},
             missing={"options.marketSimConfig.chargeQuantile": "marketSimConfig.chargeQuantile", "options.marketSimConfig.dischargeQuantile": "marketSimConfig.dischargeQuantile"}, where=_SIMULATION),
    Function("market simulation, two-sided", options=market(clearingModel="twoSided", demandElasticFraction=0.25, demandWtp=10.0),
             blank={"options.marketSimConfig": [k for k in _OPTIONAL_MARKET if k != "clearingModel"]},
             missing={"options.marketSimConfig.demandElasticFraction": "marketSimConfig.demandElasticFraction", "options.marketSimConfig.demandWtp": "marketSimConfig.demandWtp"}, where=_SIMULATION),
    Function("strategic bids", sheets={}, unit={"owner": "O"}, options=market(voll=VOLL, strategic={"enabled": True, "owner": "O", "strategy": "markup", "maxAdder": 30.0}),
             missing={"options.marketSimConfig.strategic.maxAdder": "marketSimConfig.strategic.maxAdder"}, where=_SIMULATION),
    Function("strategic withholding", unit={"owner": "O"}, options=market(voll=VOLL, strategic={"enabled": True, "owner": "O", "strategy": "withhold", "maxWithholdPct": 0.5}),
             missing={"options.marketSimConfig.strategic.maxWithholdPct": "marketSimConfig.strategic.maxWithholdPct"}, where=_SIMULATION),
    Function("auction", options=market(engine="auction"), blank={"options.marketSimConfig": ["pricing", "clearingModel", "voll", "auction", "bids", "markups", "withheldMw"]}),
    Function("auction, short of supply", unit={"p_nom": 50.0}, options=market(engine="auction", voll=VOLL), blank={"options.marketSimConfig": ["pricing", "clearingModel", "auction", "bids"]},
             missing={"options.marketSimConfig.voll": "marketSimConfig.voll"}, where=_SIMULATION),
    Function("auction, short in one zone", sheets=TWO_ZONES, options=market(engine="auction", voll=VOLL, auction={"network": "nodes"}), blank={"options.marketSimConfig": ["pricing", "bids"]},
             missing={"options.marketSimConfig.voll": "marketSimConfig.voll"}, where=_SIMULATION),
    Function("auction offers", sheets={"RAGNAROK_AuctionOffers": [{"generator": "g", "price": 25.0, "quantity": SIZE}]}, options=market(engine="auction"),
             blank={"sheets.RAGNAROK_AuctionOffers.0": ["from", "to", "basis"]},
             missing={f"sheets.RAGNAROK_AuctionOffers.0.{c}": f"row 1: {c} is missing" for c in ("generator", "price", "quantity")}, where="RAGNAROK_AuctionOffers"),
    Function("auction blocks", sheets={"RAGNAROK_AuctionBlocks": [BLOCK]}, options=market(engine="auction"), blank={"sheets.RAGNAROK_AuctionBlocks.0": ["repeat", "min_accept", "parent", "group"]},
             missing={f"sheets.RAGNAROK_AuctionBlocks.0.{c}": f"row 1: {c} is missing" for c in BLOCK}, where="RAGNAROK_AuctionBlocks"),
    Function("auction reserve offers", sheets={"RAGNAROK_AuctionReserves": [{"product": "Reserve", "unit": "g", "price": 3.0}]},
             options={**market(engine="auction"), **reserve(requirementType="fixed", requirementMw=5.0)}, blank={"sheets.RAGNAROK_AuctionReserves.0": ["quantity", "from", "to"]},
             missing={f"sheets.RAGNAROK_AuctionReserves.0.{c}": f"row 1: {c} is missing" for c in ("product", "unit", "price")}, where="RAGNAROK_AuctionReserves"),
]
BY_NAME = {f.name: f for f in FUNCTIONS}
BLOCKS = ("fuelCosts", "fuelContracts", "capacityMarket", "marketSimulation")


def of(name: str, **changes: Any) -> Run:
    """The run of a function; ``changes`` by path go over its values."""
    f = BY_NAME[name]
    (given, scenario), options = f.without()
    for path, value in changes.items():
        *way, last = path.split("__")
        at: Any = {"options": options, "model": given}
        for step in way:
            at = at[int(step)] if isinstance(at, list) else at[step]
        at[last] = value
    return run(given, scenario, **options)


# ── 1: without the module ────────────────────────────────────────────────────


def test_the_model_runs_without_the_modules_and_asks_for_nothing() -> None:
    off = {key: {"enabled": False} for key in ("reserveConfig", "capacityMarketConfig", "marketSimConfig", "fuelCosts")}
    for options in ({}, off):
        result = run(model(), **options)
        np.testing.assert_allclose(made(result), LOAD, rtol=RTOL)
        np.testing.assert_allclose(price(result), COST, rtol=RTOL)
        assert not [b for b in BLOCKS if result.get(b)] and not (result.get("reserve") or {}).get("enabled")
        assert dry_run(model(), **options)["status"] == "checked"


@pytest.mark.parametrize("module", ["fuel-costs", "reserves", "capacity_market", "market-studies"])
def test_the_core_runs_with_the_module_not_loaded(module: str) -> None:
    with without_module(module):
        np.testing.assert_allclose(made(run(model())), LOAD, rtol=RTOL)


# ── 2: a required value is missing ───────────────────────────────────────────


@pytest.mark.usefixtures("no_solve")
@pytest.mark.parametrize(("function", "path", "said"), rows(FUNCTIONS))
def test_a_missing_value_stops_the_run_and_the_dry_run(function: Function, path: str, said: str) -> None:
    check_stops(function, path, said)


# ── 3: every optional value is empty ─────────────────────────────────────────


@pytest.mark.parametrize("function", FUNCTIONS, ids=lambda f: f.name)
def test_an_empty_optional_value_changes_nothing(function: Function) -> None:
    given, options = function.without()
    absent = run(*given, **options)
    given, options = function.with_blanks()
    empty = run(*given, **options)
    assert dry_run(*given, **options)["status"] == "checked"
    np.testing.assert_allclose(sold(empty), sold(absent), rtol=RTOL)


# ── 4: the result is the one of the formula ──────────────────────────────────


def sold(result: Run) -> float:
    """MWh of the generator, from the solve or from the market simulation that takes its place."""
    simulated = result.get("marketSimulation")
    return float(simulated["units"][0]["energyMWh"]) if simulated else float(made(result).sum())


def cleared(result: Run) -> dict[str, Any]:
    return result["marketSimulation"]["summary"]


def values(rows_: list[dict[str, Any]]) -> np.ndarray:
    return np.array([float(r["value"]) for r in rows_])


def test_fuel_price_and_variable_om_are_the_price() -> None:
    """price = fuel / efficiency + VOM."""
    np.testing.assert_allclose(price(of("fuel price")), FUEL / ETA, rtol=RTOL)
    np.testing.assert_allclose(price(of("variable O&M")), VOM, rtol=RTOL)
    both = run(model(None, **GAS, **BY_NAME["variable O&M"].sheets))
    np.testing.assert_allclose(price(both), FUEL / ETA + VOM, rtol=RTOL)


def test_an_empty_efficiency_is_1_and_said() -> None:
    """price = fuel / 1."""
    empty = run(model({"efficiency": None}, **GAS))
    np.testing.assert_allclose(price(empty), FUEL, rtol=RTOL)
    assert "no efficiency is stated for Generator g" in json.dumps(empty)
    assert "no efficiency is stated" not in json.dumps(of("fuel price"))


def test_a_fuel_contract_delivers_before_the_market() -> None:
    """The fuel burnt is sum(L) / efficiency. Without a quantity all of it costs price + transport; with Q MWh a year the run gets Q * 24 / 8760, the rest is bought at
    the market price; of a quantity to be paid for in any case (take_or_pay, MWh a year) the unused part is paid too."""
    row, burnt = "model__RAGNAROK_FuelContracts__0__", LOAD.sum() / ETA

    def bought(**cells: float) -> dict[str, Any]:
        result = of("fuel contract", **{row + k: v for k, v in cells.items()})
        np.testing.assert_allclose(result["fuelContracts"]["fuels"][0]["burnt"], burnt, rtol=RTOL)
        return result["fuelContracts"]["contracts"][0] | {"all": result["fuelContracts"]["fuels"][0]["cost"]}

    np.testing.assert_allclose(bought(transport=TRANSPORT)["cost"], (LOCAL + TRANSPORT) * burnt, rtol=RTOL)
    some = bought(quantity=1000.0 / YEAR)
    np.testing.assert_allclose([some["taken"], some["all"]], [1000.0, 1000.0 * LOCAL + (burnt - 1000.0) * FUEL], rtol=RTOL)
    much = bought(quantity=4000.0 / YEAR, take_or_pay=3000.0 / YEAR)
    np.testing.assert_allclose([much["taken"], much["unused"], much["all"]], [burnt, 3000.0 - burnt, 3000.0 * LOCAL], rtol=RTOL)


def test_a_reserve_is_held_and_takes_from_the_dispatch() -> None:
    """share: R(t) = 0.1 L(t). fixed, unit of P MW: p(t) = min(L(t), P - R), the rest is not served."""
    held = of("reserve, share of the load")["reserve"]
    np.testing.assert_allclose(values(held["requirementMwSeries"]), 0.1 * LOAD, rtol=RTOL)
    np.testing.assert_array_less(values(held["requirementMwSeries"]) - 1e-6, values(held["providedMwSeries"]))
    short = of("reserve, fixed", model__generators__0__p_nom=60.0, options__enableLoadShedding=True, options__loadSheddingCost=VOLL)
    np.testing.assert_allclose(made(short), np.minimum(LOAD, 60.0 - 5.0), rtol=RTOL)


def test_a_spinning_reserve_is_limited_by_the_output() -> None:
    """A unit with minimum stable load m holds at most (1 - m) / m of its output: with m = 0.9, p / 9. What is missing pays the shortfall price."""
    held = of("reserve, spinning", options__reserveConfig__minStableLoad=0.9, options__reserveConfig__shortfallPrice=7.0)["reserve"]
    missing = np.maximum(0.0, 5.0 - LOAD / 9.0)
    np.testing.assert_allclose(held["shortfallMwh"], missing.sum(), rtol=1e-3)  # (rounded in the result)
    np.testing.assert_allclose(held["shortfallCost"], 7.0 * missing.sum(), rtol=1e-3)


@pytest.mark.parametrize("hours", [1.0, 2.0])
def test_a_storage_holds_reserve_with_its_energy(hours: float) -> None:
    """The generator may hold none (reserve_max_pu 0), so the storage of 10 MW holds R = 5 MW for h hours in every hour: never less than R * h is in it, and no more is left."""
    result = of("reserve from storage", model__generators__0__reserve_max_pu=0.0, model__storage_units__0__max_hours=2.0, options__reserveConfig__reserveDurationHours=hours)
    level = series(result, "storage_units-state_of_charge", "s")
    np.testing.assert_allclose([level.min(), level[-1]], 5.0 * hours, rtol=RTOL)
    np.testing.assert_allclose(made(result).sum(), LOAD.sum() + 5.0 * hours, rtol=RTOL)


def test_the_capacity_market_clears_at_the_cost_of_the_unit() -> None:
    """P = requirement / credit; the price pays the capital cost of the run, per credited MW and year: capital_cost / credit / years. Requirement: 1.1 * max(L), or MW."""
    for name, needed in (("capacity market, peak", 1.1 * LOAD.max()), ("capacity market, MW", 80.0)):
        found = of(name)["capacityMarket"]
        np.testing.assert_allclose([found["requirementMw"], found["rows"][0]["capacityMw"]], [needed, needed / 0.8], rtol=RTOL)
        np.testing.assert_allclose(found["price"], CAPEX / 0.8 / YEAR, rtol=RTOL)


def test_a_fixed_capacity_payment_is_income_by_credited_mw() -> None:
    """income per year = payment * credit * P, and P = max(L)."""
    found = of("capacity market, fixed payment")["capacityMarket"]["rows"][0]
    np.testing.assert_allclose([found["capacityMw"], found["incomePerYear"]], [LOAD.max(), 20_000.0 * 0.8 * LOAD.max()], rtol=RTOL)


def test_the_simulated_market_prices_unserved_hours_at_the_value_of_lost_load() -> None:
    """The unit of 50 MW is short in the hours with L > 50: price COST before, VOLL there."""
    short = LOAD > 50.0
    found = cleared(of("market simulation, short of supply"))
    np.testing.assert_allclose(found["unservedMWh"], (LOAD - 50.0)[short].sum(), rtol=RTOL)
    np.testing.assert_allclose(found["avgPrice"], np.where(short, VOLL, COST).mean(), rtol=RTOL)


def test_the_simulated_storage_buys_in_the_cheap_hours_and_sells_in_the_dear() -> None:
    """The cost is 1, 2, .. 24: the storage of 10 MW and 10 MWh fills in the first hour and empties at the first price from the upper quartile on (17.75 + 0.5: hour 19)."""
    cost = np.arange(1.0, 25.0)
    result = of("market simulation, storage", **{"model__generators-marginal_cost": [{"snapshot": s, "g": c} for s, c in zip(STAMPS, cost.tolist(), strict=True)]})
    sells = cost[cost >= np.quantile(cost, 0.75)][0]
    found = result["marketSimulation"]["storage"][0]
    np.testing.assert_allclose([found["energyChargedMWh"], found["energyDischargedMWh"], found["arbitrageRevenue"]], [10.0, 10.0, 10.0 * (sells - cost[0])], rtol=RTOL)


def test_demand_that_would_pay_less_than_the_price_is_not_served() -> None:
    """A quarter of the load pays up to 10 < 20 and gets nothing; at 30 > 20 it gets all."""
    np.testing.assert_allclose(cleared(of("market simulation, two-sided"))["curtailedMWh"], 0.25 * LOAD.sum(), rtol=RTOL)
    assert cleared(of("market simulation, two-sided", options__marketSimConfig__demandWtp=30.0))["curtailedMWh"] == 0.0


def test_the_best_strategic_bid_of_a_single_seller() -> None:
    """The demand is firm. markup a: profit a * sum(L), best at the highest. withhold half of 100 MW: 50 * (VOLL - COST) in each hour with L > 50."""
    np.testing.assert_allclose(of("strategic bids")["strategicBidding"]["best"]["ownerProfit"], 30.0 * LOAD.sum(), rtol=RTOL)
    np.testing.assert_allclose(of("strategic withholding")["strategicBidding"]["best"]["ownerProfit"], 50.0 * (VOLL - COST) * (LOAD > 50.0).sum(), rtol=RTOL)


def test_the_auction_clears_at_the_offers() -> None:
    """The price is the cost, or the offer in its place. A block of 30 MW at 5 is taken whole and earns (COST - 5) * 30 * 24. A reserve offer of 3 is paid for 5 MW in 24 hours."""
    np.testing.assert_allclose(cleared(of("auction"))["avgPrice"], COST, rtol=RTOL)
    np.testing.assert_allclose(cleared(of("auction offers"))["avgPrice"], 25.0, rtol=RTOL)
    block = of("auction blocks")["marketSimulation"]["auction"]["blocks"][0]
    np.testing.assert_allclose([block["energyMWh"], block["surplus"]], [30.0 * HOURS, (COST - 5.0) * 30.0 * HOURS], rtol=RTOL)
    held = of("auction reserve offers")["marketSimulation"]["auction"]["reserves"][0]
    np.testing.assert_allclose([held["heldMWh"], held["payment"]], [5.0 * HOURS, 3.0 * 5.0 * HOURS], rtol=RTOL)


# ── 5: a value of another place arrives ──────────────────────────────────────


@pytest.mark.parametrize(("fuel", "efficiency", "vom"), [(FUEL, ETA, VOM), (2 * FUEL, ETA, VOM), (FUEL, 0.4, VOM), (FUEL, ETA, 3 * VOM)])
def test_link_fuel_price_efficiency_and_vom_to_the_price_of_the_solve_and_of_the_market(fuel: float, efficiency: float, vom: float) -> None:
    sheets = {"carriers": [{"name": "gas", "co2_emissions": CO2, "fuel_cost_thermal": fuel}], "RAGNAROK_VariableOM": [{"component": "Generator", "name": "g", "vom": vom}]}
    given = model({"efficiency": efficiency}, **sheets)
    np.testing.assert_allclose(price(run(given)), fuel / efficiency + vom, rtol=RTOL)
    np.testing.assert_allclose(cleared(run(given, **market()))["avgPrice"], fuel / efficiency + vom, rtol=1e-4)  # (four decimals)


def test_link_hourly_fuel_price_to_the_hour() -> None:
    hourly = np.arange(10.0, 10.0 + HOURS)
    result = run(model(None, **GAS, RAGNAROK_FuelPrices=[{"snapshot": s, "gas": p} for s, p in zip(STAMPS, hourly.tolist(), strict=True)]))
    np.testing.assert_allclose(price(result), hourly / ETA, rtol=RTOL)


@pytest.mark.parametrize("carbon", [50.0, 100.0])
def test_link_carbon_price_to_the_solve_the_market_and_the_auction(carbon: float) -> None:
    """price = COST + carbon price * factor of the fuel / efficiency."""
    due = COST + carbon * CO2 / ETA
    np.testing.assert_allclose(price(run(model(), {"carbonPrice": carbon})), due, rtol=RTOL)
    for engine in ("stack", "auction"):
        np.testing.assert_allclose(cleared(run(model(), {"carbonPrice": carbon}, **market(engine=engine)))["avgPrice"], due, rtol=RTOL)


@pytest.mark.parametrize("factor", [1.0, 1.2])
def test_link_load_to_the_reserve_and_the_capacity_requirement(factor: float) -> None:
    rows_ = [{"snapshot": s, "L": mw} for s, mw in zip(STAMPS, (factor * LOAD).tolist(), strict=True)]
    held = of("reserve, share of the load", **{"model__loads-p_set": rows_})["reserve"]
    np.testing.assert_allclose(values(held["requirementMwSeries"]), 0.1 * factor * LOAD, rtol=RTOL)
    wanted = of("capacity market, peak", **{"model__loads-p_set": rows_})["capacityMarket"]
    np.testing.assert_allclose(wanted["requirementMw"], 1.1 * factor * LOAD.max(), rtol=RTOL)


@pytest.mark.parametrize("reserve_mw", [5.0, 20.0])
def test_link_reserve_requirement_to_the_dispatch(reserve_mw: float) -> None:
    result = of("reserve, fixed", options__reserveConfig__requirementMw=reserve_mw, model__generators__0__p_nom=60.0, options__enableLoadShedding=True, options__loadSheddingCost=VOLL)
    np.testing.assert_allclose(made(result), np.minimum(LOAD, 60.0 - reserve_mw), rtol=RTOL)


@pytest.mark.parametrize("agreed", [LOCAL, 2 * LOCAL])
def test_link_contract_price_to_the_price_of_power(agreed: float) -> None:
    result = of("fuel contract", model__RAGNAROK_FuelContracts__0__price=agreed)
    np.testing.assert_allclose(price(result), agreed / ETA, rtol=RTOL)


@pytest.mark.parametrize("code", ["EUR", "KRW"])
def test_link_project_currency_to_the_results(code: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The currency is stated once, in the Settings of the project; no run and no module states one."""
    settings = {app_state.SETTINGS_KEY: json.dumps({"currencyCode": code})}
    monkeypatch.setattr(model_store, "get_app_state", lambda _: settings)
    for name in ("fuel price", "market simulation, short of supply"):
        found = of(name)
        assert (found.get("marketSimulation") or found["fuelCosts"])["currency"] == symbols()[code]
