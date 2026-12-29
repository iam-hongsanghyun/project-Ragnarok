"""Chain paths and settings over HTTP and MCP: read, write, and a run that uses what was set (models of test_chain_paths)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.project_settings import app_state
from backend.app.session import model_store, session_store
from backend.market.structure.stages.chain import paths, plans, settings
from backend.run.scenarios import run_settings
from backend.tests.market.structure.test_chain_paths import (
    END,
    MID,
    STAMPS,
    _cost,
    _limit_plan,
    _model,
    _run,
)

client = TestClient(app)
LIMIT = {"kind": "yearly_limits", "name": "C-e_sum_max"}
POINTS = [{"time": r["time"], "value": r["value"], "price": r["price"]} for r in _limit_plan(20.0)]


@pytest.fixture(autouse=True)
def _session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model_store.save_model("default", _model(limit=True, reservoir=True), filename="case.xlsx", scenario_name="")


def _post(path: str, body: dict[str, Any]) -> Any:
    res = client.post(path, json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _get(**params: Any) -> Any:
    return client.get("/api/chain/paths", params=params).json()


def test_a_new_project_shows_what_a_plan_can_name_and_the_starting_settings() -> None:
    got = _get()
    assert got["paths"] == [] and got["problem"] is None
    assert [c["name"] for c in got["canFollow"]["yearly_limits"]] == ["C-e_sum_max"]
    assert [c["name"] for c in got["canFollow"]["storage_level"]] == ["R"]
    assert {s["key"]: s["value"] for s in got["settings"]} == {
        "method": "target", "band": 0.25, "priceFloor": 0.01, "priceCapShare": 0.9, "stepHours": 3.0, "commitment": "off", "minStorageHours": 48.0,
        "gapWarnPct": 2.0, "planWarnPct": 2.0, "placeMethod": "rule", "placeSeconds": 60.0, "zeroRunHours": 24.0, "pasaReserve": "off", "inflowScenarios": "off", "cascadePlans": "off",
        "sddpStageHours": 168.0, "sddpWindowEnds": "on", "sddpPersistence": 0.0, "sddpSamples": 4.0, "sddpIterations": 100.0, "sddpTolerancePct": 1.0, "sddpStableIterations": 5.0,
        "sddpSimulations": 200.0, "sddpConfidencePct": 95.0, "sddpSeed": 42.0, "sddpPenalty": 10.0, "pasaNetwork": "off", "pasaRegionColumn": "", "pasaRegions": 5.0, "ltStepHours": 4.0, "ltCommitment": "off",
        "outages": "off", "outageSamples": 10.0, "outagePick": "first", "outageSeed": 42.0, "defaultOutageRate": 0.05, "defaultRepairHours": 48.0, "largeUnitWarnPct": 10.0,
        "adequacyLoop": "off", "loleTarget": 3.0, "loleSamples": 200.0, "loleSeed": 42.0, "maxRounds": 4.0, "toleranceMw": 1.0, "tolerancePct": 0.1,
        "creditSteps": 10.0, "carryLimits": "off", "carryStorage": "off",
        "priceCap": None, "unusedLimit": "hours", "negativeWaterValues": "zero", "pasaPowerFactor": 1.0, "outageRankBy": "unserved", "outageShown": "mean",
        "reliabilityMeasure": "lole", "eueTarget": None, "splitLimits": "use",
            "mtUpdate": "off", "mtUpdateWindows": 4.0, "mtUpdatePct": 5.0, "mtUpdateOutPct": 5.0,
    }
    assert not any(s["isSet"] for s in got["settings"])
    assert "5 to 9 %" in next(s["effect"] for s in got["settings"] if s["key"] == "band")


def test_write_read_change_and_delete_a_plan() -> None:
    made = _post("/api/chain/paths/set", {**LIMIT, "rows": POINTS})
    assert made["warning"] is None and (made["path"]["method"], made["path"]["ownMethod"]) == ("target", None)
    _post("/api/chain/paths/set", {**LIMIT, "method": "hard"})
    changed = _post("/api/chain/paths/set", {**LIMIT, "method": "target", "band": 0.5, "price": 35})["path"]
    assert (changed["band"], changed["ownBand"], changed["minPrice"], changed["points"]) == (0.5, 0.5, 35.0, 3)
    (full,) = _get(rows=True)["paths"]
    assert [r["value"] for r in full["rows"]] == [0.0, 0.0, 10_000.0] and {r["price"] for r in full["rows"]} == {35}
    cleared = _post("/api/chain/paths/set", {**LIMIT, "band": "default", "method": "default"})["path"]
    assert cleared["ownBand"] is None and cleared["band"] == 0.25
    _post("/api/chain/paths/set", {**LIMIT, "rows": POINTS, "period": 2040, "band": 0.1})
    both = _get()["paths"]
    assert [(p["period"], p["ownBand"]) for p in both] == [(None, None), (2040, 0.1)]
    _post("/api/chain/paths/delete", {**LIMIT, "period": 2040})
    _post("/api/chain/paths/delete", LIMIT)
    assert _get()["paths"] == []
    assert client.post("/api/chain/paths/delete", json=LIMIT).status_code == 404


def test_one_plan_is_edited_without_touching_another() -> None:
    _post("/api/chain/paths/set", {**LIMIT, "rows": POINTS})
    _post("/api/chain/paths/set", {"kind": "storage_level", "name": "R", "method": "hard", "rows": [{"time": END, "value": 0}, {"time": MID, "value": 10_000}]})
    _post("/api/chain/paths/set", {**LIMIT, "method": "price"})
    assert {p["name"]: p["method"] for p in _get()["paths"]} == {"C-e_sum_max": "price", "R": "hard"}
    (storage,) = _get(kind="storage_level", rows=True)["paths"]
    assert [r["time"] for r in storage["rows"]] == [MID, END]  # in time order


def test_a_preview_writes_nothing_and_an_unknown_name_is_said() -> None:
    res = _post("/api/chain/paths/set", {**LIMIT, "name": "nope", "rows": POINTS, "apply": False})
    assert "nope" in res["warning"] and res["applied"] is False and _get()["paths"] == []


@pytest.mark.parametrize("body", [
    {"rows": []}, {"method": "hard"}, {"rows": POINTS, "method": "soft"}, {"rows": POINTS, "band": -0.1}, {"rows": [{"time": MID, "value": "x", "price": 1}]},
    {"rows": [{"time": MID, "value": 1}]}, {"kind": "other", "rows": POINTS},
])
def test_an_unreadable_plan_is_refused(body: dict[str, Any]) -> None:
    assert client.post("/api/chain/paths/set", json={**LIMIT, **body}).status_code == 400
    assert _get()["paths"] == []


def test_a_sheet_broken_by_hand_is_reported_not_an_error() -> None:
    model_store.merge_static_model("default", {paths.SHEET: [{"kind": "nope", "name": "x", "time": MID}]})
    assert "kind must be" in _get()["problem"]


# ── settings ─────────────────────────────────────────────────────────────────


def test_settings_are_stored_in_the_project_and_cleared_with_null() -> None:
    _post("/api/chain/paths/set", {**LIMIT, "rows": POINTS})
    _post("/api/chain/settings", {"values": {"band": 0.5, "priceCapShare": 0.8}})
    assert json.loads(model_store.get_app_state("default")[settings.STATE_KEY]) == {"band": 0.5, "priceCapShare": 0.8}
    assert _get()["paths"][0]["band"] == 0.5
    after = {s["key"]: s for s in _post("/api/chain/settings", {"values": {"band": None}})["settings"]}
    assert (after["band"]["value"], after["band"]["isSet"], after["priceCapShare"]["value"]) == (0.25, False, 0.8)


@pytest.mark.parametrize("values", [{"band": -0.1}, {"band": True}, {"method": "soft"}, {"nope": 1}, {"priceFloor": "x"}, {"priceCapShare": -0.5}, {"eueTarget": "low"}, {"outageShown": "best"}])
def test_a_bad_setting_is_refused(values: dict[str, Any]) -> None:
    assert client.post("/api/chain/settings", json={"values": values}).status_code == 400


def test_submit_keeps_the_settings_with_the_run_and_a_stated_option_wins() -> None:
    state = {settings.STATE_KEY: json.dumps({"band": 0.5, "method": "hard"})}
    model = {**_model(limit=True, plan=_limit_plan(20.0)), app_state.SHEET: app_state.to_rows(state)}
    out = settings.freeze({"model": model, "options": {settings.OPTION_KEY: {"method": "price"}}})
    assert out["options"][settings.OPTION_KEY] == settings.with_starting_values({"method": "price", "band": 0.5})
    assert settings.freeze({"model": _model(limit=True), "options": {}}) == {"model": _model(limit=True), "options": {}}
    with pytest.raises(HTTPException):
        settings.freeze({"model": model, "options": {settings.OPTION_KEY: {"band": -2}}})


def test_the_settings_decide_the_run() -> None:
    """Model A with too low a price: 12 per MWh, while C saves 20 in window 1. Going past the plan then costs 12*(1+band).
    Band 0.25: 15 < 20, so window 1 takes all of C (2,400,000). Band 0.9: 22.8 > 20, so the plan is kept (700,000)."""
    plan = _limit_plan(12.0)
    assert _cost(_run(_model(limit=True, plan=plan), chainSettings={"band": 0.25})) == pytest.approx(2_400_000, rel=1e-6)
    assert _cost(_run(_model(limit=True, plan=plan), chainSettings={"band": 0.9})) == pytest.approx(700_000, rel=1e-6)
    assert _cost(_run(_model(limit=True, plan=plan), chainSettings={"method": "hard"})) == pytest.approx(700_000, rel=1e-6)
    # A plan's own band wins over the setting.
    assert _cost(_run(_model(limit=True, plan=_limit_plan(12.0, band=0.9)), chainSettings={"band": 0.25})) == pytest.approx(700_000, rel=1e-6)
    # The floor does the same for a plan without a price.
    free = _limit_plan(0.0)
    assert _cost(_run(_model(limit=True, plan=free), chainSettings={"priceFloor": 0.01})) == pytest.approx(2_400_000, rel=1e-6)
    assert _cost(_run(_model(limit=True, plan=free), chainSettings={"priceFloor": 25.0})) == pytest.approx(700_000, rel=1e-6)


def test_the_cap_share_decides_the_highest_price() -> None:
    """Load shedding at 1,000, dearest plant 200: the cap is share * 800. At 0.02 it is 16 < 20, so the plan is left."""
    plan = _limit_plan(190.0)
    shed = {"enableLoadShedding": True, "loadSheddingCost": 1000.0}
    assert _cost(_run(_model(limit=True, plan=plan), chainSettings={"priceCapShare": 0.9}, **shed)) == pytest.approx(700_000, rel=1e-6)
    assert _cost(_run(_model(limit=True, plan=plan), chainSettings={"priceCapShare": 0.02}, **shed)) == pytest.approx(2_400_000, rel=1e-6)


# ── MCP ──────────────────────────────────────────────────────────────────────


def test_the_mcp_tools_read_and_write_plans_and_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            return _post(path, body)

    monkeypatch.setattr(server, "_client", Direct())

    async def go() -> None:
        await chain_tools.set_chain_path(LIMIT["kind"], LIMIT["name"], rows=POINTS, method="hard", confirm=True)
        await chain_tools.set_chain_path(LIMIT["kind"], LIMIT["name"], method="target", band=0.4, price=30, confirm=True)
        await chain_tools.set_chain_settings({"band": 0.5}, confirm=True)
        got = await chain_tools.get_chain_paths(LIMIT["kind"], LIMIT["name"])
        (plan,) = got["paths"]
        assert (plan["method"], plan["band"], plan["maxPrice"], len(plan["rows"])) == ("target", 0.4, 30.0, 3)
        assert next(s["value"] for s in got["settings"] if s["key"] == "band") == 0.5
        assert "rows" not in (await chain_tools.get_chain_paths())["paths"][0]
        await chain_tools.delete_chain_path(LIMIT["kind"], LIMIT["name"], confirm=True)
        assert (await chain_tools.get_chain_paths())["paths"] == []

    asyncio.run(go())


def test_candidates_cover_every_source_of_a_limit() -> None:
    model = {
        "global_constraints": [{"name": "co2", "type": "primary_energy", "constant": 5}, {"name": "x", "type": "tech_capacity_expansion_limit"}],
        "generators": [{"name": "g", "e_sum_min": 3, "e_sum_max": float("inf")}], "stores": [{"name": "s"}],
        "RAGNAROK_PeriodBudgets": [{"measure": "emissions", "value": 2}, {"name": "gas", "value": 1}],
    }
    got = plans.candidates(model)
    assert [(c["name"], c["unit"]) for c in got["yearly_limits"]] == [("co2", "tCO2"), ("g-e_sum_min", "MWh"), ("row1", "tCO2"), ("gas", "MWh")]
    assert [c["name"] for c in got["storage_level"]] == ["s"]


def test_the_stamps_of_the_models_are_the_ones_used_here() -> None:
    assert STAMPS[100].isoformat() == MID


def test_place_maintenance_preview_apply_and_the_two_sheets() -> None:
    from backend.mcp import server
    from backend.mcp.tools.app import outages as outage_tools
    from backend.mcp.tools.structure import chain as chain_tools

    model = _model(limit=True)
    model["generators"][0] |= {"maintainable": True, "maintenance_duration": 48.0}
    model_store.save_model("default", model, filename="case.xlsx", scenario_name="")
    assert client.get("/api/chain/maintenance").json()["waiting"] == ["generators D"]

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    async def go() -> None:
        rule = {"rule": "excluded", "start": "01-01", "end": "01-01"}
        await outage_tools.set_maintenance_schedule(rules=[rule], confirm=True)
        plan = await outage_tools.get_maintenance_plan()
        assert not plan["applied"] and plan["rows"][0]["start"] == "2030-01-02" and plan["schedule"] == [] and plan["rules"] == [rule]
        assert client.get("/api/chain/maintenance").json()["waiting"] == ["generators D"]
        # The reserve is that of the project's run settings, and the setting is the project's own.
        assert plan["reserve"]["counted"] is False and "pasaReserve is off" in plan["reserve"]["note"]
        state = run_settings.apply({}, {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 25}})
        model_store.set_app_state("default", state, replace=False)
        await chain_tools.set_chain_settings({"pasaReserve": "on"}, confirm=True)
        assert next(s["value"] for s in (await chain_tools.get_chain_paths())["settings"] if s["key"] == "pasaReserve") == "on"
        kept = await outage_tools.get_maintenance_plan()
        assert kept["reserve"]["counted"] and kept["peakBefore"] == pytest.approx(plan["peakBefore"] + 25)
        assert (await outage_tools.get_maintenance_plan(settings={"pasaReserve": "off"}))["peakBefore"] == plan["peakBefore"]
        await outage_tools.place_maintenance(confirm=True)
        got = client.get("/api/chain/maintenance").json()
        assert got["waiting"] == [] and got["schedule"] == plan["rows"]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server, "_client", Direct())
        asyncio.run(go())
    for body, text in (({"schedule": [{"component": "generators", "name": "X"}]}, "no generators X"), ({"rules": [{"rule": "gap"}]}, "min_days"),
                       ({"schedule": [{"component": "generators", "name": "D", "start": "2030-01-02"}]}, "both a start")):
        res = client.post("/api/chain/maintenance", json=body)
        assert res.status_code == 400 and text in res.json()["detail"]
