"""Function check 6 (docs/plan-values-cleanup.md): the modules together, and the errors that only appear in combination.

One day of 24 hours on one or two buses (20 MW, then 80 MW). :data:`PAIRS` has one row for each value that one module hands to another, and the row ``all on``
with everything that can be on at once. A row states what puts the modules in use, every value they cannot do without and how each is left empty with its module
out of use, and the relations its result keeps, written as formulas of the inputs. A new combination is one more row.
"""
from __future__ import annotations

import json
import math
import queue
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.project_settings import app_state
from backend.app.session import model_store as session_store
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue
from backend.run.queue.options import experimental_use
from backend.run.queue.worker import _solve_worker
from backend.tests._component_checks import (
    COST,
    DAY,
    ENERGY,
    LOAD,
    NIGHT,
    STAMPS,
    YEARS,
    Desk,
    Rows,
    annuity,
    cost,
    one_day,
    open_desk,
    reason,
    series,
)

FUEL, ETA, CO2, VOM, CARBON = 10.0, 0.5, 0.2, 3.0, 30.0  # currency/MWh of fuel, MWh/MWh, t/MWh of fuel, currency/MWh, currency/t
RATIO = CO2 / ETA  # t per MWh of power
GAS = (FUEL + CARBON * CO2) / ETA + VOM  # currency per MWh of power, with its carbon
VOLL = 1000.0  # currency per MWh not served
RATE, OWN = 0.08, 0.12  # the discount rate of the Settings, and that of one plant
PRICE, LIFE, PEAK = 500_000.0, 20, 90.0  # of the candidate: currency per MW, years, currency per MWh
SHED = {"enableLoadShedding": True, "loadSheddingCost": VOLL}
BUDGET = "RAGNAROK_PeriodBudgets"
OML = "RAGNAROK_VariableOM"


@pytest.fixture(autouse=True)
def _isolated_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests have a project of their own and not the base model of this folder."""
    monkeypatch.setenv("RAGNAROK_JOURNAL_DIR", str(tmp_path / "_journal"))


@pytest.fixture(autouse=True)
def _isolated_backend_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_REGISTRY_DIR", str(tmp_path / "_registry"))


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


@dataclass(frozen=True)
class Lack:
    """One required value. ``words``: what the error says of the input and of its module. ``off``: what puts that module out of use, by path."""

    words: tuple[str, ...]
    off: dict[str, Any]


@dataclass(frozen=True)
class Together:
    """Modules in use at once.

    Attributes:
        model: the workbook.
        options, scenario: what a run states.
        required: path (``options.reserveConfig.fraction``, ``model.generators.0.efficiency``) -> :class:`Lack`.
        formula: reads the result and compares it with the relations stated there.
    """

    model: Callable[[], Rows]
    formula: Callable[[dict[str, Any]], None]
    options: dict[str, Any] = field(default_factory=dict)
    scenario: dict[str, Any] = field(default_factory=dict)
    required: dict[str, Lack] = field(default_factory=dict)

    def run(self, changes: dict[str, Any] | None = None) -> tuple[Rows, dict[str, Any], dict[str, Any]]:
        """The model, the options and the scenario, with ``changes`` by path."""
        parts = {"model": self.model(), "options": deepcopy(self.options), "scenario": deepcopy(self.scenario)}
        for path, value in (changes or {}).items():
            *way, last = path.split(".")
            at: Any = parts
            for step in way:
                at = at[int(step)] if isinstance(at, list) else at.setdefault(step, {})
            at[last] = value
        return parts["model"], parts["options"], parts["scenario"]


# ── the models ───────────────────────────────────────────────────────────────


def _gas(**more: Any) -> dict[str, Any]:
    return {"name": "g", "bus": "b", "carrier": "gas", "p_nom": 100.0, "efficiency": ETA, **more}


def _plant(name: str, price: float, **more: Any) -> dict[str, Any]:
    return {"name": name, "bus": "b", "carrier": name, "p_nom": 100.0, "marginal_cost": price, **more}


def _candidate(name: str, price: float, rate: float, **more: Any) -> dict[str, Any]:
    return _plant(name, price, **{"p_nom": 0.0, "p_nom_extendable": True, "overnight_cost": PRICE, "lifetime": LIFE, "discount_rate": rate, **more})


def _day(*generators: dict[str, Any], **sheets: Any) -> Rows:
    carriers = [{"name": "AC"}, {"name": "gas", "co2_emissions": CO2}, *({"name": g["carrier"]} for g in generators if g["carrier"] != "gas")]
    return {**one_day(carriers=carriers, generators=list(generators)), **sheets}


def _fuelled(*others: dict[str, Any], **sheets: Any) -> Rows:
    """A gas plant whose cost is that of its fuel and its variable O&M."""
    day = _day(_gas(), *others, **{OML: [{"component": "Generator", "name": "g", "vom": VOM}], **sheets})
    day["carriers"][1]["fuel_cost_thermal"] = FUEL
    return day


def _everything() -> Rows:
    """a: gas and wind. b: the load, a battery and a plant that can be built. A line with a resistance between them."""
    day = _fuelled(_plant("wind", 0.0, p_nom=30.0), _candidate("new", PEAK, RATE, p_nom_max=100.0))
    for row in day["generators"][:2]:
        row["bus"] = "a"
    day["generators"][0]["p_nom"] = 60.0
    return {**day, "buses": [{"name": n, "carrier": "AC", "v_nom": 100} for n in "ab"],
            "carriers": [*day["carriers"], {"name": "battery"}],
            "lines": [{"name": "ab", "bus0": "a", "bus1": "b", "x": 1, "r": 1, "s_nom": 200}],
            "generators-p_max_pu": [{"snapshot": t, "wind": 0.8 if h < 12 else 0.3} for h, t in enumerate(STAMPS)],
            "storage_units": [{"name": "s", "bus": "b", "carrier": "battery", "p_nom": 10.0, "max_hours": 4.0, "efficiency_store": 0.9, "efficiency_dispatch": 0.9,
                               "cyclic_state_of_charge": True}],
            BUDGET: [{"name": "co2", "measure": "emissions", "sense": "<=", "value": LIMIT}]}


def _years() -> Rows:
    """24 snapshots for each of two years; in the second one a limit on the emissions."""
    day = _fuelled(_plant("clean", 100.0))
    stamps = [(year, t.replace("2030", str(year))) for year in (2030, 2035) for t in STAMPS]
    return {**day, "snapshots": [{"snapshot": t, "period": year} for year, t in stamps],
            "loads-p_set": [{"snapshot": t, "period": year, "l": mw} for (year, t), mw in zip(stamps, LOAD * 2)],
            BUDGET: [{"name": "co2", "measure": "emissions", "sense": "<=", "value": LIMIT, "investment_period": "2035"}]}


# ── the relations ────────────────────────────────────────────────────────────

LIMIT = 200.0  # t
KEPT = LIMIT / RATIO  # MWh of gas that the limit leaves
CAPITAL = PRICE * YEARS  # currency per MW in a day, for an annuity of 1
RESERVE = 25.0  # MW


def _column(result: dict[str, Any], sheet: str, name: str) -> np.ndarray:
    """An hourly output; 0 where the outputs leave it out because it is 0 all day."""
    return np.array(series(result, sheet, name) or [0.0] * len(LOAD))


def _by_unit(result: dict[str, Any], unit: str) -> np.ndarray:
    return np.array(series(result, "generators-p", unit))


def _marginal(result: dict[str, Any]) -> None:
    """price = (fuel + carbon price * t per MWh of fuel) / efficiency + VOM, and the cost is that for every MWh."""
    assert_allclose([row["values"]["b"] for row in result["nodalPriceSeries"]], GAS, rtol=1e-6)
    assert_allclose(cost(result), GAS * ENERGY, rtol=1e-6)


def _two_rates(result: dict[str, Any]) -> None:
    """Both are built to their 40 MW: cost = c E + K 24/8760 * 40 (a(r of the Settings) + a(r of its own))."""
    assert_allclose(cost(result), COST * ENERGY + CAPITAL * 40 * (annuity(RATE, LIFE) + annuity(OWN, LIFE)), rtol=1e-6)


def _held_by_storage(result: dict[str, Any]) -> None:
    """The unit of 90 MW cannot serve 80 and hold 25; with the storage nothing is unserved: cost = c E. Hour by hour r_g + r_s >= 25,
    p_g + r_g <= 90, and the storage keeps two hours of what it holds."""
    assert_allclose(cost(result), COST * ENERGY, rtol=1e-6)
    level, held = (np.array(series(result, "storage_units-" + name, "s")) for name in ("state_of_charge", "r"))
    made, by_unit = _by_unit(result, "run"), np.array(series(result, "generators-r", "run"))
    assert (by_unit + held >= RESERVE - 1e-6).all() and (made + by_unit <= 90 + 1e-6).all() and (level >= 2 * held - 1e-6).all()
    assert held.sum() > 0


def _limit_beside_price(result: dict[str, Any]) -> None:
    """The limit leaves L / r MWh of gas, which still pay the carbon price; the rest is clean at 100. One tonne more saves (100 - c_gas) / r."""
    gas = _by_unit(result, "g").sum()
    assert_allclose(gas, KEPT, rtol=1e-6)
    assert_allclose(cost(result), GAS * KEPT + 100 * (ENERGY - KEPT), rtol=1e-6)


def _within_budget(result: dict[str, Any]) -> None:
    """Of the cheap one no more than B = 480 MWh may be made, and the least size for it is B / 24 h: cost = K a(r) 24/8760 B / 24 + c B + 100 (E - B)."""
    assert_allclose(_by_unit(result, "new").sum(), 480, rtol=1e-6)
    assert_allclose(cost(result), CAPITAL * annuity(RATE, LIFE) * 20 + COST * 480 + 100 * (ENERGY - 480), rtol=1e-6)


def _within_size(result: dict[str, Any]) -> None:
    """At most 30 MW may be built: cost = K a(r) 24/8760 * 30 + c (12 * 20 + 12 * 30) + 100 * 12 * 50."""
    assert_allclose(result["outputs"]["static"]["generators"]["new"]["p_nom_opt"], 30, rtol=1e-6)
    assert_allclose(cost(result), CAPITAL * annuity(RATE, LIFE) * 30 + COST * 12 * (NIGHT + 30) + 100 * 12 * (DAY - 30), rtol=1e-6)


def _limited_year(result: dict[str, Any]) -> None:
    """cost = w(2030) c_gas E + w(2035) (c_gas L / r + 100 (E - L / r)), with the weights 2 and 3 of the periods."""
    assert_allclose(_by_unit(result, "g")[24:].sum(), KEPT, rtol=1e-6)
    assert_allclose(cost(result), 2 * GAS * ENERGY + 3 * (GAS * KEPT + 100 * (ENERGY - KEPT)), rtol=1e-6)


def _all_of_it(result: dict[str, Any]) -> None:
    """Hour by hour: what is made + what the battery and the shifted load give - the loss of the line = the load. The cost is the sum of its parts:
    c_gas * gas + 90 * new + K a(r) 24/8760 P. Every limit and every reserve holds."""
    gas, wind, new = (_by_unit(result, unit) for unit in ("g", "wind", "new"))
    size = result["outputs"]["static"]["generators"]["new"]["p_nom_opt"]
    lost = np.array(series(result, "lines-p0", "ab")) + np.array(series(result, "lines-p1", "ab"))
    battery, moved = _column(result, "storage_units-p", "s"), _column(result, "stores-p", "drstore_l")
    assert_allclose(gas + wind + new + battery + moved - lost, LOAD, atol=1e-4)
    assert (lost > 0).all() and abs(moved.sum()) < 1e-4 and np.abs(moved).sum() > 1
    assert_allclose(cost(result), GAS * gas.sum() + PEAK * new.sum() + CAPITAL * annuity(RATE, LIFE) * size, rtol=1e-6)
    assert gas.sum() * RATIO <= LIMIT + 1e-6 and size >= 30 - 1e-6 and wind.sum() >= 100
    level, held = (_column(result, "storage_units-" + name, "s") for name in ("state_of_charge", "r"))
    by_gas, by_new, by_wind = (_column(result, "generators-r", unit) for unit in ("g", "new", "wind"))
    assert (held + by_gas + by_new + by_wind >= 0.1 * np.array(LOAD) - 1e-6).all()
    assert (gas + by_gas <= 60 + 1e-6).all() and (new + by_new <= size + 1e-6).all() and (held <= 0.9 * level + 1e-6).all()


# ── the combinations ─────────────────────────────────────────────────────────

RESERVES = {"enabled": True, "requirementType": "fixed", "requirementMw": RESERVE, "includeStorageUnits": True, "reserveDurationHours": 2}
SCHEDULE = {"carbonPriceSchedule": [{"year": 2030, "price": CARBON}]}
SMALL = {"constraints": [{"enabled": True, "label": "at most", "metric": "carrier_max_cap", "carrier": "new", "value": 30}]}
LEAST = {"constraints": [{"enabled": True, "label": "at least", "metric": "carrier_min_cap", "carrier": "new", "value": 30}], "carbonPrice": CARBON,
         "customDsl": "gen(wind) >= 100"}
PATHWAY = {"pathwayConfig": {"enabled": True, "periods": [{"period": 2030, "objectiveWeight": 2}, {"period": 2035, "objectiveWeight": 3}]}}
ALL = {**SHED, "transmissionLosses": True, "demandResponseConfig": {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 4},
       "reserveConfig": {"enabled": True, "requirementType": "fraction", "fraction": 0.1, "includeStorageUnits": True, "reserveDurationHours": 1}}

EFFICIENCY = Lack(("Generator g", "efficiency"), {"options.fuelCosts": {"enabled": False}})
VOM_CELL = Lack((OML, "row 1", "vom"), {f"model.{OML}": []})
HOLD = Lack(("reserveConfig.reserveDurationHours", "Operating reserve"), {"options.reserveConfig.enabled": False})
TONNES = Lack((BUDGET, "value"), {f"model.{BUDGET}": []})
MEASURE = Lack((BUDGET, "measure"), {f"model.{BUDGET}": []})


def _no_rate(i: int, name: str) -> Lack:
    return Lack(("overnight_cost", "discount_rate", name), {f"model.generators.{i}.overnight_cost": None})


PAIRS: dict[str, Together] = {
    "fuel, efficiency and carbon price": Together(_fuelled, _marginal, SCHEDULE, required={
        "model.generators.0.efficiency": EFFICIENCY, f"model.{OML}.0.vom": VOM_CELL,
        "options.carbonPriceSchedule.0.price": Lack(("Carbon price schedule", "price"), {"options.carbonPriceSchedule": []})}),
    "discount rate of a plant beside that of the Settings": Together(
        lambda: _day(_candidate("one", COST, RATE, p_nom_max=40), _candidate("two", COST, OWN, p_nom_max=40)), _two_rates, required={
            "model.generators.1.discount_rate": _no_rate(1, "two")}),
    "reserve and storage": Together(
        lambda: _day(_plant("run", COST, p_nom=90.0), storage_units=[{"name": "s", "bus": "b", "p_nom": 20.0, "max_hours": 4.0, "cyclic_state_of_charge": True}]),
        _held_by_storage, {**SHED, "reserveConfig": RESERVES}, required={
            "options.reserveConfig.reserveDurationHours": HOLD,
            "options.reserveConfig.requirementMw": Lack(("reserveConfig.requirementMw", "Operating reserve"), {"options.reserveConfig.enabled": False})}),
    "emission limit and carbon price": Together(
        lambda: _fuelled(_plant("clean", 100.0), **{BUDGET: [{"name": "co2", "measure": "emissions", "sense": "<=", "value": LIMIT}]}), _limit_beside_price, SCHEDULE, required={
            f"model.{BUDGET}.0.value": TONNES, f"model.{BUDGET}.0.measure": MEASURE, "model.generators.0.efficiency": EFFICIENCY}),
    "expansion and a budget of energy": Together(
        lambda: _day(_plant("dear", 100.0), _candidate("new", COST, RATE), **{BUDGET: [{"name": "most", "measure": "energy", "carrier": "new", "sense": "<=", "value": 480}]}),
        _within_budget, required={f"model.{BUDGET}.0.value": TONNES, "model.generators.1.discount_rate": _no_rate(1, "new")}),
    "expansion and a limit of size": Together(lambda: _day(_plant("dear", 100.0), _candidate("new", COST, RATE)), _within_size, scenario=SMALL, required={
        "scenario.constraints.0.value": Lack(("at most", "no value"), {"scenario.constraints.0.enabled": False}), "model.generators.1.discount_rate": _no_rate(1, "new")}),
    "two years and a limit in one of them": Together(_years, _limited_year, {**PATHWAY, "carbonPriceSchedule": [{"year": 2030, "price": CARBON}]}, required={
        "options.pathwayConfig.periods.1.period": Lack(("Investment periods", "row 2", "period"), {"options.pathwayConfig.enabled": False, f"model.{BUDGET}.0.investment_period": None}),
        f"model.{BUDGET}.0.value": TONNES}),
    "all on": Together(_everything, _all_of_it, ALL, LEAST, {
        "model.generators.0.efficiency": EFFICIENCY, f"model.{OML}.0.vom": VOM_CELL, "model.generators.2.discount_rate": _no_rate(2, "new"),
        "options.reserveConfig.reserveDurationHours": HOLD, "options.reserveConfig.fraction": Lack(("reserveConfig.fraction", "Operating reserve"), {"options.reserveConfig.enabled": False}),
        "options.demandResponseConfig.shiftFraction": Lack(("shiftFraction", "Demand response"), {"options.demandResponseConfig.enabled": False}),
        "options.demandResponseConfig.maxShiftHours": Lack(("maxShiftHours", "Demand response"), {"options.demandResponseConfig.enabled": False}),
        "scenario.constraints.0.value": Lack(("at least", "no value"), {"scenario.constraints.0.enabled": False}), f"model.{BUDGET}.0.value": TONNES}),
}
LACKING = [pytest.param(name, path, id=f"{name}-{path}") for name, pair in PAIRS.items() for path in pair.required]


def refusal(desk: Desk, options: dict[str, Any], scenario: dict[str, Any]) -> str:
    """The error of the submission, which is that of the dry run too, with nothing queued."""
    run, dry = desk.submit(options, scenario), desk.dry_run(options, scenario)
    assert (run.status_code, dry.status_code) == (400, 400), (run.text, dry.text)
    assert reason(run) == reason(dry) and not desk.sent
    return reason(run)


def named(lack: Lack, said: str) -> list[str]:
    """The words that are not in the error."""
    return [word for word in lack.words if word.lower() not in said.lower()]


# ── 1 and 2: together they give the relations of the formulas ────────────────


@pytest.mark.parametrize("name", PAIRS)
def test_modules_together_keep_the_relations_of_their_formulas(desk: Desk, name: str) -> None:
    model, options, scenario = PAIRS[name].run()
    desk.store(model)
    PAIRS[name].formula(desk.solve(options, scenario))


def test_a_carbon_price_is_the_only_cost_of_a_model_without_other_costs(desk: Desk) -> None:
    """The module of the fuel is off and no cost is entered, so each is 0: price = carbon price * t per MWh of fuel / efficiency, and with no carbon price 0."""
    model, options, scenario = PAIRS["fuel, efficiency and carbon price"].run({"options.fuelCosts": {"enabled": False}})
    desk.store(model)
    result = desk.solve(options, scenario)
    assert_allclose([row["values"]["b"] for row in result["nodalPriceSeries"]], CARBON * RATIO, rtol=1e-6)
    assert_allclose(cost(result), CARBON * RATIO * ENERGY, rtol=1e-6)
    free = desk.solve({**options, "carbonPriceSchedule": []}, scenario)
    assert_allclose(cost(free), 0, atol=1e-6)
    assert_allclose(_by_unit(free, "g"), LOAD, rtol=1e-6)


def test_a_storage_that_holds_no_reserve_serves_instead(desk: Desk) -> None:
    """The unit keeps the 25 MW alone and gives 65; the storage gives its 80 MWh over the day: 12 * 15 - 80 MWh are not served."""
    model, options, scenario = PAIRS["reserve and storage"].run({"options.reserveConfig.includeStorageUnits": False, "options.reserveConfig.reserveDurationHours": None})
    desk.store(model)
    assert_allclose(cost(desk.solve(options, scenario)), COST * (ENERGY - 100) + VOLL * 100, rtol=1e-6)


def test_the_builder_takes_the_rate_of_the_settings_and_a_plant_its_own(desk: Desk) -> None:
    """The same two plants, entered where a person enters them."""
    desk.store(_day(_plant("dear", 100.0)), {"discountRate": RATE})
    for name, own in (("one", {}), ("two", {"discountRate": OWN})):
        said = desk.post("/api/build/plant", type="generator", apply=True, spec={
            "plantId": name, "bus": "b", "carrier": name, "extendable": True, "pNomMax": 40, "capitalCost": PRICE, "marginalCost": COST, "lifetime": LIFE, **own})
        assert said.status_code == 200, said.text
    _two_rates(desk.solve())


def _flow(value: float | None) -> dict[str, Any]:
    """A box that sets the price of the fuel, and a solve."""
    change = {"sheet": "carriers", "column": "fuel_cost_thermal", "name": "gas", "op": "set", "value": value}
    box = {"groupId": "all", "params": {}}
    return {"name": "F", "groups": [{"id": "all", "name": "All", "kind": "group"}], "nodes": [
        {**box, "id": "base", "name": "Base", "kind": "base"}, {**box, "id": "edit", "name": "Edit", "kind": "edit", "parentId": "base", "params": {"adjustments": [change]}},
        {**box, "id": "solve", "name": "Solve", "kind": "solve", "parentId": "edit"}]}


def test_a_box_of_a_flow_edits_the_price_that_the_fuel_module_reads(desk: Desk) -> None:
    """price = (20 + carbon) / efficiency + VOM: 20 from the box, the carbon price from the Settings."""
    desk.store(_fuelled(), {"carbonPrice": CARBON})
    assert desk.client.put("/api/flow", json={"sessionId": "checks", "flow": _flow(20)}).status_code == 200
    said = desk.post("/api/flow/run")
    assert said.status_code == 200 and desk.sent, said.text
    from backend.run.engine.results import run_pypsa

    sent = desk.sent[-1]
    assert_allclose(cost(run_pypsa(sent.model, sent.scenario or {}, sent.options or {})), ((20 + CARBON * CO2) / ETA + VOM) * ENERGY, rtol=1e-6)


# ── 3: errors in combination ─────────────────────────────────────────────────


@pytest.mark.parametrize(("name", "path"), LACKING)
def test_a_missing_value_is_named_while_the_others_are_on(desk: Desk, name: str, path: str) -> None:
    pair = PAIRS[name]
    model, options, scenario = pair.run({path: None})
    desk.store(model)
    said = refusal(desk, options, scenario)
    assert not named(pair.required[path], said), said


@pytest.mark.parametrize(("name", "path"), LACKING)
def test_the_same_value_is_not_asked_for_while_its_module_is_off(desk: Desk, name: str, path: str) -> None:
    pair = PAIRS[name]
    model, options, scenario = pair.run({path: None, **pair.required[path].off})
    desk.store(model)
    dry = desk.dry_run(options, scenario)
    assert dry.status_code == 200, dry.text


@pytest.mark.parametrize("name", [n for n, p in PAIRS.items() if len(p.required) > 1])
def test_no_missing_value_hides_that_of_another_module(desk: Desk, name: str) -> None:
    """Everything that is missing is said at once."""
    pair = PAIRS[name]
    model, options, scenario = pair.run(dict.fromkeys(pair.required))
    desk.store(model)
    said = refusal(desk, options, scenario)
    assert not {path: words for path, lack in pair.required.items() if (words := named(lack, said))}, said


def test_a_box_of_a_flow_that_takes_a_value_away_is_refused_by_the_module_that_reads_it(desk: Desk) -> None:
    model = _fuelled()
    model["generators"][0]["efficiency"] = None
    model["carriers"][1]["fuel_cost_thermal"] = None
    model[OML] = []
    desk.store(model)
    desk.client.put("/api/flow", json={"sessionId": "checks", "flow": _flow(20)})
    run, dry = desk.post("/api/flow/run", force=True), desk.post("/api/flow/run", force=True, dryRun=True)
    assert (run.status_code, dry.status_code) == (400, 400) and run.json() == dry.json() and not desk.sent, (run.text, dry.text)
    assert not named(EFFICIENCY, reason(dry)), dry.text


# ── 4: the order in which the inputs are entered ─────────────────────────────


def _enter(desk: Desk, step: str) -> None:
    path, body = {
        "plant": ("/api/build/plant", {"type": "generator", "apply": True, "spec": {
            "plantId": "new", "bus": "b", "carrier": "new", "extendable": True, "pNomMax": 100, "capitalCost": PRICE, "marginalCost": PEAK, "lifetime": LIFE}}),
        "fuel": ("/api/fuel-costs/price/set", {"carrier": "gas", "price": FUEL, "unit": "MWh_th"}),
        "vom": ("/api/fuel-costs/vom/set", {"component": "Generator", "name": "g", "vom": VOM}),
        "shift": ("/api/demand-response/apply", {"config": ALL["demandResponseConfig"]}),
        "reserve": ("", {"reserveConfig": ALL["reserveConfig"], "transmissionLosses": True}),
        "policy": ("", {"carbonPrice": CARBON, "constraints": LEAST["constraints"]}),
    }[step]
    if path:
        said = desk.post(path, **body)
        assert said.status_code == 200, said.text
    else:
        desk.settings(**body)


def test_the_order_of_entry_does_not_change_the_result(desk: Desk) -> None:
    """The model of ``all on``, entered step by step. The discount rate of the Settings is there first: a plant is written with the rate of that moment."""
    found = []
    steps = ["plant", "fuel", "vom", "shift", "reserve", "policy"]
    for order in (steps, steps[::-1], [*steps[3:], *steps[:3]]):
        bare = _everything()
        bare["generators"] = bare["generators"][:2]
        bare["carriers"] = [{k: v for k, v in c.items() if k != "fuel_cost_thermal"} for c in bare["carriers"] if c["name"] != "new"]
        desk.store({k: v for k, v in bare.items() if k != OML}, {"discountRate": RATE, "loadShedding": True, "loadSheddingCost": VOLL})
        for step in order:
            _enter(desk, step)
        result = desk.solve(None, None)
        found.append(cost(result))
        _all_of_it(result)
    assert_allclose(found, found[0], rtol=1e-6)
    assert math.isfinite(found[0])


# ── 5: the switch of the experimental functions ──────────────────────────────

SWITCH_OFF = {app_state.SETTINGS_KEY: json.dumps({"showExperimental": False})}
#: What the refusal says: the function, the option that uses it, and where the switch is.
BY_NAME = Lack(("Flexible demand", "demandResponseConfig", "Settings > Project defaults > Experimental functions"), {"options.demandResponseConfig": {"enabled": False}})


@pytest.mark.switch_not_stated
@pytest.mark.parametrize("state", [SWITCH_OFF, {app_state.SETTINGS_KEY: "{}"}], ids=["off", "not stated"])
@pytest.mark.parametrize("saved", [False, True], ids=["stated by the run", "saved in the project"])
def test_a_combined_run_with_an_experimental_function_is_refused_by_name_while_the_switch_is_off(desk: Desk, saved: bool, state: dict[str, str]) -> None:
    """``all on`` uses one: the shiftable demand."""
    model, options, scenario = PAIRS["all on"].run()
    if saved:
        state = {**state, app_state.CONTROLS_KEY: json.dumps({"scenario": {"demandResponseConfig": options.pop("demandResponseConfig")}})}
    desk.store(model, None, state)
    said = refusal(desk, options, scenario)
    assert not named(BY_NAME, said), said


def test_a_request_cannot_switch_it_on_by_itself(desk: Desk) -> None:
    """A model sent with the request may carry settings of its own: those of the project count."""
    model, options, scenario = PAIRS["all on"].run()
    desk.store(model, None, SWITCH_OFF)
    forged = {**model, app_state.SHEET: app_state.to_rows({app_state.SETTINGS_KEY: json.dumps({"showExperimental": True})})}
    said = desk.client.post("/api/queue", json={"sessionId": "checks", "model": forged, "options": options, "scenario": scenario})
    assert said.status_code == 400 and not named(BY_NAME, reason(said)) and not desk.sent, said.text


def test_the_worker_refuses_a_run_that_was_queued_past_the_check(desk: Desk) -> None:
    model, options, scenario = PAIRS["all on"].run()
    desk.store(model)
    assert desk.submit(options, scenario).status_code == 200
    sent = desk.sent[-1]
    sent.model[app_state.SHEET] = app_state.to_rows(SWITCH_OFF)
    answer: queue.Queue[tuple[str, Any]] = queue.Queue()
    _solve_worker(sent, answer)
    status, said = answer.get_nowait()
    assert status == "err" and not named(BY_NAME, str(said)), said


def test_an_item_of_the_queue_follows_the_switch_as_it_is_when_it_is_started_again(desk: Desk) -> None:
    """Queued with the switch on, switched off since: refused. Queued with it off (by an earlier version), switched on since: it starts, also in the worker."""
    model, options, scenario = PAIRS["all on"].run()
    switch_on = {app_state.SETTINGS_KEY: json.dumps({"showExperimental": True})}
    desk.store(model, None, switch_on)
    assert desk.submit(options, scenario).status_code == 200
    sent = desk.sent[-1]
    item = run_queue._QueueItem(id="again", payload_path=queue_files._write_queue_payload("again", sent), label="", summary={}, submitted_at="", status="done")
    run_queue._run_queue.append(item)
    session_store.set_app_state("checks", SWITCH_OFF)
    said = desk.client.post("/api/queue/again/rerun")
    assert said.status_code == 400 and not named(BY_NAME, reason(said)) and item.status == "done", said.text

    sent.model[app_state.SHEET] = app_state.to_rows(SWITCH_OFF)
    queue_files._write_queue_payload("again", sent)
    session_store.set_app_state("checks", switch_on)
    assert desk.client.post("/api/queue/again/rerun").status_code == 200 and item.status == "queued"
    again = queue_files._read_queue_payload(item.payload_path)
    assert experimental_use.experimental_problem(again.model, again.options) is None
    run_queue._run_queue.clear()


def test_a_stored_run_solved_again_takes_the_switch_of_the_open_project(desk: Desk) -> None:
    """ST of a chain solved again: ``/api/chain/runs/st-again`` puts the switch of now into the stored model; the other settings stay those of the run."""
    desk.store({"buses": [{"name": "b"}]}, None, SWITCH_OFF)
    kept = {"other_key": "kept", app_state.SETTINGS_KEY: json.dumps({"showExperimental": True, "currency": "EUR"})}
    now = app_state.from_rows(experimental_use.with_switch_of("checks", {app_state.SHEET: app_state.to_rows(kept)})[app_state.SHEET])
    assert json.loads(now[app_state.SETTINGS_KEY]) == {"showExperimental": False, "currency": "EUR"} and now["other_key"] == "kept"


def test_the_rest_of_the_combination_runs_while_the_switch_is_off(desk: Desk) -> None:
    model, options, scenario = PAIRS["all on"].run(BY_NAME.off)
    desk.store(model, None, SWITCH_OFF)
    assert desk.dry_run(options, scenario).status_code == 200
    assert desk.submit(options, scenario).status_code == 200


def test_with_the_switch_on_the_same_run_starts(desk: Desk) -> None:
    model, options, scenario = PAIRS["all on"].run()
    desk.store(model, None, {app_state.SETTINGS_KEY: json.dumps({"showExperimental": True})})
    assert desk.dry_run(options, scenario).status_code == 200
    _all_of_it(desk.solve(options, scenario))
