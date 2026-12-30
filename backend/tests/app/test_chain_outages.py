"""Forced outages in a chain: the events, what a run does with them, and the mean and range over the samples.

Trip case, worked by hand. Load 100 MW. N: 100 MW at 10/MWh, ramp limits 20 %/h. P: 200 MW at 100/MWh. N is out in hours 5 and 6 of 10:
After the repair N may rise 20 MW/h, so it gives
20, 40, 60 MW in hours 7 to 9: 5 h x 1,000 + 2 h x 10,000 + (120 x 10 + 180 x 100) = 44,200. With the ramp-down limit kept, N would go
down before the trip: 80, 60, 40, 20 MW in hours 1 to 4, which is 200 MWh more from P.
"""
from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.outages import samples as outages
from backend.app.outages import units as chain_outages
from backend.app.session import model_store
from backend.market.structure.stages.chain import figures, report, settings
from backend.results.results.history import run_store
from backend.run.engine.results import run_pypsa
from backend.tests._outage_data import with_outages
from backend.tests._plants_fixtures import add_plant
from backend.tests.market.structure.test_chain_paths import SCENARIO, _cost, _energy, _model
from backend.tests.market.structure.test_chain_report import _solve_again
from backend.tests.market.structure.test_chain_run import BASE, STEP4, _work, store  # noqa: F401 - store is a fixture

client = TestClient(app)
YEAR = pd.date_range("2030-01-01", periods=8760, freq="h")
Unit = outages.Unit


# ── the events ───────────────────────────────────────────────────────────────


def test_same_seed_same_events_and_another_unit_changes_nothing() -> None:
    a, b = Unit("generators", "a", 0.1, 24.0), Unit("generators", "b", 0.1, 24.0)
    one = outages.draw([a], YEAR, seed=7, sample=3)
    assert one and one == outages.draw([a], YEAR, seed=7, sample=3)
    assert [r for r in outages.draw([b, a], YEAR, seed=7, sample=3) if r["name"] == "a"] == one
    assert outages.draw([a], YEAR, seed=8, sample=3) != one != [{**r, "sample": 3} for r in outages.draw([a], YEAR, seed=7, sample=4)]
    assert outages.draw([Unit("links", "a", 0.1, 24.0)], YEAR, seed=7, sample=3)[0]["start"] != one[0]["start"]


def test_share_of_hours_out_tends_to_the_rate_and_length_to_the_repair_time() -> None:
    rows = pd.DataFrame([r for k in range(1, 201) for r in outages.draw([Unit("generators", "a", 0.05, 48.0)], YEAR, seed=1, sample=k)])
    hours = (pd.to_datetime(rows["end"]) - pd.to_datetime(rows["start"])) / pd.Timedelta(hours=1)
    # About 1,825 outages of 48 h: the standard error is near 2.4 % of either figure, twice that for the share.
    assert hours.sum() / (200 * 8760) == pytest.approx(0.05, rel=0.1)
    assert hours.mean() == pytest.approx(48.0, rel=0.1)


def test_a_row_of_several_units_loses_one_unit_at_a_time() -> None:
    rows = outages.draw([Unit("generators", "a", 0.1, 24.0, count=4)], YEAR, seed=1, sample=1)
    assert {r["share_out"] for r in rows} == {0.25} and len(rows) > 60  # four times 8760 * 0.1 / 24 = 36 outages
    assert outages.draw([Unit("generators", "a", 0.0, 24.0)], YEAR, seed=1, sample=1) == []


def test_only_a_unit_that_states_outage_data_fails() -> None:
    model = {
        "generators": [
            {"name": "g", "carrier": "gas", "p_nom": 1000.0, "forced_outage_rate": 0.2, "mean_time_to_repair": 9, "outage_unit_mw": 250.0}, {"name": "h", "carrier": "gas", "p_nom": 10.0},
            {"name": "w", "carrier": "onwind", "p_nom": 10.0}, {"name": "x", "carrier": "gas", "p_nom": 10.0, "active": False},
        ],
        "links": [{"name": "dc", "p_nom": 10.0}, {"name": "hv", "p_nom": 10.0, "forced_outage_rate": 0.01, "mean_time_to_repair": 5}],
    }
    assert [u for u in chain_outages.units(model) if u.fails] == [Unit("generators", "g", 0.2, 9.0, 4), Unit("links", "hv", 0.01, 5.0)]
    model["links"][1]["forced_outage_rate"] = 5
    with pytest.raises(HTTPException, match="links hv: forced_outage_rate = 5"):
        chain_outages.units(model)


@pytest.mark.parametrize(("sheet", "columns", "text"), [
    ("generators", {"forced_outage_rate": 0.1}, "generators u: forced_outage_rate = 0.1 is stated, but mean_time_to_repair is blank"),
    ("links", {"mean_time_to_repair": 8}, "links u: mean_time_to_repair = 8 is stated, but forced_outage_rate is blank"),
])
def test_a_half_stated_unit_is_an_error_that_names_it_and_the_column(sheet: str, columns: dict[str, Any], text: str) -> None:
    with pytest.raises(HTTPException) as stopped:
        chain_outages.units({sheet: [{"name": "u", "carrier": "gas", "p_nom": 10.0, **columns}]})
    assert stopped.value.status_code == 400 and text in stopped.value.detail


def test_a_model_without_outage_data_has_no_outage() -> None:
    model = {"generators": [{"name": "u", "carrier": "gas", "p_nom": 10.0}], "links": [{"name": "l", "p_nom": 10.0}]}
    assert not [u for u in chain_outages.units(model) if u.fails]


def test_the_removed_settings_are_dropped_from_a_project_and_refused_when_stated() -> None:
    assert "defaultOutageRate" not in settings.clean({"defaultOutageRate": 0.05, "outages": "samples"})
    refused = client.post("/api/chain/settings", json={"values": {"defaultRepairHours": 48}})
    assert refused.status_code == 400 and "defaultRepairHours" in refused.json()["detail"]


def test_the_water_of_a_hydro_cascade_is_no_unit_that_fails(store: Path) -> None:  # noqa: F811
    """The inflow is a fixed output: with the average outage loss taken off its size, MT had no solution."""
    model = _model()
    dam = {"name": "dam", "bus": model["buses"][0]["name"], "turbineMw": 20, "energyPerWaterKwhM3": 1.0, "inflowM3s": 2.0, "reservoirM3": 1e5}
    model = add_plant(model, "hydro_cascade", {"plantId": "c", "dams": [dam]})[0]
    with_outages(model, 0.05, 48)
    next(g for g in model["generators"] if g["name"] == "c_dam_inflow").pop("forced_outage_rate", None)
    assert not [u.name for u in chain_outages.units(model) if u.fails and u.name.startswith("c_")]
    name = _work(store, model, chainSettings={**ON, "outages": "average"})[1]["runName"]
    assert max(float(r["c_dam_inflow"]) for r in run_store.get_run(name)["result"]["outputs"]["series"]["generators-p"]) == pytest.approx(7.2)
    next(g for g in model["generators"] if g["name"] == "c_dam_inflow").update(forced_outage_rate=0.1, mean_time_to_repair=48)
    assert [u.rate for u in chain_outages.units(model) if u.name == "c_dam_inflow"] == [0.1]


# ── a trip under a ramp limit ────────────────────────────────────────────────


def _trip(*, window: int | None, committable: bool = False, per_hour: bool = False) -> list[float]:
    stamps = pd.date_range("2030-01-01", periods=10, freq="h")
    ramp = {} if per_hour else {"ramp_limit_up": 0.2, "ramp_limit_down": 0.2, **({"ramp_limit_start_up": 0.2} if committable else {})}
    model: dict[str, Any] = {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}, {"name": "oil"}], "snapshots": [{"snapshot": t.isoformat()} for t in stamps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [
            {"name": "N", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0, "committable": committable, "p_min_pu": 0.1 if committable else 0.0, **ramp},
            {"name": "P", "bus": "b", "carrier": "oil", "p_nom": 200.0, "marginal_cost": 100.0, "ramp_limit_up": 1.0, "ramp_limit_down": 1.0},
        ],
        outages.SHEET: [{"sample": 2, "component": "generators", "name": "N", "start": stamps[5].isoformat(), "end": stamps[7].isoformat(), "share_out": 1.0},
                        {"sample": 1, "component": "generators", "name": "N", "start": stamps[0].isoformat(), "end": stamps[9].isoformat(), "share_out": 1.0}],
    }
    rolling = {"enabled": bool(window), "horizonHours": window or 10, "overlapHours": 0}
    more = {"rampConfig": {"enabled": True, "rampLimitUp": 0.2, "rampLimitDown": 0.2}} if per_hour else {}
    res = run_pypsa(model, dict(SCENARIO), {"snapshotCount": 10, "snapshotWeight": 1.0, "enableLoadShedding": False, "rollingConfig": rolling, "outageSample": 2, **more})
    return [float(r["N"]) for r in res["outputs"]["series"]["generators-p"]]


@pytest.mark.parametrize("window,extra", [(None, {}), (5, {}), (3, {}), (None, {"committable": True}), (5, {"committable": True}), (5, {"per_hour": True})])
def test_a_trip_does_not_change_output_before_it(window: int | None, extra: dict[str, bool]) -> None:
    """Window 5: the trip is in the first hour of window 2, and the limit would leave that window without a solution."""
    assert _trip(window=window, **extra) == pytest.approx([100, 100, 100, 100, 100, 0, 0, 20, 40, 60], abs=1e-4)


def _coal(sheet: str, rows: list[dict[str, Any]], *, window: int | None = None, p_min: float = 0.4, **options: Any) -> list[float]:
    """Output of a 100 MW unit that has to run at 40 MW or more and moves by 30 MW per hour, with oil next to it."""
    stamps = [t.isoformat() for t in pd.date_range("2030-01-01", periods=12, freq="h")]
    model: dict[str, Any] = {
        "buses": [{"name": "b"}], "carriers": [{"name": "coal"}, {"name": "oil"}], "snapshots": [{"snapshot": t} for t in stamps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [
            {"name": "Coal", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "p_min_pu": p_min, "ramp_limit_up": 0.3, "ramp_limit_down": 0.3},
            {"name": "Oil", "bus": "b", "carrier": "oil", "p_nom": 200.0, "marginal_cost": 90.0},
        ],
        sheet: [{"component": "generators", "name": "Coal", "start": stamps[4], "end": stamps[6], "share_out": 1.0, **r} for r in rows],
    }
    res = run_pypsa(model, dict(SCENARIO), {"snapshotCount": 12, "snapshotWeight": 1.0, "enableLoadShedding": False,
                                           "rollingConfig": {"enabled": bool(window), "horizonHours": window or 12, "overlapHours": 0}, **options})
    return [float(r["Coal"]) for r in res["outputs"]["series"]["generators-p"]]


@pytest.mark.parametrize("window", [None, 4, 6])
def test_a_unit_with_a_minimum_output_comes_back_after_a_trip(window: int | None) -> None:
    """After the repair it has to run at 40 MW or more, and its limit alone would allow 30: no solution, also with load shedding."""
    assert _coal(outages.SHEET, [{"sample": 1}], window=window, outageSample=1) == pytest.approx([100, 100, 100, 100, 0, 0, 40, 70, 100, 100, 100, 100], abs=1e-4)


def test_a_unit_with_a_minimum_output_goes_into_maintenance_and_comes_back() -> None:
    assert _coal("RAGNAROK_MaintenanceSchedule", [{}]) == pytest.approx([100, 100, 70, 40, 0, 0, 40, 70, 100, 100, 100, 100], abs=1e-4)


@pytest.mark.parametrize("p_min,back", [(0.4, [40, 70, 100]), (0.0, [30, 60, 90])])
def test_maintenance_that_begins_with_a_rolling_window_leaves_the_window_solvable(p_min: float, back: list[float]) -> None:
    """The window before does not see the outage and ends at 100 MW."""
    assert _coal("RAGNAROK_MaintenanceSchedule", [{}], window=4, p_min=p_min)[:9] == pytest.approx([100, 100, 100, 100, 0, 0, *back], abs=1e-4)


def test_the_sheet_does_nothing_without_the_option() -> None:
    model = _model(limit=True, **{outages.SHEET: [{"sample": 1, "component": "generators", "name": "D", "start": None, "end": None, "share_out": 1.0}]})
    run = {"snapshotCount": 200, "snapshotWeight": 1.0, "enableLoadShedding": False}
    assert _cost(run_pypsa(model, dict(SCENARIO), run)) == pytest.approx(700_000)
    assert _energy(run_pypsa(model, dict(SCENARIO), {**run, "outageSample": 1}), "D") == 0


# ── the chain ────────────────────────────────────────────────────────────────


def _system(**diesel: Any) -> dict[str, Any]:
    """Model A whose diesel never fails, so that every sample has a solution."""
    model = _model(limit=True)
    model["generators"][1].update({"forced_outage_rate": 0, **diesel})
    return model


ON = {**STEP4, "outages": "samples", "outageSamples": 3, "outageSeed": 5}


def test_rate_zero_gives_the_run_without_outages(store: Path) -> None:  # noqa: F811
    plain = _work(store, _model(limit=True))[1]["runName"]
    zero = _work(store, _model(limit=True), chainSettings=ON)[1]["runName"]
    cost = report.compare(plain, settings.to_settings({}))["st"]["cost"]
    seen = report.compare(zero, settings.to_settings({}))
    assert seen["outages"]["spread"]["cost"] == pytest.approx({"mean": cost, "standardError": 0.0, "lowest": cost, "highest": cost}, abs=1e-6 * cost)
    assert _cost(run_store.get_run(zero)["result"]) == pytest.approx(_cost(run_store.get_run(plain)["result"]))
    assert report.compare(plain, settings.to_settings({}))["outages"] is None


def test_a_chain_gives_mean_error_and_range_and_keeps_the_sample_nearest_the_mean(store: Path) -> None:  # noqa: F811
    model = with_outages(_system(), 0.1, 10)
    signal, outcome = _work(store, model, chainSettings=ON)
    assert signal == "ok", outcome
    name = outcome["runName"]
    assert outages.SHEET not in model and len(run_store.list_runs()) == 2  # MT and one ST
    seen = report.compare(name, settings.to_settings({}))
    drawn, costs = seen["outages"], [s["cost"] for s in seen["outages"]["samples"]]
    assert len(set(costs)) == 3
    spread = drawn["spread"]["cost"]
    assert (spread["mean"], spread["lowest"], spread["highest"]) == pytest.approx((np.mean(costs), min(costs), max(costs)))
    assert spread["standardError"] == pytest.approx(np.std(costs, ddof=1) / math.sqrt(3))
    assert drawn["spread"]["averagePrice"]["mean"] > 0 and drawn["spread"]["shedMwh"]["highest"] == 0
    assert seen["gapPercent"] == pytest.approx(100 * (np.mean(costs) - seen["mt"]["cost"]) / seen["mt"]["cost"])
    nearest = min(range(3), key=lambda i: abs(costs[i] - np.mean(costs)))
    assert drawn["shown"] == nearest + 1 and seen["st"]["cost"] == pytest.approx(costs[nearest])
    assert "outages: 3 sample(s), seed 5" in seen["about"]

    # The stored run holds every event, and a unit gives nothing during those of the sample shown.
    stored = run_store.get_run(name)
    events = [r for r in stored["model"][outages.SHEET] if r["sample"] == drawn["shown"] and r["name"] == "C"]
    power = {str(r["snapshot"])[:19]: float(r["C"]) for r in stored["result"]["outputs"]["series"]["generators-p"]}
    out = [p for t, p in power.items() for e in events if e["start"] <= t.replace(" ", "T") < e["end"]]
    assert events and max(out) == pytest.approx(0, abs=1e-6) and max(power.values()) > 0
    # MT sees every unit smaller by the rate, and no event.
    mt = run_store.get_run(seen["mt"]["run"])
    assert {(r["sample"], r["share_out"]) for r in mt["model"][outages.SHEET]} == {(0, 0.1)}
    assert max(float(r["D"]) for r in mt["result"]["outputs"]["series"]["generators-p"]) == pytest.approx(90)

    # ST again with more samples, on the same plans: the first three come out the same. Outages off is refused: MT was made with them. The seed is of ST alone.
    again = report.compare(_solve_again(store, name, outageSamples=4), settings.to_settings({}))
    assert [s["cost"] for s in again["outages"]["samples"]][:3] == pytest.approx(costs) and again["mt"]["run"] == seen["mt"]["run"]
    with pytest.raises(HTTPException, match="Run the chain instead"):
        report.st_again(name, None, {"outages": "off"})


def test_average_is_one_run_with_smaller_units(store: Path) -> None:  # noqa: F811
    name = _work(store, with_outages(_model(limit=True), 0.1, 10), chainSettings={**ON, "outages": "average"})[1]["runName"]
    seen = report.compare(name, settings.to_settings({}))
    assert seen["outages"]["mode"] == "average" and seen["outages"]["spread"] is None
    assert max(float(r["D"]) for r in run_store.get_run(name)["result"]["outputs"]["series"]["generators-p"]) == pytest.approx(90)


def test_a_sample_without_a_solution_gives_no_mean(store: Path) -> None:  # noqa: F811
    """Diesel of 30 MW cannot replace D or C when both are needed. A sample that fails in the first window is recorded like any other."""
    model = with_outages(_system(p_nom=30.0), 0.05, 10)
    chain = {**ON, "outageSamples": 4}
    seen = report.compare(_work(store, model, chainSettings=chain)[1]["runName"], settings.to_settings({}))
    assert seen["outages"]["failed"] and seen["outages"]["spread"] is None and seen["gapPercent"] is None
    assert any("no mean and no range" in w for w in seen["warnings"])
    assert any("Switch load shedding on" in w for w in seen["warnings"])
    on = report._no_solution({"failed": [1], "samples": [{}, {}]}, shedding=True)
    assert "Switch" not in on and "minimum output or a ramp limit" in on
    shed = report.compare(_work(store, model, chainSettings=chain, enableLoadShedding=True)[1]["runName"], settings.to_settings({}))
    assert shed["outages"]["spread"]["shedMwh"]["mean"] > 0 and any("on average" in w for w in shed["warnings"])


def test_large_units_are_named_once_a_size_is_missing(store: Path) -> None:  # noqa: F811
    model = with_outages(_model(limit=True), 0.1, 10)
    found = chain_outages.units(model)
    large = chain_outages.too_large(model, BASE, found, settings.to_settings({}))
    assert [(u["name"], u["mw"], u["percent"]) for u in large] == [("diesel", 1000.0, 500.0), ("D", 100.0, 50.0), ("C", 100.0, 50.0)]
    assert chain_outages.too_large(model, BASE, [Unit("generators", "D", 0.1, 10.0, 5)], settings.to_settings({})) == []


def test_spread_of_one_sample_has_no_error() -> None:
    one = figures.spread([{"cost": 5.0, "averagePrice": None}])
    assert one["cost"] == {"mean": 5.0, "standardError": None, "lowest": 5.0, "highest": 5.0} and one["averagePrice"] is None


def test_settings_preview_and_mcp(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    model_store.save_model("default", with_outages(_model(limit=True), 0.1, 48), filename="case.xlsx", scenario_name="")

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    monkeypatch.setattr(server, "_client", Direct())

    async def go() -> None:
        assert (await chain_tools.preview_chain(options=dict(BASE)))["outages"] == {"mode": "off", "samples": 10.0, "pick": "first", "seed": 42.0, "units": []}
        await chain_tools.set_chain_settings({"outages": "samples", "outageSamples": 2}, confirm=True)
        shown = {s["key"]: s["value"] for s in (await chain_tools.get_chain_paths())["settings"] if s["group"] == "outages"}
        assert shown == {"outages": "samples", "outageSamples": 2, "outagePick": "first", "outageRankBy": "unserved", "outageShown": "mean", "outageSeed": 42, "largeUnitWarnPct": 10}
        seen = (await chain_tools.preview_chain(options=dict(BASE)))["outages"]
        assert seen["samples"] == 2 and seen["units"][0] == {"component": "generators", "name": "D", "rate": 0.1, "repairHours": 48.0, "units": 1}

    asyncio.run(go())
    assert client.post("/api/chain/settings", json={"values": {"outageSamples": 2.5}}).status_code == 400
    run = _work(store, with_outages(_system(), 0.1, 10), chainSettings=ON)[1]["runName"]
    got = asyncio.run(chain_tools.get_chain_run(run))
    assert got["outages"]["spread"]["cost"]["mean"] > 0
