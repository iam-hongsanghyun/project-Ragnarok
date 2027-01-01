"""The inputs, refusals and results of the ten function fixes, reached as an agent reaches them: every call goes through the MCP tool to the app itself.

The model is that of ``_function_checks``: 1 bus, 1 generator, 1 load, 24 hours.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from numpy.testing import assert_allclose

from backend.app import main
from backend.app.session import model_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.run.queue import queue as run_queue
from backend.tests._function_checks import COST, LOST, SID, small
from backend.tests.run.test_flow_function_checks import TOTAL, Flow, L, box, edits


class Agent(Flow):
    """A project that only the MCP tools touch; a queued run is solved and stored at once."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(folder, monkeypatch)
        monkeypatch.setattr(run_queue, "_enqueue_payload", self._solved)
        monkeypatch.setattr(server, "_client", RagnarokClient(Config(api_base="http://test", session_id=SID, timeout=60.0), transport=httpx.ASGITransport(app=main.app)))

    def open(self, model: dict[str, Any], **settings: Any) -> None:
        super().open(model, **settings)
        state = model_store.get_app_state(SID) or {}
        shown = {**json.loads(state.get("project_ragnarok_settings") or "{}"), "showExperimental": True}
        model_store.set_app_state(SID, {**state, "project_ragnarok_settings": json.dumps(shown)}, replace=True)

    def call(self, tool: str, **arguments: Any) -> Any:
        return asyncio.run(server.mcp._tool_manager.call_tool(tool, arguments))

    def fails(self, tool: str, **arguments: Any) -> str:
        with pytest.raises(Exception) as err:  # noqa: PT011 - the server wraps the answer of the app
            self.call(tool, **arguments)
        return str(err.value)

    def refuses(self, scenario: dict[str, Any] | None = None, **options: Any) -> str:
        """The refusal of submit_solve, the same for a dry run, with nothing queued."""
        run, dry = (self.fails("submit_solve", scenario=scenario, options={**options, **extra}, wait=False, confirm=True) for extra in ({}, {"dryRun": True}))
        assert run == dry and self.sent == []
        return run

    def result(self, study: str, **options: Any) -> dict[str, Any]:
        """What get_study_result reads of a run that submit_solve queued."""
        job = self.call("submit_solve", options=options, wait=False, confirm=True)
        return self.call("get_study_result", run_name=self.found[job["jobId"]].run_name, study=study)

    def draw(self, *boxes: dict[str, Any], loop: dict[str, Any] | None = None) -> None:
        groups = [{"id": "one", "name": "One", "kind": "group"}, *([{"id": "loop", "name": "Loop", "kind": "loop", "loop": loop}] if loop else [])]
        assert self.call("save_flow", flow={"id": "f", "name": "F", "groups": groups, "nodes": list(boxes)}, confirm=True)["saved"] is True

    def go(self) -> dict[str, Any]:
        """run_flow until nothing waits: its last answer."""
        for _ in range(10):
            said = self.call("run_flow", confirm=True)
            if not said["waiting"] and not said["submittedJobs"]:
                return said
        return pytest.fail(f"it still waits: {said['waiting']}")


@pytest.fixture
def agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    return Agent(tmp_path, monkeypatch)


def about(agent: Agent, study: str) -> str:
    return str(agent.call("describe_studies", study=study)["studies"][0]["enable"])


def test_1_a_merchant_study_asks_where_the_price_comes_from(agent: Agent) -> None:
    agent.open(small())
    said = agent.refuses(merchantConfig={"enabled": True, "owner": "me"})
    assert "Where the price comes from" in said and "merchantConfig.priceSource" in said
    assert "priceSource" in about(agent, "merchant") and "required" in about(agent, "merchant")
    assert agent.result("merchant", merchantConfig={"enabled": True, "owner": "me", "priceSource": "lmp"})["ran"] is True


def test_2_a_convergence_loop_needs_its_stop_rule_and_says_how_it_ended(agent: Agent) -> None:
    """40, then 50 and 50 MW: the third pass costs what the second did."""
    boxes = [box("base", "base"), box("run", "solve", "base", group="loop"),
             box("carry", "feedback", "run", group="loop", rules=[{"from": "p_nom_opt", "to": "p_nom", "damping": 0, "offset": 50}])]
    agent.open(small())
    agent.draw(*boxes, loop={"mode": "convergence"})
    said = agent.fails("run_flow", confirm=True)
    assert all(w in said for w in ("the metric that has to settle", "the tolerance", "the highest number of passes"))
    agent.draw(*boxes, loop={"mode": "convergence", "metric": "total_cost", "tolerance": 0.01, "maxIterations": 4})
    ended = agent.go()["loops"]
    assert (ended[0]["passes"], ended[0]["converged"]) == (3, True) and "Converged after 3 passes" in ended[0]["message"]
    assert agent.call("get_flow")["plan"]["loops"] == ended


def test_3_an_override_holds_in_its_year_alone(agent: Agent) -> None:
    agent.open(small())
    boxes = lambda year: [box("base", "base"), box("it", "edit", "base", **edits(column="p_nom", value=50, year=year)), box("run", "solve", "it", group="loop")]  # noqa: E731
    years = {"mode": "years", "years": [2030, 2031]}
    agent.draw(*boxes(2033), loop=years)
    assert "it: override 1 is for 2033, but the years of the loop below it are 2030, 2031" in agent.fails("run_flow", confirm=True)
    agent.draw(*boxes(2031), loop=years)
    said = agent.go()
    cost = next(n["cache"] for n in said["flow"]["nodes"] if n["id"] == "run")
    assert_allclose([cost[y]["summary"]["total_cost"] for y in ("2030", "2031")], [TOTAL, L.sum() * COST], rtol=1e-6)
    assert any("2031" in note for note in said["loops"][0]["notes"])


def test_4_a_change_of_a_setting_or_of_the_model_makes_the_solve_stale(agent: Agent) -> None:
    agent.open(small())
    agent.draw(box("base", "base"), box("run", "solve", "base"))
    agent.go()

    def stale() -> list[str]:
        return [s["nodeId"] for s in agent.call("plan_flow")["steps"] if s["status"] == "stale"]

    assert stale() == []
    agent.call("set_run_settings", values={"loadSheddingCost": 2 * LOST}, confirm=True)
    assert stale() == ["run"]
    agent.go()
    assert stale() == []
    model_store.patch_sheet(SID, "generators", [{"op": "set", "row": 0, "column": "marginal_cost", "value": 20}])
    assert stale() == ["run"]


def test_5_an_edit_that_can_change_nothing_is_refused_by_name(agent: Agent) -> None:
    agent.open(small())
    agent.draw(box("base", "base"), box("it", "edit", "base", **edits(column="p_nom", name="h", value=1)), box("run", "solve", "it"))
    said = [agent.fails("run_flow", confirm=True, dry_run=dry) for dry in (False, True)]
    assert said[0] == said[1] and "it: the sheet generators has no row 'h', so its p_nom cannot be changed." in said[0]


def test_6_the_boxes_that_wait_are_named(agent: Agent) -> None:
    agent.open(small())
    agent.draw(box("base", "base"), box("run", "solve", "base"), box("read", "extract", "run", source="total_cost", targetVar="x"))
    expected = [{"nodeId": "read", "name": "read", "iteration": "default", "waitsFor": ["run"]}]
    assert agent.call("run_flow", confirm=True)["waiting"] == expected
    agent.found["job1"].status = "running"
    assert agent.call("get_flow")["plan"]["waiting"] == agent.call("plan_flow")["waiting"] == expected


def test_7_an_overnight_cost_without_its_rate_is_refused(agent: Agent) -> None:
    agent.open(small(overnight_cost=1000.0, lifetime=20))
    said = agent.refuses()
    assert "carry an overnight_cost but no discount_rate (g)" in said
    assert "carry an overnight_cost but no discount_rate (g)" in str(agent.call("validate_model", options={}))


def test_8_an_unknown_word_is_refused_with_the_ones_it_may_be(agent: Agent) -> None:
    agent.open(small())
    words = "ppaConfig.structure is 'swap', which is not one of cfd, floor, cap, collar. Choose one."
    asked = {"ppaConfig": {"enabled": True, "structure": "swap"}}
    assert words in agent.refuses(**asked)
    assert words in agent.call("validate_model", options=asked)["errors"]
    assert words in agent.fails("set_run_settings", values=asked, confirm=True)
    allowed = {f["path"]: f.get("allowed") for f in _fields(agent.call("describe_run_options", key="options.ppaConfig"))}
    assert allowed["options.ppaConfig.structure"] == ["cfd", "floor", "cap", "collar"]


def _fields(found: Any) -> list[dict[str, Any]]:
    """Every row with a ``path`` in an answer."""
    if isinstance(found, list):
        return [row for item in found for row in _fields(item)]
    if isinstance(found, dict):
        return ([found] if "path" in found else []) + [row for item in found.values() for row in _fields(item)]
    return []


@pytest.mark.parametrize("hours", [8760, 24])
def test_9_margin_and_capital_charge_are_of_the_same_year(agent: Agent, hours: int) -> None:
    """The least-cost size makes no profit, for a year of 8760 h and for one of the 24 h of the window."""
    agent.open(small(p_nom_extendable=True, lifetime=10, capital_cost=5000 * 24 / 8760), discountRate=0.05)
    asked = {"financeConfig": {"hoursPerYear": hours}}
    line = agent.result("company-statement", **asked)["result"]["companyStatement"]["companies"][0]
    charge = 5000 * 50 * hours / 8760
    assert_allclose([line["grossMargin"], line["capexAnnual"], line["ebit"]], [charge, charge, 0], rtol=1e-6, atol=0.02)
    assert all("hoursPerYear" in about(agent, s) for s in ("company-statement", "company-finance", "ess", "asset-swap"))


def test_10_a_convergence_study_with_nothing_to_draw_is_not_converged(agent: Agent) -> None:
    model = small(carrier="wind")
    model["carriers"] = [{"name": "wind"}]
    agent.open(model)
    asked = {"enabled": True, "forcedOutageRate": 0, "mttrHours": 1, "maxMembers": 4}
    job = agent.call("submit_solve", options={"convergenceConfig": asked}, wait=False, confirm=True)
    run = agent.found[job["jobId"]].run_name
    assert agent.call("get_study_result", run_name=run, study="convergence")["ran"] is False
    assert "Convergence-controlled sampling has no result" in str(agent.call("get_analytics", run_name=run))
    agent.open(small(p_nom=60.0))  # serves all of the demand, so no member has a shortfall
    found = agent.result("convergence", convergenceConfig=asked)["result"]["convergenceSampling"]
    assert (found["converged"], found["achievedMembers"], found["noShortfall"], found["notSampled"]) == (False, 4, True, None)
    assert "notSampled" in about(agent, "convergence")


def test_what_a_stored_run_does_not_hold_is_named_not_answered_with_nothing(agent: Agent) -> None:
    """A period, asset, carrier, group, order or row that the run has not got."""
    agent.open(small())
    run = agent.found[agent.call("submit_solve", options={}, wait=False, confirm=True)["jobId"]].run_name
    for tool, asked in (("get_run_analysis", {"topic": "setpoint-duals"}), ("get_run_analysis", {"topic": "duration-curve"}), ("get_asset_details", {}),
                        ("get_metric_options", {"focus": "generator"}), ("get_run_totals", {})):
        assert "not a multi-period" in agent.fails(tool, run_name=run, period=2099, **asked), tool
    assert "no asset 'zz'" in agent.fails("get_asset_details", run_name=run, names=["zz"])
    assert agent.call("get_asset_details", run_name=run, names=["g", "zz"])["notInRun"] == ["zz"]
    assert "no carrier 'zz'" in agent.fails("get_metric_options", run_name=run, focus="generator", carrier_filter=["zz"])
    assert "cannot be sorted by 'zz'" in agent.fails("compare_companies", run_name=run, sort_by="zz")
    assert "start -4 is no row" in agent.fails("get_run_series", run_name=run, sheet="generators-p", start=-4)
    assert "start -4 is no row" in agent.fails("get_derived", run_name=run, metric="load", start=-4)
    assert "no carrier zz" in agent.fails("get_statistics", run_name=run, metric="supply", carrier=["zz"])
    assert "Unknown aggregate_time" in agent.fails("get_statistics", run_name=run, metric="supply", aggregate_time="zz")
    assert "Unknown groupby 'zz'" in agent.fails("compare_run_statistics", run_names=[run, run], groupby="zz")
    rows = agent.call("compare_run_statistics", run_names=[run, run], metrics=["withdrawal"], groupby="bus")["items"][0]["statistics"]["withdrawal"]
    assert [r["carrier"] for r in rows if r["value"]] == ["b"]


def test_a_request_about_a_run_or_a_contract_is_used_whole_or_refused(agent: Agent) -> None:
    agent.open(small())
    run = agent.found[agent.call("submit_solve", options={}, wait=False, confirm=True)["jobId"]].run_name
    def pivot(**more: Any) -> str:
        return agent.fails("get_run_pivot", run_name=run, sheet="generators", values=["p"], **more)
    assert "No row of generators has carrier = zz" in pivot(filters=[{"scope": "component", "field": "carrier", "op": "in", "values": ["zz"]}])
    assert "would keep everything" in pivot(filters=[{"scope": "component", "field": "p_nom", "op": ">"}])
    assert "vals" in pivot(filters=[{"scope": "component", "field": "carrier", "op": "in", "vals": ["gas"]}])
    assert "endIndex 99 is past the last snapshot (23)" in pivot(end=99)
    hedge = {"enabled": True, "price": 40.0, "maxMw": 10.0}
    assert "maxMW" in agent.fails("optimize_procurement", prices=[10.0, 100.0], load_mw=10.0, forward={**hedge, "maxMW": 1.0})
    assert "bootstrap" in agent.fails("optimize_procurement", prices=[10.0, 100.0], load_mw=10.0, forward=hedge, bootstrap=-5)
    placed = small()
    placed["buses"][0].update(x=127.0, y=37.0)
    placed["generators"][0]["overnight_cost"] = 1000.0
    agent.open(placed)
    notes = agent.call("physical_risk_seed", class_of_carrier={"zz": "steel"}, confirm=True)["portfolioNotes"]
    assert any("No asset has the carrier zz" in n for n in notes)
