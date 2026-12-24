"""Several policy sets in one start: how they are set and checked, one run for each after the other, and stored runs side by side."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.session import model_store
from backend.market.market.companies import market_ledger, project_finance
from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.structure.stages.market_baseline.side_by_side import compare_runs
from backend.market.structure.stages.market_clock import in_turn, jobs
from backend.market.structure.stages.market_clock.parts import Parts
from backend.market.structure.stages.market_clock.settings import (
    SettingsError,
    changed,
    clean,
    one_each,
)
from backend.tests._market_example import dispatch, sheets
from backend.tests.market.structure.test_market_runs import SETTINGS, SID, client  # noqa: F401 - a fixture
from backend.tests.market.structure.test_market_stages import _run

TAX = {"policy": "tax", "instrument": "carbon_price", "applies_to": "all", "value": 10, "unit": "currency/t"}


def test_one_policy_set_or_several() -> None:
    assert one_each({"seed": 1}) == [{"seed": 1}] and one_each({"seed": 1, "policy": "a"}) == [{"seed": 1, "policy": "a"}]
    assert one_each(clean({"seed": 1, "policies": ["", "a"]})) == [{"seed": 1}, {"seed": 1, "policy": "a"}]
    # One set is `policy`, and each of the two takes the place of the other.
    assert clean({"policies": ["a"]}) == {"policy": "a"} and clean({"policies": [None]}) == {} and clean({"policies": []}) == {}
    assert changed({"policies": ["", "a"]}, {"policy": "b"}) == {"policy": "b"} and changed({"policies": ["", "a"]}, {"policy": None}) == {}
    assert changed({"policy": "b"}, {"policies": ["", "a"]}) == {"policies": ["", "a"]} and changed({"policy": "b"}, {"seed": 1}) == {"policy": "b", "seed": 1}
    for wrong, said in (({"policy": "a", "policies": ["", "b"]}, "one of them"), ({"policies": ["a", "a"]}, "a is named twice"), ({"policies": ["", ""]}, "no policy is named twice"),
                        ({"policies": "a"}, "a list")):
        with pytest.raises(SettingsError, match=said):
            clean(wrong)


def _wait(client: TestClient, names: list[str]) -> list[dict[str, Any]]:  # noqa: F811
    until = time.time() + 90
    seen: list[tuple[str, ...]] = []
    while time.time() < until:
        now = {r["run"]: r for r in client.get("/api/market/runs").json()["runs"]}
        seen.append(tuple(now[n]["status"] for n in names))
        if not any(s in ("queued", "starting", "running") for s in seen[-1]):
            break
        time.sleep(0.2)
    assert all(states.count("running") + states.count("starting") <= 1 for states in seen), seen
    return [now[n] for n in names]


def test_a_start_with_two_sets_runs_one_after_the_other(client: TestClient) -> None:  # noqa: F811
    tables = sheets("zonal", RAGNAROK_SimPolicies=[TAX])
    tables["RAGNAROK_SimProjects"] = [r | {"co2": 0} for r in tables["RAGNAROK_SimProjects"]]  # a project under a carbon price says what it emits
    model_store.save_model(SID, tables)
    own = {"sessionId": SID, "settings": SETTINGS | {"policies": ["", "tax", "gone"]}}
    said = client.post("/api/market/check", json=own).json()
    assert not said["ok"] and said["runs"] == 3 and [p for p in said["problems"]] == ["gone: policy: gone is not in RAGNAROK_SimPolicies"]
    assert any(n.startswith("no policy: RAGNAROK_SimPolicies has rows") for n in said["notes"]) and any(n.startswith("2030: ") for n in said["notes"])
    assert client.post("/api/market/runs", json=own).status_code == 422 and client.get("/api/market/runs").json()["runs"] == []

    own["settings"]["policies"] = ["", "tax"]
    first = client.post("/api/market/runs", json=own | {"title": "t"}).json()
    names = first["together"]
    assert first["run"] == names[0] and first["status"] in ("queued", "starting", "running")
    ends = _wait(client, names)
    assert [r["error"] for r in ends] == [None, None]
    assert [(r["status"], r["title"], r["settings"].get("policy"), r["done"]) for r in ends] == [("done", "t: no policy", None, 5), ("done", "t: tax", "tax", 5)]
    found = client.post("/api/market/baseline/side-by-side", json={"runs": names}).json()
    assert [r["policy"] for r in found["runs"]] == ["", "tax"] and found["years"] == [2030]
    assert client.post("/api/market/baseline/side-by-side", json={"runs": names[:1]}).status_code == 422
    for n in names:
        assert client.delete(f"/api/market/runs/{n}").status_code == 200


def test_a_run_that_waits_can_be_stopped_continued_and_outlives_its_queue(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Nobody starts the queue here, as after a crash."""
    class Gone:
        def poll(self) -> int:
            return 0

    monkeypatch.setattr("backend.market.structure.stages.market_clock.files.subprocess.Popen", lambda *a, **k: Gone())
    names = jobs.start_together(sheets("zonal"), [SETTINGS, SETTINGS | {"seed": 8}])["together"]
    assert [jobs.describe(n)["status"] for n in names] == ["interrupted", "interrupted"]
    from backend.market.structure.stages.market_clock.files import hold
    from backend.market.structure.stages.market_clock.store import RunStore

    lock = hold(RunStore.queue_path(names[0]))
    assert lock is not None
    assert [jobs.describe(n)["status"] for n in names] == ["queued", "queued"] and jobs.stop(names[1])["status"] == "stopped"
    lock.close()
    worked: list[str] = []
    monkeypatch.setattr(in_turn.subprocess, "run", lambda args, **k: worked.append(args[-1]))
    in_turn.work_through(names[0], [*names, "deleted"])
    assert worked == names[:1]  # the stopped one is passed over
    assert jobs.describe(names[0])["status"] == "interrupted"  # its process said nothing
    assert not RunStore.queue_path(names[0]).exists()


def _nobody(tables: Tables, step: Row) -> Tables:
    return {"decisions": []}


@pytest.mark.parametrize("stages", [("LT",), ("LT", "ST")])
def test_runs_side_by_side_show_what_a_policy_changes(stages: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    parts = Parts(_nobody, dispatch, market_ledger.run, project_finance.run)
    grant = {"policy": "grant", "instrument": "investment_subsidy", "applies_to": "wind_s", "value": 0.5, "unit": "0-1"}
    tables = sheets("zonal", RAGNAROK_SimPolicies=[grant])
    _run(stages, tables, parts, "plain")
    _run(stages, tables, parts, "with", policy="grant")
    found = compare_runs(["plain", "with"])
    assert [(r["policy"], r["stages"]) for r in found["runs"]] == [("", list(stages)), ("grant", list(stages))] and found["years"] == [2030, 2031]
    price = {(r["year"], r["project"]): r["needed_price"] for r in found["projects"]}
    assert price[2030, "wind_s"][0] / 2 < price[2030, "wind_s"][1] < price[2030, "wind_s"][0]  # half of the investment, all of the upkeep
    assert price[2030, "wind_n"][0] == pytest.approx(price[2030, "wind_n"][1])
    assert found["runs"][0]["capacity_mw"] == found["runs"][1]["capacity_mw"] == {y: {"coal": 300, "gas": 300} for y in (2030, 2031)}
    if "ST" in stages:
        assert found["runs"][0]["total"]["system_cost"] == pytest.approx(found["runs"][1]["total"]["system_cost"])  # a grant is a transfer
        assert found["runs"][0]["years"][2030]["demand_mwh"] > 0
    else:
        assert found["runs"][0]["total"] == {} and any("ST did not run in plain, with" in n for n in found["notes"])
    with pytest.raises(ExchangeError, match="two or more different runs"):
        compare_runs(["plain", "plain"])
