"""The functions of the demand: hydrogen and its products, electric vehicles, flexible demand and the forecasts, on one bus for 24 hours (20 MW, then 80 MW).

One row of :data:`STEPS` is a function that writes into the model, one row of :data:`FUNCTIONS` one that a run puts in use; a new one is one more row. The checks:
1 a run without any of them, 2 a required value that is missing stops both ways with the same error, 3 the required values are enough, 4 the numbers are those of
the formula stated in the row, 5 a value changed at its source reaches the result.
"""
from __future__ import annotations

import json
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
    SID,
    STAMPS,
    YEARS,
    Desk,
    Function,
    Rows,
    Step,
    annuity,
    cases,
    check_formula,
    check_missing,
    check_required_only,
    check_step_formula,
    check_step_missing,
    check_step_required_only,
    cost,
    one_day,
    open_desk,
    series,
)

RATE = 0.08
LHV = 33.33  # kWh per kg of H2
CHEAP, DEAR = 10.0, 100.0  # currency per MWh at night and by day
APART = CHEAP * 12 * NIGHT + DEAR * 12 * DAY  # the cost of the day with these two prices
HALVES = [1.0] * 12 + [0.0] * 12, [0.0] * 12 + [1.0] * 12


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


def two_prices(**sheets: Any) -> Rows:
    """The day with power at 10 per MWh at night and at 100 by day."""
    return one_day(generator={"p_nom": 200}, **{"generators-marginal_cost": [
        {"snapshot": t, "g": CHEAP if i < 12 else DEAR} for i, t in enumerate(STAMPS)], **sheets})


def _costs(formula: Callable[[], float], rtol: float = 1e-6) -> Callable[[Desk, dict[str, Any]], None]:
    def check(desk: Desk, _said: dict[str, Any]) -> None:
        assert_allclose(cost(desk.solve()), formula(), rtol=rtol)

    return check


def _loads(formula: Callable[[int], float]) -> Callable[[Desk, dict[str, Any]], None]:
    """The load of every hour, MW."""
    def check(desk: Desk, _said: dict[str, Any]) -> None:
        assert_allclose([row["l"] for row in desk.model()["loads-p_set"]], [formula(h) for h in range(24)], rtol=1e-6)

    return check


# ── hydrogen and its products ────────────────────────────────────────────────

ELECTROLYSER = {"tech": "aec", "pNom": 40}
CHAIN = {"chainId": "x", "products": ["H2"], "discountRate": RATE, "electrolyser": ELECTROLYSER, "offtake": {"H2": {"mode": "flat", "mw": 10}}}
SIZED = {**CHAIN, "electrolyser": {"tech": "aec", "extendable": True}, "params": {"electrolyser_aec.capex": 600}}


def _product(name: str, **params: float) -> dict[str, Any]:
    return {"chainId": "x", "products": [name], "discountRate": RATE, "electrolyser": ELECTROLYSER, "synthesis": {name: {"pNom": 40}},
            "offtake": {name: {"mode": "flat", "mw": 10}}, "params": {k.replace("__", "."): v for k, v in params.items()}}


def _chain(spec: dict[str, Any], required: dict[str, tuple[str, ...]], formula: Callable[..., None], **full: Any) -> Step:
    return Step("/api/p2x/chain", {"spec": spec}, {f"spec.{k}": v for k, v in required.items()}, formula, {"spec": full}, lambda: one_day(generator={"p_nom": 200}))


def _capture(energy_per_ton: float) -> float:
    """Its size is t/h (2 t/h for 10 MW of a product with 0.2 t per MWh), so its yearly cost is that of 2 t/h whatever power it draws."""
    assert energy_per_ton > 0
    return 1e6 * annuity(RATE, 20) * YEARS * 2


CO2 = {"co2": {"source": "dac"}}
FEED = {"co2_dac__el_input": 1.5, "co2_dac__capex": 1e6}

CHAINS: dict[str, Step] = {
    # eta = 33.33 / kWh per kg; cost = c * (E + 24 * offtake / eta)
    "hydrogen": _chain(CHAIN, {"products": ("products",), "electrolyser.tech": ("electrolyser.tech",), "electrolyser.pNom": ("size of the electrolyser", "pNom"),
                               "offtake.H2.mw": ("tonnesPerYear", "mw")},
                       _costs(lambda: COST * (ENERGY + 240 * 50 / LHV)), params={"electrolyser_aec.specific_energy": 50}),
    # + water: 200 kg per MWh of electricity at 2 per m3
    "water of the electrolyser": _chain({**CHAIN, "params": {"electrolyser_aec.water_use": 200, "water.supply_cost": 2}}, {"params.water.supply_cost": ("water.supply_cost",)},
                                        _costs(lambda: COST * (ENERGY + 240) + 0.2 * 2 * 240)),
    # + K * (a(r, n) + fom) * 24 / 8760 per MW of electricity
    "electrolyser sized by the solver": _chain(SIZED, {"params.electrolyser_aec.capex": ("electrolyser_aec.capex",)}, _costs(
        lambda: COST * (ENERGY + 240) + 6e5 * (annuity(RATE, 20) + 0.03) * YEARS * 10), params={"electrolyser_aec.lifetime": 20, "electrolyser_aec.fom": 3}),
    # offtake = t a year * 33.33 / 8760 MW
    "offtake in tonnes": _chain({**CHAIN, "offtake": {"H2": {"mode": "flat", "tonnesPerYear": 2000}}}, {}, _costs(lambda: COST * (ENERGY + 24 * 2000 * LHV / 8760))),
    # per MWh of methanol: h of H2, e of power and m tonnes of CO2 with 1.5 MWh each
    "methanol": _chain({**_product("MeOH", methanolisation__co2_input=0.2, **FEED), **CO2}, {
        "co2.source": ("co2.source",), "synthesis.MeOH.pNom": ("synthesis", "pNom"), "params.methanolisation.co2_input": ("methanolisation.co2_input",),
        "params.co2_dac.capex": ("co2_dac.capex",), "params.co2_dac.el_input": ("co2_dac.el_input",)},
        _costs(lambda: COST * (ENERGY + 240 * (1.2 + 0.05 + 0.2 * 1.5)) + _capture(1.5)),
        params={"methanolisation.h2_input": 1.2, "methanolisation.el_input": 0.05, "co2_dac.lifetime": 20}),
    "e-fuel": _chain({**_product("eFuel", fischer_tropsch__co2_input=0.2, efuel__lhv=12, **FEED), **CO2}, {
        "params.fischer_tropsch.co2_input": ("fischer_tropsch.co2_input",), "params.efuel.lhv": ("efuel.lhv",)},
        _costs(lambda: COST * (ENERGY + 240 * (1.5 + 0.2 * 1.5)) + _capture(1.5)), params={"fischer_tropsch.h2_input": 1.5, "co2_dac.lifetime": 20}),
    # per MWh of ammonia 0.2 t of nitrogen with 0.5 MWh each
    "ammonia": _chain(_product("NH3", haber_bosch__n2_input=0.2, asu__specific_energy_el=0.5, asu__capex=1e6), {
        "params.haber_bosch.n2_input": ("haber_bosch.n2_input",), "params.asu.specific_energy_el": ("asu.specific_energy_el",), "params.asu.capex": ("asu.capex",)},
        _costs(lambda: COST * (ENERGY + 240 * (1.1 + 0.2 * 0.5)) + _capture(0.5)), params={"haber_bosch.h2_input": 1.1, "asu.lifetime": 20}),
    "chain as a plant": Step("/api/build/plant", {"type": "p2x", "spec": {"plantId": "x", "product": "H2", "electrolyserTech": "pem", "pNom": 40, "offtakeMw": 10, "discountRate": RATE}}, {
        "spec.product": ("product",), "spec.electrolyserTech": ("electrolyserTech",), "spec.pNom": ("pNom",)}, _costs(lambda: COST * (ENERGY + 240 / 0.6)),
        {"spec": {"params": {"electrolyser_pem.specific_energy": LHV / 0.6}}}, lambda: one_day(generator={"p_nom": 200})),
    # full by the end of the night: the H2 of the day is made at 10 instead of 100
    "hydrogen tank": Step("/api/p2x/chain", {"spec": {**CHAIN, "storage": {"type": "tank", "eNom": 1000}}}, {"spec.storage.eNom": ("size of the H2 store", "eNom")},
                          _costs(lambda: APART + CHEAP * 240), {}, two_prices),
}

# ── electric vehicles ────────────────────────────────────────────────────────

FLEET = {"name": "f", "bus": "b", "vehicles": 1000, "batteryKWh": 50, "chargerKW": 10, "dailyKWh": 10, "cyclic": True, "driving": HALVES[1]}
EV_LOAD = {"fleetSize": 1000, "kwhPerVehicleDay": 12, "homeChargingShare": 0.75, "homeProfile": HALVES[0], "workProfile": HALVES[1]}


def _fleet(**more: Any) -> dict[str, Any]:
    return {"config": {"fleets": [{**FLEET, **more}]}}


CARS: dict[str, Step] = {
    # they drive 1000 * 10 kWh by day and charge at night: cost = that of the day + 10 * 10 MWh / eta
    "fleet": Step("/api/ev-fleet/apply", _fleet(), {f"config.fleets.0.{k}": (k, "EV fleet") for k in ("vehicles", "batteryKWh", "chargerKW", "dailyKWh", "cyclic", "driving")},
                  _costs(lambda: APART + CHEAP * 10), {}, two_prices, preview_path="/api/ev-fleet/preview"),
    "fleet that starts with a charge": Step("/api/ev-fleet/apply", _fleet(cyclic=False, initialSoc=0.5), {"config.fleets.0.initialSoc": ("initialSoc", "EV fleet")},
                                            _costs(lambda: APART + 0), {}, two_prices, preview_path="/api/ev-fleet/preview"),
    # 50 MWh by morning, 10 to drive with: 40 go back at 100 with a wear of 5
    "vehicle to grid": Step("/api/ev-fleet/apply", _fleet(v2gShare=0.5, degradationCost=5), {}, _costs(lambda: APART + CHEAP * 50 + (5 - DEAR) * 40), {}, two_prices,
                            preview_path="/api/ev-fleet/preview"),
    # 12 MWh a day: 9 at home over the night, 3 at work over the day
    "charging load": Step("/api/session/snapshots/ev-demand", EV_LOAD, {
        "kwhPerVehicleDay": ("kwhPerVehicleDay",), "homeChargingShare": ("homeChargingShare",), "homeProfile": ("homeProfile",), "workProfile": ("workProfile",)},
        _loads(lambda h: LOAD[h] + (9 / 12 if h < 12 else 3 / 12)), previews=False),
}

# ── flexible demand ──────────────────────────────────────────────────────────


def _resource(name: str, **columns: Any) -> dict[str, Any]:
    return {"resource": {"name": name, **columns}}


def _beside() -> Rows:
    """A second bus with power at 4 per MWh."""
    day = two_prices()
    day["buses"].append({"name": "far", "carrier": "AC"})
    day["generators"].append({"name": "h", "bus": "far", "carrier": "gas", "p_nom": 200, "marginal_cost": 4})
    return day


SHIFT = {"enabled": True, "shiftFraction": 0.25, "maxShiftHours": 4}
ELASTIC = {"elasticEnabled": True, "elasticFraction": 0.25, "wtpMax": 160, "elasticTiers": 2}
RESOURCES: dict[str, tuple[dict[str, Any], tuple[str, ...], Callable[[], float], Callable[[], Rows]]] = {
    "shift": (_resource("s", kind="shift", load="l", energy_mwh=40, p_max_mw=200), ("load", "energy_mwh", "p_max_mw"), lambda: APART - (DEAR - CHEAP) * 40, two_prices),
    "reduce": (_resource("r", kind="reduce", load="l", cost=40, p_max_mw=10), ("load", "cost", "p_max_mw"), lambda: APART - (DEAR - 40) * 120, two_prices),
    "serve": (_resource("w", kind="serve", bus="b", energy_mwh=100, p_max_mw=20), ("bus", "energy_mwh", "p_max_mw"), lambda: APART + CHEAP * 100, two_prices),
    # everything at the other bus, with a fifth more
    "site": (_resource("a", kind="site", load="l", bus="far", p_max_mw=200, factor=1.2), ("load", "bus", "p_max_mw"), lambda: 4 * 1.2 * ENERGY, _beside),
}

FLEXIBLE: dict[str, Step] = {
    # a quarter of the peak for four hours: 80 MWh move from the day to the night
    "shiftable load": Step("/api/demand-response/apply", {"config": SHIFT}, {"config.shiftFraction": ("shiftFraction",), "config.maxShiftHours": ("maxShiftHours",)},
                           _costs(lambda: APART - (DEAR - CHEAP) * 80), {}, two_prices, preview_path="/api/demand-response/preview"),
    # two steps of 10 MW worth 120 and 40: by day the second is given up
    "price-elastic load": Step("/api/demand-response/apply", {"config": ELASTIC}, {"config.elasticFraction": ("elasticFraction",), "config.wtpMax": ("wtpMax",)},
                               _costs(lambda: APART - (DEAR - 40) * 120), {}, two_prices, preview_path="/api/demand-response/preview"),
    **{f"resource: {kind}": Step("/api/flex-demand/set", body, {f"resource.{k}": (k,) for k in needed}, _costs(formula), {}, model, previews=False)
       for kind, (body, needed, formula, model) in RESOURCES.items()},
}

# ── forecasts ────────────────────────────────────────────────────────────────

TEN = {"fromYear": 2030, "toYear": 2040}


def _three_years() -> Rows:
    """Eight hours of each of three years, 10 % more in each."""
    stamps = [f"{year}-06-03 {hour:02d}:00:00" for year in (2028, 2029, 2030) for hour in range(8)]
    return one_day(snapshots=[{"snapshot": t} for t in stamps], **{"loads-p_set": [{"snapshot": t, "l": 40 * 1.1 ** (i // 8)} for i, t in enumerate(stamps)]})


def _factor(expected: float, rtol: float = 1e-4) -> Callable[[Desk, dict[str, Any]], None]:
    def check(desk: Desk, said: dict[str, Any]) -> None:
        assert_allclose(said["growthFactor"], expected, rtol=rtol)
        assert all(str(r["snapshot"]).startswith("2032") for r in desk.model()["loads-p_set"])

    return check


FORECASTS: dict[str, Step] = {
    "growth a year": Step("/api/session/snapshots/forecast", {**TEN, "growthPct": 2}, {"growthPct": ("growthPct",)}, _loads(lambda h: LOAD[h] * 1.02**10), {}, previews=False),
    "linear growth": Step("/api/session/snapshots/forecast", {**TEN, "growthPct": 2}, {"growthPct": ("growthPct",)}, _loads(lambda h: LOAD[h] * (1 + 0.02 * 10)), {"method": "linear"}, previews=False),
    "trend": Step("/api/session/snapshots/forecast", {"fromYear": 2030, "toYear": 2032, "method": "regression"}, {}, _factor(1.1**2), {}, _three_years, previews=False),
    # a random walk goes on from the last year
    "arima": Step("/api/session/snapshots/forecast", {"fromYear": 2030, "toYear": 2032, "method": "arima", "arimaOrder": [0, 1, 0]}, {"arimaOrder": ("arimaOrder",)},
                  _factor(1.0), {}, _three_years, previews=False),
    # d' = d * (1 + p)^n * (1 + e * y)^n + the heat and the EV energy of the window, each spread by its profile
    "drivers": Step("/api/session/snapshots/driver-forecast", {
        **TEN, "gdpGrowthPct": 2, "gdpElasticity": 0.5, "heatAddedGWh": 8.76, "heatPeakMonth": 6, "heatProfile": HALVES[0], "evAddedGWh": 4.38, "evProfile": HALVES[1]}, {
        "gdpElasticity": ("gdpElasticity",), "heatPeakMonth": ("heatPeakMonth",), "heatProfile": ("heatProfile",), "evProfile": ("evProfile",)},
        _loads(lambda h: LOAD[h] * 1.01**10 * 1.01**10 + (24 if h < 12 else 12) / 12), {"popGrowthPct": 1}, previews=False),
}

STEPS: dict[str, Step] = {**CHAINS, **CARS, **FLEXIBLE, **FORECASTS}

# ── what a run puts in use ───────────────────────────────────────────────────


def _resource_sheet(kind: str) -> Rows:
    body, _, _, model = RESOURCES[kind]
    return {**model(), "RAGNAROK_FlexDemand": [dict(body["resource"])]}


def _green(share: list[float]) -> Rows:
    """The day with an electrolyser of 20 MW, a load of 10 MW of H2, a tank for it, and a generator of 60 MW at 30 per MWh that is there in ``share`` of the hours."""
    day = one_day(generator={"p_nom": 200})
    day["carriers"] += [{"name": "H2"}, {"name": "electrolysis"}, {"name": "wind"}]
    day["buses"].append({"name": "h2", "carrier": "H2"})
    day["loads"].append({"name": "x", "bus": "h2", "p_set": 10})
    day["generators"].append({"name": "wind", "bus": "b", "carrier": "wind", "p_nom": 60, "marginal_cost": 30})
    return {**day, "generators-p_max_pu": [{"snapshot": t, "wind": v} for t, v in zip(STAMPS, share)],
            "links": [{"name": "ely", "bus0": "b", "bus1": "h2", "carrier": "electrolysis", "p_nom": 20, "efficiency": 1}],
            "stores": [{"name": "tank", "bus": "h2", "carrier": "H2", "e_nom": 1000, "e_cyclic": True}]}


def _matched(result: dict[str, Any]) -> None:
    """The 240 MWh of the electrolyser are wind at 30 and not at 10, and in no hour does it take more than the wind gives."""
    assert_allclose(cost(result), COST * ENERGY + 30 * 240, rtol=1e-6)
    wind = series(result, "generators-p", "wind")
    assert all(taken <= given + 1e-6 for taken, given in zip(series(result, "links-p0", "ely"), wind))
    assert not sum(wind[12:])


def _matched_over_the_month(result: dict[str, Any]) -> None:
    assert_allclose(cost(result), COST * ENERGY + 30 * 240, rtol=1e-6)
    assert_allclose(sum(series(result, "links-p0", "ely")), 240, rtol=1e-6)


def _run_costs(formula: Callable[[], float]) -> Callable[[dict[str, Any]], None]:
    return lambda result: assert_allclose(cost(result), formula(), rtol=1e-6)


GREEN = {"enabled": True, "temporal": "hourly", "designatedGenerators": ["wind"]}

FUNCTIONS: dict[str, Function] = {
    "renewable hydrogen, by the hour": Function(lambda: _green(HALVES[0]), {"rfnboConfig": GREEN}, {"rfnboConfig.temporal": ("matching period", "temporal")}, _matched),
    "renewable hydrogen, by the month": Function(lambda: _green(HALVES[0]), {"rfnboConfig": {**GREEN, "temporal": "monthly"}}, {}, _matched_over_the_month),
    "price rule of renewable hydrogen": Function(lambda: _green(HALVES[0]), {"rfnboConfig": {**GREEN, "priceRule": {"enabled": True, "thresholdEurPerMwh": 20}}}, {
        "rfnboConfig.priceRule.thresholdEurPerMwh": ("price threshold",)}, _matched),
    # a workbook without the rows of the apply step: the run asks for the same values and has the same result
    "shiftable load of a run": Function(two_prices, {"demandResponseConfig": SHIFT}, {
        "demandResponseConfig.shiftFraction": ("shiftFraction",), "demandResponseConfig.maxShiftHours": ("maxShiftHours",)}, _run_costs(lambda: APART - (DEAR - CHEAP) * 80)),
    "price-elastic load of a run": Function(two_prices, {"demandResponseConfig": ELASTIC}, {
        "demandResponseConfig.elasticFraction": ("elasticFraction",), "demandResponseConfig.wtpMax": ("wtpMax",)}, _run_costs(lambda: APART - (DEAR - 40) * 120)),
    **{f"sheet of resources: {kind}": Function(lambda kind=kind: _resource_sheet(kind), {}, {f"RAGNAROK_FlexDemand[0].{k}": (k,) for k in needed}, _run_costs(formula))
       for kind, (_, needed, formula, _model) in RESOURCES.items()},
}


def test_1_the_smallest_model_runs_without_any_module() -> None:
    with mh.isolated(empty=True):
        assert_allclose(cost(run_pypsa(two_prices(), {}, {})), APART, rtol=1e-9)


@pytest.mark.parametrize(("name", "field_name"), [pytest.param(n, k, id=f"{n}-{k}") for n, s in STEPS.items() for k in s.required])
def test_2_a_missing_value_stops_the_preview_and_the_write(desk: Desk, name: str, field_name: str) -> None:
    check_step_missing(desk, STEPS[name], field_name)


@pytest.mark.parametrize(("name", "field_name"), cases(FUNCTIONS))
def test_2_a_missing_value_stops_the_run_and_the_dry_run(desk: Desk, name: str, field_name: str) -> None:
    check_missing(desk, FUNCTIONS[name], field_name)


@pytest.mark.parametrize("name", STEPS)
def test_3_the_required_values_are_enough(desk: Desk, name: str) -> None:
    check_step_required_only(desk, STEPS[name])


@pytest.mark.parametrize("name", FUNCTIONS)
def test_3_a_run_with_the_required_values(desk: Desk, name: str) -> None:
    check_required_only(desk, FUNCTIONS[name])


@pytest.mark.parametrize("name", STEPS)
def test_4_what_is_written_has_the_numbers_of_the_formula(desk: Desk, name: str) -> None:
    check_step_formula(desk, STEPS[name])


@pytest.mark.parametrize("name", FUNCTIONS)
def test_4_a_run_has_the_cost_of_the_formula(desk: Desk, name: str) -> None:
    check_formula(desk, FUNCTIONS[name])


def test_4_flexible_demand_held_still_costs_what_the_day_costs(desk: Desk) -> None:
    """``flexDemandFixed`` has no input. The build finds the schedule without flexibility, so it is no row of the table, whose dry runs solve nothing at all."""
    desk.store(_resource_sheet("shift"))
    assert_allclose(cost(desk.solve({"flexDemandFixed": True})), APART, rtol=1e-6)


# ── 5: links ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("rate", [0.03, 0.09])
def test_5_the_discount_rate_of_settings_reaches_the_electrolyser(desk: Desk, rate: float) -> None:
    """cost = c * (E + 240) + K * a(r, 20) * 24 / 8760 * 10, with r of Settings."""
    desk.store(one_day(generator={"p_nom": 200}), {"discountRate": rate})
    spec = {**SIZED, "discountRate": None, "params": {"electrolyser_aec.capex": 600, "electrolyser_aec.lifetime": 20}}
    assert desk.post("/api/p2x/chain", spec=spec, apply=True).status_code == 200
    assert_allclose(cost(desk.solve()), COST * (ENERGY + 240) + 6e5 * annuity(rate, 20) * YEARS * 10, rtol=1e-6)


def test_5_the_matching_of_the_project_reaches_a_run_that_states_none(desk: Desk) -> None:
    desk.store(_green(HALVES[0]))
    assert_allclose(cost(desk.solve()), COST * (ENERGY + 240), rtol=1e-6)
    said = desk.client.put("/api/p2x/rfnbo/config", json={"sessionId": "checks", "config": GREEN})
    assert said.status_code == 200, said.text
    _matched(desk.solve())


def test_5_a_matching_of_the_project_without_its_period_is_not_passed_over(desk: Desk) -> None:
    desk.store(_green(HALVES[0]), state={"ragnarok:p2x:rfnbo": json.dumps({**GREEN, "temporal": None})})
    submitted, dry = desk.submit(), desk.dry_run()
    assert (submitted.status_code, dry.status_code) == (400, 400), submitted.text
    assert "temporal" in submitted.text and "temporal" in dry.text


def test_5_the_number_of_cars_reaches_the_load_and_the_cost(desk: Desk) -> None:
    """cost = c * (E + N * 12 / 1000); a second call takes the place of the first."""
    desk.store(one_day())
    for cars in (1000, 500):
        assert desk.post("/api/session/snapshots/ev-demand", **{**EV_LOAD, "fleetSize": cars}).status_code == 200
        assert_allclose(cost(desk.solve()), COST * (ENERGY + cars * 12 / 1000), rtol=1e-6)


def test_5_the_load_reaches_what_can_be_shifted(desk: Desk) -> None:
    """The share is of the peak of the load: with twice the load twice the energy moves."""
    desk.store(two_prices(**{"loads-p_set": [{"snapshot": t, "l": 2 * mw} for t, mw in zip(STAMPS, LOAD)], "generators": [
        {"name": "g", "bus": "b", "carrier": "gas", "p_nom": 400}]}))
    assert_allclose(cost(desk.solve({"demandResponseConfig": SHIFT})), 2 * (APART - (DEAR - CHEAP) * 80), rtol=1e-6)


def test_2_demand_inputs_out_of_range_are_refused_not_clipped(desk: Desk) -> None:
    """A share of 2 was applied as 1, 0 tiers as 1, a home share of 3 as 1; a window that starts at a word waited for the run."""
    desk.store(one_day())
    shift = {"enabled": True, "shiftFraction": 0.2, "maxShiftHours": 2}
    elastic = {"elasticEnabled": True, "elasticFraction": 0.5, "wtpMax": 50, "elasticTiers": 2}
    for config, name in (({**shift, "shiftFraction": 2}, "shiftFraction"), ({**shift, "enabled": "maybe"}, "enabled"), ({**elastic, "elasticTiers": 0}, "elasticTiers"), ({**elastic, "wtpMax": -5}, "wtpMax")):
        said = desk.post("/api/demand-response/apply", config=config)
        assert said.status_code == 400 and name in said.text, said.text
    said = desk.post("/api/session/snapshots/ev-demand", **{**EV_LOAD, "homeChargingShare": 3})
    assert said.status_code == 400 and "homeChargingShare" in said.text, said.text
    said = desk.post("/api/ev-fleet/apply", **_fleet(v2gshare=0.5))
    assert said.status_code == 400 and "v2gshare" in said.text, said.text
    desk.store({**one_day(), "RAGNAROK_FlexDemand": [_resource("late", kind="reduce", load="l", p_max_mw=5, cost=1, start="soon")["resource"]]})
    said = desk.submit()
    assert said.status_code == 400 and "'soon' is not a date" in said.text, said.text


def test_2_the_settings_of_hydrogen_rules_are_read_as_written(desk: Desk) -> None:
    desk.store(one_day())
    put = lambda **config: desk.client.put("/api/p2x/rfnbo/config", json={"sessionId": SID, "config": config})  # noqa: E731
    assert "has no field foo" in put(foo=1).json()["detail"]
    assert "enabled must be true or false" in put(enabled="maybe").json()["detail"]
    assert put(enabled="no").json()["config"]["enabled"] is False
