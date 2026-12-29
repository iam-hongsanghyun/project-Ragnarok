"""Every module of the market part that lost a default, on the smallest model there is: one bus, one generator, one load and one hour.

A: in use without its value, it stops with a message that names the input. B: not in use, the model solves and asks for nothing.
C: in use with its required values only, it runs, and what was left empty is neutral.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.exchange import ExchangeError
from backend.app.outages import units as outage_units
from backend.app.session.payloads import RunPayload
from backend.market.market.capacity.config import parse
from backend.market.market.companies.build_limits import edit as build_limits
from backend.market.market.contracts.contract_terms import read
from backend.market.market.fuel import edit as fuel_edit
from backend.market.policy.limits import period_budgets
from backend.market.structure.stages.market_dispatch import run as run_day
from backend.run.engine.results import run_pypsa
from backend.run.queue import submit
from backend.tests._market_dispatch_case import case, smp, step_of
from backend.tests.market.structure.test_chain_run import (  # noqa: F401 - store is a fixture
    _work,
    store,
)

LOAD, SIZE, COST = 50.0, 100.0, 20.0
MODEL: dict[str, Any] = {
    "buses": [{"name": "b"}], "carriers": [{"name": "gas", "co2_emissions": 0.2}], "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
    "loads": [{"name": "L", "bus": "b", "p_set": LOAD}], "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": SIZE, "marginal_cost": COST}],
}
BUDGET = {"name": "limit", "measure": "energy", "sense": "<=", "value": 1000.0}
FAILS = {"forced_outage_rate": 0.1, "mean_time_to_repair": 5.0}
PPA = {"contract": "c", "kind": "ppa", "seller": "S", "buyer": "B", "subject": "g", "price": 60, "price_unit": "currency/MWh"}


#: A chain needs two snapshots.
TWO = {"snapshots": [{"snapshot": f"2030-01-01T0{h}:00:00"} for h in range(2)]}


def model(unit: dict[str, Any] | None = None, **sheets: Any) -> dict[str, Any]:
    made = copy.deepcopy(MODEL) | sheets
    made["generators"][0] |= unit or {}
    return made


def run(given: dict[str, Any], **options: Any) -> dict[str, Any]:
    """The run as the queue takes it: the checks before a run, then the run."""
    made = submit._resolve_payload_model(RunPayload(sessionId="none", model=given, scenario={"discountRate": 0.05}, options={
        "snapshotStart": 0, "snapshotCount": 1, "enableLoadShedding": False, **options}))
    return run_pypsa(made.model, made.scenario or {}, made.options or {})


def made_mwh(result: dict[str, Any]) -> float:
    return float(result["outputs"]["series"]["generators-p"][0]["g"])


# ── A: in use, its value not given ───────────────────────────────────────────


@pytest.mark.parametrize(("given", "options", "said"), [
    (model(loads=[{"name": "L", "bus": "b", "p_set": 2 * SIZE}]), {"marketSimConfig": {"enabled": True}}, "marketSimConfig.voll"),
    (model(), {"marketSimConfig": {"enabled": True, "clearingModel": "twoSided", "demandWtp": 80}}, "marketSimConfig.demandElasticFraction"),
    (model(), {"marketSimConfig": {"enabled": True, "clearingModel": "twoSided", "demandElasticFraction": 0.2}}, "marketSimConfig.demandWtp"),
    (model(storage_units=[{"name": "s", "bus": "b", "p_nom": 1, "max_hours": 1}]), {"marketSimConfig": {"enabled": True}}, "marketSimConfig.chargeQuantile"),
    (model(), {"reserveConfig": {"enabled": True}}, "is not given. Enter it in Market > Reserves > Operating reserve (reserveConfig.requirementType)"),
    (model(), {"reserveConfig": {"enabled": True, "requirementType": "fraction"}}, "is not given. Enter it in Market > Reserves > Operating reserve (reserveConfig.fraction)"),
    (model(), {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 5, "includeStorageUnits": True}}, "is not given. Enter it in Market > Reserves > Operating reserve (reserveConfig.reserveDurationHours)"),
    (model(), {"capacityMarketConfig": {"enabled": True}}, "is not given. Enter it in Market > Capacity > Capacity market (capacityMarketConfig.mode)"),
    (model(**{period_budgets.SHEET: [{**BUDGET, "measure": None}]}), {}, "row 1: measure must be"),
    (model(**{period_budgets.SHEET: [{**BUDGET, "sense": None}]}), {}, "row 1: sense must be"),
], ids=["lost load", "elastic share", "willingness to pay", "storage rule", "reserve kind", "reserve share", "reserve hours", "capacity market", "budget measure", "budget sense"])
def test_a_run_stops_and_names_the_input(given: dict[str, Any], options: dict[str, Any], said: str) -> None:
    with pytest.raises(HTTPException) as stopped:
        run(given, **options)
    assert stopped.value.status_code == 400 and said in stopped.value.detail


@pytest.mark.parametrize(("unit", "settings", "said"), [
    ({"forced_outage_rate": 0.1}, {"outages": "samples"}, "generators g: forced_outage_rate = 0.1 is stated, but mean_time_to_repair is blank"),
    ({"mean_time_to_repair": 5.0}, {"outages": "samples"}, "generators g: mean_time_to_repair = 5 is stated, but forced_outage_rate is blank"),
    (FAILS, {"adequacyLoop": "on"}, "loleTarget"),
], ids=["repair time", "outage rate", "reliability target"])
def test_a_chain_stops_and_names_the_input(store: Path, unit: dict[str, Any], settings: dict[str, Any], said: str) -> None:  # noqa: F811
    with pytest.raises(HTTPException) as stopped:
        _work(store, model(unit, **TWO), snapshotCount=2, chainSettings=settings)
    assert stopped.value.status_code == 400 and said in stopped.value.detail


@pytest.mark.parametrize(("word", "market"), [("offer_rule", {}), ("price_setting", {}), ("shortage_sets_price", {"shortage_value": 500})])
def test_a_day_of_the_market_stops_and_names_the_input(word: str, market: dict[str, Any]) -> None:
    tables = case({"b": [2 * SIZE if market else LOAD]}, [MODEL["generators"][0]], market)
    tables["RAGNAROK_SimMarket"] = [r for r in tables["RAGNAROK_SimMarket"] if r["name"] != word]
    with pytest.raises(ExchangeError, match=rf"RAGNAROK_SimMarket: {word} is not stated, and .*Enter it under Market > Rules"):
        run_day(tables, step_of(hours=1))


def test_a_contract_a_fuel_price_and_a_build_limit_stop_and_name_the_input() -> None:
    with pytest.raises(ExchangeError, match="quantity_form is blank"):
        read({**PPA, "take_or_pay": 0.8, "settlement": "month", "untaken": "seller"}, 1)
    with pytest.raises(HTTPException) as stopped:
        fuel_edit.convert_price("gas", 10.0, None, model())
    assert "unit is not stated" in stopped.value.detail
    with pytest.raises(ExchangeError, match="kind is not stated"):
        build_limits.state({}, {"mw": 100, "applies_to": "all"})


# ── B: not in use ────────────────────────────────────────────────────────────


def test_the_model_solves_when_no_module_is_in_use() -> None:
    off = {key: {"enabled": False} for key in ("marketSimConfig", "reserveConfig", "capacityMarketConfig")}
    # Rows of modules that this run does not use, each without the value its module would ask for.
    unused = {"RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}], "RAGNAROK_SimContracts": [{**PPA, "take_or_pay": 0.8}],
              "RAGNAROK_SimCapacityLimits": [{"mw": 1}], "RAGNAROK_PeriodBudgets": []}
    for given, options in ((model(), {}), (model(), off), (model({"forced_outage_rate": 0.1}, **unused), off)):
        assert made_mwh(run(given, **options)) == pytest.approx(LOAD)


# ── C: in use, only what is required ─────────────────────────────────────────


def test_the_market_simulation_runs_without_a_price_of_lost_load_or_elastic_demand() -> None:
    summary = run(model(), marketSimConfig={"enabled": True})["marketSimulation"]["summary"]
    assert (summary["avgPrice"], summary["totalLoadMWh"], summary["unservedMWh"]) == (COST, LOAD, 0)


def test_the_reserve_costs_nothing_and_must_be_held() -> None:
    result = run(model(), reserveConfig={"enabled": True, "requirementType": "fixed", "requirementMw": 5})
    assert made_mwh(result) == pytest.approx(LOAD)
    with pytest.raises(Exception, match=r"(?i)infeasible"):  # no price of a shortfall = none is allowed
        run(model(), reserveConfig={"enabled": True, "requirementType": "fixed", "requirementMw": SIZE})


def test_the_capacity_market_has_no_shortfall_price_and_no_credits() -> None:
    made = parse({"enabled": True, "mode": "clearing", "requirement": "mw", "requirementMw": 50})
    assert made.shortfall_price is None and made.credits == {}


def test_a_budget_without_dates_covers_the_run() -> None:
    assert made_mwh(run(model(**{period_budgets.SHEET: [{**BUDGET, "carrier": "gas"}]}))) == pytest.approx(LOAD)


def test_a_chain_without_outage_data_has_no_outage(store: Path) -> None:  # noqa: F811
    assert not [u for u in outage_units.units(model()) if u.fails]
    signal, outcome = _work(store, model(**TWO), snapshotCount=2, chainSettings={"outages": "samples"})
    assert signal == "ok", outcome


def test_a_day_of_the_market_runs_on_the_words_it_needs() -> None:
    tables = case({"b": [LOAD]}, [MODEL["generators"][0]])
    tables["RAGNAROK_SimMarket"] = [r for r in tables["RAGNAROK_SimMarket"] if r["name"] in ("price_rule", "offer_rule", "price_setting")]
    out = run_day(tables, step_of(hours=1))
    assert smp(out) == [COST] and not out["shortage"]


def test_a_contract_a_fuel_price_and_a_build_limit_need_nothing_more() -> None:
    terms = read(PPA, 1)
    assert not terms.take_or_pay and not terms.grid_charge
    assert fuel_edit.convert_price("gas", 10.0, "MWh_th", model()) == 10.0
    assert build_limits.state({}, {"kind": "total", "mw": 100, "applies_to": "all"})["ops"]
