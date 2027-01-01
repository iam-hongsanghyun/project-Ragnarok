"""Tests for the experimental-function registry, config bundle, and MCP gating."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.app.project_settings import config_provider
from backend.app.session.payloads import RunPayload
from backend.component.demand.p2x import config_store
from backend.market.policy.constraints import control_panel
from backend.mcp import experimental as mcp_exp
from backend.mcp import server as mcp_server
from backend.mcp import unified as mcp_unified
from backend.mcp.catalogue import render_catalogue
from backend.mcp.tools.analysis import studies as study_tools
from backend.run.queue import queue as run_queue
from backend.run.scenarios import run_settings


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class _StubClient:
    """Minimal MCP client stub with configurable ``showExperimental`` app state."""

    def __init__(self, *, show_experimental: bool | None = None, saved: dict[str, Any] | None = None,
                 scenarios: dict[str, dict[str, Any]] | None = None, jobs: list[dict[str, Any]] | None = None) -> None:
        self.show_experimental = show_experimental
        self.saved = saved or {}  # app-state key -> value (stored as JSON text)
        self.scenarios = scenarios or {}  # id -> the options its run body carries
        self.jobs = jobs or []
        self.calls: list[str] = []
        self.session_id = "s"

    async def get_app_state(self) -> dict[str, Any]:
        if self.show_experimental is None:
            return {"state": {}}
        state = {**self.saved, mcp_exp.SETTINGS_KEY: {**self.saved.get(mcp_exp.SETTINGS_KEY, {}), "showExperimental": self.show_experimental}}
        return {"state": {key: json.dumps(value) for key, value in state.items()}}

    async def get_meta(self) -> dict[str, Any]:
        return {"sheets": []}

    async def list_scenarios(self) -> dict[str, Any]:
        return {"scenarios": [{"id": i, "label": i} for i in self.scenarios]}

    async def resolve_scenario(self, scenario_id: str, *, options_patch: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        return {"scenario": {}, "options": {**self.scenarios[scenario_id], **(options_patch or {})}, "scenarioLabel": scenario_id}

    async def validate_run(self, scenario: Any, options: Any) -> dict[str, Any]:
        return {"valid": True}

    async def export_lp(self, file_name: str, scenario: Any, options: Any) -> dict[str, Any]:
        self.calls.append("export_lp")
        return {"path": file_name}

    async def get_queue(self) -> dict[str, Any]:
        return {"jobs": self.jobs}

    async def rerun_queue_item(self, item_id: str) -> dict[str, Any]:
        self.calls.append("rerun_queue_item")
        return {"id": item_id}

    async def physical_risk_libraries(self) -> dict[str, Any]:
        self.calls.append("physical_risk_libraries")
        return {"hazards": ["flood"]}

    async def get_market_rules(self) -> dict[str, Any]:
        self.calls.append("list_market_rules")
        return {"groups": [], "names": [], "rows": [], "missing": []}

    async def _get(self, path: str, params: Any = None) -> dict[str, Any]:
        if path == "/api/chain/runs":
            self.calls.append("list_chain_runs")
            return {"runs": []}
        if path == "/api/fuel-costs/inputs":
            self.calls.append("get_fuel_inputs")
            return {"rows": []}
        return {}

    async def _post(self, path: str, body: Any = None) -> dict[str, Any]:
        if path == "/api/expansion/room":
            self.calls.append("list_expansion_room")
        return {"rows": []}

    async def get_analytics(self, run_name: str) -> dict[str, Any]:
        self.calls.append(f"get_analytics:{run_name}")
        return {"result": {"adequacy": {"lole": 0.0}, "outageMc": {"meanLole": 1.2}}}

    async def set_custom_dsl(self, text: str, *, allow_errors: bool = False) -> dict[str, Any]:
        return {"text": text}

    async def save_scenario(self, scenario_id: str, fields: dict[str, Any], *, activate: bool = False) -> dict[str, Any]:
        return {"id": scenario_id}

    async def submit_solve(self, scenario: Any, options: Any, *, staged: bool = False) -> dict[str, Any]:
        self.calls.append("submit_solve")
        return {"dryRun": True, "status": "checked", "options": options}


def _patch_client(monkeypatch: pytest.MonkeyPatch, stub: _StubClient) -> None:
    monkeypatch.setattr(mcp_server, "_client", stub)


# ── Registry integrity & config bundle ────────────────────────────────────────


def test_experimental_json_matches_registered_tools_and_studies() -> None:
    cfg = mcp_exp.load_experimental_config()
    entries = cfg["entries"]
    assert len(entries) >= 13
    assert isinstance(cfg.get("confirmed"), list)

    registered_tools = {t.name for t in mcp_server.mcp._tool_manager.list_tools()}
    registered_studies = {s["id"] for s in study_tools.STUDIES}

    seen_ids: set[str] = set()
    for entry in entries:
        assert entry["id"] not in seen_ids, f"duplicate entry id: {entry['id']}"
        seen_ids.add(entry["id"])
        assert entry["function"] and entry["items"] and entry["label"] and entry["reason"]
        for tool_name in entry.get("mcp_tools") or []:
            assert tool_name in registered_tools, f"unknown MCP tool in experimental.json: {tool_name}"
        for study_id in entry.get("studies") or []:
            assert study_id in registered_studies, f"unknown study id in experimental.json: {study_id}"


def test_config_bundle_exposes_experimental_registry() -> None:
    bundle = config_provider.load_bundle()
    payload = bundle.to_json()
    assert "experimental" in payload
    assert payload["experimental"] == mcp_exp.load_experimental_config()


# ── MCP tool gating (OFF -> refused, ON -> warning) ───────────────────────────


@pytest.mark.parametrize("tool_name", ["physical_risk_libraries", "list_market_rules", "list_chain_runs", "list_expansion_room", "get_fuel_inputs"])
def test_experimental_mcp_tool_refused_when_off(monkeypatch: pytest.MonkeyPatch, tool_name: str) -> None:
    stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool(tool_name, {}))
    assert out["status"] == "disabled"
    assert out["experimental"] is True
    assert out["tool"] == tool_name
    assert "Settings" in out["howToEnable"]
    assert stub.calls == [], "underlying client method must not run when disabled"


def test_experimental_mcp_tool_refused_by_default_when_setting_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubClient(show_experimental=None)
    _patch_client(monkeypatch, stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool("physical_risk_libraries", {}))
    assert out["status"] == "disabled"
    assert stub.calls == []


@pytest.mark.parametrize("tool_name", ["physical_risk_libraries", "list_market_rules", "list_chain_runs", "list_expansion_room", "get_fuel_inputs"])
def test_experimental_mcp_tool_runs_with_warning_when_on(monkeypatch: pytest.MonkeyPatch, tool_name: str) -> None:
    stub = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, stub)

    out = _run(mcp_server.mcp._tool_manager.call_tool(tool_name, {}))
    assert out.get("status") != "disabled"
    assert out["experimental"] is True
    assert "not yet user-confirmed" in out["experimentalWarning"]
    assert stub.calls == [tool_name]


# ── Experimental run options & studies ────────────────────────────────────────


def test_submit_solve_gates_experimental_options(monkeypatch: pytest.MonkeyPatch) -> None:
    off_stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, off_stub)

    # Core option passes freely when OFF.
    core = _run(mcp_server.mcp._tool_manager.call_tool(
        "submit_solve", {"options": {"dryRun": True}, "confirm": True},
    ))
    assert core["status"] == "checked"
    assert "experimentalWarning" not in core
    assert off_stub.calls == ["submit_solve"]

    # Experimental option refused when OFF.
    off_stub.calls.clear()
    refused = _run(mcp_server.mcp._tool_manager.call_tool(
        "submit_solve",
        {"options": {"dryRun": True, "outageMcConfig": {"enabled": True}}, "confirm": True},
    ))
    assert refused["status"] == "disabled"
    assert "outageMcConfig" in refused["detail"]
    assert off_stub.calls == []

    # Experimental option succeeds with warning when ON.
    on_stub = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, on_stub)
    allowed = _run(mcp_server.mcp._tool_manager.call_tool(
        "submit_solve",
        {"options": {"dryRun": True, "outageMcConfig": {"enabled": True}}, "confirm": True},
    ))
    assert allowed["status"] == "checked"
    assert allowed["experimental"] is True
    assert "experimentalWarning" in allowed
    assert on_stub.calls == ["submit_solve"]


@pytest.mark.parametrize("option", [
    {"chainRun": True},
    {"chainRun": {"stages": ["LT", "ST"]}},
    {"chainStage": {"kind": "dispatch"}},
    {"chainSettings": {"method": "sddp"}},
    {"retirementConfig": {"enabled": False, "parts": {"storage": {"enabled": True}}}},
    {"samplingConfig": {"enabled": True}},
])
@pytest.mark.parametrize("unified", [False, True])
def test_options_without_a_plain_switch_are_refused_when_off(monkeypatch: pytest.MonkeyPatch, option: dict[str, Any], unified: bool) -> None:
    """The stage chain (and other blocks) cannot be reached through ``submit_solve``, nor through the one ``call`` tool."""
    arguments = {"options": {"dryRun": True, **option}, "confirm": True}

    def submit() -> Any:
        if unified:
            return _run(mcp_unified.dispatch_call(tool="submit_solve", arguments=arguments))
        return _run(mcp_server.mcp._tool_manager.call_tool("submit_solve", arguments))

    off = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, off)
    refused = submit()
    assert refused["status"] == "disabled"
    assert next(iter(option)) in refused["detail"]
    assert off.calls == []

    on = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, on)
    assert "experimentalWarning" in submit()
    assert on.calls == ["submit_solve"]


@pytest.mark.parametrize("option", [
    {"samplingConfig": {"enabled": False, "blockSize": 24}}, {"chainRun": False}, {"chainSettings": {}}, {"outageMcConfig": {"samples": 5}},
    {"rollingConfig": {"enabled": True, "horizonHours": 24}}, {"pathwayConfig": {"enabled": True}}, {"stochasticConfig": {"enabled": True}}, {"riskPreference": {"alpha": 0.9, "omega": 0.5}},
    {"mgaConfig": {"enabled": True}}, {"securityConstrainedConfig": {"enabled": True}}, {"powerFlowConfig": {"enabled": True}}, {"contingencyConfig": {"enabled": True}},
    {"iterativeExpansion": {"enabled": True}}, {"reserveConfig": {"enabled": True}}, {"annualBudgets": {"enabled": True}}, {"carbonPriceSchedule": [{"year": 2030, "price": 50}]},
])
def test_switched_off_and_open_options_pass_when_off(monkeypatch: pytest.MonkeyPatch, option: dict[str, Any]) -> None:
    stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, stub)
    out = _run(mcp_server.mcp._tool_manager.call_tool("submit_solve", {"options": option, "confirm": True}))
    assert out["status"] == "checked" and "experimentalWarning" not in out


# ── Every way to start a run passes the same check ────────────────────────────

_SAMPLING = {"samplingConfig": {"enabled": True}}
_SCENARIOS = {"plain": {}, "sampled": _SAMPLING, "fuel": {"modelOverrides": [{"sheet": "RAGNAROK_SimMarket", "name": "a", "column": "b", "value": 1}]}}


def _call(tool: str, arguments: dict[str, Any], unified: bool = False) -> Any:
    if unified:
        return _run(mcp_unified.dispatch_call(tool=tool, arguments=arguments))
    return _run(mcp_server.mcp._tool_manager.call_tool(tool, arguments))


@pytest.mark.parametrize("unified", [False, True])
@pytest.mark.parametrize(("tool", "arguments", "named"), [
    ("submit_scenario", {"scenario_id": "sampled", "confirm": True}, "samplingConfig"),
    ("submit_scenario", {"scenario_id": "plain", "options_patch": _SAMPLING, "confirm": True}, "samplingConfig"),
    ("submit_scenario", {"scenario_id": "fuel", "confirm": True}, "RAGNAROK_SimMarket"),
    ("submit_scenarios", {"scenario_ids": ["plain", "sampled"], "confirm": True}, "scenario 'sampled'"),
    ("submit_scenarios", {"confirm": True}, "RAGNAROK_SimMarket"),
    ("export_lp", {"options": _SAMPLING}, "samplingConfig"),
    ("export_lp", {"scenario_id": "sampled"}, "samplingConfig"),
    ("rerun_queue_item", {"item_id": "new", "confirm": True}, "outageMcConfig"),
    ("rerun_queue_item", {"item_id": "patched", "confirm": True}, "RAGNAROK_SimMarket"),
    ("rerun_queue_item", {"item_id": "old", "confirm": True}, "chainRun"),
])
def test_every_run_path_is_refused_when_off(monkeypatch: pytest.MonkeyPatch, tool: str, arguments: dict[str, Any], named: str, unified: bool) -> None:
    jobs = [{"id": "new", "optionsOn": ["chainSettings", "outageMcConfig"]}, {"id": "old", "chain": True},
            {"id": "patched", "optionsOn": ["modelOverrides"], "overrideSheets": ["RAGNAROK_SimMarket"]}]
    off = _StubClient(show_experimental=False, scenarios=_SCENARIOS, jobs=jobs)
    _patch_client(monkeypatch, off)
    refused = _call(tool, arguments, unified)
    assert refused["status"] == "disabled" and refused["tool"] == tool
    assert named in refused["detail"] and "howToEnable" in refused
    assert off.calls == []

    on = _StubClient(show_experimental=True, scenarios=_SCENARIOS, jobs=jobs)
    _patch_client(monkeypatch, on)
    assert "experimentalWarning" in _call(tool, arguments, unified)
    assert on.calls


@pytest.mark.parametrize(("tool", "arguments"), [
    ("submit_scenario", {"scenario_id": "plain", "confirm": True}),
    ("submit_scenario", {"scenario_id": "sampled", "options_patch": {"samplingConfig": {"enabled": False}}, "confirm": True}),
    ("submit_scenarios", {"scenario_ids": ["plain"], "confirm": True}),
    ("export_lp", {}),
    ("rerun_queue_item", {"item_id": "plain", "confirm": True}),
])
def test_core_runs_pass_on_every_path_when_off(monkeypatch: pytest.MonkeyPatch, tool: str, arguments: dict[str, Any]) -> None:
    stub = _StubClient(show_experimental=False, scenarios=_SCENARIOS, jobs=[{"id": "plain", "optionsOn": ["chainSettings", "reserveConfig"]}])
    _patch_client(monkeypatch, stub)
    out = _call(tool, arguments)
    assert out.get("status") != "disabled" and "experimentalWarning" not in out
    assert stub.calls


_SAVED = [
    ({mcp_exp.CONTROLS_KEY: _SAMPLING}, "samplingConfig", {"enabled": False}),
    ({mcp_exp.CONTROLS_KEY: {"scenario": {"outageMcConfig": {"enabled": True}}}}, "outageMcConfig", {"enabled": False}),
    ({mcp_exp.SETTINGS_KEY: {"advancedSolve": {"twoStage": True}}}, "twoStage", {"enabled": False}),
    ({mcp_exp.RFNBO_KEY: {"enabled": True}}, "rfnboConfig", {"enabled": False}),
    ({mcp_exp.CONTROL_SWITCHES_KEY: {"version": 1, "rules": [{"id": "r", "on": False}]}}, "controlSwitches", []),
]


@pytest.mark.parametrize(("saved", "key", "off_value"), _SAVED)
@pytest.mark.parametrize(("tool", "arguments", "field"), [
    ("submit_solve", {"confirm": True}, "options"),
    ("submit_scenario", {"scenario_id": "plain", "confirm": True}, "options_patch"),
    ("submit_scenarios", {"scenario_ids": ["plain"], "confirm": True}, "options_patch"),
    ("export_lp", {}, "options"),
])
def test_saved_experimental_options_are_refused_when_off(
    monkeypatch: pytest.MonkeyPatch, saved: dict[str, Any], key: str, off_value: Any, tool: str, arguments: dict[str, Any], field: str,
) -> None:
    """A run that states nothing takes the project's saved options, so those are checked too; stating one off clears it."""
    stub = _StubClient(show_experimental=False, saved=saved, scenarios=_SCENARIOS)
    _patch_client(monkeypatch, stub)
    refused = _call(tool, arguments)
    assert refused["status"] == "disabled" and refused["savedOptions"] == [key]
    assert key in refused["detail"] and "clear the saved option" in refused["detail"]
    assert json.dumps({key: off_value}) in refused["howToClear"]
    assert stub.calls == []

    assert _call(tool, {**arguments, field: {key: off_value}}).get("status") != "disabled"
    assert stub.calls


def test_saved_options_that_change_no_run_pass_when_off(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubClient(show_experimental=False, saved={
        mcp_exp.CONTROLS_KEY: {"samplingConfig": {"enabled": False}, "scenario": _SAMPLING}, mcp_exp.RFNBO_KEY: {"enabled": False},
        mcp_exp.CONTROL_SWITCHES_KEY: {"version": 1, "rules": [{"id": "r", "on": True}]}, "ragnarok:chain:settings": {"method": "sddp"},
    })
    _patch_client(monkeypatch, stub)
    assert _call("submit_solve", {"confirm": True})["status"] == "checked"


def test_saved_settings_that_cannot_be_read_do_not_let_a_run_through(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubClient(show_experimental=False)

    async def broken() -> dict[str, Any]:
        raise RuntimeError("no answer")

    stub.get_app_state = broken  # type: ignore[method-assign]
    _patch_client(monkeypatch, stub)
    with pytest.raises(Exception, match="no answer"):
        _call("submit_solve", {"confirm": True})
    assert stub.calls == []


def test_the_saved_keys_and_the_completed_run_match_the_backend() -> None:
    """The MCP reads the settings by itself: hold it to what the server really adds to a run."""
    assert mcp_exp.CONTROLS_KEY == run_settings.CONTROLS_KEY and mcp_exp.SETTINGS_KEY == run_settings.SETTINGS_KEY
    assert mcp_exp.RFNBO_KEY == config_store.APP_STATE_KEY and mcp_exp.CONTROL_SWITCHES_KEY == control_panel.STATE_KEY
    registered = [k for e in mcp_exp.load_experimental_config()["entries"] for k in e.get("options") or []]
    advanced = {"flexDemandFixed": True, "twoStage": True, "riskPreference": {"alpha": 0.9, "omega": 0.5},
                "iterativeExpansion": {"enabled": True}, "cofiringConfig": {"enabled": True}}
    state = {
        run_settings.CONTROLS_KEY: json.dumps({"scenario": {k: {"enabled": True} for k in registered if k.endswith("Config")}}),
        run_settings.SETTINGS_KEY: json.dumps({"advancedSolve": advanced}),
    }
    _, completed = run_settings.payload_defaults(state)
    server_side = {k for k, _ in mcp_exp.enabled_experimental_options(completed)}
    assert server_side and server_side <= {k for k, _ in mcp_exp.enabled_experimental_options(mcp_exp.saved_run_options(state))}


def test_a_queue_item_records_the_options_a_rerun_would_use() -> None:
    options = {"mgaConfig": {"enabled": True}, "samplingConfig": {"enabled": False}, "retirementConfig": {"parts": {"a": {"enabled": True}}},
               "chainRun": "path", "outageMcConfig": {"samples": 5}, "riskPreference": {"alpha": 0.9}, "controlSwitchesApplied": [{"id": "r"}],
               "modelOverrides": [{"sheet": "generators", "name": "g", "column": "p_nom", "value": 1}]}
    summary = run_queue._queue_summary(RunPayload(model={}, scenario={}, options=options))
    used = {k for k, _ in mcp_exp.enabled_experimental_options(dict.fromkeys(summary["optionsOn"], True))}
    assert used == {k for k, _ in mcp_exp.enabled_experimental_options(options)} | {"controlSwitches"}
    assert summary["overrideSheets"] == ["generators"]


# ── The four market and policy functions that are not experimental ────────────


@pytest.mark.parametrize(("tool_name", "arguments"), [
    ("set_custom_dsl", {"text": "gen(coal) <= 1000"}),
    ("set_annual_budget", {"component": "generators", "name": "g", "attribute": "e_sum_max", "annual": 1.0}),
    ("set_carbon_price", {"scenario_id": "a", "price": 50.0}),
])
def test_constraints_limits_and_carbon_stay_open(monkeypatch: pytest.MonkeyPatch, tool_name: str, arguments: dict[str, Any]) -> None:
    _patch_client(monkeypatch, _StubClient(show_experimental=False))
    out = _run(mcp_server.mcp._tool_manager.call_tool(tool_name, arguments))
    assert out.get("status") != "disabled" and "experimental" not in out


def test_the_four_exceptions_are_not_in_the_register() -> None:
    entries = mcp_exp.load_experimental_config()["entries"]
    items = {(e["function"], i) for e in entries for i in e["items"]}
    sheets = {s for e in entries for s in e["sheets"]}
    for item in (("policy/constraints", "constraints"), ("policy/constraints", "constraintsAdvanced"), ("policy/limits", "annualBudgets"),
                 ("policy/carbon", "carbon"), ("market/reserves", "reserve")):
        assert item not in items
    assert not sheets & {f"RAGNAROK_{s}" for s in ("Constraints", "CustomDSL", "AnnualBudgets", "PeriodBudgets", "CarrierOutputCap",
                                                   "CarrierOutputFloor", "CarbonSchedules")}
    for tool in ("set_custom_dsl", "get_annual_budgets", "set_annual_budget", "apply_annual_budgets", "get_carbon_price", "set_carbon_price",
                 "set_carbon_schedule", "delete_carbon_schedule", "cluster_network", "cluster_network_hac"):
        assert mcp_exp.entry_for_tool(tool) is None
    for study in ("reserves", "annual-budgets", "rolling", "pathway", "stochastic", "near-optimal", "power-flow", "contingency", "security-constrained"):
        assert mcp_exp.entry_for_study(study) is None


def test_get_study_result_and_describe_studies_mark_experimental(monkeypatch: pytest.MonkeyPatch) -> None:
    off_stub = _StubClient(show_experimental=False)
    _patch_client(monkeypatch, off_stub)

    # Core study works when OFF.
    core = _run(mcp_server.mcp._tool_manager.call_tool(
        "get_study_result", {"run_name": "r1", "study": "adequacy"},
    ))
    assert core["ran"] is True
    assert "experimentalWarning" not in core

    # Experimental study refused when OFF.
    refused = _run(mcp_server.mcp._tool_manager.call_tool(
        "get_study_result", {"run_name": "r1", "study": "outage-mc"},
    ))
    assert refused["status"] == "disabled"
    assert "outage-mc" in refused["detail"]

    # Experimental study returns warning when ON.
    on_stub = _StubClient(show_experimental=True)
    _patch_client(monkeypatch, on_stub)
    allowed = _run(mcp_server.mcp._tool_manager.call_tool(
        "get_study_result", {"run_name": "r1", "study": "outage-mc"},
    ))
    assert allowed["ran"] is True
    assert allowed["experimental"] is True
    assert "experimentalWarning" in allowed

    # describe_studies flags experimental studies and leaves core studies unmarked.
    described = _run(study_tools.describe_studies())
    by_id = {s["id"]: s for s in described["studies"]}
    assert by_id["outage-mc"].get("experimental") is True
    assert by_id["market-simulation"].get("experimental") is True
    assert by_id["bid-strategy"].get("experimental") is True
    assert by_id["asset-swap"].get("experimental") is True
    assert by_id["ess"].get("experimental") is True
    assert "experimental" not in by_id["adequacy"]
    assert "experimental" not in by_id["merchant"]
    assert "experimental" not in by_id["ppa"]


def test_tool_catalogue_marks_experimental_tools() -> None:
    tools = mcp_server.mcp._tool_manager.list_tools()
    overview = render_catalogue(tools)
    assert "experimental" in overview
    market_text = render_catalogue(tools, "market")
    assert "[R, experimental] list_market_rules:" in market_text
    pr_text = render_catalogue(tools, "physical_risk")
    assert "[R, experimental] physical_risk_libraries:" in pr_text
    assert "[R, experimental] list_plants:" in render_catalogue(tools, "composites")
    assert "experimental]" not in render_catalogue(tools, "inspect")


@pytest.mark.parametrize("on", [False, True])
def test_lists_say_which_tools_and_studies_are_off(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    _patch_client(monkeypatch, _StubClient(show_experimental=on))
    area = asyncio.run(mcp_server.mcp._tool_manager.call_tool("tool_catalogue", {"area": "composites"}))
    assert ("list_plants: OFF. " in area) is not on
    found = asyncio.run(mcp_unified.dispatch_call(action="search", query="list_plants"))["matches"]
    assert all(("off" in t) is (t["experimental"] and not on) for t in found)
    assert ("off" in asyncio.run(mcp_unified.dispatch_call(action="describe", tool="list_plants"))) is not on
    studies = asyncio.run(mcp_server.mcp._tool_manager.call_tool("describe_studies", {}))["studies"]
    assert {bool(s.get("off")) for s in studies if s.get("experimental")} == {not on}
    assert not any("off" in s for s in studies if not s.get("experimental"))
