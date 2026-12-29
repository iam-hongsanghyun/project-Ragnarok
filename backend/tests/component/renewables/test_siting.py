"""Siting over HTTP: from a file to plants in the model, for the three ways; adding twice, taking out, undo; Screening's sites; weather; and the MCP tools on the same routes."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store
from backend.component.renewables.siting import entry, weather
from backend.component.renewables.siting.plan import Weather
from backend.component.renewables.siting.potential import Place, PotentialError
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.renewables import siting as tools
from backend.mcp.tools.renewables import siting_screening as screening_tools

CSV = b"site,lat,lon,carrier,mw\nW1,37.4,127.0,solar,950\nE1,35.2,129.1,solar,40\nbad,,1,solar,5\n"
HOURS = pd.date_range("2030-01-01", periods=4, freq="h")
TERMS = {"solar": {"overnightCost": 1000.0, "lifetime": 25}}


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    model_store.clear("default")
    model_store.save_model("default", {
        "buses": [{"name": "north", "x": 127.0, "y": 37.5, "zone": "N"}, {"name": "south", "x": 129.0, "y": 35.2, "zone": "S"}],
        "snapshots": [{"snapshot": t.strftime("%Y-%m-%d %H:%M")} for t in HOURS],
        "generators": [{"name": "gas", "bus": "north", "carrier": "gas", "p_nom": 1000.0, "marginal_cost": 50}],
        "loads": [{"name": "l", "bus": "north", "p_set": 100}],
    })
    return TestClient(app)


def upload(client: TestClient, data: bytes = CSV, name: str = "sites.csv") -> dict[str, Any]:
    r = client.post("/api/siting/potentials", files={"file": (name, data)}, data={"sessionId": "default"})
    assert r.status_code == 200, r.text
    return r.json()


def stated(p: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {**p["plan"], "sharing": {"method": "nearest"}, "cut": {"sizeMw": {"solar": 100}}, "availability": {"missing": "flat", "flat": {"solar": 0.2}},
            "entry": {"way": "expansion", "discountRate": 0.05, "terms": TERMS}, **more}


def post(client: TestClient, route: str, p: dict[str, Any], plan: dict[str, Any] | None = None, **more: Any) -> Any:
    return client.post(f"/api/siting/{route}", json={"potentialId": p["id"], "plan": plan, **more})


def test_from_a_file_to_plants_and_back(client: TestClient) -> None:
    p = upload(client)
    assert p["proposal"] == {"name": "site", "lat": "lat", "lon": "lon", "carrier": "carrier", "mw": "mw"} == {k: v for k, v in p["plan"]["mapping"].items() if v}
    before = model_store.load_full_model("default")
    seen = post(client, "preview", p, stated(p)).json()
    assert seen["canApply"] and seen["totals"] | {"rows": 0} == {"places": 2, "cells": 0, "givenMw": 990, "attachedMw": 990, "leftOutMw": 0, "plants": 11, "buses": 2, "busesTakingPart": 2, "rows": 0, "hourlyColumns": 0}
    assert [(g["bus"], g["mw"], g["plants"]) for g in seen["groups"]] == [("north", 950, 10), ("south", 40, 1)]
    assert seen["problems"] == [{"row": 4, "name": "bad", "reason": "the latitude is blank"}]
    assert [x["buses"] for x in seen["map"]["points"]] == [["north"], ["south"]]
    assert "do not change the result of a linear run" in " ".join(seen["notes"])
    assert model_store.load_full_model("default") == before  # a preview changes nothing

    done = post(client, "apply", p, stated(p)).json()
    assert done["added"] == {"generators": 11}
    after = model_store.load_full_model("default")
    assert [g["p_nom_max"] for g in after["generators"][1:]] == [100] * 9 + [50, 40] and "p_max_pu" in after["generators"][1]
    [there] = client.get("/api/siting/potentials").json()["applied"]
    assert (there["application"], there["mw"], there["pieces"]) == (done["applied"], 990, 11)

    # The same potential again: refused, also as another upload with another name and order. Replace or add says what is meant.
    q = upload(client, b"id,longitude,latitude,technology,capacity\nx,129.1,35.2,solar,40\ny,127.0,37.4,solar,950\n", "other.csv")
    again = post(client, "preview", q, stated(q)).json()
    assert not again["canApply"] and "is in the model already" in again["blocked"][0]
    assert post(client, "apply", q, stated(q)).status_code == 409 and post(client, "apply", p).status_code == 409
    assert len(model_store.load_full_model("default")["generators"]) == 12
    new = post(client, "apply", q, stated(q, cut={}), ifApplied="replace").json()
    assert new["replaced"] == [done["applied"]] and len(model_store.load_full_model("default")["generators"]) == 3
    post(client, "apply", q, None, ifApplied="add")  # the plan is kept in the project
    names = [g["name"] for g in model_store.load_full_model("default")["generators"]]
    assert len(set(names)) == len(names) == 5

    # Undo is that of any other edit; taking out is an edit too.
    entries = client.get("/api/session/journal").json()["entries"]
    assert client.post(f"/api/session/journal/{entries[0]['id']}/undo").status_code == 200
    assert len(model_store.load_full_model("default")["generators"]) == 3
    gone = client.post("/api/siting/remove", json={"applications": [new["applied"]]}).json()
    assert gone["removed"] == {"generators": 2} and model_store.load_full_model("default")["generators"] == before["generators"]
    assert client.post("/api/siting/remove", json={"applications": ["nothing"]}).status_code == 422
    assert client.post(f"/api/session/journal/{gone['journalEntry']}/undo").status_code == 200
    assert len(client.get("/api/siting/potentials").json()["applied"]) == 1


def test_an_applied_potential_solves_and_its_result_is_counted(client: TestClient) -> None:
    from backend.run.engine.results import run_pypsa

    p = upload(client)
    post(client, "apply", p, stated(p))
    result = run_pypsa(model_store.load_full_model("default"), {"carbonPrice": 0.0, "discountRate": 0.05}, {})
    assert {e["name"] for e in result["expansionResults"]} >= {"siting_solar_north_1", "siting_solar_south_1"}


def test_existing_plants_and_market_projects(client: TestClient) -> None:
    p = upload(client)
    post(client, "apply", p, stated(p, entry={"way": "existing", "terms": {}}))
    added = model_store.load_full_model("default")["generators"][1:]
    assert sum(g["p_nom"] for g in added) == 990 and not any(g["p_nom_extendable"] for g in added)
    market = {"way": "market", "terms": {"solar": {**TERMS["solar"], "fixedCost": 10, "marginalCost": 0, "leadYears": 1, "finance": "plain"}}}
    seen = post(client, "preview", p, stated(p, entry=market, standing={"mode": "none"}), ifApplied="replace").json()
    assert seen["canApply"] and seen["limits"] == [{"kind": "total", "applies_to": "solar", "bus": b, "mw": mw, "stands": 0} for b, mw in (("north", 950), ("south", 40))]
    post(client, "apply", p, stated(p, entry=market, standing={"mode": "none"}), ifApplied="replace")
    model = model_store.load_full_model("default")
    assert len(model["generators"]) == 1 and len(model[entry.PROJECTS]) == 11 and [r["mw"] for r in model[entry.LIMITS]] == [950, 40]


def test_what_is_missing_stops_the_adding_and_not_the_preview(client: TestClient) -> None:
    p = upload(client)
    seen = post(client, "preview", p, stated(p, entry={"way": "market"})).json()
    assert not seen["canApply"] and len(seen["missing"]) == 6 and seen["totals"]["attachedMw"] == 990
    r = post(client, "apply", p, stated(p, entry={"way": "market"}))
    assert r.status_code == 422 and "The fixed cost" in r.json()["detail"]
    assert post(client, "preview", p, stated(p, mapping={"mw": "nope"})).status_code == 422
    assert post(client, "preview", {"id": "sp_gone"}).status_code == 404
    assert client.post("/api/siting/potentials", files={"file": ("x.pdf", b"x")}).status_code == 422
    client.put("/api/session/app-state", json={"sessionId": "default", "state": {"project_ragnarok_settings": json.dumps({"limits": {"limitUploadMb": 1}})}, "replace": False})
    assert client.post("/api/siting/potentials", files={"file": ("x.csv", b"a" * 1_100_000)}).status_code == 413


def test_areas_are_drawn_with_their_bus(client: TestClient) -> None:
    ring = [[126, 35], [130, 35], [130, 38], [126, 38], [126, 35]]
    data = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"carrier": "solar", "mw": 100}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}
    p = upload(client, json.dumps(data).encode(), "area.geojson")
    seen = post(client, "preview", p, stated(p)).json()
    assert sum(g["mw"] for g in seen["groups"]) == pytest.approx(100) and {a["bus"] for a in seen["map"]["areas"]} == {"north", "south"}
    near = post(client, "preview", p, stated(p, sharing={"method": "nearest", "maxDistanceKm": 50})).json()
    assert near["totals"]["attachedMw"] + near["totals"]["leftOutMw"] == pytest.approx(100) and near["leftOutByReason"][0]["reason"] == "further than 50 km from its bus"
    assert None in {a["bus"] for a in near["map"]["areas"]}


def test_a_project_with_the_settings_of_the_old_siting_opens(client: TestClient) -> None:
    old = {"ui:siting:bbox": "[126,34,130,38]", "ui:siting:gridPoints": "25", "ui:siting:siteCapacityMw": "100", "ui:siting:plan:sp_x": '{"of": "another version"}'}
    client.put("/api/session/app-state", json={"sessionId": "default", "state": old, "replace": False})
    p = upload(client)
    assert client.get(f"/api/siting/potentials/{p['id']}").status_code == 200
    from backend.component.renewables.siting import store

    assert store.stored_plan("default", "sp_x") is None


# ── availability ───────────────────────────────────────────────────────────────
def test_hourly_series_reach_the_model(client: TestClient) -> None:
    p = upload(client)
    series = pd.DataFrame({"time": HOURS, "W1": [0, 0.5, 1, 0.5], "E1": [0.1] * 4}).to_csv(index=False).encode()
    url = f"/api/siting/potentials/{p['id']}/availability"
    assert client.post(url, files={"file": ("a.csv", series.replace(b"0.1", b"55"))}).status_code == 422
    assert client.post(url, files={"file": ("a.csv", series)}, data={"timezone": "UTC"}).json()["availability"]["series"] == 2
    post(client, "apply", p, stated(p, cut={}, availability={}))
    rows = model_store.load_full_model("default")["generators-p_max_pu"]
    np.testing.assert_allclose([r["siting_solar_north_1"] for r in rows], [0, 0.5, 1, 0.5])
    assert client.delete(url).json()["availability"] is None


@pytest.fixture()
def sky(monkeypatch: pytest.MonkeyPatch) -> list[tuple[float, float]]:
    asked: list[tuple[float, float]] = []

    async def fetch(_http: Any, lat: float, lon: float, *_: Any) -> dict[str, Any]:
        asked.append((lat, lon))
        return {"time": [str(t) for t in HOURS], "ghi": [0.0, 500.0, 1000.0, 0.0], "wind_ms": [3.0] * 4}

    monkeypatch.setattr(weather, "fetch_point", fetch)
    return asked


def test_the_weather_fills_only_what_the_file_does_not_have(client: TestClient, sky: list[Any]) -> None:
    p = upload(client)
    series = pd.DataFrame({"time": HOURS, "W1": [1.0] * 4}).to_csv(index=False).encode()
    client.post(f"/api/siting/potentials/{p['id']}/availability", files={"file": ("a.csv", series)}, data={"timezone": "UTC"})
    plan = stated(p, cut={}, availability={}, weather={"source": "open-meteo", "dateFrom": "2030-01-01", "dateTo": "2030-01-01", "kinds": {"solar": "solar"}})
    assert "performance ratio" in post(client, "weather", p, plan).json()["detail"]
    plan["weather"]["performanceRatio"] = 0.8
    got = post(client, "weather", p, plan).json()["weather"]
    assert got["filled"] == ["E1"] and sky == [(35.2, 129.1)]
    post(client, "apply", p, plan)
    rows = model_store.load_full_model("default")["generators-p_max_pu"]
    np.testing.assert_allclose([r["siting_solar_south_1"] for r in rows], [0, 0.4, 0.8, 0])
    np.testing.assert_allclose([r["siting_solar_north_1"] for r in rows], 1)


def test_the_zone_of_a_series_and_what_its_gaps_take_are_asked_for(client: TestClient) -> None:
    p = upload(client)
    url, series = f"/api/siting/potentials/{p['id']}/availability", pd.DataFrame({"time": HOURS, "W1": [1.0, None, 0.5, 0.5], "E1": 0.5}).to_csv(index=False).encode()
    r = client.post(url, files={"file": ("a.csv", series)})
    assert r.status_code == 422 and "time zone is missing" in r.json()["detail"]
    client.post(url, files={"file": ("a.csv", series)}, data={"timezone": "UTC"})
    missing = post(client, "preview", p, stated(p, cut={}, availability={})).json()["missing"]
    assert any("availability.fill = other_year, between or none" in m for m in missing)
    assert post(client, "preview", p, stated(p, cut={}, availability={"fill": "between"})).json()["missing"] == []


def test_wind_from_the_weather_takes_the_turbine_of_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fetch(_http: Any, *_at: Any) -> dict[str, Any]:
        return {"time": ["2030-01-01T00:00", "2030-01-01T01:00", "2030-01-01T02:00"], "wind_ms": [2.0, 12.0, 30.0]}

    monkeypatch.setattr(weather, "fetch_point", fetch)
    monkeypatch.setattr(weather.limits, "of_session", lambda *_: None)
    places = [Place(row=0, name="w", carrier="wind", mw=1.0, lat=37.0, lon=127.0)]
    rule = {"source": "open-meteo", "dateFrom": "2030-01-01", "dateTo": "2030-01-01", "kinds": {"wind": "wind"}}
    with pytest.raises(PotentialError, match=r"cut-in .*weather.cutIn.*rated .*weather.ratedSpeed.*cut-out .*weather.cutOut.*Siting"):
        asyncio.run(weather.fill(places, Weather(**rule), "s"))
    frame, _, _ = asyncio.run(weather.fill(places, Weather(**rule, cutIn=3, ratedSpeed=12, cutOut=25), "s"))
    assert frame["0"].tolist() == [0.0, 1.0, 0.0]


def test_a_grid_of_weather_and_the_limit_on_its_points(client: TestClient, sky: list[Any]) -> None:
    p = upload(client)
    plan = stated(p, weather={"source": "open-meteo", "dateFrom": "2030-01-01", "dateTo": "2030-01-01", "kinds": {"solar": "solar"}, "performanceRatio": 1, "gridPoints": 4})
    post(client, "weather", p, plan)
    assert sorted(sky) == [(35.75, 128.575), (36.85, 127.525)]  # the middles of a 2 x 2 grid over the places; only the nearest of each place are asked
    client.put("/api/session/app-state", json={"sessionId": "default", "state": {"project_ragnarok_settings": json.dumps({"limits": {"limitSitingCandidates": 1}})}, "replace": False})
    said = post(client, "weather", p, plan).json()["weather"]["notes"]
    assert any("limitSitingCandidates" in n for n in said)
    plan["weather"]["gridPoints"] = None
    r = post(client, "weather", p, plan)
    assert r.status_code == 422 and "limitSitingCandidates" in r.json()["detail"]


# ── Screening ──────────────────────────────────────────────────────────────────
def dataset(client: TestClient) -> str:
    index = pd.date_range("2030-01-01", periods=48, freq="h")
    series = pd.DataFrame({"time": index, "S1": np.tile(np.arange(24) / 23, 2), "S2": 0.5}).to_csv(index=False).encode()
    sites = b"name,lat,lon,technology,region,capacity_mw\nS1,37.4,127.1,solar,N,80\nS2,35.3,129.0,wind,S,\n"
    r = client.post("/api/screening/datasets", files={"file": ("s.csv", series), "sitesFile": ("t.csv", sites)}, data={"layout": "wide", "name": "history", "timezone": "UTC", "defaultUnit": "cf"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_screening_hands_its_sites_to_siting(client: TestClient) -> None:
    ds = dataset(client)
    p = client.post("/api/siting/potentials/from-screening", json={"datasetId": ds, "sites": ["S1", "S2"]}).json()
    assert p["plan"]["mapping"]["mw"] == "mw" and p["availability"]["series"] == 2
    seen = post(client, "preview", p, {**p["plan"], "sharing": {"method": "nearest"}, "entry": {"way": "existing"}}).json()
    assert [(g["bus"], g["carrier"], g["mw"]) for g in seen["groups"]] == [("north", "solar", 80)]
    assert seen["problems"] == [{"row": 3, "name": "S2", "reason": "the capacity is blank"}]  # no size is made up
    p = client.post("/api/siting/potentials/from-screening", json={"datasetId": ds, "sites": ["S1", "S2"], "mw": {"S2": 30}}).json()
    post(client, "apply", p, {**p["plan"], "sharing": {"method": "nearest"}, "entry": {"way": "existing"}})
    model = model_store.load_full_model("default")
    assert [(g["bus"], g["carrier"], g["p_nom"]) for g in model["generators"][1:]] == [("north", "solar", 80), ("south", "wind", 30)]
    np.testing.assert_allclose([r["siting_solar_north_1"] for r in model["generators-p_max_pu"]], np.arange(4) / 23, atol=1e-6)
    assert client.post("/api/siting/potentials/from-screening", json={"datasetId": ds, "sites": ["ghost"]}).status_code == 422
    assert client.post("/api/screening/promote", json={}).status_code in (404, 405)


# ── MCP ────────────────────────────────────────────────────────────────────────
@pytest.fixture()
def mcp_on(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The MCP client on this app instead of a server."""
    mcp = RagnarokClient(Config(api_base="http://test", session_id="default", timeout=60))

    async def request(method: str, path: str, **kw: Any) -> Any:
        kw.pop("timeout", None)
        r = client.request(method, path, **{k: v for k, v in kw.items() if v is not None})
        assert r.status_code < 400, r.text
        return r.json()

    monkeypatch.setattr(mcp, "_request", request)
    monkeypatch.setattr(server, "_client", mcp)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    return client


def test_an_agent_goes_from_a_file_to_plants(mcp_on: TestClient, tmp_path: Path, sky: list[Any]) -> None:
    def call(fn: Any, *args: Any, **kw: Any) -> Any:
        first = asyncio.run(fn(*args, **kw))
        assert first["status"] == "preview", first
        return asyncio.run(fn(*args, **kw, confirm=True))

    (tmp_path / "sites.csv").write_bytes(CSV)
    p = call(tools.upload_siting_potential, str(tmp_path / "sites.csv"))
    assert asyncio.run(tools.get_siting_potential(p["id"]))["columns"] == ["site", "lat", "lon", "carrier", "mw"]
    seen = asyncio.run(tools.set_siting_plan(p["id"], {"sharing": {"method": "nearest"}, "entry": {"way": "existing"},
                                                       "weather": {"source": "open-meteo", "dateFrom": "2030-01-01", "dateTo": "2030-01-01", "kinds": {"solar": "solar"}, "performanceRatio": 1}}))
    assert "availability" in seen["missing"][0] and "map" not in seen and "plants" not in seen
    assert len(call(tools.fill_siting_availability, p["id"])["weather"]["filled"]) == 2
    seen = asyncio.run(tools.set_siting_plan(p["id"], {"cut": {"sizeMw": {"solar": 500}}}, include_plants=True))
    assert seen["canApply"] and [x["mw"] for x in seen["plants"]] == [500, 450, 40]
    done = call(tools.apply_siting_potential, p["id"])
    assert done["added"] == {"generators": 3}
    [there] = asyncio.run(tools.list_siting_potentials())["applied"]
    assert call(tools.remove_siting_plants, [there["application"]])["removed"] == {"generators": 3}
    assert asyncio.run(tools.set_siting_plan(p["id"], {"cut": {"sizeMw": None}}))["totals"]["plants"] == 2
    call(tools.set_siting_availability, p["id"], text="time,W1,E1\n2030-01-01 00:00,1,1\n", timezone="UTC")
    call(tools.set_siting_availability, p["id"], clear="availability")
    call(tools.delete_siting_potential, p["id"])
    assert asyncio.run(tools.list_siting_potentials()) == {"potentials": [], "applied": []}
    made = call(screening_tools.promote_siting_sites, dataset(mcp_on), ["S1"], mw={"S1": 12})
    assert asyncio.run(tools.preview_siting_potential(made["id"]))["totals"]["givenMw"] == 12


# ── maps in several files, and rasters ─────────────────────────────────────────
SQUARES = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"carrier": "solar", "mw": 60}, "geometry": {
    "type": "Polygon", "coordinates": [[[127, 37.4], [127.1, 37.4], [127.1, 37.5], [127, 37.5], [127, 37.4]]]}}]}


def test_the_parts_of_a_shapefile_in_one_upload(client: TestClient, tmp_path: Path) -> None:
    import geopandas

    geopandas.GeoDataFrame.from_features(SQUARES, crs=4326).to_file(tmp_path / "land.shp")
    parts = sorted(tmp_path.glob("land.*"))
    p = client.post("/api/siting/potentials", files=[("file", (f.name, f.read_bytes())) for f in parts]).json()
    assert (p["kind"], p["name"], p["crs"], p["plan"]["mapping"]["mw"]) == ("map", "land", "EPSG:4326", "mw")
    assert [(g["bus"], g["mw"]) for g in post(client, "preview", p, stated(p)).json()["groups"]] == [("north", 60)]
    lone = client.post("/api/siting/potentials", files=[("file", (f.name, f.read_bytes())) for f in parts if f.suffix == ".shp"])
    assert lone.status_code == 422 and "Choose the .shp, .shx, .dbf and .prj together" in lone.json()["detail"]
    assert len(client.get("/api/siting/potentials").json()["potentials"]) == 1  # what cannot be read is not kept


def tif(path: Path, value: Any) -> Path:
    import rasterio
    from rasterio.transform import from_origin

    a = np.broadcast_to(np.asarray(value, "f8"), (4, 10)).copy()
    with rasterio.open(path, "w", driver="GTiff", width=10, height=4, count=1, dtype="float64", crs=4326, transform=from_origin(127, 37.5, 0.01, 0.01)) as out:
        out.write(a, 1)
    return path


@pytest.mark.parametrize("way", ["expansion", "existing", "market"])
def test_a_raster_with_a_second_one_to_plants_and_back(client: TestClient, tmp_path: Path, way: str) -> None:
    pytest.importorskip("rasterio")
    p = client.post("/api/siting/potentials", files={"file": ("mw.tif", tif(tmp_path / "mw.tif", 5).read_bytes())}).json()
    assert (p["kind"], p["raster"]["width"], p["raster"]["height"], p["raster"]["bands"], p["crs"]) == ("raster", 10, 4, ["Band 1"], "EPSG:4326")
    p = client.post(f"/api/siting/potentials/{p['id']}/files", files={"file": ("cf.tif", tif(tmp_path / "cf.tif", [0.1] * 5 + [0.3] * 5).read_bytes())}).json()
    assert p["layers"] == ["mw", "cf"] and p["plan"]["mapping"]["layer"] == "mw" and p["kind"] == "raster"
    plan = stated(p, mapping={"layer": "mw", "carrierValue": "solar"}, raster={"holds": "mw", "second": "availability", "secondLayer": "cf"}, cut={"sizeMw": {"solar": 80}}, availability={},
                  entry={"way": way, "discountRate": 0.05, "terms": {"solar": {**TERMS["solar"], "fixedCost": 0, "marginalCost": 0, "leadYears": 1, "finance": "f"}}})
    seen = post(client, "preview", p, plan).json()
    assert seen["canApply"] and (seen["totals"]["cells"], seen["totals"]["givenMw"]) == (40, pytest.approx(200))
    assert [(round(x["mw"], 6), round(x["availability"], 6)) for x in seen["plants"]] == [(80, 0.3), (80, 0.15), (40, 0.1)]
    assert [a["bus"] for a in seen["map"]["areas"]] == ["north"] and seen["map"]["points"] == []
    before = model_store.load_full_model("default")
    done = post(client, "apply", p, plan).json()
    assert done["attachedMw"] == pytest.approx(200) and post(client, "apply", p, plan).status_code == 409
    q = client.post("/api/siting/potentials", files={"file": ("same.tif", (tmp_path / "mw.tif").read_bytes())}).json()
    assert post(client, "preview", q, {**plan, "mapping": {"carrierValue": "solar"}, "raster": {"holds": "mw"}}).json()["alreadyApplied"]
    assert client.post(f"/api/session/journal/{done['journalEntry']}/undo", params={"session_id": "default"}).status_code == 200
    after = model_store.load_full_model("default")
    assert after["generators"] == before["generators"] and not after.get(entry.PROJECTS) and not after.get(entry.RECORD)


def test_a_raster_by_mcp(tmp_path: Path, mcp_on: TestClient) -> None:
    pytest.importorskip("rasterio")
    a, b = tif(tmp_path / "mw.tif", 0.5), tif(tmp_path / "grade.tif", [1] * 5 + [2] * 5)
    p = asyncio.run(tools.upload_siting_potential(paths=[str(a)], confirm=True))
    assert "confirm" in json.dumps(asyncio.run(tools.add_siting_files(p["id"], [str(b)])))
    p = asyncio.run(tools.add_siting_files(p["id"], [str(b)], confirm=True))
    seen = asyncio.run(tools.set_siting_plan(p["id"], {"mapping": {"carrierValue": "solar"}, "raster": {"holds": "share", "mwPerKm2": 10, "second": "class", "secondLayer": "grade"},
                                                       "sharing": {"method": "nearest"}, "cut": {"byClass": True}, "availability": {"missing": "flat", "flat": {"solar": 0.2}}, "entry": {"way": "existing"}}, include_plants=True))
    assert seen["canApply"] and [x["class"] for x in seen["plants"]] == ["1", "2"]
    assert seen["totals"]["attachedMw"] == pytest.approx(0.5 * 10 * 40 * 0.98163, rel=1e-4)  # 0.01 degrees at 37.48 north are 1.10985 km by 0.88447 km
