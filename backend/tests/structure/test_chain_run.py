"""MT and ST in one run (models A and B of test_chain_paths): the same result as the two runs with Apply in between."""
from __future__ import annotations

import asyncio
import json
import queue
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.hook_registry import module_hooks
from backend.app.main import app
from backend.app.outages import maintenance_schedule
from backend.app.session import model_store, session_store
from backend.app.session.payloads import RunPayload
from backend.results.results.history import run_store
from backend.run.engine import plan_paths as paths
from backend.run.engine.results import run_pypsa
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue
from backend.run.queue import worker
from backend.run.queue.progress import solve_progress
from backend.run.queue.submit import _resolve_payload_model
from backend.structure.stages.chain import definition, plans, report, settings
from backend.tests.structure.test_chain_paths import SCENARIO, _cost, _limit_plan, _model, _run
from backend.tests.structure.test_chain_stages import ROLLING, STEP4, _mt

client = TestClient(app)
BASE = {"snapshotStart": 0, "snapshotCount": 200, "snapshotWeight": 1.0, "enableLoadShedding": False, **ROLLING, "chainSettings": STEP4}


def _chain(st: dict[str, Any] | None = None, *links: dict[str, Any]) -> dict[str, Any]:
    out = definition.standard()
    out["stages"][-1]["settings"] = st or {}
    if links:
        out["links"] = [{"from": "mt", "to": "st", **link} for link in links]
    return out


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "RUNS_DIR", tmp_path / "runs")
    return tmp_path


def _work(folder: Path, model: dict[str, Any], chain: Any = True, **options: Any) -> tuple[str, dict[str, Any]]:
    """Submit and let the queue's own worker run it, in this process. ``(signal, outcome.json)``."""
    data = module_hooks.run_submit({"model": model, "scenario": dict(SCENARIO), "options": {**BASE, "chainRun": chain, **options}})
    job = folder / "job"
    job.mkdir(exist_ok=True)
    queue_files._write_json_atomic(job / "payload.json", queue_files._payload_to_dict(RunPayload(**data)))
    signal: queue.Queue[Any] = queue.Queue()
    worker._solve_worker(str(job / "payload.json"), signal)  # type: ignore[arg-type]
    return signal.get_nowait()[0], json.loads((job / "outcome.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("which", [{"limit": True}, {"reservoir": True}])
def test_one_run_gives_what_mt_apply_and_rolling_give(store: Path, which: dict[str, bool]) -> None:
    model = _model(**which)
    made = _mt(model)["chainPlan"]["rows"]
    sheet, _ = plans.apply_rows(model, settings.to_settings(settings.clean(STEP4)), made)
    apart = _cost(_run({**model, paths.SHEET: sheet}))

    before = json.dumps(model)
    signal, outcome = _work(store, model)
    assert signal == "ok" and json.dumps(model) == before
    st = run_store.get_run(outcome["runName"])
    assert _cost(st["result"]) == pytest.approx(apart, rel=1e-6)
    assert apart < 1_500_000  # without a plan: 1,550,000 (A) and worse (B)
    kept = st["options"]["chainRun"]
    assert run_store.get_run(kept["mtRun"])["result"]["chainPlan"]["rows"] == made
    assert kept["definition"]["links"] == definition.standard()["links"]
    mt, st_meta = sorted(run_store.list_runs(), key=lambda r: not r.get("chainStage"))
    assert (mt["tags"], mt["resolutionHours"]) == (["MT plan"], 4) and st_meta["tags"] == ["ST on an MT plan"]
    assert mt["totalDemandMwh"] == pytest.approx(30_000) and st_meta["totalDemandMwh"] == pytest.approx(30_000)  # 100 h x 100 MW + 100 h x 200 MW


def test_only_linked_quantities_pass_and_a_link_sets_its_method(store: Path) -> None:
    model = _model(limit=True, reservoir=True)
    _, outcome = _work(store, model, _chain(None, {"quantity": "yearly_limits", "method": "hard"}))
    (plan,) = plans.summary(run_store.get_run(outcome["runName"])["model"], settings.to_settings({}))
    assert (plan["name"], plan["ownMethod"]) == ("C-e_sum_max", "hard")


def test_a_plan_of_the_project_is_replaced_in_the_run_only(store: Path) -> None:
    """The project's plan puts all of C in window 1 (2,400,000); the run follows the plan MT made."""
    wrong = _limit_plan(20.0)
    wrong[1]["value"] = 10_000.0
    model = _model(limit=True, plan=wrong)
    _, outcome = _work(store, model)
    assert _cost(run_store.get_run(outcome["runName"])["result"]) < 775_000
    assert model[paths.SHEET] == wrong


def test_the_failing_stage_is_named_and_mt_stays(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Backend:
        fails = "ST"

        def run(self, model: Any, scenario: Any, options: Any) -> Any:
            if ("ST" if options["rollingConfig"]["enabled"] else "MT") == self.fails:
                raise ValueError("infeasible")
            return run_pypsa(model, scenario, options)

    backend = Backend()
    monkeypatch.setattr(worker, "get_backend", lambda _name: backend)
    assert _work(store, _model(limit=True))[1]["error"] == "ST: infeasible"
    assert len(run_store.list_runs()) == 1 and run_store.list_runs()[0]["chainStage"]
    backend.fails = "MT"
    signal, outcome = _work(store, _model(limit=True))
    assert (signal, outcome["status"], outcome["error"]) == ("err", "error", "MT: infeasible")
    assert len(run_store.list_runs()) == 1


def test_progress_names_the_stage_and_starts_again(tmp_path: Path) -> None:
    reporter = solve_progress.ProgressReporter(tmp_path)
    reporter.part("MT")
    reporter.solve_started()
    assert solve_progress.read_progress(tmp_path)["part"] == "MT"  # type: ignore[index]
    reporter.part("ST")
    assert solve_progress.read_progress(tmp_path) == {"phase": "building", "solveIndex": None, "solveCount": None, "part": "ST"}


# ── the definition ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("change,says", [
    (lambda d: d["stages"].pop(), "one dispatch stage"),
    (lambda d: d["stages"].append({"id": "st", "kind": "rolling"}), "its own id"),
    (lambda d: d["stages"].append({"id": "p2", "kind": "adequacy"}), "at most one invest"),
    (lambda d: d["stages"][1].update(settings={"samples": 200}), "placeMethod"),
    (lambda d: d["links"][0].update(method="samples"), "method fixed"),
    (lambda d: (d["stages"].pop(1), d.update(links=[k for k in d["links"] if k["quantity"] != "capacities"])), "must go from the adequacy stage"),
    (lambda d: d["stages"][2].update(kind="market"), "kind must be"),
    (lambda d: d["stages"][2].update(settings={"ltStepHours": 3}), "stage mt: unknown setting ltStepHours. Known: stepHours"),
    (lambda d: d["stages"][2].update(settings={"stepHours": 0}), "stage mt: Chain setting stepHours"),
    (lambda d: d["stages"].insert(0, d["stages"].pop(2)), "stage lt: LT cannot run after MT"),
    (lambda d: d["stages"].reverse(), "stage mt: MT cannot run after ST"),
    (lambda d: d["stages"].append({"id": "st2", "kind": "rolling"}), "stage st2: a second ST stage is not built"),
    (lambda d: (d["stages"].pop(0), d["stages"][0].update(settings={"adequacyLoop": "on"})), "stage pasa: building to a reliability target"),
    (lambda d: d.update(loops=[{"maxRounds": 4}]), "loops are not built"),
    (lambda d: d["stages"][3].update(settings={"windowHours": 24, "overlapHours": 24}), "shorter than the window"),
    (lambda d: d["stages"][3].update(settings={"windw": 1}), "unknown setting windw"),
    (lambda d: d["stages"][3].update(settings={"window": "week"}), "window must be"),
    (lambda d: d["stages"][3].update(settings={"windowHours": 0}), "above 0"),
    (lambda d: d["links"][-1].update(quantity="outages"), "produces"),
    (lambda d: d["links"].append(d["links"][-1]), "stated twice"),
    (lambda d: d["links"][-1].update(method="soft"), "method must be"),
    (lambda d: d["links"][-1].update(band=1), "band must be"),
    (lambda d: d["links"][-1].update({"from": "st", "to": "mt"}), "must go from mt to st"),
    (lambda d: d["links"].clear(), "nothing passes"),
])
def test_a_definition_that_cannot_run_is_refused_by_name(change: Any, says: str) -> None:
    raw = definition.standard()
    change(raw)
    with pytest.raises(HTTPException) as err:
        definition.check(raw)
    assert says in err.value.detail


def test_every_problem_names_its_card() -> None:
    raw = definition.standard()
    raw["stages"][2]["settings"] = {"stepHours": -1, "windw": 2}
    raw["links"][-1]["band"] = 2
    found, problems = definition.examine(raw)
    assert found is None
    assert [(p["stage"], (p["link"] or {}).get("quantity")) for p in problems] == [("mt", None), ("mt", None), (None, "storage_level")]


def test_a_setting_of_a_stage_goes_over_the_projects_and_one_left_out_does_not() -> None:
    chain = definition.standard()
    chain["stages"][2]["settings"] = {"stepHours": 2}
    chain["stages"][3]["settings"] = {"outages": "average", "windowHours": 50}
    data = {"model": _model(limit=True), "scenario": dict(SCENARIO), "options": {**BASE, "chainSettings": {**STEP4, "band": 0.5}}}
    plain = module_hooks.run_submit({**data, "options": {**data["options"], "chainRun": True}})["options"]
    own = module_hooks.run_submit({**data, "options": {**data["options"], "chainRun": chain}})["options"]
    assert own["chainSettings"] == {**plain["chainSettings"], "stepHours": 2.0, "outages": "average"}
    assert own["rollingConfig"] == {**plain["rollingConfig"], "horizonHours": 50.0}  # a chain setting is no rolling setting


def test_st_again_takes_the_outages_of_a_new_definition_and_keeps_what_mt_ran_with() -> None:
    from backend.structure.stages.chain import runner

    old, new = definition.standard(), definition.standard()
    old["stages"][3]["settings"] = {"outages": "samples", "outageSamples": 2.0}
    new["stages"][2]["settings"], new["stages"][3]["settings"] = {"stepHours": 2}, {"outages": "samples", "outageSamples": 3}
    options = {"chainSettings": {**STEP4, "outages": "samples", "outageSamples": 2}, "rollingConfig": ROLLING["rollingConfig"], "chainRun": {"definition": old}}
    _, again = runner.st_only({}, options, "mt", [], new, {"outageSamples": 5})
    assert (again["chainSettings"]["outageSamples"], again["chainSettings"]["stepHours"]) == (3, 4)
    assert [s.get("settings") for s in again["chainRun"]["definition"]["stages"][2:]] == [{"stepHours": 4}, {"outages": "samples", "outageSamples": 3}]
    _, again = runner.st_only({}, options, "mt", [], None, {"outageSamples": 5})
    assert again["chainRun"]["definition"]["stages"][3]["settings"]["outageSamples"] == 5


def test_window_settings_of_the_stage_go_over_the_projects() -> None:
    project = {"enabled": False, "horizonHours": 100, "overlapHours": 24}
    assert definition.rolling_config(definition.check(_chain()), project) == {**project, "enabled": True}
    month = definition.rolling_config(definition.check(_chain({"window": "month", "lookaheadDays": 3, "windowHours": ""})), project)
    assert (month["window"], month["lookaheadDays"], month["horizonHours"]) == ("month", 3.0, 100)
    with pytest.raises(HTTPException, match="shorter than the window"):
        definition.rolling_config(definition.check(_chain({"windowHours": 24})), project)


@pytest.mark.parametrize("change,says", [
    (lambda m, o: (m["generators"][0].update(p_nom_extendable=True), o.update(iterativeExpansion={"enabled": True})), "line impedances"),
    (lambda m, o: m["storage_units"][0].update(cyclic_state_of_charge=True), "non-cyclic"),
    (lambda m, o: o.update(stochasticConfig={"enabled": True}), "stochastic"),
    (lambda m, o: o.update(chainStage={"kind": "dispatch"}), "already contains"),
])
def test_a_chain_that_would_stop_later_is_refused_at_submit(change: Any, says: str) -> None:
    model, options = _model(reservoir=True), {**BASE, "chainRun": True}
    change(model, options)
    with pytest.raises(HTTPException, match=says):
        module_hooks.run_submit({"model": model, "scenario": dict(SCENARIO), "options": options})


# ── project, HTTP and MCP ────────────────────────────────────────────────────


def test_definition_preview_and_submit_over_http_and_mcp(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    model_store.save_model("default", _model(limit=True), filename="case.xlsx", scenario_name="")
    asked: dict[str, Any] = {}

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    async def solve(**kwargs: Any) -> dict[str, Any]:
        asked.update(kwargs)
        return {"status": "done"}

    monkeypatch.setattr(server, "_client", Direct())
    monkeypatch.setattr(chain_tools, "submit_solve", solve)
    chain = _chain({"windowHours": 100, "overlapHours": 0}, {"quantity": "yearly_limits", "band": 0.5})

    async def go() -> None:
        assert (await chain_tools.get_chain_definition())["isStandard"]
        await chain_tools.set_chain_definition(chain, confirm=True)
        assert (await chain_tools.get_chain_definition())["definition"] == definition.check(chain)
        seen = await chain_tools.preview_chain(options=dict(BASE))
        assert seen["canRun"] and seen["st"]["windowHours"] == 100 and seen["mt"]["stepHours"] == 4 and seen["canPlan"]["yearly_limits"] == 1
        assert seen["definition"] == definition.check(chain)
        refused = await chain_tools.preview_chain(options={**BASE, "stochasticConfig": {"enabled": True}})
        assert not refused["canRun"] and "stochastic" in refused["problem"]
        await chain_tools.submit_chain(confirm=True)
        assert asked["options"] == {"chainRun": True}

    asyncio.run(go())
    payload = _resolve_payload_model(RunPayload(sessionId="default", scenario=dict(SCENARIO), options={**BASE, "chainRun": True}))
    assert payload.options["chainRun"]["definition"] == definition.check(chain)  # the project's own, read by the run
    assert run_queue._queue_summary(payload)["chain"] is True
    assert client.post("/api/chain/definition", json={"definition": {"version": 1, "stages": [], "links": []}}).status_code == 400
    assert client.post("/api/chain/definition", json={"definition": None}).json()["isStandard"]


# ── PASA, MT and ST in one run ───────────────────────────────────────────────


def _with_need(**extra: Any) -> dict[str, Any]:
    """Model A with a cheap unit M that needs two days. Load is 100 MW until 04:00 of day 5, then 200 MW: days 1 to 4 have most room."""
    model = _model(limit=True, **extra)
    model["generators"].append({"name": "M", "bus": "b", "carrier": "gas", "p_nom": 60.0, "marginal_cost": 5.0, "maintainable": True, "maintenance_duration": 48.0})
    return model


def _out_days(run: str) -> list[str]:
    """Days on which M does not run at all."""
    days: dict[str, float] = {}
    for r in run_store.get_run(run)["result"]["outputs"]["series"]["generators-p"]:
        day = str(r["snapshot"])[:10]
        days[day] = days.get(day, 0.0) + abs(float(r["M"]))
    return [d for d, mwh in days.items() if mwh < 1e-6]


def test_pasa_gives_the_dates_and_both_stages_keep_them(store: Path) -> None:
    model = _with_need()
    before = json.dumps(model)
    signal, outcome = _work(store, model)
    assert signal == "ok", outcome
    st = outcome["runName"]
    seen = report.compare(st, settings.to_settings({}))
    (unit,) = seen["maintenance"]["units"]
    assert unit["name"] == "M" and [(o["start"], o["end"]) for o in unit["outages"]] == [("2030-01-01", "2030-01-02")]
    assert _out_days(st) == _out_days(seen["mt"]["run"]) == ["2030-01-01", "2030-01-02"]
    assert json.dumps(model) == before
    assert any("PASA gave dates to 1 outage" in x for x in run_store.get_run(st)["result"]["narrative"])
    # ST again: same dates, without placing anything again.
    again = report.st_again(st, None, {"band": 0.5})
    assert again["model"][maintenance_schedule.SHEET][0]["start"] == "2030-01-01" and again["options"]["chainRun"]["maintenance"]["placed"] == 1


def test_dates_of_the_project_stay_and_a_chain_without_pasa_refuses_the_need(store: Path) -> None:
    placed = {"component": "generators", "name": "M", "start": "2030-01-03", "end": "2030-01-04", "source": "placed"}
    without = _chain()
    without["stages"] = [s for s in without["stages"] if s["kind"] != "adequacy"]
    without["links"] = definition.plan_links(without)
    with pytest.raises(HTTPException, match=r"generators M.*Place maintenance"):
        _work(store, _with_need(), without)
    for chain in (True, without):
        st = _work(store, _with_need(**{maintenance_schedule.SHEET: [placed]}), chain)[1]["runName"]
        assert _out_days(st) == ["2030-01-03", "2030-01-04"] and report.compare(st, settings.to_settings({}))["maintenance"] is None


def test_maintenance_that_does_not_fit_stops_the_chain_before_mt(store: Path) -> None:
    rules = {"RAGNAROK_MaintenanceRules": [{"rule": "excluded", "start": "01-01", "end": "12-31"}]}
    signal, outcome = _work(store, _with_need(**rules))
    assert signal == "err" and outcome["error"].startswith("PASA: ") and "It would fit without: excluded period 01-01 to 12-31" in outcome["error"]
    assert run_store.list_runs() == []
    with pytest.raises(HTTPException, match="rule must be one of"):
        _work(store, _with_need(RAGNAROK_MaintenanceRules=[{"rule": "x"}]))
