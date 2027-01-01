"""The plants of generation and what takes them out, each on one bus, one generator and one load for 24 hours (20 MW for twelve hours, then 80 MW).

One row of :data:`STEPS` is one plant; a new one is one more row. The generator of the model costs 100 per MWh, so a plant shows by what it saves. The checks:
1 a run without it, 2 a required value that is missing stops the preview and the write with the same error, 3 the required values are enough, 4 the cost is that of
the formula stated in the row, 5 a value of Settings or of another sheet reaches the plant.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.run.engine.results import run_pypsa
from backend.tests._component_checks import (
    COST,
    DAY,
    ENERGY,
    LOAD,
    NIGHT,
    YEARS,
    Desk,
    Rows,
    Step,
    annuity,
    check_step_formula,
    check_step_missing,
    check_step_required_only,
    cost,
    one_day,
    open_desk,
)

DEAR = 100.0  # currency per MWh of the generator the plants take the place of
GAS, H2 = 20.0, 60.0  # currency per MWh of fuel
RATE = 0.08
WATER = 1000 * 9.80665 / 3.6e9  # MWh from 1 m3 of water that falls 1 m


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


def _dear() -> Rows:
    return one_day(generator={"marginal_cost": DEAR, "carrier": "AC"}, carriers=[{"name": "AC"}])


def _costs(formula: Callable[[], float], rtol: float = 1e-6) -> Callable[[Desk, dict[str, Any]], None]:
    def check(desk: Desk, _said: dict[str, Any]) -> None:
        assert_allclose(cost(desk.solve()), formula(), rtol=rtol)

    return check


def _blend(desk: Desk, said: dict[str, Any]) -> None:
    """A volume share x of H2 is an energy share s = x * lh / (x * lh + (1 - x) * lg); cost = (((1 - s) * gas + s * h2) / eta + vom) * E."""
    lh, lg = 10.78, 35.8  # MJ per Nm3
    s = 0.3 * lh / (0.3 * lh + 0.7 * lg)
    assert_allclose(cost(desk.solve()), (((1 - s) * GAS + s * H2) / 0.5 + 3) * ENERGY, rtol=1e-6)


def _plant(kind: str, spec: dict[str, Any], required: dict[str, tuple[str, ...]], formula: Callable[..., None], **full: Any) -> Step:
    return Step("/api/build/plant", {"type": kind, "spec": {"plantId": "p", **spec}}, {f"spec.{k}": v for k, v in required.items()}, formula, {"spec": full}, _dear)


TURBINE = {"pNom": 100, "gasPrice": GAS}
SIZED = {"extendable": True, "gasPrice": GAS, "params": {"ccgt.capex": 50}}
NIGHTS = DEAR * 12 * NIGHT
MODES = [{"name": "gt", "minMw": 10, "maxMw": 40, "efficiency": 0.4}, {"name": "cc", "minMw": 50, "maxMw": 100, "efficiency": 0.5}]
DAM = {"name": "dam", "turbineMw": 10, "headM": 100, "inflowM3s": 1}

STEPS: dict[str, Step] = {
    # cost = (K * a(r, n) * 24 / 8760) * 80 MW + mc * E
    "generator": _plant("generator", {"extendable": True, "marginalCost": 5, "capitalCost": 1000}, {
        "marginalCost": ("marginal cost", "marginalCost"), "capitalCost": ("capital cost", "capitalCost")},
        _costs(lambda: 1000 * annuity(RATE, 10) * YEARS * DAY + 5 * ENERGY), discountRate=RATE, lifetime=10),
    "generator of a stated size": _plant("generator", {"pNom": 50, "marginalCost": 5}, {"pNom": ("pNom",)},
                                         _costs(lambda: 5 * (12 * NIGHT + 12 * 50) + DEAR * 12 * 30)),
    # cost = (gas / eta + vom) * E
    "ccgt": _plant("ccgt", TURBINE, {"gasPrice": ("gas price", "gasPrice"), "pNom": ("pNom",)}, _costs(lambda: (GAS / 0.5 + 3) * ENERGY),
                   efficiency=0.5, params={"ccgt.vom": 3}),
    "ocgt": _plant("ocgt", TURBINE, {"gasPrice": ("gas price", "gasPrice")}, _costs(lambda: (GAS / 0.4 + 2) * ENERGY), efficiency=0.4, params={"ocgt.vom": 2}),
    # cost = K * (a(r, n) + fom) * 24 / 8760 * 80 MW + gas / eta * E, with K in currency per MW of electricity
    "ccgt sized by the solver": _plant("ccgt", SIZED, {"params.ccgt.capex": ("overnight cost", "ccgt.capex")}, _costs(
        lambda: 50_000 * (annuity(RATE, 25) + 0.02) * YEARS * DAY + GAS / 0.5 * ENERGY),
        efficiency=0.5, discountRate=RATE, params={"ccgt.lifetime": 25, "ccgt.fom": 2}),
    # below its minimum load of 40 MW the unit is off: cost = 100 * 12 * 20 + gas / eta * 12 * 80 + one start of 5 per MW * 100 MW
    "unit commitment": _plant("ccgt", {**TURBINE, "committable": True}, {}, _costs(lambda: NIGHTS + GAS / 0.5 * 12 * DAY + 500),
                              efficiency=0.5, params={"ccgt.min_load": 0.4, "ccgt.start_up_cost": 5}),
    # fuel(P) = F0 + b * P through 125 MW at 50 MW and 200 MW at 100 MW: 170 MW at 80 MW
    "part-load efficiency": _plant("ccgt", {**TURBINE, "committable": True}, {}, _costs(lambda: NIGHTS + GAS * 12 * 170, rtol=1e-5),
                                   efficiency=0.5, minLoadEfficiency=0.4, params={"ccgt.min_load": 0.5}),
    # off for the twelve hours of the night, which is more than eight: the start is warm
    "warm start": _plant("ccgt", {**TURBINE, "committable": True, "startCostHot": 5, "startCostWarm": 9, "startWarmAfterHours": 8}, {
        "startWarmAfterHours": ("startWarmAfterHours",)}, _costs(lambda: NIGHTS + GAS / 0.5 * 12 * DAY + 900), efficiency=0.5, params={"ccgt.min_load": 0.4}),
    # cost = gas * (12 * 20 / 0.4 + 12 * 80 / 0.5) + the transition
    "configurations": _plant("ccgt", {"gasPrice": GAS, "configurations": MODES, "transitions": [{"from": "gt", "to": "cc"}], "startConfiguration": "gt"}, {
        "configurations.0.minMw": ("Configuration 'gt'", "minimum and maximum"), "configurations.1.maxMw": ("Configuration 'cc'", "minimum and maximum"),
        "configurations.1.efficiency": ("Configuration 'cc'", "efficiency"), "transitions": ("transitions between the configurations",)},
        _costs(lambda: GAS * (12 * NIGHT / 0.4 + 12 * DAY / 0.5) + 100), transitions=[{"from": "gt", "to": "cc", "cost": 100}]),
    "co-firing, one generator": _plant("cofiring_simple", {**TURBINE, "turbine": "ccgt", "h2Price": H2, "h2Share": 0.3, "h2ShareUnit": "vol"}, {
        "turbine": ("turbine",), "gasPrice": ("gas price",), "h2Price": ("H2 price",), "h2Share": ("H2 share",), "h2ShareUnit": ("h2ShareUnit",)},
        _blend, efficiency=0.5, params={"ccgt.vom": 3}),
    # H2 is dearer than gas, so its least share holds in every hour: cost = (0.7 * gas + 0.3 * h2) / eta * E
    "co-firing, fuel buses": _plant("cofiring_network", {**TURBINE, "turbine": "ccgt", "h2Price": H2, "blendMin": 0.3, "blendUnit": "energy", "blendScope": "hourly"}, {
        "turbine": ("turbine",), "gasPrice": ("gas price",), "h2Price": ("H2 price",), "blendUnit": ("blendUnit",), "blendScope": ("blendScope",)},
        _costs(lambda: (0.7 * GAS + 0.3 * H2) / 0.5 * ENERGY), efficiency=0.5),
    # P = rho * g * H * eta * Q: 3600 m3 an hour through 100 m, and what one dam lets go through 50 m of the next
    "hydro cascade": _plant("hydro_cascade", {"dams": [DAM]}, {"dams.0.turbineMw": ("turbineMw",), "dams.0.headM": ("headM", "energyPerWaterKwhM3")},
                            _costs(lambda: DEAR * (ENERGY - 24 * 3600 * WATER * (100 * 0.9 + 50 * 0.9))),
                            dams=[{**DAM, "efficiency": 0.9, "downstream": "low"}, {"name": "low", "turbineMw": 10, "headM": 50, "efficiency": 0.9}]),
}


def test_1_the_smallest_model_runs_without_any_module() -> None:
    with mh.isolated(empty=True):
        assert_allclose(cost(run_pypsa(one_day(), {}, {})), COST * ENERGY, rtol=1e-9)


@pytest.mark.parametrize(("name", "field_name"), [pytest.param(n, k, id=f"{n}-{k}") for n, s in STEPS.items() for k in s.required])
def test_2_a_missing_value_stops_the_preview_and_the_write(desk: Desk, name: str, field_name: str) -> None:
    check_step_missing(desk, STEPS[name], field_name)


@pytest.mark.parametrize("name", STEPS)
def test_3_the_required_values_are_enough(desk: Desk, name: str) -> None:
    check_step_required_only(desk, STEPS[name])


@pytest.mark.parametrize("name", STEPS)
def test_4_the_cost_is_that_of_the_formula(desk: Desk, name: str) -> None:
    check_step_formula(desk, STEPS[name])


# ── maintenance and outages ──────────────────────────────────────────────────


def _resting() -> Rows:
    return one_day(generator={"maintainable": True, "maintenance_duration": 3, "maintenance_events": 1, "maintenance_pu": 1})


def test_4_maintenance_taken_off_leaves_the_unit_running(desk: Desk) -> None:
    """With it 60 MWh are not served, without it cost = c * E; the preview writes nothing."""
    desk.store(_resting())
    assert desk.post("/api/model/relax-maintenance", apply=False).json()["changed"]
    assert desk.model()["generators"][0]["maintainable"]
    assert desk.post("/api/model/relax-maintenance", apply=True).json()["applied"]
    assert_allclose(cost(desk.solve()), COST * ENERGY, rtol=1e-9)


STUDY = {"outageMcConfig": {"enabled": True, "nMembers": 4, "hoursPerYear": 24}}


@pytest.mark.parametrize(("field_name", "stated"), [("forcedOutageRate", {}), ("mttrHours", {"forced_outage_rate": 0.5})])
def test_2_an_outage_study_asks_for_the_data_of_the_unit(desk: Desk, field_name: str, stated: dict[str, Any]) -> None:
    desk.store(one_day(generator=stated))
    submitted, dry = desk.submit(STUDY), desk.dry_run(STUDY)
    assert (submitted.status_code, dry.status_code) == (400, 400), submitted.text
    assert field_name in submitted.text and field_name in dry.text and "Outage Monte Carlo" in dry.text


def test_5_the_outage_data_of_a_unit_reach_its_availability(desk: Desk) -> None:
    """The energy not served is the load of the hours in which the unit is out: EUE = sum(LOLP * L). A higher rate of the unit gives more of them."""
    unserved = []
    for rate in (0.0, 0.2, 0.6):
        desk.store(one_day(generator={"forced_outage_rate": rate, "mean_time_to_repair": 6}))
        found = desk.solve(STUDY)["outageMc"]
        assert_allclose(found["eueDistribution"]["mean"], sum(p["value"] * mw for p, mw in zip(found["lolpSeries"], LOAD)), rtol=1e-3, atol=1e-6)
        unserved.append(found["eueDistribution"]["mean"])
    assert unserved[0] == 0 and unserved[0] < unserved[1] < unserved[2]


# ── 5: links ─────────────────────────────────────────────────────────────────


def _built(desk: Desk, kind: str, settings: dict[str, Any] | None = None, **spec: Any) -> None:
    desk.store(_dear(), settings)
    said = desk.post("/api/build/plant", type=kind, spec={"plantId": "p", **spec}, apply=True)
    assert said.status_code == 200, said.text


@pytest.mark.parametrize("rate", [0.03, 0.09])
def test_5_the_discount_rate_of_settings_reaches_the_annuity(desk: Desk, rate: float) -> None:
    """cost = K * a(r, 10) * 24 / 8760 * 80 + mc * E, with r of Settings."""
    _built(desk, "generator", {"discountRate": rate}, extendable=True, marginalCost=5, capitalCost=1000, lifetime=10)
    assert_allclose(cost(desk.solve()), 1000 * annuity(rate, 10) * YEARS * DAY + 5 * ENERGY, rtol=1e-6)


def test_5_fuel_price_and_efficiency_reach_the_marginal_cost(desk: Desk) -> None:
    """An edit of the plant works its rows out again: cost = gas / eta * E."""
    _built(desk, "ccgt", **TURBINE, efficiency=0.5)
    for change, expected in (({"gasPrice": 30}, 30 / 0.5), ({"efficiency": 0.6}, 30 / 0.6)):
        assert desk.post("/api/build/plant/edit", plantId="p", spec=change, apply=True).status_code == 200
        assert_allclose(cost(desk.solve()), expected * ENERGY, rtol=1e-6)


@pytest.mark.parametrize("kind", ["ccgt", "cofiring_simple"])
def test_5_the_emission_factor_and_the_carbon_price_reach_the_cost(desk: Desk, kind: str) -> None:
    """cost = (gas + factor * price) / eta * E; the blend has half of the factor, and its H2 costs what the gas does."""
    blend = {"turbine": "ccgt", "h2Share": 0.5, "h2ShareUnit": "energy", "h2Price": GAS} if kind == "cofiring_simple" else {}
    _built(desk, kind, {"carbonPrice": 50}, **TURBINE, **blend, efficiency=0.5, params={"fuels.gas_co2": 0.2})
    assert_allclose(cost(desk.solve()), (GAS + (0.1 if blend else 0.2) * 50) / 0.5 * ENERGY, rtol=1e-6)


def test_5_the_factor_of_the_gas_carrier_reaches_a_plant_that_states_none(desk: Desk) -> None:
    day = _dear()
    desk.store({**day, "carriers": [*day["carriers"], {"name": "gas", "co2_emissions": 0.3}]}, {"carbonPrice": 50})
    assert desk.post("/api/build/plant", type="ccgt", spec={"plantId": "p", **TURBINE, "efficiency": 0.5}, apply=True).status_code == 200
    assert_allclose(cost(desk.solve()), (GAS + 0.3 * 50) / 0.5 * ENERGY, rtol=1e-6)


def test_2_a_plant_reads_its_words_and_numbers_as_written(desk: Desk) -> None:
    """``"no"`` is a no; a word, a text in a number field and a minimum load above the capacity are refused by name."""
    desk.store(one_day())
    gas = {"bus": "b", "pNom": 10, "gasPrice": 10, "efficiency": 0.5}
    for spec, name in (({"committable": "maybe"}, "committable"), ({"pNomMax": "x"}, "pNomMax"), ({"committable": True, "params": {"ccgt.min_load": 2}}, "ccgt.min_load")):
        said = desk.post("/api/build/plant", type="ccgt", spec={**gas, "plantId": "u", **spec}, apply=True)
        assert said.status_code == 400 and name in said.text, said.text
    said = desk.post("/api/build/plant", type="ccgt", spec={**gas, "plantId": "u", "committable": "no"}, apply=True)
    assert said.status_code == 200, said.text
    assert not desk.model()["links"][0].get("committable")
