"""The component modules hold no values of their own, on the smallest model: 1 bus, 1 generator, 1 load, 1 hour.

A: the module is used and a value it needs is not given: it stops and names the input. B: the modules are not used: the model solves and asks for nothing.
C: the needed values are given and the optional ones left blank: it runs with the neutral value, or with the one of the project Settings.
A module of lines has a second bus and one line.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.composites import catalog
from backend.app.log.book import Book
from backend.app.project_settings import module_configs
from backend.app.session import fragment_merge
from backend.component.demand.ev import ev_movement, fleet
from backend.component.demand.flexible import flexibility, rows
from backend.component.demand.forecast import drivers, growth
from backend.component.demand.p2x import results as p2x_results
from backend.component.demand.p2x import rfnbo
from backend.component.demand.p2x.chains import build_chain
from backend.component.network.line_rating import on_log as line_rating
from backend.component.network.security.power_flow import pf_kwargs_from_config
from backend.component.renewables.siting.screening import correlation, datasets
from backend.run.engine.results import run_pypsa

Model = dict[str, list[dict[str, Any]]]
HOUR = "2030-07-01T00:00:00"
SCENARIO = {"discountRate": 0.05, "carbonPrice": 0.0}
RATE = {"discountRate": 0.05}
DAY = [1.0] * 24


def small() -> Model:
    return {
        "buses": [{"name": "bus", "carrier": "AC"}], "carriers": [{"name": "AC"}, {"name": "coal"}], "snapshots": [{"snapshot": HOUR}],
        "generators": [{"name": "plant", "bus": "bus", "carrier": "coal", "p_nom": 100, "marginal_cost": 10}],
        "loads": [{"name": "town", "bus": "bus", "p_set": 60}],
    }


def lined(**line: Any) -> Model:
    m = small()
    m["buses"].append({"name": "far", "carrier": "AC"})
    m["loads"][0]["bus"] = "far"
    m["lines"] = [{"name": "line", "bus0": "bus", "bus1": "far", "x": 0.1, "r": 0.01, **line}]
    return m


def solved(model: Model, options: dict[str, Any] | None = None) -> dict[str, Any]:
    res = run_pypsa(model, SCENARIO, options or {})
    assert res["outputs"]["series"]["generators-p"]
    return res


def merged(fragment: dict[str, Any]) -> Model:
    return fragment_merge.merge_fragment(small(), fragment)


def plant(kind: str, spec: dict[str, Any]) -> Model:
    return merged(catalog.build_plant(kind, spec, small())["fragment"])


def chain(spec: dict[str, Any]) -> Model:
    return merged(build_chain(spec, small())["fragment"])


def row(model: Model, sheet: str, name: str) -> dict[str, Any]:
    return next(r for r in model[sheet] if r["name"] == name)


def sites(**given: Any) -> Any:
    table = pd.DataFrame([{"name": "a", "lat": 50, "lon": 10, "technology": "wind", **({"unit": given.pop("unit")} if "unit" in given else {})}])
    series = pd.DataFrame({"time": [f"2030-01-01 {h:02d}:00" for h in range(4)], "a": given.pop("values", [0.1, 0.2, 0.3, 0.4])})
    return datasets.build_dataset(series, layout="wide", sites_df=table, max_interp_steps=module_configs.default("sitingScreeningConfig")["maxInterpSteps"], **given)


def rated(ratings: dict[str, dict[str, float]], months: list[int] | None) -> Model:
    model = lined(s_nom=100)
    book = Book(model.get, model)
    line_rating.rate(book, ratings, months, False, "replace")
    return {**model, "lines-s_max_pu": book.rows("lines-s_max_pu") or []}


BATTERY = {"plantId": "p", "bus": "bus", "pNom": 10, "maxHours": 2, "cyclicSoc": True}
PUMPED = {"plantId": "p", "bus": "bus", "pNom": 10, "pumpPower": 1, "maxHours": 2, "cyclicSoc": True}
TURBINE = {"plantId": "p", "bus": "bus", "pNom": 10, "gasPrice": 30}
DAM = {"name": "dam", "turbineMw": 10, "headM": 100, "inflowM3s": 1}
CHAIN = {**RATE, "chainId": "h", "anchorBus": "bus", "products": ["H2"], "electrolyser": {"tech": "aec", "pNom": 10}, "storage": {"type": "none"}}
FLEET = {"name": "cars", "bus": "bus", "vehicles": 1000, "batteryKWh": 60, "chargerKW": 7, "dailyKWh": 0, "cyclic": True}
DRIVE = {"from_year": 2030, "to_year": 2031}
SERIES = [{"snapshot": HOUR, "town": 60.0}]
HISTORY = {"loads-p_set": [{"snapshot": f"{y}-07-01T00:00:00", "town": 60.0 + y - 2027} for y in (2027, 2028, 2029, 2030)]}


def without(spec: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in spec.items() if k not in keys}


MISSING: dict[str, tuple[Callable[[], Any], str]] = {
    "generator marginal cost": (lambda: plant("generator", {"plantId": "p", "pNom": 10}), "marginalCost"),
    "generator size cost": (lambda: plant("generator", {"plantId": "p", "extendable": True, "marginalCost": 0}), "capitalCost"),
    "ccgt gas price": (lambda: plant("ccgt", without(TURBINE, "gasPrice")), "gasPrice"),
    "ocgt gas price": (lambda: plant("ocgt", without(TURBINE, "gasPrice")), "gasPrice"),
    "ccgt size cost": (lambda: plant("ccgt", {**without(TURBINE, "pNom"), **RATE, "extendable": True}), "ccgt.capex"),
    "ccgt discount rate": (lambda: plant("ccgt", {**TURBINE, "params": {"ccgt.capex": 900}}), "discountRate"),
    "co-firing share": (lambda: plant("cofiring_simple", {**TURBINE, "turbine": "ccgt", "h2Price": 90, "h2ShareUnit": "energy"}), "h2Share"),
    "co-firing turbine": (lambda: plant("cofiring_network", TURBINE), "turbine"),
    "battery duration": (lambda: plant("bess", without(BATTERY, "maxHours")), "maxHours"),
    "battery end": (lambda: plant("bess", without(BATTERY, "cyclicSoc")), "cyclicSoc"),
    "pumped hydro pump": (lambda: plant("pumped_hydro", without(PUMPED, "pumpPower")), "pumpPower"),
    "hydro turbine": (lambda: plant("hydro_cascade", {"plantId": "p", "bus": "bus", "dams": [without(DAM, "turbineMw")]}), "turbineMw"),
    "chain product": (lambda: plant("p2x", {"plantId": "p", "pNom": 10, "electrolyserTech": "aec"}), "product"),
    "chain electrolyser": (lambda: chain({**CHAIN, "electrolyser": {"pNom": 10}}), "electrolyser.tech"),
    "chain size cost": (lambda: chain({**CHAIN, "electrolyser": {"tech": "pem", "extendable": True}}), "electrolyser_pem.capex"),
    "RFNBO period": (lambda: rfnbo.normalise_config({"enabled": True}), "rfnboConfig.temporal"),
    "EV fleet battery": (lambda: fleet.compute_rows(small(), {"fleets": [without(FLEET, "batteryKWh")]}), "batteryKWh"),
    "EV fleet driving": (lambda: fleet.compute_rows(small(), {"fleets": [{**FLEET, "dailyKWh": 8}]}), "driving"),
    "EV charging load": (lambda: ev_movement.ev_demand_adjustment(SERIES, fleet_size=1000), "kwhPerVehicleDay"),
    "demand drivers": (lambda: drivers.driver_demand_forecast(SERIES, **DRIVE, gdp_growth_pct=2), "gdpElasticity"),
    "arima": (lambda: growth.estimate_growth_factor(HISTORY, 2030, 2031, "arima"), "arimaOrder"),
    "shiftable demand": (lambda: solved(small(), {"demandResponseConfig": {"enabled": True}}), "shiftFraction"),
    "price-elastic demand": (lambda: solved(small(), {"demandResponseConfig": {"elasticEnabled": True}}), "elasticFraction"),
    "contract": (lambda: flexibility._stated(flexibility.Contract(mw=10)), "strike"),
    "line rating": (lambda: rated({"line": {"summer": 50, "winter": 70}}, None), "summerMonths"),
    "site time zone": (lambda: sites(unit="cf"), "timezone"),
    "site unit": (lambda: sites(timezone_name="UTC"), "defaultUnit"),
    "site gaps": (lambda: sites(unit="cf", timezone_name="UTC", values=[0.1, None, 0.3, 0.4]), "gapPolicy"),
}


@pytest.mark.parametrize("case", MISSING)
def test_a_missing_value_is_an_error_that_names_the_input(case: str) -> None:
    use, name = MISSING[case]
    with pytest.raises((ValueError, HTTPException)) as stopped:                      # PlantError, DatasetError and TableError are ValueErrors
        use()
    assert name in str(getattr(stopped.value, "detail", stopped.value))


def test_without_a_rating_a_security_study_says_which_input_is_missing() -> None:
    with pytest.raises(HTTPException) as stopped:
        run_pypsa(lined(), SCENARIO, {"contingencyConfig": {"enabled": True}})
    assert stopped.value.status_code == 400 and "Enter s_nom on the lines" in stopped.value.detail


def test_b_unused_modules_ask_for_nothing() -> None:
    res = solved(small(), {"demandResponseConfig": {"enabled": False}, "rfnboConfig": {"enabled": False}, "powerFlowConfig": {"enabled": False},
                           "contingencyConfig": {"enabled": False}})
    assert res["outputs"]["series"]["generators-p"][0]["plant"] == pytest.approx(60)
    assert not [n for n in res["narrative"] if "required" in n or "no default" in n]
    assert fleet.compute_rows(small(), {"fleets": []})["fleets"] == []


def test_c_plants_run_with_neutral_values() -> None:
    m = plant("generator", {"plantId": "p", "pNom": 10, "marginalCost": 5})
    assert m["generators"][-1].get("efficiency", 1) == 1 and "capital_cost" not in m["generators"][-1]
    solved(m)
    for kind in ("ccgt", "ocgt"):
        m = plant(kind, TURBINE)
        link = row(m, "links", "p")
        assert (link["efficiency"], link["p_nom"]) == (1, 10) and not {"overnight_cost", "lifetime", "p_min_pu", "start_up_cost"} & {k for k, v in link.items() if v}
        solved(m)
    m = plant("cofiring_simple", {**TURBINE, "turbine": "ccgt", "h2Price": 90, "h2Share": 0.5, "h2ShareUnit": "energy"})
    assert row(m, "generators", "p")["marginal_cost"] == pytest.approx(60)           # (30 + 90) / 2, no loss and no other cost
    solved(m)
    solved(plant("cofiring_network", {**TURBINE, "turbine": "ccgt", "h2Price": 90}))
    m = plant("bess", BATTERY)
    unit = row(m, "storage_units", "p")
    assert (unit["efficiency_store"], unit["efficiency_dispatch"], unit["max_hours"]) == (1, 1, 2) and not {"lifetime", "overnight_cost", "standing_loss"} & set(unit)
    solved(m)
    m = plant("pumped_hydro", PUMPED)
    unit = row(m, "storage_units", "p")
    assert (unit["efficiency_store"], unit["efficiency_dispatch"], unit["max_hours"]) == (1, 1, 2) and not {"lifetime", "overnight_cost", "marginal_cost"} & set(unit)
    solved(m)
    m = plant("hydro_cascade", {"plantId": "p", "bus": "bus", "dams": [DAM]})
    turbine = next(link for link in m["links"] if link["bus1"] == "bus")
    assert turbine["efficiency"] == pytest.approx(1000 * 1000 * 9.80665 * 100 / 3.6e9, rel=1e-6)       # MWh per 1000 m3 at 100 m, no loss
    solved(m)


def test_c_a_chain_runs_with_neutral_values_and_its_levelised_cost_names_what_is_missing() -> None:
    m = chain(CHAIN)
    link = next(r for r in m["links"] if r["p_nom"] == 10)
    assert link["efficiency"] == pytest.approx(1) and not {"overnight_cost", "lifetime"} & {k for k, v in link.items() if v}
    res = solved(m)
    out = p2x_results.p2x_results({"model": m, "result": res, "options": {"buildVersion": 5}, "scenario": SCENARIO})
    assert "electrolyser_aec.capex" in str(out)
    assert rfnbo.normalise_config({"enabled": True, "temporal": "hourly"})["priceRule"]["enabled"] is False


def test_c_demand_modules_run_with_neutral_values() -> None:
    out = fleet.compute_rows(small(), {"fleets": [FLEET]})
    unit = out["model"]["storage_units"][0]
    assert (unit["efficiency_store"], unit["efficiency_dispatch"], unit.get("marginal_cost", 0)) == (1, 1, 0)
    solved(out["model"])
    ev_movement.ev_demand_adjustment(SERIES, fleet_size=1000, kwh_per_vehicle_day=8, home_charging_share=1, home_profile=DAY)       # no work profile needed
    same, _ = drivers.driver_demand_forecast(SERIES, **DRIVE)
    assert same[0]["town"] == pytest.approx(60)                                      # every driver blank: no growth, nothing added
    assert math.isfinite(growth.estimate_growth_factor(HISTORY, 2030, 2031, "arima", [0, 1, 0])[0])
    assert rows.elastic_kwargs({"elasticEnabled": True, "elasticFraction": 0.1, "wtpMax": 100})["tiers"] == 4      # the setting's default
    solved(small(), {"demandResponseConfig": {"enabled": True, "shiftFraction": 0.1, "maxShiftHours": 1}})
    solved(small(), {"demandResponseConfig": {"elasticEnabled": True, "elasticFraction": 0.1, "wtpMax": 100}})
    assert flexibility._stated(flexibility.Contract()) == flexibility.Contract(strike=0.0, mw=0.0, excess_share=0.0)


def test_c_network_and_siting_take_the_numbers_of_the_settings() -> None:
    m = rated({"line": {"summer": 80, "winter": 70}}, [7])
    assert m["lines-s_max_pu"][0]["line"] == pytest.approx(0.8)
    solved(m)
    settings = module_configs.default("networkConfig")
    assert {k: pf_kwargs_from_config({})[k] for k in ("x_tol", "slack_weights")} == {"x_tol": settings["xTol"], "slack_weights": settings["slackWeights"]}
    assert run_pypsa(lined(s_nom=100), SCENARIO, {"powerFlowConfig": {"enabled": True, "linear": True}})["powerFlow"]
    assert run_pypsa(lined(s_nom=100), SCENARIO, {"contingencyConfig": {"enabled": True}})["contingency"]
    series, _, _ = sites(unit="cf", timezone_name="UTC")
    assert list(series["a"]) == [0.1, 0.2, 0.3, 0.4]
    screening = module_configs.default("sitingScreeningConfig")
    assert correlation.portfolio_metrics(series, {"a": 1.0}, low_threshold=screening["lowThreshold"], worst_n=screening["worstN"])
