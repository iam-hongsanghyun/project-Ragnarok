"""The function checks of the importers, the transforms and Forge (docs/plan-values-cleanup.md). ``test_missing_inputs`` has checks 1 to 3 of the
importers and Forge (a missing input is named, no value of ours, only what is required); here are 4, the value of the formula, and 5, the column that an
importer writes is what the solve uses. An importer is asked with a small made-up answer of its source: no request leaves the test.
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.app.session import model_store
from backend.run.engine.results import run_pypsa
from backend.tests._function_checks import COST, HOURS, LOAD, LOST, OUTPUT, SID, SIZE, Project, small
from backend.tests.tools.test_missing_inputs import CASES, DAY, ENDS, HISTORY, HOUR, TURBINE, WEATHER, fetch
from backend.tests.tools.test_missing_inputs import (
    own_folders as own_folders,  # the caches of the importers in the folder of the test
)
from backend.tools.master.routes import master_id

Sheets = dict[str, list[dict[str, Any]]]
SHED = {"enableLoadShedding": True, "loadSheddingCost": LOST}
Q, L = np.array(OUTPUT), np.array(LOAD)
TOTAL = float(Q.sum() * COST + (L - Q).sum() * LOST)  # cost of the 24 hours: energy of g at its cost, the rest at the cost of lost load


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    at = Project(tmp_path, monkeypatch)
    at.open(small())
    return at


def post(project: Project, path: str, **body: Any) -> dict[str, Any]:
    answer = project.client.post(path, json={"sessionId": SID, **body})
    assert answer.status_code == 200, answer.text
    return answer.json()


def cost(model: Sheets) -> float:
    return float(run_pypsa(model, {}, SHED)["runMeta"]["totalCost"])


# ── importers: the value ─────────────────────────────────────────────────────


def cell(sheet: str, column: str, row: int = 0) -> Callable[[Sheets], Any]:
    return lambda sheets: sheets[sheet][row][column]


#: Great circle of 0.5 degrees of longitude at 51 north: 2 R asin(cos(lat) sin(dlon/2)), R = 6371 km.
ARC = 2 * 6371 * np.arcsin(np.cos(np.radians(51)) * np.sin(np.radians(0.25)))
VALUES: dict[str, tuple[Callable[[Sheets], Any], float]] = {
    "osm": (cell("lines", "length"), ARC),
    "osm_powerplants": (cell("buses", "y"), 51.0),
    "wri_gppd": (cell("generators", "p_nom"), 10.0),
    "worldbank_demand": (cell("loads", "p_set"), 8760.0 * 1000 / 8760 / 1000),  # kWh a head x people / hours / 1000
    "eia_demand": (cell("loads-p_set", "US48_demand"), 5.0),
    "entsoe_load": (cell("loads-p_set", "FRA_demand"), 50.0),
    "entsoe_capacity": (cell("generators", "p_nom"), 50.0),
    "entsoe_generation_profile": (cell("generators-p_max_pu", "gen_FRA_solar"), 50 / 50),  # output / installed capacity
    "entsoe_price": (cell("electricity_price", "price"), 50.0),
    "openelectricity_demand": (cell("loads-p_set", "NEM_demand"), 5.0),
    "openelectricity_renewable": (cell("generators-p_max_pu", "NEM_solar"), 5 / 10),  # output / the capacity stated
    "elexon_demand": (cell("loads-p_set", "GBR_demand"), 5.0),
    "elexon_renewable": (cell("generators-p_max_pu", "GBR_solar"), 5 / 10),
    "renewables_ninja": (cell("generators-p_max_pu", "solar_ninja_GBR"), 0.5),
    "climatewatch_policy": (cell("emission_history", "emissions_mt"), 100.0),
    "climatewatch_co2_limit": (cell("global_constraints", "constant"), 100e6 * (1 - 0.4)),  # t of the base year x (1 - reduction)
    "openmeteo_renewable": (cell("generators-p_max_pu", "solar_GBR"), 500 / 1000),  # radiation / 1000 W/m2
    "openmeteo_demand": (cell("loads-p_set", "demand_GBR"), 8.784 * 1000 / 8784),  # yearly energy over the hours of the year
    "fuel_prices": (cell("carriers", "fuel_cost_thermal"), 10 / 0.29307107),  # per MMBtu -> per MWh
    "ember_history": (cell("generation_history", "generation_gwh"), 1.0 * 1000),
}


def test_every_importer_has_a_value_here() -> None:
    assert set(VALUES) == set(CASES)


@pytest.mark.parametrize("dataset", VALUES)
def test_an_importer_writes_the_value_of_the_formula(dataset: str) -> None:
    read, expected = VALUES[dataset]
    assert_allclose(read(fetch(dataset, *CASES[dataset])), expected, rtol=1e-4)


def test_the_output_of_a_turbine_follows_its_curve() -> None:
    """(v^3 - in^3)/(rated^3 - in^3), at a hub of another height v (h/h0)^shear."""
    weather = {"hourly": {**WEATHER["hourly"], "wind_speed_100m": [6.0]}}
    for more, v in (({}, 6.0), ({"hub_height": 150, "wind_shear": 0.2}, 6 * 1.5**0.2)):
        found = fetch("openmeteo_renewable", "GBR", {**DAY, **TURBINE, **more}, weather)["generators-p_max_pu"][0]["wind_GBR"]
        assert_allclose(found, (v**3 - 3**3) / (12**3 - 3**3), rtol=1e-3)


# ── importers: the column in the model ───────────────────────────────────────


def joined(*parts: Sheets) -> Sheets:
    """Sheets one after the other, as the screen adds an import to the model."""
    return {k: [row for p in parts for row in p.get(k, [])] for k in {k for p in parts for k in p}}


def hour(bus: str = "", mw: float = 0.0, **generator: Any) -> Sheets:
    """One hour with a dear unit of 100 MW, and a load at ``bus``."""
    return {"snapshots": [{"snapshot": HOUR}], "carriers": [{"name": "own"}, *([{"name": generator["carrier"]}] if "carrier" in generator else [])],
            "generators": [{"name": "dear", "bus": bus, "carrier": "own", "p_nom": 100.0, "marginal_cost": 50.0, **generator}],
            **({"loads": [{"name": "l", "bus": bus, "p_set": mw}]} if mw else {})}


def made(model: Sheets, name: str) -> float:
    return float(run_pypsa(model, {}, SHED)["outputs"]["series"]["generators-p"][0][name])


@pytest.mark.parametrize("dataset", ["eia_demand", "entsoe_load", "openelectricity_demand", "elexon_demand", "openmeteo_demand"])
def test_an_imported_demand_is_the_one_that_is_served(dataset: str) -> None:
    sheets = fetch(dataset, *CASES[dataset])
    model = joined(sheets, hour(sheets["buses"][0]["name"]))
    assert_allclose(made(model, "dear"), VALUES[dataset][1], rtol=1e-4)


@pytest.mark.parametrize("dataset", ["entsoe_generation_profile", "openelectricity_renewable", "elexon_renewable"])
def test_an_imported_profile_limits_the_unit_it_belongs_to(dataset: str) -> None:
    """The free unit gives p_nom x profile, the dear one the rest of 80 MW."""
    sheets = fetch(dataset, *CASES[dataset])
    unit = sheets["generators"][0]
    model = joined(sheets, hour(sheets["buses"][0]["name"], 80.0))
    free = unit["p_nom"] * VALUES[dataset][1]
    assert_allclose([made(model, unit["name"]), made(model, "dear")], [free, 80 - free], rtol=1e-6)


def test_an_imported_fuel_price_is_the_cost_of_the_carrier() -> None:
    """marginal cost = fuel / efficiency."""
    sheets = fetch("fuel_prices", *CASES["fuel_prices"])
    model = {**hour("b", 80.0, carrier="gas", efficiency=0.5, marginal_cost=0.0), "buses": [{"name": "b"}]}
    model["carriers"] = [{"name": "gas", **sheets["carriers"][0]}]
    assert_allclose(run_pypsa(model, {}, {})["runMeta"]["totalCost"], 80 * 10 / 0.29307107 / 0.5, rtol=1e-4)


def test_an_imported_emission_limit_binds_the_run() -> None:
    """10 t less 40 % at 1 t/MWh leave 6 MWh to the cheap unit."""
    ten = {"data": [{**HISTORY["data"][0], "emissions": [{"year": 2020, "value": 1e-5}]}]}
    sheets = fetch("climatewatch_co2_limit", "GBR", CASES["climatewatch_co2_limit"][1], ten)
    model = {**hour("b", 80.0), "buses": [{"name": "b"}], "carriers": [{"name": "own"}, {"name": "coal", "co2_emissions": 1.0}], "global_constraints": sheets["global_constraints"]}
    model["generators"].append({"name": "cheap", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 1.0})
    assert_allclose(made(model, "cheap"), 6.0, rtol=1e-6)


def test_an_imported_line_joins_its_two_stations() -> None:
    """The power of one end reaches the other: the reactance and the rating are the user's, which the source does not have."""
    sheets = fetch("osm", *CASES["osm"])
    a, b = (row["name"] for row in sheets["buses"])
    assert len(sheets["buses"]) == len(ENDS)
    model = joined(sheets, hour(a), {"loads": [{"name": "l", "bus": b, "p_set": 30.0}]})
    model["lines"][0].update(x=0.1, r=0.01, s_nom=100.0)
    assert_allclose(made(model, "dear"), 30.0, rtol=1e-6)


# ── transforms ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("path", "body", "said"), [
    ("temporal", {"method": "resample"}, "offset"),
    ("temporal", {"method": "downsample"}, "stride"),
    ("temporal", {"method": "segment"}, "numSegments"),
    ("merge", {}, "otherRun or otherSessionId"),
    ("sample", {}, "samplingConfig"),
])
def test_a_transform_names_what_is_missing(project: Project, path: str, body: dict[str, Any], said: str) -> None:
    answer = project.client.post(f"/api/transform/{path}", json={"sessionId": SID, **body})
    assert answer.status_code == 400 and said in answer.json()["detail"], answer.text


@pytest.mark.parametrize(("path", "body", "hours", "expected"), [
    # the mean of 2 equal hours with a weight of 2, every second hour with a weight of 2, two steps of 12 equal hours: energy and cost are kept
    ("temporal", {"method": "resample", "offset": "2h"}, 12, TOTAL),
    ("temporal", {"method": "downsample", "stride": 2}, 12, TOTAL),
    ("temporal", {"method": "segment", "numSegments": 2}, 2, TOTAL),
    # the first 12 hours alone; blocks of 6 at both ends that stand for 12 hours each
    ("slice", {"start": 0, "end": 12}, 12, 12 * 30 * COST),
    ("sample", {"options": {"samplingConfig": {"enabled": True, "mode": "count", "blockSize": 6, "blockCount": 2}}}, 12, TOTAL),
])
def test_a_shorter_model_costs_what_it_stands_for(project: Project, path: str, body: dict[str, Any], hours: int, expected: float) -> None:
    done = post(project, f"/api/transform/{path}", **body)["model"]
    assert len(done["snapshots"]) == hours
    assert_allclose(cost(done), expected, rtol=1e-6)


def test_the_original_costs_that_too() -> None:
    assert_allclose(cost(small()), TOTAL, rtol=1e-9)


def two_buses() -> Sheets:
    """The model with its demand behind a line of 20 MW."""
    model = small()
    return {**model, "buses": [{"name": "a", "area": "n"}, {"name": "b", "area": "n"}], "generators": [{**model["generators"][0], "bus": "a"}],
            "lines": [{"name": "x", "bus0": "a", "bus1": "b", "x": 0.1, "r": 0.01, "s_nom": 20}]}


def test_two_buses_in_one_have_no_line_between_them(project: Project) -> None:
    """The line held the unit at 20 MW; on one bus it gives what it has."""
    project.open(two_buses())
    assert_allclose(cost(two_buses()), 24 * 20 * COST + (L - 20).sum() * LOST, rtol=1e-6)
    done = post(project, "/api/transform/cluster", nClusters=1, groupByColumn="area")["model"]
    assert len(done["buses"]) == 1 and not done.get("lines")
    assert_allclose(cost(done), TOTAL, rtol=1e-6)


def test_a_part_of_the_buses_stands_alone(project: Project) -> None:
    project.open({**small(), "buses": [{"name": "b"}, {"name": "far"}], "loads": [*small()["loads"], {"name": "l2", "bus": "far", "p_set": 1}]})
    assert_allclose(cost(post(project, "/api/transform/slice", buses=["b"])["model"]), TOTAL, rtol=1e-6)


def test_two_models_in_one_cost_what_both_cost(project: Project) -> None:
    other = {"buses": [{"name": "c"}], "carriers": [{"name": "oil"}], "snapshots": small()["snapshots"], "loads": [{"name": "m", "bus": "c", "p_set": 1.0}],
             "generators": [{"name": "h", "bus": "c", "carrier": "oil", "p_nom": 2.0, "marginal_cost": 7.0}]}
    model_store.save_model("other", other)
    done = post(project, "/api/transform/merge", otherSessionId="other")["model"]
    assert_allclose(cost(done), TOTAL + 24 * 7, rtol=1e-6)


def test_a_seasonal_rating_limits_the_line_in_its_months(project: Project) -> None:
    """January is no summer month: 10 MVA instead of 20 pass."""
    project.open(two_buses())
    refused = project.client.post("/api/transform/seasonal-rating", json={"sessionId": SID, "ratings": {"x": {"summer": 20, "winter": 10}}})
    assert refused.status_code == 400 and "summerMonths" in refused.json()["detail"], refused.text
    done = post(project, "/api/transform/seasonal-rating", ratings={"x": {"summer": 20, "winter": 10}}, summerMonths=[7])["model"]
    assert_allclose(cost(done), 24 * 10 * COST + (L - 10).sum() * LOST, rtol=1e-6)


# ── Forge and the master model ───────────────────────────────────────────────


@pytest.mark.parametrize(("path", "body", "expected"), [
    # 10 -> 12 per MWh; 40 -> 50 MW serves all; 10.4 -> 10
    ("/api/forge/adjust", {"apply": True, "adjustments": [{"sheet": "generators", "attribute": "marginal_cost", "action": "add", "amount": 2}]}, TOTAL + 2 * Q.sum()),
    ("/api/forge/query/apply", {"target": "generators", "attribute": "p_nom", "edit": {"op": "multiply", "amount": 1.25}}, L.sum() * COST),
    ("/api/transform/scale-carrier-capacity", {"carrier": "gas", "targetMw": 50, "component": "generators", "method": "proportional", "mode": "fix"}, L.sum() * COST),
])
def test_an_edit_of_forge_arrives_in_the_run(project: Project, path: str, body: dict[str, Any], expected: float) -> None:
    done = post(project, path, **body)
    model = done["model"] if "scale" in path else model_store.load_full_model(SID)
    assert_allclose(cost(model), expected, rtol=1e-6)


def test_rounding_arrives_in_the_run(project: Project) -> None:
    project.open(small(marginal_cost=10.4))
    post(project, "/api/forge/round", sheet="generators", decimals=0, columns=["marginal_cost"], apply=True)
    assert_allclose(cost(model_store.load_full_model(SID)), TOTAL, rtol=1e-6)


@pytest.mark.parametrize("mode", ["remove", "deactivate"])
def test_a_year_of_the_master_has_the_units_of_that_year(project: Project, mode: str) -> None:
    """The old unit ends in 2030, so in 2030 the demand is lost where the new one falls short, as in the model without it."""
    master = small(build_year=2025, lifetime=50)
    master["generators"].append({"name": "old", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 1.0, "build_year": 1990, "lifetime": 30})
    model_store.save_model(master_id(SID), master)
    post(project, "/api/session/master/derive", years=[2030], mode=mode)
    model = model_store.load_full_model(SID)
    assert len(model["generators"]) == (1 if mode == "remove" else 2)
    assert_allclose(cost(model), TOTAL, rtol=1e-6)


# ── weather by coordinate ────────────────────────────────────────────────────


def test_a_profile_from_the_weather_limits_the_unit_and_an_inflow_feeds_the_reservoir(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    """solar = radiation / 1000 x ratio; inflow = capacity x factor x river / its mean."""
    from backend.tools.data import routes_profiles
    from backend.tools.data.databases.openmeteo_renewable import inflow

    async def weather(*_: Any, **__: Any) -> dict[str, Any]:
        return {"time": HOURS, "ghi": [500.0] * 24, "wind_ms": [12.0] * 24}

    async def river(*_: Any, **__: Any) -> dict[str, Any]:
        return {"time": [HOURS[0][:10]], "discharge": [5.0]}

    monkeypatch.setattr(routes_profiles, "fetch_point", weather)
    monkeypatch.setattr(inflow, "fetch_discharge", river)
    model = {**small(marginal_cost=0.0, p_nom=SIZE), "buses": [{"name": "b", "x": 1.0, "y": 51.0}],
             "storage_units": [{"name": "dam", "bus": "b", "carrier": "lake", "p_nom": 10.0, "p_min_pu": 0.0, "max_hours": 24.0}]}
    model["carriers"].append({"name": "lake"})
    project.open(model)
    window = {"dateFrom": "2030-01-01", "dateTo": "2030-01-01"}
    post(project, "/api/transform/renewable-profiles", **window, source="open-meteo", solarCarriers=["gas"], performanceRatio=0.9)
    post(project, "/api/transform/hydro-inflow", **window, targetCapacityFactor=0.25, hydroCarriers=["lake"])
    after = model_store.load_full_model(SID)
    assert_allclose(cost(after), (L.sum() - 24 * SIZE * 0.45 - 24 * 10 * 0.25) * LOST, rtol=1e-6)


def test_the_core_solves_what_a_tool_wrote_with_no_module_loaded(project: Project) -> None:
    """The tools change the model and are not needed to solve it."""
    done = post(project, "/api/transform/temporal", method="resample", offset="2h")["model"]
    with mh.isolated(empty=True):
        assert_allclose(cost(done), TOTAL, rtol=1e-6)


def test_4_a_run_reads_the_log_of_forge_without_the_routes() -> None:
    """A worker loads the hooks of the parts, not the routes. Without the operations of Forge there, no run after a capacity target could be stored."""
    code = (
        "from backend.app.hook_registry import module_hooks as mh; mh.load_modules(); from backend.app.log import kinds; "
        "import sys; assert 'backend.app.main' not in sys.modules; [kinds.of(k) for k in ('capacity_target', 'capacity_extendable', 'round')]"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-800:]
