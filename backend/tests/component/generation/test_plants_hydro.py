"""Hydro cascade against hand-calculated cases (two dams in a line, with and without travel time) and the water balance.

Case: 1 kWh/m3 at both dams, 1 m3/s = 3.6 thousand m3/h. Upper: inflow 10 m3/s = 36 thousand m3/h -> 36 MW; lower has no own inflow.
"""
from __future__ import annotations

import asyncio

import httpx
import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from numpy.testing import assert_allclose

from backend.app import main
from backend.app.session import session_store
from backend.results.results.history import run_store
from backend.app.composites import catalog
from backend.app.composites import registry
from backend.app.composites.results import plant_results
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.app import composites as plants_tools
from backend.run.engine.results import run_pypsa

from backend.tests._plants_fixtures import SCENARIO, add_plant, bundle, grid, series

RTOL, ATOL = 1e-6, 1e-5


def _case(delay: int = 0, before: float | None = None, inflow=10.0):
    base = grid(8, load_mw=100.0)
    base["generators"] = [{"name": "gas", "bus": "grid", "p_nom": 500, "marginal_cost": 50.0}]
    upper = {"name": "upper", "downstream": "lower", "turbineMw": 50, "energyPerWaterKwhM3": 1.0, "inflowM3s": inflow, "travelTimeH": delay, "releaseBeforeM3s": before}
    return add_plant(base, "hydro_cascade", {"plantId": "c", "dams": [upper, {"name": "lower", "turbineMw": 50, "energyPerWaterKwhM3": 1.0}]})


@pytest.mark.parametrize(("delay", "before", "head"), [(0, None, 36.0), (3, None, 0.0), (3, 5.0, 18.0)])
@pytest.mark.parametrize("rolling", [False, True])
def test_two_run_of_river_dams_in_a_line(delay: int, before: float | None, head: float, rolling: bool) -> None:
    model, _ = _case(delay, before)
    options = {"rollingConfig": {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 2}} if rolling else {}
    res = run_pypsa(model, SCENARIO, options)
    assert_allclose(series(res, "links-p0", "c_upper_turbine"), np.full(8, 36.0), rtol=RTOL, atol=ATOL)
    want = np.full(8, 36.0)
    want[:delay] = head
    assert_allclose(series(res, "links-p0", "c_lower_turbine"), want, rtol=RTOL, atol=ATOL)
    assert_allclose(-np.array(series(res, "links-p1", "c_upper_river")), want, rtol=RTOL, atol=ATOL)


def test_series_is_stored_once_and_survives_edit_and_remove() -> None:
    model, _ = _case(inflow=[float(i) for i in range(8)])
    change = catalog.edit_plant(model, "c", {"dams": {"upper": {"turbineMw": 40}}})
    edited = registry.apply_change(model, change)
    assert_allclose([r["c_upper_inflow"] for r in edited["generators-p_set"]], np.arange(8) * 3.6, rtol=1e-12)
    assert next(r for r in edited["links"] if r["name"] == "c_upper_turbine")["p_nom"] == pytest.approx(40.0)
    gone = registry.apply_change(edited, registry.delete_change(edited, "c"))
    assert [g["name"] for g in gone["generators"]] == ["gas"] and not gone.get("generators-p_set") and not gone["links"]


def _one_dam(**dam) -> dict:
    """One dam (1 kWh/m3, inflow 10 m3/s = 36 thousand m3/h) and gas at 10 for four hours, then 50: water is worth more in the last four."""
    base = grid(8, load_mw=100.0)
    base["generators"] = [{"name": "gas", "bus": "grid", "p_nom": 500, "marginal_cost": 50.0}]
    base["generators-marginal_cost"] = [{"snapshot": s["snapshot"], "gas": 10.0 if t < 4 else 50.0} for t, s in enumerate(base["snapshots"])]
    spec = {"name": "top", "turbineMw": 72, "energyPerWaterKwhM3": 1.0, "inflowM3s": 10.0, **dam}
    return add_plant(base, "hydro_cascade", {"plantId": "c", "dams": [spec]})[0]


@pytest.mark.parametrize(("dam", "early", "late"), [
    ({"reservoirM3": 1e6}, 0.0, 288.0),                                # 8 h x 36 all turbined in the dear hours: 4 x 72
    ({"reservoirM3": 1e5}, 44.0, 244.0),                               # only 100 of the first 144 can be kept
    ({"reservoirM3": 1e6, "endVolumeM3": 1e5}, 0.0, 188.0),            # 100 thousand m3 must still be there at the end
    ({"reservoirM3": 1e6, "startVolumeM3": 5e4, "endVolumeM3": 5e4}, 0.0, 288.0),
    ({"reservoirM3": 1e6, "startVolumeM3": 5e4}, 50.0, 288.0),         # a blank end volume is free, in a rolling run too
    ({"reservoirM3": 1e6, "minReleaseM3s": 5.0}, 72.0, 216.0),         # 18 thousand m3/h in each cheap hour
    ({"reservoirM3": 1e6, "maxReleaseM3s": 15.0}, 72.0, 216.0),        # 54 at most in each dear hour, the rest earlier
])
@pytest.mark.parametrize("rolling", [False, True])
def test_reservoir_moves_water_to_the_dear_hours(dam: dict, early: float, late: float, rolling: bool) -> None:
    model = _one_dam(**dam)
    if rolling:
        options = {"rollingConfig": {"enabled": True, "horizonSnapshots": 8, "overlapSnapshots": 4}}
    else:
        options = {}
    turbined = np.array(series(run_pypsa(model, SCENARIO, options), "links-p0", "c_top_turbine"))
    assert_allclose([turbined[:4].sum(), turbined[4:].sum()], [early, late], rtol=RTOL, atol=1e-4)


def test_run_of_river_dam_spills_what_the_turbine_cannot_take() -> None:
    model, _ = add_plant(_gas(), "hydro_cascade", {"plantId": "c", "dams": [
        {"name": "top", "turbineMw": 36, "energyPerWaterKwhM3": 1.0, "inflowM3s": [0, 5, 10, 15, 20, 5, 0, 10]}]})
    res = run_pypsa(model, SCENARIO, {})
    assert not model.get("stores")
    assert_allclose(series(res, "links-p0", "c_top_turbine"), [0, 18, 36, 36, 36, 18, 0, 36], rtol=RTOL, atol=ATOL)
    assert_allclose(series(res, "links-p0", "c_top_spill"), [0, 0, 0, 18, 36, 0, 0, 0], rtol=RTOL, atol=ATOL)


def _gas() -> dict:
    base = grid(8, load_mw=200.0)
    base["generators"] = [{"name": "gas", "bus": "grid", "p_nom": 500, "marginal_cost": 50.0}]
    return base


def _tributary() -> dict:
    """main (10 m3/s, 2 h) and side (5 m3/s, 1 h) meet at join; join (reservoir) runs into low without travel time."""
    dam = {"turbineMw": 100, "energyPerWaterKwhM3": 1.0}
    return add_plant(_gas(), "hydro_cascade", {"plantId": "c", "dams": [
        {**dam, "name": "main", "downstream": "join", "inflowM3s": 10.0, "travelTimeH": 2, "releaseBeforeM3s": 2.0},
        {**dam, "name": "side", "downstream": "join", "inflowM3s": 5.0, "travelTimeH": 1},
        {**dam, "name": "join", "downstream": "low", "reservoirM3": 1e6, "startVolumeM3": 1e5, "endVolumeM3": 4e4},
        {**dam, "name": "low", "energyPerWaterKwhM3": None, "headM": 100.0, "efficiency": 0.9, "turbineMw": 30, "inflowM3s": 1.0}]})[0]


@pytest.mark.parametrize("rolling", [False, True])
def test_tributary_joins_and_the_water_balance_closes_at_every_dam(rolling: bool) -> None:
    model = _tributary()
    options = {"rollingConfig": {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 1}} if rolling else {}
    res = run_pypsa(model, SCENARIO, options)
    arrivals = -np.array(series(res, "links-p1", "c_main_river")) - np.array(series(res, "links-p1", "c_side_river"))
    assert_allclose(arrivals, [7.2, 25.2, 54, 54, 54, 54, 54, 54], rtol=RTOL, atol=ATOL)

    plant = plant_results(bundle(model, res, options), plant_id="c")["plants"][0]
    dams = {d["name"]: d for d in plant["dams"]}
    for d in dams.values():
        assert_allclose(d["inflowM3"] + d["arrivalsM3"], d["turbinedM3"] + d["spilledM3"] + d["storageChangeM3"], rtol=1e-6, atol=0.1)
        assert_allclose(d["balanceErrorM3"], 0.0, atol=0.1)
    join, low = dams["join"], dams["low"]
    assert_allclose([join["arrivalsM3"], join["startVolumeM3"], join["inflowM3"]], [356_400, 100_000, 0], rtol=1e-6, atol=0.1)
    assert join["endVolumeM3"] >= 40_000 - 0.1
    assert_allclose([dams["main"]["underWayAtEndM3"], dams["side"]["underWayAtEndM3"], low["underWayAtEndM3"]], [72_000, 18_000, 0], rtol=1e-6, atol=0.1)
    assert_allclose(low["arrivalsM3"], join["turbinedM3"] + join["spilledM3"], rtol=1e-6)
    # k = rho g H eta = 1000 * 9.80665 * 100 * 0.9 J/m3 = 0.2451663 kWh/m3
    assert_allclose(low["generationMwh"], low["turbinedM3"] * 0.2451663e-3, rtol=1e-6)
    assert_allclose(plant["generationMwh"], sum(d["generationMwh"] for d in dams.values()), rtol=1e-9)
    assert plant["capacityMwEl"] == pytest.approx(330.0)


def test_water_value_is_the_gas_price_times_the_energy_in_the_water() -> None:
    model = _one_dam(reservoirM3=1e6, startVolumeM3=1e5, turbineMw=1000)
    model["loads"][0]["p_set"] = 2000.0
    model["generators"][0]["p_nom"] = 3000.0
    plant = plant_results(bundle(model, run_pypsa(model, SCENARIO, {})))["plants"][0]
    assert_allclose(plant["dams"][0]["waterValuePerM3"], 50.0 * 1e-3, rtol=1e-6)        # 1 m3 = 1 kWh sold at 50 per MWh


def test_a_turbine_is_not_read_as_a_battery_loss_in_a_rolling_run() -> None:
    from backend.run.engine import rolling
    from backend.run.engine.network import build_network

    model = _one_dam(reservoirM3=1e6, startVolumeM3=1e5, energyPerWaterKwhM3=0.2)
    network = build_network(model, SCENARIO, {})[0]
    assert rolling._discharge_efficiency(network) == 1.0
    assert rolling.terminal_soc_targets(network) == {"StorageUnit": {}, "Store": {}}


def test_a_wrong_cascade_is_refused_with_the_dam_named() -> None:
    def build(*dams: dict) -> None:
        catalog.build_plant("hydro_cascade", {"plantId": "c", "bus": "grid", "dams": list(dams)}, _gas())

    ok = {"name": "a", "turbineMw": 1, "energyPerWaterKwhM3": 1.0}
    for dams, words in [
        ([], "at least one dam"), ([{**ok, "downstream": "x"}], "downstream"), ([{**ok, "turbineMw": None}], "turbine capacity"),
        ([{**ok, "downstream": "b"}, {**ok, "name": "b", "downstream": "a"}], "circle"), ([ok, ok], "different"),
        ([{**ok, "headM": 10}], "not both"), ([{**ok, "energyPerWaterKwhM3": None}], "headM"), ([{**ok, "travelTimeH": 1.5}], "whole number"),
        ([{**ok, "reservoirM3": 5, "startVolumeM3": 6}], "above the reservoir"), ([{**ok, "inflowM3s": [1, 2]}], "snapshots"),
    ]:
        with pytest.raises(ValueError, match=words):
            build(*dams)


def test_uneven_steps_with_a_travel_time_are_refused_and_fine_without() -> None:
    for delay, fails in ((3, True), (0, False)):
        model, _ = _case(delay)
        for t, row in enumerate(model["snapshots"]):
            row.update({k: 1.0 if t < 4 else 2.0 for k in ("objective", "stores", "generators")})
        if fails:
            with pytest.raises(HTTPException) as err:
                run_pypsa(model, SCENARIO, {})
            assert err.value.status_code == 400
        else:
            assert_allclose(series(run_pypsa(model, SCENARIO, {}), "links-p0", "c_lower_turbine"), np.full(8, 36.0), rtol=RTOL, atol=ATOL)


def test_travel_time_is_rounded_up_to_whole_steps() -> None:
    model, _ = _case(3, 5.0)                                                  # 3 h on a 2 h step = 2 steps = 4 h
    for row in model["snapshots"]:
        row.update({k: 2.0 for k in ("objective", "stores", "generators")})
    res = run_pypsa(model, SCENARIO, {})
    assert_allclose(series(res, "links-p0", "c_lower_turbine"), [18, 18, 36, 36, 36, 36, 36, 36], rtol=RTOL, atol=ATOL)
    upper = plant_results(bundle(model, res))["plants"][0]["dams"][0]
    assert_allclose([upper["underWayAtEndM3"], upper["balanceErrorM3"]], [4 * 36_000, 0.0], rtol=1e-6, atol=0.1)


def test_no_load_shedding_on_water_buses() -> None:
    model = _tributary()
    res = run_pypsa(model, SCENARIO, {"enableLoadShedding": True})
    names = {k for rows in res["outputs"]["series"].values() for r in rows[:1] for k in r}
    assert not [n for n in names if "shed" in n.lower() and "c_" in n]


def test_cascade_through_the_session_and_mcp(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path / "data"))
    api, sid = TestClient(main.app), "hydro-mcp"
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://test", session_id=sid, timeout=60.0), transport=httpx.ASGITransport(app=main.app)))
    base = _gas()
    base["generators-p_max_pu"] = [{"snapshot": s["snapshot"], "gas": 1.0} for s in base["snapshots"]]
    base["river_flow"] = [{"snapshot": s["snapshot"], "q": float(t)} for t, s in enumerate(base["snapshots"])]
    assert api.post("/api/session/model", json={"model": base, "sessionId": sid}).status_code == 200

    def sheet(name: str) -> list[dict]:
        got = api.get(f"/api/session/sheet/{name}", params={"session_id": sid})
        return [] if got.status_code == 404 else got.json()["rows"]

    types = asyncio.run(plants_tools.list_plant_types())["types"]
    fields = {f["key"]: f for f in next(t for t in types if t["id"] == "hydro_cascade")["fields"]}
    assert {"turbineMw", "inflowM3s", "travelTimeH", "releaseBeforeM3s"} <= {c["key"] for c in fields["dams"]["columns"]}

    dam = {"turbineMw": 50, "energyPerWaterKwhM3": 1.0}
    spec = {"plantId": "c", "bus": "grid", "dams": [{**dam, "name": "up", "downstream": "low", "travelTimeH": 2, "inflowM3s": list(range(8))}, {**dam, "name": "low"}]}
    asyncio.run(plants_tools.add_plant("hydro_cascade", spec, confirm=True))
    assert_allclose([r["c_up_inflow"] for r in sheet("generators-p_set")], np.arange(8) * 3.6, rtol=1e-9)
    asyncio.run(plants_tools.edit_plant("c", {"dams": {"up": {"reservoirM3": 1e5}, "side": {**dam, "downstream": "low", "inflowM3s": 2.0}}}, confirm=True))
    assert {"c_up_reservoir"} == {r["name"] for r in sheet("stores")} and "c_side_turbine" in {r["name"] for r in sheet("links")}
    assert_allclose([r["c_up_inflow"] for r in sheet("generators-p_set")], np.arange(8) * 3.6, rtol=1e-9)      # the series outlives the edit
    assert api.post("/api/build/plant/place", json={"sessionId": sid, "fromPlant": "c", "buses": ["grid"]}).status_code == 400
    # The browser sends its static sheets only: the stored series and a named column are read from the session.
    static = {name: sheet(name) for name in ("buses", "carriers", "generators", "links", "stores", "snapshots", "RAGNAROK_PLANTS")}
    stored = [{**dam, "name": "up", "downstream": "low", "inflowM3s": {"stored": "c_up_inflow"}}, {**dam, "name": "low", "inflowM3s": {"sheet": "river_flow", "column": "q"}}]
    out = api.post("/api/build/plant/edit", json={"sessionId": sid, "plantId": "c", "spec": {"dams": stored}, "model": static})
    assert out.status_code == 200, out.text
    for name in ("c_up_inflow", "c_low_inflow"):
        assert_allclose([r[name] for r in out.json()["fragment"]["sheets"]["generators-p_set"]], np.arange(8) * 3.6, rtol=1e-9)
    asyncio.run(plants_tools.remove_plant("c", confirm=True))
    assert not sheet("links") and not sheet("generators-p_set") and [b["name"] for b in sheet("buses")] == ["grid"]
