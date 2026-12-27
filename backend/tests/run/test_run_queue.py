"""Tests for the disk-backed serial run queue (backend/run/queue/).

Covers enqueue ordering / position, payload retention, cancellation, rerun, and
explicit deletion. The actual subprocess execution is exercised by the
``_solve_worker`` test in test_run_store.py — here we test the queue bookkeeping
without spawning real solves.
"""
from __future__ import annotations

import asyncio
import os

import pytest

from backend.app.session import model_store, session_store
from backend.app.session.payloads import RunPayload
from backend.paths import REPO_ROOT
from backend.run.queue import files as queue_files
from backend.run.queue import queue as run_queue
from backend.run.queue import routes as queue_routes
from backend.run.queue import submit


@pytest.fixture(autouse=True)
def _skip_model_validity_gate(monkeypatch):
    """These tests use skeleton models to exercise queue bookkeeping, not validity.

    The pre-run ``validate_model`` gate has its own tests (test_run_lifecycle.py).
    """
    monkeypatch.setattr(submit, "_refuse_invalid_model", lambda payload: None)


def _payload(label: str = "A", snaps: int = 10) -> RunPayload:
    return RunPayload(
        model={"buses": [{"name": "n1"}]},
        scenario={"label": label},
        options={
            "snapshotStart": 0,
            "snapshotEnd": snaps,
            "snapshotWeight": 1,
            "solverType": "auto",
            "filename": "case.xlsx",
        },
    )


@pytest.fixture(autouse=True)
def _clear_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(queue_files, "_QUEUE_DIR", tmp_path / "queue")
    # Each test starts from the serial default; monkeypatch restores after.
    monkeypatch.setattr(run_queue, "_queue_concurrency", 1)
    run_queue._run_queue.clear()
    yield
    run_queue._run_queue.clear()


def test_enqueue_appends_in_order_with_positions() -> None:
    r1 = asyncio.run(queue_routes.enqueue_run(_payload("A", 10)))
    r2 = asyncio.run(queue_routes.enqueue_run(_payload("B", 24)))
    assert r1["status"] == "queued" and r1["position"] == 1
    assert r2["position"] == 2

    jobs = queue_routes.get_queue()["jobs"]
    assert [j["label"] for j in jobs] == ["A", "B"]
    # The display summary is carried through.
    assert jobs[0]["snapshots"] == 10 and jobs[0]["snapshotWeight"] == 1
    assert jobs[1]["snapshots"] == 24
    assert jobs[0]["status"] == "queued"
    assert jobs[0]["payloadAvailable"] is True
    assert queue_files._queue_payload_path(r1["id"]).exists()


def test_cancel_queued_marks_cancelled() -> None:
    r = asyncio.run(queue_routes.enqueue_run(_payload("A")))
    res = asyncio.run(queue_routes.cancel_queued(r["id"]))
    assert res["status"] == "cancelled"
    assert queue_routes.get_queue()["jobs"][0]["status"] == "cancelled"
    assert queue_files._queue_payload_path(r["id"]).exists()


def test_cancel_unknown_is_not_found() -> None:
    assert asyncio.run(queue_routes.cancel_queued("does-not-exist"))["status"] == "not_found"


def test_rerun_reactivates_in_place_no_duplicate() -> None:
    r = asyncio.run(queue_routes.enqueue_run(_payload("Stopped", 12)))
    asyncio.run(queue_routes.cancel_queued(r["id"]))

    rerun = asyncio.run(queue_routes.rerun_queued(r["id"]))

    # Same card, flipped back to queued — no duplicate row, no duplicated model.
    assert rerun["status"] == "queued"
    assert rerun["id"] == r["id"]
    jobs = queue_routes.get_queue()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["status"] == "queued" and jobs[0]["label"] == "Stopped"


def test_enqueue_staged_parks_without_running() -> None:
    r = asyncio.run(queue_routes.enqueue_run(_payload("Later", 10), staged=True))
    assert r["status"] == "staged"
    jobs = queue_routes.get_queue()["jobs"]
    assert jobs[0]["status"] == "staged"
    # The pump only picks "queued" items, so a staged item is never auto-run.
    nxt = next((it for it in run_queue._run_queue if it.status == "queued"), None)
    assert nxt is None


def test_staged_then_run_activates_in_place() -> None:
    r = asyncio.run(queue_routes.enqueue_run(_payload("Later", 10), staged=True))
    res = asyncio.run(queue_routes.rerun_queued(r["id"]))
    assert res["status"] == "queued" and res["id"] == r["id"]
    assert len(queue_routes.get_queue()["jobs"]) == 1


def test_cancel_staged_marks_cancelled() -> None:
    r = asyncio.run(queue_routes.enqueue_run(_payload("Later", 10), staged=True))
    res = asyncio.run(queue_routes.cancel_queued(r["id"]))
    assert res["status"] == "cancelled"


def test_import_queue_item_loads_model_into_session(_session_dir) -> None:
    # Set up + assert via the model_store facade (the active store production uses).
    model_store.save_model("default", _session_model(), filename="case.xlsx", scenario_name="ref")
    payload = RunPayload(scenario={"label": "ref"}, options={"snapshotStart": 0, "snapshotEnd": 6}, sessionId="default")
    r = asyncio.run(queue_routes.enqueue_run(payload))
    # Clear the session, then import the queued item's snapshot back into it.
    model_store.clear("default")
    meta = asyncio.run(queue_routes.import_queue_item(r["id"]))
    assert meta["componentCounts"].get("buses") == 1
    assert model_store.get_meta("default") is not None


def test_import_queue_item_returns_the_run_controls(_session_dir) -> None:
    """The queued payload is the ONLY place the run controls survive.

    Handing back the session meta alone left the editor to fall back to its
    defaults, so importing a queued run silently reset the window, resolution,
    carbon price, discount rate and constraints.
    """
    model_store.save_model("default", _session_model(), filename="case.xlsx", scenario_name="ref")
    constraints = [{"id": "c1", "enabled": True, "metric": "co2_cap", "value": 1000.0}]
    payload = RunPayload(
        scenario={"label": "ref", "carbonPrice": 42.0, "discountRate": 0.07, "constraints": constraints},
        options={"snapshotStart": 2, "snapshotEnd": 5, "snapshotWeight": 3, "filename": "queued.xlsx"},
        sessionId="default",
    )
    r = asyncio.run(queue_routes.enqueue_run(payload))
    meta = asyncio.run(queue_routes.import_queue_item(r["id"]))

    assert (meta["snapshotStart"], meta["snapshotEnd"], meta["snapshotWeight"]) == (2, 5, 3)
    assert meta["scenario"]["carbonPrice"] == 42.0
    assert meta["scenario"]["discountRate"] == 0.07
    assert meta["scenario"]["constraints"] == constraints
    assert meta["filename"] == "queued.xlsx"
    # The full model (series included) still lands in the session.
    assert "generators-p_max_pu" in (model_store.load_full_model("default") or {})


def test_delete_queue_item_removes_payload_files() -> None:
    r = asyncio.run(queue_routes.enqueue_run(_payload("A")))
    payload_path = queue_files._queue_payload_path(r["id"])
    assert payload_path.exists()

    res = asyncio.run(queue_routes.delete_queue_item(r["id"]))

    assert res["deleted"] is True
    assert queue_routes.get_queue()["jobs"] == []
    assert not payload_path.exists()


def _session_model() -> dict:
    return {
        "buses": [{"name": "n1", "v_nom": 380.0}],
        "snapshots": [{"snapshot": f"2030-01-01T{h:02d}:00:00"} for h in range(6)],
        "generators-p_max_pu": [
            {"snapshot": f"2030-01-01T{h:02d}:00:00", "g": float(h)} for h in range(6)
        ],
    }


@pytest.fixture()
def _session_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")


def test_enqueue_with_session_id_snapshots_model(_session_dir) -> None:
    # A thin client submits only a sessionId; the backend must snapshot the
    # session's model into the persisted payload so a later edit can't change it.
    session_store.save_model("default", _session_model(), filename="case.xlsx", scenario_name="ref")
    payload = RunPayload(
        scenario={"label": "ref"},
        options={"snapshotStart": 0, "snapshotEnd": 6},
        sessionId="default",
    )
    r = asyncio.run(queue_routes.enqueue_run(payload))
    assert r["status"] == "queued"
    stored = queue_files._read_queue_payload(queue_files._queue_payload_path(r["id"]))
    assert stored.model is not None
    assert stored.model["buses"][0]["name"] == "n1"
    assert "generators-p_max_pu" in stored.model


def test_enqueue_without_model_or_session_is_400(_session_dir) -> None:
    payload = RunPayload(scenario={}, options={})
    with pytest.raises(queue_routes.HTTPException) as exc:
        asyncio.run(queue_routes.enqueue_run(payload))
    assert exc.value.status_code == 400


def test_enqueue_with_unknown_session_is_400(_session_dir) -> None:
    payload = RunPayload(options={}, sessionId="ghost")
    with pytest.raises(queue_routes.HTTPException) as exc:
        asyncio.run(queue_routes.enqueue_run(payload))
    assert exc.value.status_code == 400


# ── Restart recovery: a backend restart must not lose a running solve ─────────


def _mark_running(item, pid: int | None = None) -> None:
    item.status = "running"
    item.started_at = queue_files._now_iso()
    item.pid = pid
    run_queue._persist_queue_meta(item)


def test_restart_recovery_dead_worker_is_error_not_cancelled() -> None:
    # No outcome on disk and the pid is gone → the job is reported as an ERROR
    # ("rerun"), never silently "cancelled" (the user didn't cancel anything).
    r = asyncio.run(queue_routes.enqueue_run(_payload("A")))
    _mark_running(run_queue._run_queue[0], pid=2**22 + 12345)  # certainly not alive

    run_queue._run_queue.clear()
    run_queue._load_queue_from_disk()

    jobs = queue_routes.get_queue()["jobs"]
    assert jobs[0]["id"] == r["id"]
    assert jobs[0]["status"] == "error"
    assert "Rerun" in jobs[0]["error"]


def test_restart_recovery_adopts_finished_orphan_outcome() -> None:
    # The worker finished while the backend was down (outcome.json on disk) →
    # the restarted backend adopts it as DONE; the run is already in History.
    r = asyncio.run(queue_routes.enqueue_run(_payload("B")))
    item = run_queue._run_queue[0]
    _mark_running(item)
    queue_files._write_json_atomic(
        queue_files._queue_outcome_path(item.id),
        {"status": "done", "runName": "b_2026-01-01T00-00-00", "error": None, "finishedAt": queue_files._now_iso()},
    )

    run_queue._run_queue.clear()
    run_queue._load_queue_from_disk()

    jobs = queue_routes.get_queue()["jobs"]
    assert jobs[0]["id"] == r["id"]
    assert jobs[0]["status"] == "done"
    assert jobs[0]["error"] is None


def test_restart_recovery_keeps_live_orphan_running(monkeypatch) -> None:
    # The worker is STILL solving (its pid is alive) → the card stays "running";
    # the lifespan watcher will flip it when outcome.json appears. This process is
    # alive but is not a spawn worker, so stand in for the worker-identity probe.
    monkeypatch.setattr(run_queue, "_pid_is_solver", run_queue._pid_alive)
    asyncio.run(queue_routes.enqueue_run(_payload("C")))
    item = run_queue._run_queue[0]
    _mark_running(item, pid=os.getpid())  # this test process: definitely alive

    run_queue._run_queue.clear()
    run_queue._load_queue_from_disk()

    jobs = queue_routes.get_queue()["jobs"]
    assert jobs[0]["status"] == "running"


def test_orphan_watcher_flips_running_to_done() -> None:
    # While "running" with a live pid, the watcher adopts outcome.json as soon
    # as the worker writes it.
    asyncio.run(queue_routes.enqueue_run(_payload("D")))
    item = run_queue._run_queue[0]
    _mark_running(item, pid=os.getpid())

    async def run_watch() -> None:
        watch = asyncio.ensure_future(run_queue._watch_orphan(item))
        await asyncio.sleep(0.05)
        queue_files._write_json_atomic(
            queue_files._queue_outcome_path(item.id),
            {"status": "done", "runName": "d_run", "error": None, "finishedAt": queue_files._now_iso()},
        )
        await asyncio.wait_for(watch, timeout=10)

    asyncio.run(run_watch())
    assert item.status == "done"
    assert item.finished_at is not None


# ── Concurrency: user-selectable parallel runs + per-run core budget ──────────


def test_get_queue_reports_concurrency_and_core_budget() -> None:
    body = queue_routes.get_queue()
    assert body["concurrency"] == 1
    assert body["maxConcurrency"] == run_queue._CPU_COUNT
    assert body["cpuCount"] == run_queue._CPU_COUNT


def test_set_concurrency_clamps_and_persists(monkeypatch) -> None:
    monkeypatch.setattr(run_queue, "_CPU_COUNT", 4)
    # Above the core count clamps down; below 1 clamps up.
    assert queue_routes.set_queue_concurrency({"value": 99})["concurrency"] == 4
    assert queue_routes.set_queue_concurrency({"value": 0})["concurrency"] == 1

    # A valid value is persisted and survives a reload (restart).
    queue_routes.set_queue_concurrency({"value": 3})
    monkeypatch.setattr(run_queue, "_queue_concurrency", 1)
    run_queue._load_queue_concurrency()
    assert run_queue._queue_concurrency == 3


def test_set_concurrency_rejects_non_int() -> None:
    with pytest.raises(queue_routes.HTTPException) as exc:
        queue_routes.set_queue_concurrency({"value": "lots"})
    assert exc.value.status_code == 400


def test_job_cores_auto_splits_by_concurrency(monkeypatch) -> None:
    # Auto (solverThreads 0) → an equal share of the machine: cpu // concurrency.
    monkeypatch.setattr(run_queue, "_CPU_COUNT", 8)
    monkeypatch.setattr(run_queue, "_queue_concurrency", 4)
    asyncio.run(queue_routes.enqueue_run(_payload("Auto")))
    assert queue_routes.get_queue()["jobs"][0]["cores"] == 2  # 8 // 4

    # An explicit thread count is honoured verbatim, regardless of concurrency.
    pinned = _payload("Pinned")
    pinned.options["solverThreads"] = 5
    asyncio.run(queue_routes.enqueue_run(pinned))
    assert queue_routes.get_queue()["jobs"][1]["cores"] == 5


def test_pump_fills_up_to_concurrency_without_double_dispatch(monkeypatch) -> None:
    # Replace the real solve with a stub that stays "running" so we can observe
    # how many slots the pump fills, and prove no item is dispatched twice.
    monkeypatch.setattr(run_queue, "_CPU_COUNT", 8)
    monkeypatch.setattr(run_queue, "_queue_concurrency", 2)
    dispatched: list[str] = []

    async def _stub(item) -> None:
        dispatched.append(item.id)
        await asyncio.sleep(30)  # hold the slot; cancelled at teardown

    monkeypatch.setattr(run_queue, "_run_queue_item", _stub)
    ids = [asyncio.run(queue_routes.enqueue_run(_payload(n)))["id"] for n in ("A", "B", "C")]

    async def drive() -> None:
        pump = asyncio.ensure_future(run_queue._queue_pump())
        await asyncio.sleep(1.0)
        pump.cancel()
        for t in list(run_queue._inflight_tasks):
            t.cancel()

    asyncio.run(drive())

    status = {j["id"]: j["status"] for j in queue_routes.get_queue()["jobs"]}
    running = [i for i in ids if status[i] == "running"]
    queued = [i for i in ids if status[i] == "queued"]
    assert len(running) == 2          # exactly concurrency slots filled
    assert len(queued) == 1           # the rest wait
    assert len(dispatched) == 2       # no over-dispatch
    assert len(set(dispatched)) == 2  # and never the same item twice
    # Each running job recorded its resolved core share (8 // 2 = 4).
    for it in run_queue._run_queue:
        if it.status == "running":
            assert it.cores == 4


def test_run_queue_item_finalizer_frees_slot_on_dispatch_failure(monkeypatch) -> None:
    # If spawning the worker throws, the item must not stay stuck "running"
    # (which would permanently consume a concurrency slot). The try/finally
    # forces it to "error" so the slot is reclaimed.
    asyncio.run(queue_routes.enqueue_run(_payload("Boom")))
    item = run_queue._run_queue[0]
    item.status = "running"  # the pump claims it synchronously before dispatch

    def _explode(*_a, **_k):
        raise RuntimeError("spawn failed")

    monkeypatch.setattr(run_queue.mp, "get_context", _explode)
    # The coroutine re-raises (the pump's task done-callback logs it), but the
    # finally clause must have already flipped the item off "running".
    with pytest.raises(RuntimeError):
        asyncio.run(run_queue._run_queue_item(item))

    assert item.status == "error"
    assert item.error is not None


def test_running_job_shows_progress_and_every_active_job_an_estimate(monkeypatch) -> None:
    from backend.run.queue.progress import estimate as run_estimate
    from backend.run.queue.progress import solve_progress

    monkeypatch.setattr(run_estimate, "_history", lambda: [(item.summary["solveProfile"], 720.0, "2026-01-01")])
    r = asyncio.run(queue_routes.enqueue_run(_payload("A")))
    item = run_queue._find_queue_item(r["id"])
    job = queue_routes.get_queue()["jobs"][0]
    assert job["progress"] is None and job["estimate"]["seconds"] == 720.0

    _mark_running(item)
    solve_progress.ProgressReporter(queue_files._queue_item_dir(item.id)).solve_started()
    assert queue_routes.get_queue()["jobs"][0]["progress"]["phase"] == "solving"

    item.status = "done"
    job = queue_routes.get_queue()["jobs"][0]
    assert job["progress"] is None and job["estimate"] is None


def test_free_slots_go_to_the_periods_of_a_chain() -> None:
    from backend.run.queue.progress.parallel_parts import share

    assert share(4, [(1, 1), (1, 5)]) == [1, 3]  # one ordinary run, one chain with five periods left
    assert share(4, [(1, 5), (1, 5)]) == [3, 1]
    assert share(4, [(3, 2)]) == [2]  # two periods left: the rest is free for the queue
    assert share(2, [(4, 6), (1, 1)]) == [1, 1]  # the setting was lowered


def test_pump_counts_the_periods_of_a_chain(monkeypatch) -> None:
    import json

    from backend.run.queue.progress import parallel_parts, solve_progress

    monkeypatch.setattr(run_queue, "_queue_concurrency", 3)
    chain, other = [run_queue._find_queue_item(asyncio.run(queue_routes.enqueue_run(_payload(n)))["id"]) for n in ("A", "B")]
    chain.summary["chain"] = True
    _mark_running(chain)
    _mark_running(other)
    folder = queue_files._queue_item_dir(chain.id)
    assert run_queue._share_slots() == 2 and parallel_parts.wanted(folder) == 1  # LT: one solve
    parts = [{"name": str(y), "status": "waiting"} for y in (2030, 2040, 2050)]
    (folder / solve_progress.PARTS_FILE).write_text(json.dumps({"parts": parts}), encoding="utf-8")
    assert run_queue._share_slots() == 3 and json.loads((folder / parallel_parts.SLOTS_FILE).read_text()) == {"slots": 2, "limit": 3}
    parts[0]["status"], parts[1]["status"] = "done", "running"
    (folder / solve_progress.PARTS_FILE).write_text(json.dumps({"parts": parts}), encoding="utf-8")
    (folder / "parts" / "2040").mkdir(parents=True)
    solve_progress.ProgressReporter(folder / "parts" / "2040").part("MT 2040")
    shown = solve_progress.read_progress(folder)
    assert [p["status"] for p in shown["parts"]] == ["done", "running", "waiting"] and shown["fraction"] == pytest.approx(1 / 3)
    assert shown["parts"][1]["progress"]["part"] == "MT 2040"


def test_finalizer_removes_progress_files() -> None:
    from backend.run.queue.progress import solve_progress

    r = asyncio.run(queue_routes.enqueue_run(_payload("A")))
    item = run_queue._find_queue_item(r["id"])
    folder = queue_files._queue_item_dir(item.id)
    solve_progress.ProgressReporter(folder).solve_started()
    (folder / solve_progress.SOLVER_LOG_FILE).write_text("log", encoding="utf-8")
    run_queue._finalize_queue_item(item)
    assert not (folder / solve_progress.PROGRESS_FILE).exists()
    assert not (folder / solve_progress.SOLVER_LOG_FILE).exists()
    assert queue_files._queue_payload_path(item.id).exists()


def test_a_part_ends_with_the_run_that_started_it() -> None:
    import subprocess
    import sys

    code = "import threading, time; from backend.run.queue.progress import parallel_parts as p; threading.Thread(target=p._stop_with_parent).start(); print('up', flush=True); time.sleep(60)"
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=REPO_ROOT)
    assert proc.stdout.readline().strip() == b"up"
    proc.stdin.close()
    assert proc.wait(timeout=10) == 1
