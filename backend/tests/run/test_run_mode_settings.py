"""Run-mode blocks as run settings: written over the stored block, checked with the run's own rules, never on opening."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.run.scenarios import presets
from backend.run.scenarios import run_settings as rs

MODEL: dict[str, Any] = {
    "snapshots": [{"snapshot": f"2030-01-01T0{h}:00:00", "period": y} for y in (2030, 2040) for h in range(2)],
    "buses": [{"name": "b"}],
}
STOCHASTIC = {"enabled": True, "scenarios": [
    {"name": "low", "weight": 0.4, "overrides": [{"sheet": "loads", "attribute": "p_set", "value": 0.9}]},
    {"name": "high", "weight": 0.6},
]}


def refused(state: dict[str, str], values: dict[str, Any], *words: str) -> None:
    with pytest.raises(HTTPException) as err:
        rs.apply(state, values, model=MODEL)
    assert err.value.status_code == 400
    for word in words:
        assert word in err.value.detail, err.value.detail


def options(state: dict[str, str]) -> dict[str, Any]:
    return rs.payload_defaults(state)[1]


def test_a_block_reaches_the_run_and_the_screen() -> None:
    state = rs.apply({}, {"reserveConfig": {"enabled": True, "fraction": 0.15}, "discountRate": 0.08}, labels=["a", "b"])
    assert options(state)["reserveConfig"] == {**presets.config_blocks()["reserveConfig"][0](), "enabled": True, "fraction": 0.15}
    live = json.loads(state[rs.CONTROLS_KEY])["scenario"]
    # the screen reads the live scenario without a fallback, so a new one is whole
    assert set(presets.config_blocks()) <= set(live) and live["constraints"] == []
    assert live["discountRate"] == 0.08 and live["loadSheddingCost"] == 2000.0 and live["enableLoadShedding"] is False and live["snapshotEnd"] == 2
    again = rs.apply(state, {"reserveConfig": {"providers": "thermal"}})
    assert rs.read(again)["reserveConfig"]["fraction"] == 0.15 and rs.read(again)["reserveConfig"]["providers"] == "thermal"
    assert rs.read(rs.apply(again, {"reserveConfig": {}}))["reserveConfig"] == presets.config_blocks()["reserveConfig"][0]()
    assert rs.read(rs.apply(again, {"reserveConfig": None})) == rs.read(again)


def test_pathway_is_put_on_the_snapshots_as_the_run_does() -> None:
    periods = [{"period": 2030, "yearsWeight": 10}, {"period": 2040}]
    state = rs.apply({}, {"pathwayConfig": {"enabled": True, "periods": periods}}, model=MODEL)
    block = options(state)["pathwayConfig"]
    assert block["planningMode"] == "pathway" and block["selectedPeriod"] == 2030
    assert json.loads(state[rs.CONTROLS_KEY])["pathwayConfig"] == block == json.loads(state[rs.CONTROLS_KEY])["scenario"]["pathwayConfig"]
    assert options(rs.apply(state, {"pathwayConfig": {"enabled": False}}))["pathwayConfig"]["planningMode"] == "single_period"
    for wrong in ([2030], [2030, 2040, 2050], [2030, 2030]):
        refused({}, {"pathwayConfig": {"enabled": True, "periods": [{"period": y} for y in wrong]}}, "pathwayConfig", str(wrong[-1]))
    refused({}, {"pathwayConfig": {"periods": [{"period": "2030"}]}}, "periods[0].period", "integer")
    refused({}, {"pathwayConfig": {"snapshotMappingMode": "none"}}, "repeat_all_snapshots")


def test_stochastic_refuses_what_the_run_refuses_or_would_leave_out() -> None:
    block = options(rs.apply({}, {"stochasticConfig": STOCHASTIC}))["stochasticConfig"]
    assert block["scenarios"][0]["overrides"][0]["operation"] == "multiply" and block["scenarios"][1]["overrides"] == []
    assert len({s["id"] for s in block["scenarios"]}) == 2  # the screen edits a scenario by its id
    low, high = STOCHASTIC["scenarios"]
    refused({}, {"stochasticConfig": {"enabled": True, "scenarios": [low, {**high, "weight": 0.5}]}}, "sum to 1")
    refused({}, {"stochasticConfig": {"enabled": True, "scenarios": [low]}}, "at least two")
    refused({}, {"stochasticConfig": {"enabled": True, "scenarios": [low, high, {"name": "x", "weight": 0}]}}, "weight above 0")
    refused({}, {"stochasticConfig": {"enabled": True, "scenarios": [low, {**high, "overrides": [{"sheet": "loads"}]}]}}, "attribute")
    refused({}, {"stochasticConfig": {"enabled": True, "scenarios": [low, {**high, "overrides": [{"sheet": "generators", "attribute": "bus"}]}]}}, "generators.bus")
    rs.apply({}, {"stochasticConfig": {"scenarios": [low]}})  # an unfinished block that is off may be stored


def test_modes_that_exclude_each_other() -> None:
    state = rs.apply({}, {"stochasticConfig": STOCHASTIC})
    refused(state, {"reserveConfig": {"enabled": True, "fraction": 0.1}}, "reserve", "stochastic")
    refused({}, {"reserveConfig": {"enabled": True}}, "(reserveConfig.fraction)")
    refused(state, {"securityConstrainedConfig": {"enabled": True}}, "SCLOPF")
    refused(state, {"essConfig": {"enabled": True, "maxHours": 4, "capitalCostPerMW": 30000, "minSizeMW": 10, "maxSizeMW": 100}}, "ESS")
    refused({}, {"essConfig": {"enabled": True, "maxHours": 4}}, "capitalCostPerMW", "maxSizeMW")
    both = rs.apply(state, {"stochasticConfig": {"enabled": False}, "securityConstrainedConfig": {"enabled": True, "branchOutages": ["L1"]}})
    assert options(both)["securityConstrainedConfig"] == {"enabled": True, "branchOutages": ["L1"]}
    refused(rs.apply({}, {"rolling": True, "rollingWindowHours": 2, "rollingOverlapHours": 0}), {"stochasticConfig": STOCHASTIC}, "rolling horizon")


def test_bad_fields_and_rules_are_named() -> None:
    refused({}, {"reserveConfig": {"fractoin": 0.1}}, "fractoin", "requirementType")
    refused({}, {"reserveConfig": {"enabled": "yes"}}, "boolean")
    refused({}, {"reserveConfig": {"enabled": True, "requirementType": "fixed"}}, "(reserveConfig.requirementMw)")
    refused({}, {"essConfig": {"maxHours": "four"}}, "maxHours", "number")
    refused({}, {"essConfig": "{"}, "JSON")
    refused({}, {"securityConstrainedConfig": []}, "object")


def test_route_and_a_project_saved_with_a_block_a_run_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    client = TestClient(app)
    model_store.save_model("modes", MODEL)
    ok = client.put("/api/session/run-settings", json={"sessionId": "modes", "values": {"essConfig": {"enabled": True, "maxHours": 4, "capitalCostPerMW": 30000, "minSizeMW": 10, "maxSizeMW": 100, "steps": 3, "lifetimeYears": 15}}})
    assert ok.status_code == 200, ok.text
    table = {r["setting"]: r for r in ok.json()["settings"]}
    assert table["essConfig"]["value"]["steps"] == 3 and table["essConfig"]["default"]["steps"] == 6
    bad = client.put("/api/session/run-settings", json={"sessionId": "modes", "values": {"pathwayConfig": {"enabled": True, "periods": [{"period": 2025}]}}})
    assert bad.status_code == 400 and "2025" in bad.json()["detail"]
    # the screen's own way of saving, and opening the project or its workbook, store what they are given
    broken = {"enabled": True, "scenarios": [{"id": "a", "name": "a", "weight": 3, "overrides": []}, {"id": "b", "name": "b", "weight": 3, "overrides": []}]}
    state = model_store.get_app_state("modes") or {}
    controls = json.loads(state[rs.CONTROLS_KEY])
    controls["scenario"]["stochasticConfig"] = broken
    saved = client.put("/api/session/app-state", json={"sessionId": "modes", "state": {**state, rs.CONTROLS_KEY: json.dumps(controls)}})
    assert saved.status_code == 200, saved.text
    from backend.run.queue.submit import _model_with_session_series

    exported = _model_with_session_series(None, "modes")
    assert "stochasticConfig" not in {r["setting"] for r in exported["RAGNAROK_RunSettings"]}
    model_store.save_model("modes2", exported)
    assert rs.read(model_store.get_app_state("modes2"))["stochasticConfig"] == broken
    # and what a run would refuse is told, with the run's reason
    for sid in ("modes", "modes2"):
        said = client.get("/api/session/run-settings/problems", params={"session_id": sid}).json()["problems"]
        assert said[0]["setting"] == "stochasticConfig" and "sum to 1" in said[0]["reason"]
        assert client.get("/api/session/run-settings", params={"session_id": sid}).json()["problems"] == said
        found = client.post("/api/model-check", json={"sessionId": sid}).json()["findings"]
        assert any(f["code"] == "run_mode" and "sum to 1" in f["message"] for f in found)
        assert any("sum to 1" in e for e in client.post("/api/validate", json={"sessionId": sid}).json()["errors"])
    # another setting can still be written
    assert client.put("/api/session/run-settings", json={"sessionId": "modes2", "values": {"carbonPrice": 5}}).status_code == 200


GRID = {
    "snapshots": [{"snapshot": "2030-01-01T00:00:00"}, {"snapshot": "2030-01-01T01:00:00"}],
    "buses": [{"name": "a"}, {"name": "b"}],
    "lines": [{"name": "L1", "bus0": "a", "bus1": "b", "x": 0.1, "s_nom": 100}],
    "transformers": [{"name": "T1", "bus0": "a", "bus1": "b", "x": 0.1, "s_nom": 100}],
    "generators": [{"name": "g", "bus": "a", "p_nom": 100, "marginal_cost": 10}],
    "loads": [{"name": "l", "bus": "b", "p_set": 50}],
}
CURVE = {"generators-marginal_cost-pw": [{"name": "g", "p_pu": 0, "marginal_cost": 10}, {"name": "g", "p_pu": 1, "marginal_cost": 20}]}


def run_reason(model: dict[str, Any], opts: dict[str, Any]) -> str:
    """The reason the run itself gives."""
    from backend.run.engine.results import run_pypsa

    with pytest.raises(HTTPException) as err:
        run_pypsa(model, {}, opts)
    return str(err.value.detail)


def test_a_curve_with_stochastic_scenarios_is_refused_with_the_reason_of_the_run() -> None:
    model = {**GRID, **CURVE}
    reason = run_reason(model, {"stochasticConfig": rs.run_modes.merged("stochasticConfig", None, STOCHASTIC)})
    assert "Piecewise curves" in reason
    refused_with_model({"stochasticConfig": STOCHASTIC}, model, reason)
    rs.apply({}, {"stochasticConfig": STOCHASTIC}, model=GRID)
    rs.apply({}, {"stochasticConfig": STOCHASTIC}, model={**GRID, "generators-marginal_cost-pw": []})


def refused_with_model(values: dict[str, Any], model: dict[str, Any], reason: str) -> None:
    with pytest.raises(HTTPException) as err:
        rs.apply({}, values, model=model)
    assert reason in err.value.detail


@pytest.mark.parametrize("block", ["securityConstrainedConfig", "contingencyConfig"])
def test_a_wrong_branch_name_is_refused_with_the_reason_of_the_run(block: str) -> None:
    named = {"enabled": True, "branchOutages": ["L1", "Transformer:T1", "L9", "Transformer:T9"]}
    reason = run_reason(GRID, {block: named})
    assert "Line:L9, Transformer:T9" in reason
    assert rs.run_modes.problems({}, {block: named}, GRID) == [{"setting": block, "reason": reason}]
    assert rs.run_modes.problems({}, {block: {**named, "branchOutages": ["L1", "Transformer:T1"]}}, GRID) == []
    if block in rs.run_modes.mode_keys():
        refused_with_model({block: named}, GRID, reason)


def test_an_opened_project_is_as_it_was_and_the_agent_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.client import Config, RagnarokClient
    from backend.mcp.tools.app.session import get_world_state

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://x", session_id="opened", timeout=30), transport=httpx.ASGITransport(app=app)))
    blocks = {"stochasticConfig": rs.run_modes.merged("stochasticConfig", None, STOCHASTIC), "essConfig": {"enabled": True, "maxHours": "four"}}
    state = {rs.CONTROLS_KEY: json.dumps({"scenario": blocks, "rollingConfig": {"enabled": False}}), "project_ragnarok_settings": json.dumps({"showExperimental": True})}
    model_store.save_model("opened", {**GRID, **CURVE, "RAGNAROK_AppState": rs.app_state.to_rows(state)}, filename="old")
    stored = json.loads((model_store.get_app_state("opened") or {})[rs.CONTROLS_KEY])
    assert stored["scenario"] == blocks
    world = asyncio.run(get_world_state())
    reasons = {(p["setting"], p["reason"]) for p in world["settingProblems"]}
    assert any(s == "stochasticConfig" and "Piecewise curves" in r for s, r in reasons)
    assert any(s == "essConfig" and "maxHours" in r for s, r in reasons)
    model_store.set_app_state("opened", {rs.CONTROLS_KEY: "{}"})
    assert "settingProblems" not in asyncio.run(get_world_state())


def test_a_clash_is_named_at_both_settings_and_what_one_of_them_lacks_only_at_it() -> None:
    blocks = {"procurementConfig": {"enabled": True}, "reserveConfig": {"enabled": True}}
    found = rs.run_modes.problems({}, blocks, GRID)
    said = {k: " ".join(p["reason"] for p in found if p["setting"] == k) for k in blocks}
    assert all("cannot be combined" in text for text in said.values())
    assert "no row" in said["procurementConfig"] and "no row" not in said["reserveConfig"]
    assert "requirementType" in said["reserveConfig"] and "requirementType" not in said["procurementConfig"]
    assert said["reserveConfig"].count("requirementType") == 1  # each thing once


def test_rolling_is_checked_against_the_modes_that_are_on() -> None:
    state = rs.apply({}, {"stochasticConfig": STOCHASTIC}, model=GRID)
    with pytest.raises(HTTPException, match="rolling horizon"):
        rs.apply(state, {"rolling": True, "rollingWindowHours": 48, "rollingOverlapHours": 0}, model=GRID)
    rs.apply(state, {"rollingWindowHours": 48}, model=GRID)  # off: only stored


def test_a_fault_of_the_model_does_not_stop_a_mode() -> None:
    broken = {**GRID, "loads": [], "generators": [{"name": "g", "bus": "nowhere"}]}
    rs.apply({}, {"stochasticConfig": STOCHASTIC}, model=broken)


def test_the_module_switches_of_an_older_project_are_ignored() -> None:
    old = {rs.SETTINGS_KEY: json.dumps({"enabledModules": "Data", "seenModules": "Data,P2X", "currencyCode": "KRW"})}
    _, values = rs.split_from_model({rs.SHEET: [{"setting": "enabledModules", "value": "Data"}, {"setting": "carbonPrice", "value": 9}]})
    state = rs.read(rs.apply(old, values))
    assert state["currencyCode"] == "KRW" and state["carbonPrice"] == 9 and "enabledModules" not in state


def test_reset_puts_every_setting_back() -> None:
    labels = ["a", "b", "c"]
    fresh = rs.apply({}, {}, labels=labels, reset=list(rs.by_key()))
    values = {"windowStart": "b", "windowEnd": "b", "carbonPrice": 9, "rolling": True, "rollingWindowHours": 5, "rollingOverlapHours": 1,
              "queuePollSeconds": 7, "limitResultRows": 5, "crossover": "off", "adequacyReadout": False,
              "riskPreference": {"alpha": 0.9, "omega": 0.5}, "discountRate": 0.2, "reserveConfig": {"enabled": True, "fraction": 0.5}}
    changed = rs.apply(fresh, values, labels=labels)
    assert all(rs.read(changed, labels)[k] != rs.read(fresh, labels)[k] for k in values)
    back = rs.apply(changed, {}, labels=labels, reset=list(rs.by_key()))
    assert rs.read(back, labels) == rs.read(fresh, labels)
    assert rs.read(back, labels)["windowStart"] == "a" and rs.read(back, labels)["windowEnd"] == "c"
    assert rs.read(back)["queuePollSeconds"] is None and "queuePollSeconds" not in json.loads(back[rs.SETTINGS_KEY])
    assert json.loads(back[rs.CONTROLS_KEY])["scenario"]["discountRate"] == 0.05  # the screen applies the live scenario first
    # a stated value wins, null still means "leave"
    kept = rs.apply(changed, {"carbonPrice": 3, "discountRate": None}, reset=["carbonPrice"])
    assert rs.read(kept)["carbonPrice"] == 3 and rs.read(kept)["discountRate"] == 0.2
    with pytest.raises(HTTPException):
        rs.apply({}, {}, reset=["nope"])


def test_day_ahead_is_saved_and_checked_as_a_run_checks_it() -> None:
    refused({}, {"dayAheadConfig": {"enabled": True}}, "rolling horizon")
    refused({}, {"dayAheadConfig": {"enabled": True, "errorPersistence": 2}, "rolling": True, "rollingWindowHours": 2, "rollingOverlapHours": 0}, "errorPersistence", "between 0 and 1")
    state = rs.apply({}, {"rolling": True, "rollingWindowHours": 2, "rollingOverlapHours": 0, "dayAheadConfig": {"enabled": True, "loadErrorPct": 3.5, "errorPersistence": 0.9, "errorCorrelation": 0.5}}, labels=["a", "b"])
    assert options(state)["dayAheadConfig"] == {**presets.config_blocks()["dayAheadConfig"][0](), "enabled": True, "loadErrorPct": 3.5, "errorPersistence": 0.9, "errorCorrelation": 0.5}
    refused({}, {"rolling": True, "rollingWindowHours": 2, "rollingOverlapHours": 0, "dayAheadConfig": {"enabled": True, "loadErrorPct": 3.5}}, "(dayAheadConfig.errorPersistence)", "(dayAheadConfig.errorCorrelation)")
    kept = rs.apply(state, {"dayAheadConfig": {"lookaheadHours": 6}})
    assert rs.read(kept)["dayAheadConfig"]["loadErrorPct"] == 3.5 and rs.read(kept)["dayAheadConfig"]["lookaheadHours"] == 6


def test_the_auction_is_saved_field_by_field_and_checked() -> None:
    """The tool ``set_auction_inputs`` tells an agent to switch the auction on here."""
    state = rs.apply({}, {"marketSimConfig": {"enabled": True, "engine": "auction", "auction": {"network": "zones", "hours": 48}}})
    state = rs.apply(state, {"marketSimConfig": {"auction": {"ramps": True}}})
    block = options(state)["marketSimConfig"]
    assert block["engine"] == "auction"
    assert block["auction"] == {**presets.config_blocks()["marketSimConfig"][0]()["auction"], "network": "zones", "hours": 48, "ramps": True}
    refused({}, {"marketSimConfig": {"auction": {"network": "planets"}}}, "auction.network", "zones")
    refused({}, {"marketSimConfig": {"auction": {"hour": 24}}}, "auction.hour", "hours")
    assert options(rs.apply(state, {"marketSimConfig": {}}))["marketSimConfig"]["enabled"] is False


def test_retirement_and_the_capacity_market_are_saved_reach_a_run_and_are_checked() -> None:
    assert set(rs.run_modes.mode_keys()) <= set(presets.config_blocks())  # a saved block that is not in this list never reaches a run
    refused({}, {"capacityMarketConfig": {"enabled": True}}, "(capacityMarketConfig.marginPct)")
    refused({}, {"capacityMarketConfig": {"enabled": True, "mode": "fixed"}}, "(capacityMarketConfig.payment)")
    refused({}, {"retirementConfig": {"enabled": True, "rules": [{"component": "generators", "column": "carrier", "values": []}]}}, "at least one value")
    rules = [{"component": "generators", "column": "carrier", "values": ["coal"]}]
    market = {"enabled": True, "marginPct": 10, "credits": [{"carrier": "coal", "credit": 0.9}]}
    state = rs.apply({}, {"retirementConfig": {"enabled": True, "rules": rules}, "capacityMarketConfig": market}, labels=["a", "b"])
    assert options(state)["retirementConfig"] == {**presets.config_blocks()["retirementConfig"][0](), "enabled": True, "rules": rules}
    assert options(state)["capacityMarketConfig"] == {**presets.config_blocks()["capacityMarketConfig"][0](), **market}
    # Rolling is no reason to refuse the setting: a chain needs it for ST.
    assert options(rs.apply(state, {"rolling": True, "rollingWindowHours": 2, "rollingOverlapHours": 0}))["retirementConfig"]["enabled"]
