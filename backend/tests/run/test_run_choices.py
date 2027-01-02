"""The list of what a run can solve (``scenarios/run_choices.py``): its reasons are those of the run, a run that names its choice solves it, and nothing of
the project is changed by asking."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from backend import experimental
from backend.app.session import model_store
from backend.paths import REPO_ROOT
from backend.run.queue import queue as run_queue
from backend.run.scenarios import run_choices
from backend.structure.stages.market_clock import jobs
from backend.tests._function_checks import SID
from backend.tests.market.procurement.test_procurement_run import H, one_hour
from backend.tests.mcp.test_mcp_results_function_checks import Agent
from backend.tests.run.test_queue_dry_run import HOURS, grid

OFFER = {"offer": "A", "price": 40, "max_mw": 20}


@pytest.fixture()
def agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    return Agent(tmp_path, monkeypatch)


def switch(shown: bool) -> None:
    state = model_store.get_app_state(SID) or {}
    held = {**json.loads(state.get(experimental.SETTINGS_KEY) or "{}"), "showExperimental": shown}
    model_store.set_app_state(SID, {**state, experimental.SETTINGS_KEY: json.dumps(held)}, replace=True)


def controls() -> dict[str, Any]:
    return model_store.get_app_state(SID) or {}


def row(listed: dict[str, Any], choice: str) -> dict[str, Any]:
    return next(r for group in ("what", "how", "add") for r in listed[group] if r["id"] == choice)


def choices(agent: Agent, solve: str | None = None, *chosen: str, **more: Any) -> dict[str, Any]:
    return agent.call("list_run_choices", solve=solve, with_items=list(chosen), **more)


def refused(agent: Agent, solve: str, *chosen: str, **options: Any) -> str:
    return agent.fails("submit_solve", run_choice={"solve": solve, "with": list(chosen)}, options=options, wait=False, confirm=True)


def test_the_list_names_what_is_missing_and_where_and_changes_nothing(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False)
    before = controls()
    listed = choices(agent)
    assert listed["solve"] == "grid" and listed["ok"] and row(listed, "grid")["chosen"] and row(listed, "power-flow")["available"]
    rolling = row(listed, "rolling")
    assert not rolling["available"] and "length of a rolling window" in rolling["reasons"][0] and "Structure > Horizon" in rolling["place"] and rolling["item"]
    assert "make a site first" in row(listed, "procurement")["reasons"][0]
    assert any("fromYear" in r for r in row(listed, "companies")["reasons"]) and row(listed, "companies")["without"]["dryRun"]
    assert controls() == before


@pytest.mark.parametrize(("solve", "one", "two"), [("power-flow", "rolling", None), ("grid", "rolling", "sclopf"), ("grid", "retirement", "two-stage")])
def test_a_refused_pair_has_the_reason_of_the_run(agent: Agent, solve: str, one: str, two: str | None) -> None:
    agent.open(grid(), loadShedding=False, rolling=True, rollingWindowHours=2, rollingOverlapHours=0)
    pair = [c for c in (one, two) if c]
    listed = choices(agent, solve, *pair[:-1])
    grey = row(listed, pair[-1])
    assert not grey["available"]
    said = refused(agent, solve, *pair)
    assert all(reason in said for reason in grey["reasons"]), (grey["reasons"], said)
    assert row(choices(agent, solve if two else "grid", *([] if two else pair[:-1])), pair[-1])["available"]  # taken back, it is free
    assert agent.sent == []


def test_each_choice_starts_the_run_it_names(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False, rolling=True, rollingWindowHours=2, rollingOverlapHours=0)
    before = controls()
    for solve, chosen, holds in (
        ("grid", [], None), ("grid", ["rolling"], "rollingConfig"), ("clearing", [], "marketSimConfig"), ("power-flow", [], "powerFlowConfig"),
        ("contingency", [], "contingencyConfig"), ("grid", ["sclopf"], "securityConstrainedConfig"),
    ):
        listed = choices(agent, solve, *chosen)
        assert listed["ok"], listed["reasons"]
        job = agent.call("submit_solve", run_choice={"solve": solve, "with": chosen}, wait=False, confirm=True)
        sent = agent.sent[-1].options
        on = {k for k in ("rollingConfig", "marketSimConfig", "powerFlowConfig", "contingencyConfig", "securityConstrainedConfig") if (sent.get(k) or {}).get("enabled")}
        assert on == ({holds} if holds else set()) and "runChoice" not in sent
        name = agent.found[job["jobId"]].run_name
        meta = next(r for r in agent.call("list_runs")["runs"] if r["name"] == name)
        assert meta["solved"]["id"] == solve and meta["solved"]["with"] == [row(listed, c)["label"] for c in chosen]
    assert controls() == before
    # without a choice the run is the project's, as before
    agent.call("submit_solve", wait=False, confirm=True)
    assert agent.sent[-1].options["rollingConfig"]["enabled"]


def test_a_site_of_procurement_and_what_it_does_not_go_with(agent: Agent) -> None:
    agent.open(one_hour(OFFER), loadShedding=False, reserveConfig={"enabled": False, "fraction": 0.1})
    assert choices(agent, "procurement")["ok"]
    grey = row(choices(agent, "procurement"), "reserve")
    assert grey["reasons"] and grey["reasons"][0] in refused(agent, "procurement", "reserve")
    pair = next(p for p in row(choices(agent, pairs=True), "procurement")["notWith"] if p["id"] == "reserve")
    assert pair["reason"] == " ".join(grey["reasons"])
    job = agent.call("submit_solve", run_choice={"solve": "procurement", "with": []}, wait=False, confirm=True)
    found = agent.call("get_study_result", run_name=agent.found[job["jobId"]].run_name, study="procurement")
    assert found["result"]["procurement"]["total"] == pytest.approx(10 * 40 * H)


def test_the_stages_and_the_companies_start_their_own_way(agent: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    agent.open(grid(), loadShedding=False, rollingWindowHours=2, rollingOverlapHours=0)
    assert choices(agent, "stages")["ok"]
    queued: list[Any] = []
    monkeypatch.setattr(run_queue, "_enqueue_payload", lambda payload: agent._queued(queued.append(payload) or payload))
    agent.call("submit_solve", run_choice={"solve": "stages", "with": []}, wait=False, confirm=True)
    assert run_choices.solved(queued[0].options)["with"] == []  # the windows of ST are the chain's, not a choice
    assert len(queued) == 1 and (queued[0].options.get("chainStage") or queued[0].options.get("chainRun"))
    agent.call("set_run_settings", values={"windowEnd": HOURS[0]}, confirm=True)
    assert any("at least two snapshots" in r for r in row(choices(agent), "stages")["reasons"])
    agent.call("set_run_settings", reset=["windowEnd"], confirm=True)
    assert "nothing" not in refused(agent, "stages", "mga") and "MGA" in refused(agent, "stages", "mga")
    monkeypatch.setattr(jobs, "start", lambda *_a, **_k: pytest.fail("started without its inputs"))
    said = refused(agent, "companies")
    assert all(r in said for r in row(choices(agent), "companies")["reasons"][:2])
    assert "POST /api/market/runs" in agent.client.post("/api/queue", json={"sessionId": SID, "options": {"runChoice": {"solve": "companies"}}}).json()["detail"]


def test_a_choice_that_contradicts_the_options_or_is_none(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False)
    assert "powerFlowConfig" in refused(agent, "grid", powerFlowConfig={"enabled": True})
    assert "power-flow" in refused(agent, "wind") and "rolling" in refused(agent, "grid", "wind")
    assert agent.sent == []


def test_a_run_solves_one_thing(agent: Agent) -> None:
    """More than one is refused however it is named, and a project that has two on says so and picks none."""
    agent.open(grid(), loadShedding=False)
    for said in (
        refused(agent, "grid", "power-flow"),  # not reachable as a condition
        agent.fails("submit_solve", run_choice={"solve": ["clearing", "power-flow"]}, wait=False, confirm=True),
        agent.fails("submit_solve", options={"marketSimConfig": {"enabled": True}, "powerFlowConfig": {"enabled": True}}, wait=False, confirm=True),
    ):
        assert "solves one thing" in said and "Run > Flow" in said
    state = controls()
    held = json.loads(state.get("ragnarok:session:controls") or "{}")
    live = held.get("scenario") or {}
    both = {"scenario": {**live, **{k: {**(live.get(k) or {}), "enabled": True} for k in ("marketSimConfig", "powerFlowConfig")}}}
    model_store.set_app_state(SID, {**state, "ragnarok:session:controls": json.dumps({**held, **both})}, replace=True)
    listed = agent.call("list_run_choices")
    assert listed["solve"] is None and sorted(listed["several"]) == ["clearing", "power-flow"] and not listed["ok"] and "Market clearing" in listed["reasons"][0]
    assert not any(r["chosen"] for r in listed["what"])
    assert "solves one thing" in agent.fails("submit_solve", wait=False, confirm=True)
    agent.call("submit_solve", run_choice={"solve": "power-flow"}, wait=False, confirm=True)
    assert agent.sent[-1].options["powerFlowConfig"]["enabled"] and not agent.sent[-1].options["marketSimConfig"]["enabled"]


def test_the_conditions_are_those_the_solve_takes(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False, rolling=True, rollingWindowHours=2, rollingOverlapHours=0)
    check = agent.call("list_run_choices", solve="power-flow")
    assert row(check, "power-flow")["available"]  # the thing to solve itself can be chosen; the condition that is on does not go with it
    assert not row(check, "rolling")["accepted"] and row(check, "rolling")["chosen"] and not check["ok"]
    assert row(choices(agent, "power-flow"), "mga")["accepted"] is False and row(choices(agent, "grid"), "mga")["accepted"]


def test_a_flow_is_started_as_a_flow(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False)
    assert "no Flow yet" in row(choices(agent), "flow")["reasons"][0]
    made = agent.call("get_flow")["flow"]
    empty = {**made, "nodes": [n for n in made["nodes"] if n["kind"] != "solve"]}
    agent.call("save_flow", flow=empty, confirm=True)
    assert "no box that solves" in row(choices(agent), "flow")["reasons"][0]
    lacking = {**made, "nodes": [{**n, "params": {"carbonPrice": "high"}} if n["kind"] == "policy" else n for n in made["nodes"]]}
    agent.call("save_flow", flow=lacking, confirm=True)
    assert "carbonPrice" in row(choices(agent), "flow")["reasons"][0]
    agent.call("save_flow", flow=made, confirm=True)
    listed = choices(agent, "flow")
    assert listed["ok"] and not any(r["accepted"] for r in [*listed["how"], *listed["add"]])
    out = agent.call("submit_solve", run_choice={"solve": "flow"}, wait=False, confirm=True)
    assert len(out["submittedJobs"]) == 1
    assert "POST /api/flow/run" in agent.client.post("/api/queue", json={"sessionId": SID, "options": {"runChoice": {"solve": "flow"}}}).json()["detail"]
    switch(False)
    assert "flow" not in {r["id"] for r in agent.call("list_run_choices")["what"]}


def test_an_experimental_row_is_not_listed_while_the_switch_is_off(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False, samplingConfig={"enabled": True, "mode": "count", "blockCount": 1, "blockSize": 2})
    assert row(choices(agent), "stages")["experimental"]
    switch(False)
    listed = agent.call("list_run_choices")
    ids = {r["id"] for group in ("what", "how", "add") for r in listed[group]}
    assert {"grid", "power-flow", "rolling", "reserve"} <= ids and not {"stages", "companies", "procurement", "clearing", "sampling"} & ids
    assert listed["left"]  # the project has one on that is not shown
    answer = agent.call("submit_solve", run_choice={"solve": "stages", "with": []}, wait=False, confirm=True)
    assert answer["status"] == "disabled" and "Experimental" in str(answer) and agent.sent == []


def test_a_hidden_function_that_is_on_gives_no_warning_and_is_not_in_a_run_that_names_its_choice(agent: Agent) -> None:
    agent.open(grid(), loadShedding=False, samplingConfig={"enabled": True, "mode": "count", "blockCount": 1, "blockSize": 2})
    state = controls()
    held = json.loads(state["ragnarok:session:controls"])
    held["scenario"]["procurementConfig"] = {"enabled": True}  # left on by an earlier run; the project has no site
    model_store.set_app_state(SID, {**state, "ragnarok:session:controls": json.dumps(held)}, replace=True)
    missing = agent.call("get_world_state")["settingProblems"]
    assert {"setting": "procurementConfig", "reason": row(choices(agent, "procurement"), "procurement")["reasons"][0]} in missing
    assert missing[0]["reason"] in refused(agent, "procurement")
    assert choices(agent, "grid")["ok"]
    switch(False)
    assert "settingProblems" not in agent.call("get_world_state")
    assert not [f for f in agent.call("check_model")["findings"] if f["code"] == "run_mode"]
    listed = agent.call("list_run_choices")
    assert listed["solve"] == "grid" and listed["ok"] and len(listed["left"]) == 2
    agent.call("submit_solve", run_choice={"solve": "grid"}, wait=False, confirm=True)
    sent = agent.sent[-1].options
    assert not sent["procurementConfig"]["enabled"] and not sent["samplingConfig"]["enabled"]


def test_an_engine_that_is_gone_is_named_by_the_list_without_snapshots_too(agent: Agent) -> None:
    agent.open({k: v for k, v in grid().items() if k != "snapshots"}, loadShedding=False)
    state = controls()
    settings = {**json.loads(state.get(experimental.SETTINGS_KEY) or "{}"), "backend": "mago"}
    model_store.set_app_state(SID, {**state, experimental.SETTINGS_KEY: json.dumps(settings)}, replace=True)
    listed = agent.call("list_run_choices")
    assert not listed["ok"] and "mago" in listed["reasons"][0] and listed["reasons"] == listed["problems"]


def _starts(agent: Agent) -> dict[str, str]:
    """What the dry run of the screen, that of the queue and the run say to the project as it is."""
    checked = agent.client.post("/api/validate", json={"sessionId": SID}).json()
    out = {"screen": " ".join(checked.get("errors") or [checked.get("detail", "")])}
    for name, dry in (("dry run", True), ("run", False)):
        answer = agent.client.post("/api/queue", json={"sessionId": SID, "options": {"dryRun": dry}})
        assert answer.status_code == 400, (name, answer.text)
        out[name] = answer.json()["detail"]
    return out


def test_the_dry_run_and_the_run_name_everything_that_is_missing(agent: Agent) -> None:
    curve = {"generators-marginal_cost-pw": [{"name": "g1", "p_pu": 0, "marginal_cost": 10}, {"name": "g1", "p_pu": 1, "marginal_cost": 20}]}
    weights = [{"id": n, "name": n, "weight": 0.5, "overrides": []} for n in "ab"]
    for model, on in (
        (grid(), {"procurementConfig": {"enabled": True}}),
        ({**grid(), **curve}, {"stochasticConfig": {"enabled": True, "scenarios": weights}}),  # was refused only in the worker
        (grid(), {"capacityMarketConfig": {"enabled": True}, "reserveConfig": {"enabled": True}}),  # the first is refused before the other is read
        (grid(), {"reserveConfig": {"enabled": True, "requirementType": "half"}, "rampConfig": {"enabled": True}}),  # a word that is no choice
    ):
        agent.open(model, loadShedding=False)
        state = controls()
        held = json.loads(state.get("ragnarok:session:controls") or "{}")
        held["scenario"] = {**(held.get("scenario") or {}), **on}
        model_store.set_app_state(SID, {**state, "ragnarok:session:controls": json.dumps(held)}, replace=True)
        missing = [p["reason"] for p in agent.call("get_world_state")["settingProblems"]]
        assert missing
        for start, said in _starts(agent).items():
            assert [r for r in missing if r not in said] == [], (start, on)
    assert agent.sent == []


def test_the_list_and_a_run_without_a_module(tmp_path: Path) -> None:
    shutil.copytree(REPO_ROOT / "backend", tmp_path / "backend", ignore=lambda at, names: [
        n for n in names if n in ("tests", "__pycache__") or (Path(at).name == "data" and Path(at).parent.name == "backend" and n not in ("config", "__init__.py"))])
    shutil.rmtree(tmp_path / "backend/market/procurement")
    code = (
        "from fastapi.testclient import TestClient\nfrom backend.app.main import app\nfrom backend.app.session import model_store\n"
        f"model_store.save_model('s', {grid()!r}, filename='x')\n"
        "model_store.set_app_state('s', {'project_ragnarok_settings': '{\"showExperimental\": true}'})\n"
        "r=TestClient(app).get('/api/session/run-choices', params={'session_id': 's'}).json()\n"
        "ids={x['id'] for g in ('what','how','add') for x in r[g]}\n"
        "assert r['ok'] and {'grid','rolling','clearing','power-flow'} <= ids and 'procurement' not in ids, (r['reasons'], ids)\nprint('listed')\n"
    )
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=tmp_path, env={**os.environ, "RAGNAROK_DATA_DIR": str(tmp_path / "data"), "PYTHONPATH": str(tmp_path)},
                          capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    assert "listed" in done.stdout, done.stderr[-2000:]
