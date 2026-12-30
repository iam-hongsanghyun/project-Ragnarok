"""``/api/queue``: submit a run, follow it, cancel, rerun, import or delete it."""
from __future__ import annotations

import asyncio
import os
import signal
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

from . import dry_run, submit
from . import queue as run_queue
from .files import _now_iso, _read_queue_payload, _write_queue_payload
from .options.experimental_use import experimental_problem, with_switch_of

BackendError = use("engines.BackendError")
get_backend = use("engines.get_backend")
model_store = use("session.model_store")

router = APIRouter()


@router.post("/api/queue")
async def enqueue_run(payload: RunPayload, staged: bool = False) -> dict[str, Any]:
    """Add a solve to the queue and return immediately.

    ``staged=false`` (default, the "Run" button): the job runs now if the queue
    is idle, else it's next — the pump picks it up. ``staged=true`` (the "Queue
    next Run" button): the job is parked as ``staged`` and the pump skips it
    until the user activates it (per-card Run). Either way the session model is
    snapshotted into the item now, so later edits can't change it. Returns the
    new item id, status and 1-based queue position.

    With ``options.dryRun`` (stated, or the project's setting) nothing is queued or
    solved: the reply says what was built (``run/queue/dry_run.py``).
    """
    # Snapshot the session model into the payload at submit time (see
    # _resolve_payload_model) so the queued run is immune to later edits.
    payload = submit._resolve_payload_model(payload)
    submit._refuse_invalid_model(payload)
    if dry_run.asked(payload):
        return await dry_run.answer(payload)
    item, position = run_queue._enqueue_payload(payload)
    if staged:
        item.status = "staged"
        run_queue._persist_queue_meta(item)
    return {"id": item.id, "status": item.status, "position": position}


@router.get("/api/queue")
def get_queue() -> dict[str, Any]:
    """List queue items, plus the concurrency setting + core budget for the UI."""
    return {
        "jobs": [it.to_dict() for it in run_queue._run_queue],
        "concurrency": run_queue._queue_concurrency,
        "maxConcurrency": run_queue._CPU_COUNT,
        "cpuCount": run_queue._CPU_COUNT,
    }


@router.post("/api/queue/concurrency")
def set_queue_concurrency(body: dict[str, Any]) -> dict[str, Any]:
    """Set max concurrent solves (1 = serial queue). Clamped to [1, cpuCount].

    Lowering it never kills running jobs — they finish and no new ones start
    until a slot frees. Raising it lets the pump fill the new slots on its next
    tick. Persisted so the choice survives a restart.
    """
    try:
        n = int(body.get("value"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="`value` must be an integer.") from exc
    run_queue._queue_concurrency = max(1, min(n, run_queue._CPU_COUNT))
    run_queue._save_queue_concurrency()
    return {"concurrency": run_queue._queue_concurrency, "maxConcurrency": run_queue._CPU_COUNT, "cpuCount": run_queue._CPU_COUNT}


@router.post("/api/queue/{item_id}/cancel")
async def cancel_queued(item_id: str) -> dict[str, Any]:
    """Cancel a queued job, or kill it if it is currently running.

    The queue row and payload file are intentionally retained so the user can
    rerun the same submitted model later. Use DELETE /api/queue/{item_id} to
    remove the queue record and its payload file.
    """
    item = run_queue._find_queue_item(item_id)
    if item is None:
        return {"id": item_id, "status": "not_found"}
    if item.status in ("queued", "staged"):
        item.status = "cancelled"
        item.finished_at = _now_iso()
    elif item.status == "running":
        item.status = "cancelled"
        item.finished_at = _now_iso()
        proc = item.proc
        if proc is not None and proc.is_alive():
            proc.terminate()
            await asyncio.to_thread(proc.join, 3)
            if proc.is_alive():
                proc.kill()
                await asyncio.to_thread(proc.join, 3)
        elif proc is None and run_queue._pid_is_solver(item.pid):
            # Orphaned worker (survived a backend restart) — no mp handle, only
            # the persisted pid. POSIX: SIGTERM → SIGKILL escalation. Windows:
            # os.kill with a non-console signal IS TerminateProcess (hard kill),
            # and SIGKILL does not exist there — one shot is both available and
            # sufficient.
            try:
                os.kill(item.pid, signal.SIGTERM)  # type: ignore[arg-type]
                if hasattr(signal, "SIGKILL"):
                    await asyncio.sleep(3.0)
                    if run_queue._pid_is_solver(item.pid):
                        os.kill(item.pid, signal.SIGKILL)
            except OSError:
                pass  # already gone
    else:
        return {"id": item_id, "status": item.status}
    run_queue._persist_queue_meta(item)
    return {"id": item_id, "status": "cancelled"}


@router.post("/api/queue/{item_id}/rerun")
async def rerun_queued(item_id: str) -> dict[str, Any]:
    """Activate a queue item IN PLACE — re-runs its retained model snapshot.

    Used by the per-card "Run" button on a staged or finished/cancelled card.
    The SAME card flips back to ``queued`` (no duplicate card, no duplicated
    model) and the pump picks it up. A running item is left as-is. The switch of
    the experimental functions is that of the open project, not of the snapshot.
    """
    item = run_queue._find_queue_item(item_id)
    if item is None:
        return {"id": item_id, "status": "not_found"}
    if item.status == "running":
        return {"id": item_id, "status": "running"}
    if not item.payload_path.exists():
        raise HTTPException(status_code=404, detail="Queued payload file is missing.")
    payload = _read_queue_payload(item.payload_path)
    try:
        get_backend((payload.options or {}).get("backend"))
    except BackendError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    model = with_switch_of(payload.sessionId or "default", payload.model)
    if experimental := experimental_problem(model, payload.options):
        raise HTTPException(status_code=400, detail="The run was not started: " + experimental)
    if experimental_problem(payload.model, payload.options):  # switched on since: the worker reads it from the snapshot
        payload.model = model
        _write_queue_payload(item.id, payload)
    item.status = "queued"
    item.started_at = None
    item.finished_at = None
    item.error = None
    item.run_name = None   # the previous attempt's History run is not this one's
    item.pid = None
    run_queue._persist_queue_meta(item)
    return {"id": item.id, "status": "queued", "position": run_queue._queue_position()}


@router.post("/api/queue/{item_id}/import")
async def import_queue_item(item_id: str, session_id: str = "default") -> dict[str, Any]:
    """Load a queue item's model snapshot into the current working session.

    Lets the user pull a queued/finished run back into the editor to tweak and
    re-run as a NEW entry (the original card is untouched).

    Returns the session meta **plus the item's scenario and options**, the same
    way :func:`promote_run_to_session` does: the queued payload is the only place
    the run window (``snapshotStart`` / ``snapshotEnd`` / ``snapshotWeight``),
    carbon price, discount rate and constraints survive, so handing back the meta
    alone silently reset every run control to its default.
    """
    item = run_queue._find_queue_item(item_id)
    if item is None or not item.payload_path.exists():
        raise HTTPException(status_code=404, detail="Queue item not found.")
    payload = _read_queue_payload(item.payload_path)
    if not payload.model:
        raise HTTPException(status_code=400, detail="Queue item has no model to import.")
    options = payload.options or {}
    scenario = payload.scenario or {}
    filename = str(options.get("filename") or item.label)
    meta = model_store.save_model(
        session_id,
        payload.model,
        filename=filename,
        scenario_name=str(scenario.get("label") or ""),
    )
    return {
        **meta,
        "scenario": scenario,
        "options": options,
        "snapshotStart": options.get("snapshotStart"),
        "snapshotEnd": options.get("snapshotEnd"),
        "snapshotWeight": options.get("snapshotWeight"),
        "filename": filename,
    }


@router.delete("/api/queue/{item_id}")
async def delete_queue_item(item_id: str) -> dict[str, Any]:
    """Delete a queue item and its retained model payload.

    This intentionally does not delete History entries produced by completed
    runs; History lives under backend/data/runs and has its own endpoint.
    """
    item = run_queue._find_queue_item(item_id)
    if item is None:
        run_queue._delete_queue_files(item_id)
        return {"id": item_id, "deleted": False}
    if item.status == "running":
        proc = item.proc
        item.status = "cancelled"
        item.finished_at = _now_iso()
        if proc is not None and proc.is_alive():
            proc.terminate()
            await asyncio.to_thread(proc.join, 3)
            if proc.is_alive():
                proc.kill()
                await asyncio.to_thread(proc.join, 3)
    run_queue._run_queue[:] = [it for it in run_queue._run_queue if it.id != item_id]
    run_queue._delete_queue_files(item_id)
    return {"id": item_id, "deleted": True}
