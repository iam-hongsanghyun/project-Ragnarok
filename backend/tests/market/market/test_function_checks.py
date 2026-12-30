"""Function checks 1 to 5 of the market functions of a run: fuel prices, variable O&M, fuel contracts, reserves, capacity market and market simulation.

The checks are those of ``docs/plan-values-cleanup.md``. Each function has two cases: check 2, which solves nothing, and one run with its optional
values empty, whose result is that of the formula (checks 3 and 4, :data:`RESULTS`). A new function is one more row of :data:`FUNCTIONS` and of :data:`RESULTS`. Contracts, companies and the ledger are in ``test_function_checks_companies.py``.
"""
from __future__ import annotations

import json
from collections.abc import Callable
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
    SHED,
    SIZE,
    STAMPS,
    VOLL,
    Function,
    Run,
    check_stops,
    dry_run,
    load_of,
    made,
    model,
    needing,
    no_solve,
    price,
    run,
    series,
    stamps_of,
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
    Function("reserve, fixed", unit={"p_nom": 60.0}, options={**SHED, **reserve(requirementType="fixed", requirementMw=5.0)}, blank={"options.reserveConfig": [*_OPTIONAL_RESERVE, "fraction"]},
             missing={"options.reserveConfig.requirementMw": "reserveConfig.requirementMw"}, where=_RESERVE),
    Function("reserve, spinning", options=reserve(requirementType="fixed", requirementMw=5.0, spinning=True, minStableLoad=0.95, shortfallPrice=7.0),
             blank={"options.reserveConfig": ["reserveCost", "providers", "providerSelector", "products"]},
             missing={"options.reserveConfig.minStableLoad": "reserveConfig.minStableLoad"}, where=_RESERVE),
    Function("reserve from storage", hours=2, unit={"reserve_max_pu": 0.0}, sheets={"storage_units": [{**STORE["storage_units"][0], "max_hours": 2.0}]}, options=reserve(requirementType="fixed", requirementMw=5.0, includeStorageUnits=True, reserveDurationHours=1.0),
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
    Function("market simulation, storage", hours=4, sheets={**STORE, "generators-marginal_cost": [{"snapshot": s, "g": 1.0 + i} for i, s in enumerate(stamps_of(4))]}, options=market(chargeQuantile=0.25, dischargeQuantile=0.75),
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


def values(rows_: list[dict[str, Any]]) -> np.ndarray:
    return np.array([float(r["value"]) for r in rows_])


def cleared(result: Run) -> dict[str, Any]:
    return result["marketSimulation"]["summary"]


def auctioned(result: Run, what: str) -> dict[str, Any]:
    return result["marketSimulation"]["auction"][what][0]


def capacity_row(result: Run) -> list[float]:
    found = result["capacityMarket"]
    return [found["requirementMw"], found["rows"][0]["capacityMw"], found["price"]]


def stored(result: Run) -> list[float]:
    level = series(result, "storage_units-state_of_charge", "s")
    return [level.min(), level[-1], made(result).sum()]


D = float(LOAD.sum())
NEEDED = 1.1 * LOAD.max()
#: What a run gives, and what the formula gives.
RESULTS: dict[str, tuple[Callable[[Run], Any], Any]] = {
    "fuel price": (price, FUEL / ETA),
    "variable O&M": (price, VOM),
    "fuel contract": (lambda r: [price(r)[0], r["fuelContracts"]["contracts"][0]["cost"]], [LOCAL / ETA, LOCAL * D / ETA]),
    "reserve, share of the load": (lambda r: values(r["reserve"]["requirementMwSeries"]), 0.1 * LOAD),
    "reserve, fixed": (made, np.minimum(LOAD, 60.0 - 5.0)),  # P - R, the rest is not served
    "reserve, spinning": (lambda r: r["reserve"]["shortfallMwh"], (5.0 - LOAD * 0.05 / 0.95).sum()),  # at most (1 - m) / m of the output is held
    "reserve from storage": (stored, [5.0, 5.0, load_of(2).sum() + 5.0]),  # R h stays in the storage: the generator may hold none
    "capacity market, peak": (capacity_row, [NEEDED, NEEDED / 0.8, CAPEX / 0.8 / YEAR]),  # requirement / credit; capital cost / credit / years
    "capacity market, MW": (capacity_row, [80.0, 80.0 / 0.8, CAPEX / 0.8 / YEAR]),
    "capacity market, fixed payment": (lambda r: [r["capacityMarket"]["rows"][0][k] for k in ("capacityMw", "incomePerYear")], [LOAD.max(), 20_000.0 * 0.8 * LOAD.max()]),
    "market simulation, short of supply": (lambda r: [cleared(r)["unservedMWh"], cleared(r)["avgPrice"]], [D - 50.0, VOLL]),
    #: Costs 1 to 4: it fills at 1 (up to the lower quartile) and empties at 4 (from the upper quartile on).
    "market simulation, storage": (lambda r: [r["marketSimulation"]["storage"][0][k] for k in ("energyChargedMWh", "energyDischargedMWh", "arbitrageRevenue")], [10.0, 10.0, 10.0 * (4 - 1)]),
    "market simulation, two-sided": (lambda r: cleared(r)["curtailedMWh"], 0.25 * D),  # it would pay 10, and the price is 20
    "strategic bids": (lambda r: r["strategicBidding"]["best"]["ownerProfit"], 30.0 * D),  # the demand is firm, so the highest markup is the best
    "strategic withholding": (lambda r: r["strategicBidding"]["best"]["ownerProfit"], 62.5 * (VOLL - COST)),  # in steps of 12.5 MW: the least that leaves the load short
    "auction": (lambda r: cleared(r)["avgPrice"], COST),
    "auction, short of supply": (lambda r: [cleared(r)["unservedMWh"], cleared(r)["avgPrice"]], [D - 50.0, VOLL]),
    "auction, short in one zone": (lambda r: cleared(r)["unservedMWh"], D - 50.0),
    "auction offers": (lambda r: cleared(r)["avgPrice"], 25.0),
    "auction blocks": (lambda r: [auctioned(r, "blocks")[k] for k in ("energyMWh", "surplus")], [30.0, (COST - 5.0) * 30.0]),
    "auction reserve offers": (lambda r: [auctioned(r, "reserves")[k] for k in ("heldMWh", "payment")], [5.0, 3.0 * 5.0]),
}


# ── 1: without the module ────────────────────────────────────────────────────


def test_the_model_runs_without_the_modules_and_asks_for_nothing() -> None:
    off = {key: {"enabled": False} for key in ("reserveConfig", "capacityMarketConfig", "marketSimConfig", "fuelCosts")}
    result = run(model(), **off)
    np.testing.assert_allclose([made(result), price(result)], [LOAD, [COST]], rtol=RTOL)
    assert not [b for b in BLOCKS if result.get(b)] and not (result.get("reserve") or {}).get("enabled")
    with without_module("fuel-costs", "reserves", "capacity_market", "market-studies"):
        assert dry_run(model())["status"] == "checked"
        np.testing.assert_allclose(made(run(model())), LOAD, rtol=RTOL)


# ── 2: a required value is missing ───────────────────────────────────────────


@pytest.mark.usefixtures("no_solve")
@pytest.mark.parametrize("function", needing(FUNCTIONS))
def test_a_missing_value_stops_the_run_and_the_dry_run(function: Function) -> None:
    check_stops(function)


# ── 3 and 4: the optional values are empty, and the result is the one of the formula ──


@pytest.mark.parametrize("function", FUNCTIONS, ids=lambda f: f.name)
def test_the_result_is_that_of_the_formula(function: Function) -> None:
    given, options = function.with_blanks()
    read, expected = RESULTS[function.name]
    np.testing.assert_allclose(read(run(*given, **options)), expected, rtol=1e-3 if function.name == "reserve, spinning" else RTOL)  # (rounded in the result)


def test_an_empty_efficiency_is_1_and_said() -> None:
    """price = fuel / 1."""
    empty = run(model({"efficiency": None}, **GAS))
    np.testing.assert_allclose(price(empty), FUEL, rtol=RTOL)
    assert "no efficiency is stated for Generator g" in json.dumps(empty)


def test_the_quantity_of_a_fuel_contract_is_delivered_or_paid_for() -> None:
    """The fuel burnt is D / efficiency = 126 MWh. Of 200 MWh, 150 are paid for in any case: 24 are not used. Beyond a quantity of 100 the fuel costs the market price."""
    def bought(**cells: float) -> dict[str, Any]:
        found = run(model(None, **GAS, RAGNAROK_FuelContracts=[FUEL_CONTRACT | {k: v / YEAR for k, v in cells.items()}]))["fuelContracts"]
        return found["contracts"][0] | {"all": found["fuels"][0]["cost"]}

    much, some = bought(quantity=200.0, take_or_pay=150.0), bought(quantity=100.0)
    np.testing.assert_allclose([much["taken"], much["unused"], much["all"]], [D / ETA, 150.0 - D / ETA, 150.0 * LOCAL], rtol=RTOL)
    np.testing.assert_allclose([some["taken"], some["all"]], [100.0, 100.0 * LOCAL + (D / ETA - 100.0) * FUEL], rtol=RTOL)


# ── 5: a value of another place arrives ──────────────────────────────────────


@pytest.mark.parametrize("engine", ["stack", "auction"])
def test_link_fuel_price_efficiency_vom_and_carbon_price_to_the_solve_and_the_market(engine: str) -> None:
    """price = (fuel + carbon price x factor) / efficiency + VOM."""
    given = model({"efficiency": 0.4}, **GAS, **BY_NAME["variable O&M"].sheets)
    due = (FUEL + 50.0 * CO2) / 0.4 + VOM
    np.testing.assert_allclose(cleared(run(given, {"carbonPrice": 50.0}, **market(engine=engine)))["avgPrice"], due, rtol=RTOL)
    np.testing.assert_allclose(price(run(given, {"carbonPrice": 50.0})), due, rtol=RTOL)


def test_link_hourly_fuel_price_to_the_hour() -> None:
    hourly = np.array([10.0, 11.0])
    result = run(model(None, 2, **GAS, RAGNAROK_FuelPrices=[{"snapshot": s, "gas": p} for s, p in zip(stamps_of(2), hourly.tolist(), strict=True)]))
    np.testing.assert_allclose(price(result), hourly / ETA, rtol=RTOL)


def test_link_project_currency_to_the_results(monkeypatch: pytest.MonkeyPatch) -> None:
    """The currency is stated once, in the Settings of the project; no run and no module states one."""
    monkeypatch.setattr(model_store, "get_app_state", lambda _: {app_state.SETTINGS_KEY: json.dumps({"currencyCode": "KRW"})})
    assert run(model(None, **GAS))["fuelCosts"]["currency"] == run(model(), **market())["marketSimulation"]["currency"] == symbols()["KRW"]
