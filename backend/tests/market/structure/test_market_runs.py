"""Market runs over HTTP: checked, set in the project, worked on in a process of their own, stopped, continued and read by page."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.market.market.companies import market_ledger
from backend.market.structure.stages.market_clock import jobs, worker
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts, resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests._market_example import actors, dispatch, sheets

SID = "market-api"
SETTINGS = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "example"}
PARTS = "actors.example=backend.tests._market_example:actors,dispatch=backend.tests._market_example:dispatch"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "sessions")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAGNAROK_MARKET_PARTS", PARTS)
    return TestClient(app)


def _new(tables: dict[str, Any], **settings: Any) -> RunStore:
    """A stored run nobody works on yet."""
    sim = Simulation(tables, SETTINGS | settings, Parts(actors, dispatch, market_ledger.run), "r")
    return RunStore.create("r", tables, {"title": "r", "session": SID, "settings": SETTINGS | settings, "steps": len(sim.plan)})


def test_a_run_from_the_project_to_its_statements(client: TestClient) -> None:
    model_store.save_model(SID, sheets("zonal"))
    first = client.get("/api/market/settings", params={"session_id": SID}).json()
    assert len(first["missing"]) == 5 and first["connected"]["dispatch"] and first["connected"]["pasa"]
    assert client.post("/api/market/runs", json={"sessionId": SID}).status_code == 422
    assert client.post("/api/market/settings", json={"sessionId": SID, "settings": {"days": "some"}}).status_code == 422
    client.post("/api/market/settings", json={"sessionId": SID, "settings": SETTINGS | {"policy": "x"}})
    kept = client.post("/api/market/settings", json={"sessionId": SID, "settings": {"policy": None}}).json()
    assert kept["settings"] == SETTINGS and "ragnarok:market:settings" in (model_store.get_app_state(SID) or {})
    checked = client.post("/api/market/check", json={"sessionId": SID}).json()
    assert checked["ok"], checked["problems"]
    assert (checked["steps"]["LT"], checked["steps"]["ST"]) == (1, 2)
    assert any("2 simulated days stand for 2 of its 365" in n for n in checked["notes"])

    run = client.post("/api/market/runs", json={"sessionId": SID, "title": "two days"}).json()["run"]
    until = time.time() + 60
    while (now := client.get(f"/api/market/runs/{run}").json())["status"] in ("starting", "running") and time.time() < until:
        time.sleep(0.2)
    assert (now["status"], now["error"], now["done"], now["steps"]) == ("done", None, 5, 5)
    assert [s["info"].get("price") for s in now["log"] if s["stage"] == "ST"] == [{"N": 40, "S": 80}] * 2

    page = client.get(f"/api/market/runs/{run}/table", params={"table": "decisions", "limit": 1, "offset": 1}).json()
    assert page["total"] == 2 and page["rows"][0]["place"] == "dc_n" and page["rows"][0]["reason"].startswith("saving")
    coal = client.get(f"/api/market/runs/{run}/table", params={"table": "dispatch", "asset": "coal", "since": "2030-01-02", "until": "2030-01-02"}).json()
    assert [r["mw"] for r in coal["rows"]] == [240, 240]
    assert client.get(f"/api/market/runs/{run}/table", params={"table": "dispatch", "x": 1}).status_code == 409
    assert client.get(f"/api/market/runs/{run}/table", params={"table": "nothing"}).status_code == 409

    looked = client.get(f"/api/market/runs/{run}/table", params={"table": "pasa"}).json()["rows"]
    assert {(r["time"], r["item"], r["asked"], r["value"]) for r in looked} == {("2030-01", "N", 1, 0), ("2030-01", "S", 1, 0)}

    past = RunStore(run).history(2030, 2030)  # what a finance part looks back at, with the days its rows stand for
    assert [(r["stage"], r["start"][:10], r["weight"]) for r in past["step"]] == [("ST", "2030-01-01", 1), ("ST", "2030-01-02", 1)] and past["prices"]

    found = client.get(f"/api/market/runs/{run}/statement").json()
    assert found["year"] == 2030 and found["closed"] and [p["actor"] for p in found["parents"]] == ["Kepco"]
    kepco = next(s for s in found["actors"] if s["actor"] == "Kepco")
    assert kepco["opening"] == {"cash": 0, "debt": 100000} and kepco["unexplained"] == pytest.approx(0)
    assert sum(s["net"] for s in found["actors"]) == pytest.approx(-sum(_outside(client, run)))
    assert client.get(f"/api/market/runs/{run}/statement", params={"actor": "nobody"}).status_code == 404
    assert client.get(f"/api/market/runs/{run}/state", params={"year": 2030, "at": "open"}).json()["tables"]["state_accounts"][1]["value"] == 100000

    assert client.post(f"/api/market/runs/{run}/continue").status_code == 409
    assert [r["title"] for r in client.get("/api/market/runs").json()["runs"]] == ["two days"]
    assert client.delete(f"/api/market/runs/{run}").status_code == 200
    assert client.get(f"/api/market/runs/{run}").status_code == 404
    assert client.get("/api/market/runs/..%5Cx").status_code == 404


def _outside(client: TestClient, run: str) -> list[float]:
    rows = client.get(f"/api/market/runs/{run}/table", params={"table": "ledger", "limit": 1000}).json()["rows"]
    return [r["amount"] * ((r["receiver"] == "outside") - (r["payer"] == "outside")) for r in rows]


def test_a_stopped_run_goes_on_to_the_same_rows(client: TestClient) -> None:
    whole = _new(sheets("zonal"))
    assert worker.work("r") == "done"
    wanted = {t: whole.page(t, 0, 10000)["rows"] for t in ("decisions", "seen", "demand", "dispatch", "prices", "ledger")}
    end = whole.state()
    whole.delete()
    parted = _new(sheets("zonal"))
    parted.set(stop=True)
    assert worker.work("r") == "stopped" and parted.progress()["done"] == 0
    sim = Simulation(parted.sheets(), SETTINGS, resolve(parted.sheets(), "example"), "r", history=parted.history)
    for _ in range(3):  # LT, MT and the first day, then the process is gone
        before = sim.state
        parted.save(sim.advance(), before, sim.state, 0.0)
    parted.set(status="running")
    now = jobs.describe("r")
    assert now["status"] == "interrupted" and now["done"] == 3
    assert worker.work("r") == "done"
    assert {t: parted.page(t, 0, 10000)["rows"] for t in wanted} == wanted and parted.state() == end


def test_a_step_that_fails_keeps_the_steps_before_it(client: TestClient) -> None:
    tables = sheets()
    tables["RAGNAROK_SimMarket"].append({"name": "constrained_on", "value": "wrong", "from_date": "2030-01-02"})
    store = _new(tables)
    assert worker.work("r") == "failed"
    now = jobs.describe("r")
    assert now["done"] == 3 and "ST 2030-01-02 (step 4)" in now["error"] and "'wrong'" in now["error"]
    assert store.page("dispatch", 0, 10)["total"] == 6


def test_only_one_process_works_on_a_run(client: TestClient) -> None:
    store = _new(sheets())
    lock = store.lock()
    assert lock is not None and store.is_held() and worker.work("r") == "running"
    lock.close()
    assert not store.is_held()


def test_the_check_lists_every_problem(client: TestClient) -> None:
    tables = sheets()
    tables["RAGNAROK_SimSites"][0]["bus"] = "X"
    tables["RAGNAROK_SimDemands"][0]["shape"] = "round"
    tables["RAGNAROK_SimMoves"][0]["to_site"] = "town"
    tables["RAGNAROK_SimContracts"][0]["price"] = None
    tables["RAGNAROK_SimMarket"] = [r for r in tables["RAGNAROK_SimMarket"] if r["name"] != "buyer"]
    tables["generators"][0]["owner"] = ""
    del tables["RAGNAROK_Sim_state_accounts"][1]["rate"]
    found = check_inputs(tables, SETTINGS | {"actors": "nobody"})
    text = "\n".join(found["problems"])
    for part in ("RAGNAROK_SimSites, row 1: bus X", "RAGNAROK_SimDemands, row 1: shape round", "RAGNAROK_SimMoves, row 1: town belongs to Homes",
                 "RAGNAROK_SimContracts, row 1: price is blank", "no row named buyer", "generators, row 1: owner is blank",
                 "RAGNAROK_Sim_state_accounts, row 2: rate is blank", "actors: 'nobody' is not connected"):
        assert part in text, part


def test_a_run_that_just_ended_can_be_deleted_and_continued_at_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The process writes its status a moment before it closes its files; both calls wait for it."""
    waited: list[float | None] = []

    class Closing:
        def poll(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> int:
            waited.append(timeout)
            return 0

    store = _new(sheets())
    store.set(status="stopped")
    monkeypatch.setattr(jobs, "_launch", lambda s: s.set(status="starting"))
    monkeypatch.setitem(jobs._started, "r", Closing())  # type: ignore[arg-type]
    assert client.post("/api/market/runs/r/continue").status_code == 200 and len(waited) == 1
    store.set(status="stopped")
    monkeypatch.setitem(jobs._started, "r", Closing())  # type: ignore[arg-type]
    with store.path.with_suffix(".log").open("ab"):
        code = client.delete("/api/market/runs/r").status_code
        assert code == 409 if os.name == "nt" else code == 200  # Windows keeps an open file
    if os.name == "nt":
        assert client.get("/api/market/runs/r").json()["status"] == "stopped"
        assert client.delete("/api/market/runs/r").status_code == 200
    assert len(waited) == 2


def test_the_check_names_a_wrong_payment_or_publishing_rule() -> None:
    tables = sheets()
    tables["RAGNAROK_SimMarket"] += [{"name": "payment_rule", "value": "pay_as_bid"}, {"name": "offers_published", "value": "often"},
                                     {"name": "offers_published_after_days", "value": 0}]
    problems = " ".join(check_inputs(tables, SETTINGS)["problems"])
    assert "payment_rule is 'pay_as_bid', not one of market_price, as_offered" in problems
    assert "offers_published is 'often', not yes or no" in problems
    assert "offers_published_after_days is '0', not a whole number from 1 up" in problems


@pytest.mark.parametrize(("orders", "said"), [((None, None), "have no order"), ((1, 1), "have the same order"), ((1, 2), None)])
def test_the_check_names_builders_that_do_not_know_of_each_other(orders: tuple[int | None, int | None], said: str | None) -> None:
    tables = sheets()
    tables["RAGNAROK_SimActors"].append({"actor": "Second", "type": "entrant"})
    rule = next(r for r in tables["RAGNAROK_SimRules"] if r["decision"] == "build")
    tables["RAGNAROK_SimRules"] += [rule | {"applies_to": a, "order": o} for a, o in zip(("Entrant", "Second"), orders)]
    notes = [n for n in check_inputs(tables, SETTINGS)["notes"] if "column order" in n]
    assert len(notes) == (0 if said is None else 2)
    assert said is None or (f"row 4, 5, column order: Entrant, Second may all build wind_n (RAGNAROK_SimProjects, row 1) and {said}" in notes[0])


def test_a_missing_or_old_power_pack_is_named(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    class Spec:
        submodule_search_locations = (str(tmp_path),)

    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    for there, message in (({}, "Mago (MAGOHalmi) is not installed"), ({"mago"}, "mago-ragnarok is not installed"),
                           ({"mago", "mago_ragnarok"}, "mago-ragnarok is older than")):
        monkeypatch.setattr("backend.market.structure.stages.market_clock.pack.importlib.util.find_spec", lambda name, there=there: Spec() if name in there else None)
        found = check_inputs(sheets(), SETTINGS | {"actors": "mago"})
        assert not found["connected"]["actors.mago"] and any(message in p for p in found["problems"])


def test_the_stages_are_kept_in_the_project_and_a_run_of_one_stage_says_so(client: TestClient) -> None:
    model_store.save_model(SID, sheets("zonal"))
    first = client.get("/api/market/settings", params={"session_id": SID}).json()
    assert first["stages"] == {"LT": "simulate", "PASA": "simulate", "MT": "simulate", "ST": "simulate"}
    assert client.post("/api/market/settings", json={"sessionId": SID, "settings": {"stages": {"LT": "on"}}}).status_code == 422
    client.post("/api/market/settings", json={"sessionId": SID, "settings": {"fromYear": 2030, "toYear": 2030, "stages": {"LT": "optimise", "ST": "off"}}})
    refused = client.post("/api/market/runs", json={"sessionId": SID})
    assert refused.status_code == 422 and "RAGNAROK_SimBaseline" not in refused.text and "seed is not set" in refused.text  # for the simulated MT
    client.post("/api/market/settings", json={"sessionId": SID, "settings": {"stages": {"MT": "optimise"}}})
    refused = client.post("/api/market/runs", json={"sessionId": SID})
    assert refused.status_code == 422 and "RAGNAROK_SimBaseline" in refused.text and "seed" not in refused.text  # what the solve of LT needs
    now = client.post("/api/market/settings", json={"sessionId": SID, "settings": {"stages": {"LT": "off", "MT": "off"}}}).json()
    assert (now["stages"], now["missing"]) == ({"LT": "off", "PASA": "simulate", "MT": "off", "ST": "off"}, [])

    model_store.set_app_state(SID, {"ragnarok:chain:settings": '{"stepHours": 6}'}, replace=False)
    chain = client.get("/api/market/settings", params={"session_id": SID}).json()["chainSettings"]
    assert chain["LT"] == [] and {r["key"]: r["value"] for r in chain["MT"]}["stepHours"] == 6

    timing = {"order": "once", "timing": {"PASA": {"every": 6}}}
    timed = client.post("/api/market/settings", json={"sessionId": SID, "settings": timing}).json()
    assert timed["settings"]["timing"] == {"PASA": {"every": 6}} and timed["period"] == {"every": 6, "unit": "months"}
    back = client.post("/api/market/settings", json={"sessionId": SID, "settings": {"order": None, "timing": {"PASA": {"every": None}}}}).json()
    assert back["settings"] == now["settings"]

    run = client.post("/api/market/runs", json={"sessionId": SID}).json()["run"]
    until = time.time() + 60
    while (now := client.get(f"/api/market/runs/{run}").json())["status"] in ("starting", "running") and time.time() < until:
        time.sleep(0.2)
    assert (now["status"], now["error"], now["stages"]) == ("done", None, ["PASA"])
    assert client.get(f"/api/market/runs/{run}/table", params={"table": "pasa"}).json()["total"] == 2
    assert client.get(f"/api/market/runs/{run}/table", params={"table": "prices"}).json()["total"] == 0
    said = client.get(f"/api/market/runs/{run}/statement").json()
    assert said["year"] is None and said["note"] == "Neither LT nor ST ran, so nothing was paid"
