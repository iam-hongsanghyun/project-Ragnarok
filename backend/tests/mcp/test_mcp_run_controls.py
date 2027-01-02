"""The live run controls through the MCP tools: load a scenario into them, save one from them, staged runs, and the scenario table."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.mcp import server
from backend.mcp.tools.model import model_check as model_check_tools
from backend.mcp.tools.policy import carbon_pricing as carbon_tools
from backend.mcp.tools.results import store as store_tools
from backend.mcp.tools.run import live
from backend.mcp.tools.run import options as options_tools
from backend.mcp.tools.run import queue as queue_tools
from backend.mcp.tools.run import scenarios as scenarios_tools
from backend.run.scenarios import presets as scenario_presets
from backend.run.scenarios import run_settings


def _preset(sid: str, **fields: Any) -> dict[str, Any]:
    base = {"id": sid, "label": sid.upper(), "snapshotStart": 0, "snapshotEnd": 99, "snapshotWeight": 1, "carbonPrice": 0, "discountRate": 0.05,
            "forceLp": False, "enableLoadShedding": True, "loadSheddingCost": 1000}
    return scenario_presets.build_scenario_preset({**base, **fields})


class _Fake:
    """One project of 24 hours with two scenarios, a carbon curve and its app state."""

    def __init__(self) -> None:
        self.presets = {
            "a": _preset("a", carbonPrice=30, essConfig={"enabled": True, "bus": "n1"}),
            "b": _preset("b", modelOverrides=[{"sheet": "generators", "name": "g1", "column": "p_nom", "value": 5}]),
        }
        self.state: dict[str, str] = {}
        self.curves = [{"id": "low", "name": "Low", "schedule": [{"year": 2030, "price": 50.0}]}]
        self.sent: list[tuple[Any, ...]] = []
        self.session_id = "s"

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        return {}  # the preview of a curve, which refuses none here

    async def get_meta(self) -> Any:
        return {"snapshotCount": 24, "filename": "demo"}

    async def get_app_state(self) -> Any:
        return {"state": dict(self.state)}

    async def set_app_state(self, state: dict[str, str], *, replace: bool) -> Any:
        assert replace is False
        self.state.update(state)

    async def list_scenarios(self) -> Any:
        return {"scenarios": [{"id": i, "label": p["label"]} for i, p in self.presets.items()]}

    async def get_scenario(self, scenario_id: str) -> Any:
        return {"scenario": self.presets[scenario_id]}

    async def activate_scenario(self, scenario_id: str) -> Any:
        return {"activeScenarioId": scenario_id}

    async def save_scenario(self, scenario_id: str, fields: dict[str, Any], *, activate: bool = False) -> Any:
        self.sent.append(("save", scenario_id, fields))
        return {}

    async def resolve_scenario(self, scenario_id: str, **_: Any) -> Any:
        return {"scenario": {"carbonPrice": self.presets[scenario_id]["carbonPrice"]}, "options": {"snapshotEnd": 24}}

    async def validate_run(self, scenario: Any, options: Any) -> Any:
        self.sent.append(("validate", scenario, options))
        return {"valid": True}

    async def export_lp(self, file_name: str, scenario: Any, options: Any) -> Any:
        self.sent.append(("lp", scenario, options))
        return {}

    async def submit_solve(self, scenario: Any, options: Any, *, staged: bool = False) -> Any:
        self.sent.append(("submit", staged))
        return {"id": "j1", "status": "staged" if staged else "queued"}

    async def promote_run(self, name: str) -> Any:
        return {"filename": name}

    async def import_queue_item(self, item_id: str) -> Any:
        return {"scenario": {"carbonPrice": 7}, "options": {"snapshotStart": 2, "snapshotEnd": 6}}

    async def get_analytics(self, name: str) -> Any:
        return {"scenario": {"carbonPrice": 12}, "options": {"reserveConfig": {"enabled": True}}, "snapshotStart": 3, "snapshotEnd": 9}

    async def list_carbon_schedules(self) -> Any:
        return {"schedules": self.curves}

    async def set_static_sheets(self, sheets: dict[str, Any]) -> Any:
        self.curves = scenario_presets.read_carbon_library(sheets)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> _Fake:
    f = _Fake()
    monkeypatch.setattr(server, "_client", f)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    return f


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_the_live_fields_are_the_fields_of_a_saved_scenario() -> None:
    assert set(live.FIELDS) == scenario_presets.scenario_fields() - {"label", "notes", "modelOverrides"}
    assert scenario_presets.config_blocks()["pathwayConfig"][0]() == live.NO_PATHWAY and scenario_presets.config_blocks()["rollingConfig"][0]() == live.NO_ROLLING
    assert (live.CONTROLS_KEY, live.SETTINGS_KEY) == (run_settings.CONTROLS_KEY, run_settings.SETTINGS_KEY)


def test_loading_a_scenario_makes_the_next_run_use_it(fake: _Fake) -> None:
    fake.state = {live.SETTINGS_KEY: json.dumps({"solverName": "highs", "discountRate": 0.1})}
    out = _run(scenarios_tools.set_active_scenario("a", load=True))
    assert out["controls"] == {"snapshotStart": 0, "snapshotEnd": 24, "snapshotCount": 24}  # held inside the model's snapshots
    scenario, options = run_settings.payload_defaults(fake.state)
    assert scenario["carbonPrice"] == 30 and scenario["discountRate"] == 0.05
    assert options["essConfig"]["bus"] == "n1" and options["snapshotCount"] == 24
    assert json.loads(fake.state[live.SETTINGS_KEY])["solverName"] == "highs"  # other settings stay


def test_activating_alone_leaves_the_controls(fake: _Fake) -> None:
    assert _run(scenarios_tools.set_active_scenario("a")) == {"activeScenarioId": "a"} and fake.state == {}


def test_a_scenario_saved_from_the_controls_carries_every_run_mode(fake: _Fake) -> None:
    _run(scenarios_tools.set_active_scenario("a", load=True))
    _run(scenarios_tools.save_scenario("c", {"label": "C", "carbonPrice": 45}, from_current=True))
    fields = fake.sent[-1][2]
    assert fields["carbonPrice"] == 45 and fields["essConfig"]["bus"] == "n1" and fields["loadSheddingCost"] == 1000
    assert set(fields) <= scenario_presets.scenario_fields()
    assert _run(live.get_run_controls())["controls"]["carbonPrice"] == 30


def test_restoring_the_controls_of_a_run(fake: _Fake) -> None:
    _run(scenarios_tools.set_active_scenario("a", load=True))
    assert "controls" not in _run(store_tools.promote_run("r"))
    out = _run(store_tools.promote_run("r", restore_controls=True))
    assert (out["controls"]["snapshotStart"], out["controls"]["snapshotEnd"]) == (3, 9)
    scenario, options = run_settings.payload_defaults(fake.state)
    assert scenario["carbonPrice"] == 12 and options["reserveConfig"]["enabled"] and "essConfig" not in options
    _run(queue_tools.load_queue_item("j", restore_controls=True))
    assert run_settings.payload_defaults(fake.state)[1]["snapshotCount"] == 4


def test_a_staged_run_is_not_started_or_waited_for(fake: _Fake) -> None:
    assert _run(queue_tools.submit_solve(staged=True))["status"] == "staged"
    assert _run(scenarios_tools.submit_scenarios(["a", "b"], staged=True, wait=True))["queued"] == 2
    assert [s for s in fake.sent if s[0] == "submit"] == [("submit", True)] * 3


def test_the_scenario_table_names_what_differs(fake: _Fake) -> None:
    out = _run(scenarios_tools.compare_scenarios())
    rows = {r["setting"]: r["values"] for r in out["differences"]}
    assert rows["carbonPrice"] == {"a": 30, "b": 0} and rows["model.generators.g1.p_nom"] == {"a": None, "b": 5}
    assert "discountRate" not in rows and out["sameSettings"] > 0
    assert len(_run(scenarios_tools.compare_scenarios(["a", "b"], include_same=True))["same"]) == out["sameSettings"]


def test_checks_and_lp_of_a_saved_scenario(fake: _Fake) -> None:
    _run(model_check_tools.validate_model(scenario_id="a", options={"forceLp": True}))
    assert fake.sent[-1] == ("validate", {"carbonPrice": 30}, {"snapshotEnd": 24, "forceLp": True})
    _run(options_tools.export_lp(scenario_id="a"))
    assert fake.sent[-1] == ("lp", {"carbonPrice": 30}, {"snapshotEnd": 24})


def test_the_carbon_library_can_be_edited(fake: _Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    _run(carbon_tools.set_carbon_schedule("high", [{"year": 2040, "price": 90}, {"year": 2030, "price": 60}], name="High"))
    assert [p["id"] for p in fake.curves] == ["low", "high"] and [r["year"] for r in fake.curves[1]["schedule"]] == [2030, 2040]
    _run(carbon_tools.set_carbon_schedule("low", name="Lower"))
    assert fake.curves[0] == {"id": "low", "name": "Lower", "schedule": [{"year": 2030, "price": 50.0}]}
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    assert _run(carbon_tools.delete_carbon_schedule("low"))["status"] == "preview" and len(fake.curves) == 2
    _run(carbon_tools.delete_carbon_schedule("low", confirm=True))
    assert [p["id"] for p in fake.curves] == ["high"]
    assert "error" in _run(carbon_tools.delete_carbon_schedule("low", confirm=True))
