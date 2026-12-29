"""The importers and file tools hold no value of their own, on the smallest input there is.

A: used without a value they need, they stop and name it. B: not used, the smallest model loads, saves and solves. C: used with only what
they need, they run, and a column the source does not have is not written, so PyPSA's own default applies.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pandas as pd
import pypsa
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.paths import REPO_ROOT
from backend.run.engine.results import run_pypsa
from backend.tests.tools.test_kpg193_source import Source
from backend.tests.tools.test_kpg193_source import _run as run_kpg193
from backend.tools.data import routes_profiles, routes_pypsa_earth
from backend.tools.data.context import ImportContext
from backend.tools.data.databases import wri_gppd
from backend.tools.data.databases.openmeteo_renewable import inflow
from backend.tools.data.demand_store import store
from backend.tools.data.protocol import ConvertOptions, Region
from backend.tools.data.registry import get_database, registered_databases
from backend.tools.data.starter_packs import own_recipe
from backend.tools.master.routes import master_id

HOUR = "2024-01-01T00:00:00"
DAY = {"date_from": "2024-01-01", "date_to": "2024-01-01"}
TURBINE = {"cut_in": 3, "rated_speed": 12, "cut_out": 25}
MODEL: dict[str, list[dict[str, Any]]] = {
    "snapshots": [{"snapshot": HOUR}],
    "buses": [{"name": "b"}],
    "carriers": [{"name": "gas"}],
    "generators": [{"name": "g", "bus": "b", "carrier": "gas", "p_nom": 10.0, "marginal_cost": 5.0}],
    "loads": [{"name": "l", "bus": "b", "p_set": 4.0}],
}


class Http:
    """Answers every request with one body; without a body no request may be made."""

    def __init__(self, body: Any = None) -> None:
        self.body = body

    async def _any(self, *_: Any, **__: Any) -> Any:
        assert self.body is not None, "asked the source before the inputs were checked"
        return self.body(*_, **__) if callable(self.body) else self.body

    get_json = get_text = get_bytes = post_text = _any


def fetch(dataset: str, iso: str, filters: dict[str, Any], body: Any = None) -> dict[str, list[dict[str, Any]]]:
    db = get_database(dataset)
    context = ImportContext(secrets=dict.fromkeys(db.meta.requires_secrets, "key"), http=Http(body))
    found = asyncio.run(db.fetch(Region(iso, iso, box(0, 50, 2, 52)), filters, context))
    return db.to_sheets(found, ConvertOptions()).sheets


def entsoe(series: str, quantity: str = "quantity") -> str:
    return (f"<D xmlns='urn:x'><TimeSeries>{series}<Period><timeInterval><start>2024-01-01T00:00Z</start><end>2024-01-01T01:00Z</end></timeInterval>"
            f"<resolution>PT60M</resolution><Point><position>1</position><{quantity}>50</{quantity}></Point></Period></TimeSeries></D>")


SOLAR = "<MktPSRType><psrType>B16</psrType></MktPSRType>"
WEATHER = {"hourly": {"time": ["2024-01-01T00:00"], "shortwave_radiation": [500.0], "wind_speed_100m": [12.0], "temperature_2m": [10.0]}}


def elexon(psr: str) -> dict[str, Any]:
    return {"data": [{"startTime": f"{HOUR}Z", "data": [{"psrType": psr, "quantity": 5}], "initialDemandOutturn": 5}]}


def australia(label: str) -> dict[str, Any]:
    return {"data": [{"metric": "power", "results": [{"name": label, "columns": {"fueltech_group": label}, "data": [["2024-01-01T10:00:00+10:00", 5.0]]}]},
                     {"metric": "demand", "results": [{"name": "demand", "columns": {}, "data": [["2024-01-01T10:00:00+10:00", 5.0]]}]}]}


def indicator(url: str, **_: Any) -> list[Any]:
    return [{}, [{"date": "2014", "value": 8760.0 if "ELEC" in url else 1000.0}]]


CSV = b"country,name,gppd_idnr,capacity_mw,latitude,longitude,primary_fuel,commissioning_year,owner\nGBR,A,1,10,51,1,Coal,,\n"
PLANT = json.dumps({"elements": [{"type": "node", "id": 1, "lat": 51.0, "lon": 1.0, "tags": {"power": "plant", "plant:source": "coal"}}]})
ENDS = [{"type": "node", "id": i, "lat": 51.0, "lon": lon, "tags": {"power": "substation", "voltage": "154000"}} for i, lon in ((1, 1.0), (2, 1.5))]
LINE = {"type": "way", "id": 7, "nodes": [1, 2], "tags": {"power": "line", "voltage": "154000"}, "geometry": [{"lat": 51.0, "lon": 1.0}, {"lat": 51.0, "lon": 1.5}]}
HISTORY = {"data": [{"sector": "Electricity/Heat", "gas": "CO2", "unit": "MtCO2", "emissions": [{"year": 2020, "value": 100.0}]}]}
FUEL = {"data": [{"series": "Coal", "date": "2024-01", "generation_twh": 1.0, "is_aggregate_series": False}]}
EIA = {"response": {"total": 1, "data": [{"period": "2024-01-01T01", "value": "5"}]}}
CASES: dict[str, tuple[str, dict[str, Any], Any]] = {
    "osm": ("GBR", {"snap_max_km": 1}, json.dumps({"elements": [*ENDS, LINE]})),
    "osm_powerplants": ("GBR", {}, PLANT),
    "wri_gppd": ("GBR", {}, CSV),
    "worldbank_demand": ("GBR", {"year": 2014}, indicator),
    "eia_demand": ("USA", {**DAY, "respondent": "US48"}, EIA),
    "entsoe_load": ("FRA", DAY, entsoe("")),
    "entsoe_capacity": ("FRA", {"capacity_year": 2024}, entsoe(SOLAR)),
    "entsoe_generation_profile": ("FRA", {**DAY, "profile_types": ["B16"]}, entsoe(SOLAR)),
    "entsoe_price": ("FRA", DAY, entsoe("<currency_Unit.name>EUR</currency_Unit.name>", "price.amount")),
    "openelectricity_demand": ("AUS", {**DAY, "network": "NEM"}, australia("demand")),
    "openelectricity_renewable": ("AUS", {**DAY, "network": "NEM", "own_capacity": "solar = 10"}, australia("solar")),
    "elexon_demand": ("GBR", DAY, elexon("Solar")),
    "elexon_renewable": ("GBR", {**DAY, "own_capacity": "solar = 10"}, elexon("Solar")),
    "renewables_ninja": ("GBR", {**DAY, "dataset": "merra2", "technologies": ["solar"], "tilt": 30, "azimuth": 180}, {"data": {"2024-01-01 00:00": {"electricity": 0.5}}}),
    "climatewatch_policy": ("GBR", {}, HISTORY),
    "climatewatch_co2_limit": ("GBR", {"sector": "electricity", "base_year": 2020, "target_year": 2030, "reduction_pct": 40}, HISTORY),
    "openmeteo_renewable": ("GBR", {**DAY, **TURBINE}, WEATHER),
    "openmeteo_demand": ("GBR", {**DAY, "annual_demand_gwh": 8.784, "base_fraction": 1}, WEATHER),
    "fuel_prices": ("GBR", {"gas_price": 10}, None),
    "ember_history": ("GBR", DAY, FUEL),
}
KPG193 = [(prefix, part) for prefix in ("kpg193", "kpg193_bpesd11") for part in ("network", "capacity", "demand", "renewables")]
#: These need no input: the first three bring all the source has, a fuel price is asked for only with its energy content.
NEEDS_NOTHING = {"osm_powerplants", "wri_gppd", "climatewatch_policy", "fuel_prices"}
#: What a source or the user states in these cases. Any other PyPSA column would be a value of ours.
STATED = {"name", "bus", "bus0", "bus1", "carrier", "unit", "x", "y", "v_nom", "p_nom", "p_set", "length", "carrier_attribute", "sense", "constant", "type"}
#: The KPG193 files have these too: limits and voltages, commitment, costs, losses, impedances, pump power and size of the reservoir.
IN_KPG193 = {"control", "sub_network", "v_mag_pu_set", "v_mag_pu_min", "v_mag_pu_max", "q_set", "p_min_pu", "marginal_cost", "start_up_cost", "shut_down_cost",
             "committable", "r", "b", "s_nom", "efficiency", "efficiency_store", "efficiency_dispatch", "max_hours", "p_nom_min", "tap_ratio", "phase_shift"}


@pytest.fixture(autouse=True)
def own_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_WEATHER_CACHE", str(tmp_path / "weather"))
    monkeypatch.setenv("RAGNAROK_DEMAND_DB_DIR", str(tmp_path / "demand"))
    monkeypatch.setattr(wri_gppd, "_CACHED_CSV", None)


@pytest.fixture()
def api() -> TestClient:
    client = TestClient(app)
    assert client.post("/api/session/model", json={"sessionId": "m", "model": MODEL}).status_code == 200
    return client


def of_ours(sheets: dict[str, list[dict[str, Any]]], known: set[str]) -> set[str]:
    """The PyPSA columns with a value that neither the source nor the user stated."""
    components = {c.list_name: set(c.defaults.index) for c in pypsa.Network().components.values()}
    return {f"{sheet}.{column}" for sheet, rows in sheets.items() for row in rows for column, value in row.items()
            if column in components.get(sheet, ()) and value not in ("", None) and column not in known}


def one_hour_of_demand() -> None:
    store.write_slice("opsd", "DE", pd.DataFrame({"timestamp": pd.to_datetime([HOUR], utc=True), "load_mw": [5.0], "source_url": "u"}),
                      raw_files=[{"url": "u", "sha256": "a", "bytes": 1, "fetched_at": "t"}])


# ── A: in use, the value not given ───────────────────────────────────────────

@pytest.mark.parametrize("dataset", sorted(set(registered_databases()) - NEEDS_NOTHING))
def test_an_importer_names_what_is_not_given(dataset: str) -> None:
    if dataset == "demand_db":
        one_hour_of_demand()
    covered = get_database(dataset).meta.country_coverage
    with pytest.raises(ValueError, match=r"not given: .+\[\w+\].*Enter it in Data import"):
        fetch(dataset, covered[0] if isinstance(covered, list) else "GBR", {})


@pytest.mark.parametrize(("dataset", "filters", "said"), [
    ("fuel_prices", {"coal_price": 100}, "Energy content of coal"),
    ("openmeteo_renewable", DAY, "Cut-in"),
    ("openmeteo_demand", {**DAY, "annual_demand_gwh": 1}, "base_fraction"),
    ("renewables_ninja", {**DAY, "dataset": "merra2", "technologies": ["solar"]}, "tilt"),
    ("openelectricity_renewable", {**DAY, "network": "NEM"}, "own_capacity"),
])
def test_a_value_needed_by_a_choice_is_named(dataset: str, filters: dict[str, Any], said: str) -> None:
    with pytest.raises(ValueError, match=f"not given: .*{said}"):
        fetch(dataset, "GBR", filters)


@pytest.mark.parametrize(("path", "body", "said"), [
    ("/api/import/location-model/GBR", {}, "no dataset is named"),
    ("/api/pypsa-earth/build", {"countryIso": "KOR"}, "horizonYear"),
    ("/api/transform/renewable-profiles", {"sessionId": "m"}, "the weather source"),
    ("/api/transform/hydro-inflow", {"sessionId": "m"}, "targetCapacityFactor"),
    ("/api/transform/scale-carrier-capacity", {"sessionId": "m", "carrier": "gas", "targetMw": 20}, "component, method, mode"),
    ("/api/forge/query/apply", {"sessionId": "m", "target": "generators", "attribute": "p_nom", "edit": {"op": "add"}}, "amount"),
    ("/api/session/master/derive", {}, "mode"),
])
def test_a_tool_names_what_is_not_given(api: TestClient, path: str, body: dict[str, Any], said: str) -> None:
    model_store.save_model(master_id("default"), MODEL)
    before = model_store.load_full_model("m")
    answer = api.post(path, json=body)
    assert answer.status_code == 400 and said in answer.json()["detail"], answer.text
    assert model_store.load_full_model("m") == before


def test_the_demand_database_names_the_year(api: TestClient) -> None:
    answer = api.get("/api/demand-db/slice", params={"country": "DEU"})
    assert answer.status_code == 400 and "not given: From year" in answer.json()["detail"]


# ── B: not in use ────────────────────────────────────────────────────────────

def test_the_smallest_model_loads_saves_and_solves(api: TestClient) -> None:
    saved = api.get("/api/project-file", params={"session_id": "m"})
    assert saved.status_code == 200
    opened = api.post("/api/project-file?session_id=again", files={"file": ("m.db", saved.content)})
    assert opened.status_code == 200, opened.text
    model = model_store.load_full_model("again")
    assert model["generators"] == MODEL["generators"]
    solved = run_pypsa(model, {}, {})
    assert solved["outputs"]["series"]["generators-p"][0]["g"] == pytest.approx(4.0)


def test_nothing_imports_the_deleted_wizard() -> None:
    screen = REPO_ROOT / "frontend" / "Ragnarok_default" / "src"
    assert not (screen / "file" / "files" / "wizard").exists()
    assert [f.name for f in screen.rglob("*.ts*") if "files/wizard" in f.read_text(encoding="utf-8")] == []


# ── C: in use, only what is required ─────────────────────────────────────────

@pytest.mark.parametrize("dataset", CASES)
def test_an_importer_writes_no_value_of_its_own(dataset: str) -> None:
    sheets = fetch(dataset, *CASES[dataset])
    assert any(sheets.values())
    assert of_ours(sheets, STATED) == set()


@pytest.mark.parametrize(("prefix", "part"), KPG193)
def test_kpg193_writes_no_value_of_its_own(prefix: str, part: str) -> None:
    edition = {"version": "v1_5"} if prefix == "kpg193" else {"year": 2030}
    sheets = run_kpg193(Source(), part, prefix, **edition, **({"committable": None} if part == "network" else {}))[0].sheets
    assert of_ours(sheets, STATED | IN_KPG193) == set()
    assert not any(row.get("committable") for row in sheets.get("generators", []))


def test_the_cases_hold_every_importer() -> None:
    assert {*CASES, "demand_db", "pvgis_renewable", "nasa_power_renewable"} == {d for d in registered_databases() if not d.startswith("kpg193")}


def test_the_demand_database_brings_its_hours_and_nothing_else() -> None:
    one_hour_of_demand()
    sheets = fetch("demand_db", "DEU", {"year_from": 2024})
    assert [row["DEU_demand"] for row in sheets["loads-p_set"]] == [5.0]
    assert of_ours(sheets, STATED) == set()


@pytest.mark.parametrize(("dataset", "body"), [
    ("pvgis_renewable", {"outputs": {"hourly": [{"time": "20200101:0010", "Gb(i)": 500.0, "WS10m": 12.0}]}}),
    ("nasa_power_renewable", {"properties": {"parameter": {"ALLSKY_SFC_SW_DWN": {"2020010100": 500.0}, "WS50M": {"2020010100": 12.0}}}}),
])
def test_the_other_weather_sources_bring_a_profile_and_no_plant(dataset: str, body: Any) -> None:
    sheets = fetch(dataset, "GBR", {"date_from": "2020-01-01", "date_to": "2020-01-01", **TURBINE}, body)
    assert set(sheets) == {"generators-p_max_pu"}
    assert sheets["generators-p_max_pu"][0]["solar_GBR"] == 0.5  # 500 of 1000 W/m2, no loss


def test_the_tools_change_what_was_asked_and_nothing_else(api: TestClient) -> None:
    done = api.post("/api/transform/scale-carrier-capacity",
                    json={"sessionId": "m", "carrier": "gas", "targetMw": 20, "component": "generators", "method": "equal", "mode": "cap"})
    assert done.status_code == 200, done.text
    row, = done.json()["model"]["generators"]
    assert row["p_nom_max"] == 20 and of_ours({"generators": [row]}, STATED | {"marginal_cost", "p_nom_max", "p_nom_extendable"}) == set()
    done = api.post("/api/forge/query/apply", json={"sessionId": "m", "target": "generators", "attribute": "marginal_cost", "edit": {"op": "add", "amount": 2}})
    assert done.status_code == 200, done.text
    assert model_store.load_full_model("m")["generators"] == [{**MODEL["generators"][0], "marginal_cost": 7.0}]


def test_weather_and_inflow_need_only_what_is_required(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def weather(*_: Any, **__: Any) -> dict[str, Any]:
        return {"time": [HOUR], "ghi": [500.0], "wind_ms": [12.0]}

    async def river(*_: Any, **__: Any) -> dict[str, Any]:
        return {"time": [HOUR[:10]], "discharge": [5.0]}

    monkeypatch.setattr(routes_profiles, "fetch_point", weather)
    monkeypatch.setattr(inflow, "fetch_discharge", river)
    model = {**MODEL, "buses": [{"name": "b", "x": 1.0, "y": 51.0}], "generators": [{"name": "g", "bus": "b", "carrier": "sun", "p_nom": 10.0}],
             "storage_units": [{"name": "dam", "bus": "b", "carrier": "lake", "p_nom": 10.0}]}
    assert api.post("/api/session/model", json={"sessionId": "m", "model": model}).status_code == 200
    window = {"sessionId": "m", "dateFrom": "2024-01-01", "dateTo": "2024-01-01"}
    sun = api.post("/api/transform/renewable-profiles", json={**window, "source": "open-meteo", "solarCarriers": ["sun"]})
    dam = api.post("/api/transform/hydro-inflow", json={**window, "targetCapacityFactor": 0.4, "hydroCarriers": ["lake"]})
    assert (sun.status_code, dam.status_code) == (200, 200), sun.text + dam.text
    after = model_store.load_full_model("m")
    assert after["generators-p_max_pu"][0]["g"] == 0.5 and after["storage_units-inflow"][0]["dam"] == pytest.approx(4.0)
    assert of_ours(after, STATED) == set()


def test_builds_state_nothing_the_user_did_not() -> None:
    assert own_recipe("GBR", registered_databases(), ["wri_gppd"], {})["steps"] == [{"datasets": ["wri_gppd"], "filters": {}}]
    request = routes_pypsa_earth.BuildRequest(countryIso="KOR", horizonYear=2030, clusters=1)
    routes_pypsa_earth.check_request(request)
    assert routes_pypsa_earth._build_overlay(request, "KR")["scenario"] == {"simpl": [""], "ll": ["v1.0"], "clusters": [1], "opts": [""]}


def test_the_template_has_no_row(api: TestClient) -> None:
    opened = api.post("/api/project-file?session_id=t", files={"file": ("t.db", api.get("/api/project-file/template?format=db").content)})
    assert opened.status_code == 200, opened.text
    assert not any((model_store.load_full_model("t") or {}).get(sheet) for sheet in ("buses", "generators", "loads", "snapshots"))
