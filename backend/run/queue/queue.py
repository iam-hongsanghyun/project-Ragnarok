"""The run queue (disk-backed payloads): its items, the pump that starts them, and their restore after a restart.

A single FIFO queue. Enqueue returns immediately ("queued, position N"); a background pump runs each job to completion
(which also persists it to History via the worker's store_run), then starts the next. Queue metadata is kept in memory for
quick polling; the files are in :mod:`.files`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import multiprocessing as mp
import os
import queue
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

from . import files as queue_files
from .files import (
    _QUEUE_META,
    _QUEUE_PAYLOAD,
    _now_iso,
    _queue_item_dir,
    _queue_meta_path,
    _queue_outcome_path,
    _queue_settings_path,
    _read_queue_outcome,
    _write_json_atomic,
    _write_queue_payload,
)
from .progress import estimate as run_estimate
from .progress import parallel_parts, solve_progress
from .worker import _solve_worker

solver_label = use("engine.solver_label")

_queue_logger = logging.getLogger("pypsa_gui.queue")


# Cores available to divide between concurrent solves. Also the hard ceiling for
# the user-set concurrency (more parallel solves than cores only thrashes).
_CPU_COUNT = max(1, os.cpu_count() or 1)


def _read_queue_concurrency() -> int:
    """Startup default for max concurrent solves, from RAGNAROK_QUEUE_CONCURRENCY.

    Clamped to ``[1, _CPU_COUNT]``; any malformed value falls back to 1 (serial)
    with a warning rather than crashing module import (a bare ``int()`` would
    raise on ``"2.0"`` / ``""``). 1 reproduces the original serial queue exactly.
    """
    raw = os.environ.get("RAGNAROK_QUEUE_CONCURRENCY", "1")
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        _queue_logger.warning(
            "Invalid RAGNAROK_QUEUE_CONCURRENCY=%r; defaulting to 1 (serial).", raw
        )
        return 1
    return max(1, min(n, _CPU_COUNT))


# Mutable at runtime via POST /api/queue/concurrency; seeded from the env var,
# then overridden by the persisted value (if any) on startup. Read live by the
# pump each tick, so a change takes effect within one poll interval.
_queue_concurrency: int = _read_queue_concurrency()


def _save_queue_concurrency() -> None:
    try:
        _write_json_atomic(_queue_settings_path(), {"concurrency": _queue_concurrency})
    except Exception:  # noqa: BLE001
        _queue_logger.exception("Failed to persist queue concurrency")


def _load_queue_concurrency() -> None:
    """Override the env default with the persisted value, if present and valid."""
    global _queue_concurrency
    path = _queue_settings_path()
    try:
        if not path.exists():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        n = int(data.get("concurrency"))
        _queue_concurrency = max(1, min(n, _CPU_COUNT))
    except Exception:  # noqa: BLE001
        _queue_logger.warning("Ignoring unreadable queue settings at %s", path)


def _resolve_cores(solver_threads: Any) -> int:
    """Cores a solve gets: an explicit positive count verbatim, else (Auto / 0)
    an equal share of the machine, ``cpu // concurrency`` (>= 1). With
    concurrency 1 the Auto share is all cores — the original behaviour."""
    try:
        n = int(solver_threads)
    except (TypeError, ValueError):
        n = 0
    if n > 0:
        return n
    return max(1, _CPU_COUNT // max(1, _queue_concurrency))


@dataclass
class _QueueItem:
    id: str
    payload_path: Path
    label: str
    summary: dict[str, Any]
    submitted_at: str
    status: str = "queued"  # queued | staged | running | done | error | cancelled
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    proc: mp.Process | None = field(default=None, repr=False)
    result_queue: Any = field(default=None, repr=False)
    # OS pid of the worker, persisted in meta.json. After a backend restart the
    # mp.Process handle is gone, but the pid lets the new process check whether
    # the orphaned solver is still alive (recovery + cancel).
    pid: int | None = None
    # Cores assigned to this solve, resolved at dispatch (see _resolve_cores).
    # None until dispatched — to_dict then reports a live projection instead.
    cores: int | None = None
    # History name of the run a finished solve stored (from the worker), so a
    # client can open ITS result instead of guessing the newest run.
    run_name: str | None = None
    # Dispatch generation. Bumped each time the pump claims the item, so a stale
    # task from a cancelled attempt can tell it no longer owns the item (a rerun
    # right after a cancel otherwise had the old task overwrite the new attempt).
    attempt: int = 0
    # Solves this item may run at once (a chain over investment periods, see _share_slots),
    # and the (slots, limit) last written for its worker.
    slots: int = 1
    granted: tuple[int, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        # Running/done items report the cores actually assigned at dispatch; a
        # still-queued item has none yet, so project from its solver-thread
        # setting + the current concurrency (the UI previews it this way).
        cores = self.cores if self.cores is not None else _resolve_cores(self.summary.get("solverThreads"))
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "submittedAt": self.submitted_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "error": self.error,
            "payloadAvailable": self.payload_path.exists(),
            "cores": cores,
            "runName": self.run_name,
            **self.summary,
            # Live phase / solver progress while running, and about how long runs like this one took.
            "progress": solve_progress.read_progress(self.payload_path.parent) if self.status == "running" else None,
            "estimate": (
                run_estimate.estimate(self.summary.get("solveProfile"), before=self.started_at)
                if self.status in ("queued", "staged", "running") else None
            ),
        }


_run_queue: list[_QueueItem] = []


def _pid_alive(pid: int | None) -> bool:
    """True when ``pid`` is a live process we may signal (the orphaned worker).

    Platform split is load-bearing: on POSIX ``os.kill(pid, 0)`` is the
    standard liveness probe, but on Windows ``os.kill`` with ANY non-console
    signal — including 0 — calls TerminateProcess, i.e. it would KILL the
    orphaned solve we are checking on. Windows probes via OpenProcess instead.
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _pid_is_solver(pid: int | None) -> bool:
    """``_pid_alive`` AND, where checkable, the pid still names a spawn worker.

    A pid persisted in meta.json can be recycled by an unrelated process after
    a restart; liveness alone would then keep a dead run "running" forever and,
    worse, let Cancel SIGTERM/SIGKILL a stranger. multiprocessing "spawn"
    children run ``python -c 'from multiprocessing.spawn import spawn_main …'``,
    so that is what the command line must show. Windows has no cheap equivalent
    and falls back to liveness.
    """
    if not _pid_alive(pid):
        return False
    if os.name == "nt":
        return True
    try:
        import subprocess

        out = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()
    except Exception:  # noqa: BLE001 — cannot verify: trust liveness
        return True
    return True if not out else "multiprocessing" in out


def _adopt_outcome(item: _QueueItem, outcome: dict[str, Any]) -> None:
    """Apply a worker-written outcome.json to the queue item (done/error)."""
    status = str(outcome.get("status") or "")
    item.status = "done" if status == "done" else "error"
    item.error = str(outcome["error"]) if outcome.get("error") else None
    item.finished_at = str(outcome.get("finishedAt") or _now_iso())
    item.run_name = str(outcome["runName"]) if outcome.get("runName") else item.run_name


def _queue_meta(item: _QueueItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "label": item.label,
        "summary": item.summary,
        "submittedAt": item.submitted_at,
        "status": item.status,
        "startedAt": item.started_at,
        "finishedAt": item.finished_at,
        "error": item.error,
        "pid": item.pid,
        "cores": item.cores,
        "runName": item.run_name,
        "payloadFile": _QUEUE_PAYLOAD,
    }


def _persist_queue_meta(item: _QueueItem) -> None:
    try:
        _write_json_atomic(_queue_meta_path(item.id), _queue_meta(item))
    except Exception:  # noqa: BLE001
        _queue_logger.exception("Failed to persist queue metadata for %s", item.id)


def _load_queue_from_disk() -> None:
    """Restore queued metadata and payload references from backend/data/queue."""
    _load_queue_concurrency()
    if not queue_files._QUEUE_DIR.exists():
        return
    restored: list[_QueueItem] = []
    for meta_path in sorted(queue_files._QUEUE_DIR.glob(f"*/{_QUEUE_META}")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            item_id = str(meta.get("id") or meta_path.parent.name)
            payload_path = meta_path.parent / str(meta.get("payloadFile") or _QUEUE_PAYLOAD)
            if not payload_path.exists():
                _queue_logger.warning("Skipping queue item %s without payload file", item_id)
                continue
            status = str(meta.get("status") or "queued")
            started_at = meta.get("startedAt")
            finished_at = meta.get("finishedAt")
            error = meta.get("error")
            pid_raw = meta.get("pid")
            pid = pid_raw if isinstance(pid_raw, int) else None
            cores_raw = meta.get("cores")
            cores = cores_raw if isinstance(cores_raw, int) else None
            if status == "running":
                # The previous backend died mid-solve. Three possibilities:
                # 1) the worker FINISHED while we were down → adopt its outcome;
                # 2) the worker is STILL solving (it's a separate OS process and
                #    survives the parent) → keep "running"; a watcher task
                #    (started in lifespan) flips it when outcome.json appears;
                # 3) the worker died with us → error, ask the user to rerun.
                outcome = _read_queue_outcome(item_id)
                if outcome is not None:
                    status = "done" if outcome.get("status") == "done" else "error"
                    error = outcome.get("error")
                    finished_at = outcome.get("finishedAt") or _now_iso()
                    meta["runName"] = outcome.get("runName") or meta.get("runName")
                    _queue_logger.info("Adopted finished orphan run %s: %s", item_id, status)
                elif _pid_is_solver(pid):
                    _queue_logger.info("Queue item %s still solving in orphan pid %s", item_id, pid)
                else:
                    status = "error"
                    finished_at = _now_iso()
                    error = error or (
                        "Backend restarted mid-solve and the solver did not survive. "
                        "Rerun to try again."
                    )
            item = _QueueItem(
                id=item_id,
                payload_path=payload_path,
                label=str(meta.get("label") or item_id),
                summary=meta.get("summary") if isinstance(meta.get("summary"), dict) else {},
                submitted_at=str(meta.get("submittedAt") or _now_iso()),
                status=status,
                started_at=str(started_at) if started_at else None,
                finished_at=str(finished_at) if finished_at else None,
                error=str(error) if error else None,
                pid=pid,
                cores=cores,
                run_name=str(meta["runName"]) if meta.get("runName") else None,
            )
            restored.append(item)
            if status != meta.get("status") or finished_at != meta.get("finishedAt"):
                _persist_queue_meta(item)
        except Exception:  # noqa: BLE001
            _queue_logger.exception("Skipping unreadable queue metadata: %s", meta_path)
    restored.sort(key=lambda item: item.submitted_at)
    _run_queue[:] = restored


def _delete_queue_files(item_id: str) -> None:
    shutil.rmtree(_queue_item_dir(item_id), ignore_errors=True)


def _queue_label(payload: RunPayload) -> str:
    opts = payload.options or {}
    scen = payload.scenario or {}
    return str(
        opts.get("runLabel")
        or opts.get("scenarioLabel")
        or scen.get("label")
        or opts.get("filename")
        or "Run"
    )


def _options_on(options: dict[str, Any]) -> list[str]:
    """The run options that are switched on, by name: what a re-run of the item would use (the MCP's experimental check reads it)."""

    def on(key: str, value: Any) -> bool:
        if not isinstance(value, dict):
            return bool(value)
        parts = value.get("parts")
        if value.get("enabled") is True or (
            isinstance(parts, dict) and any(isinstance(p, dict) and p.get("enabled") is True for p in parts.values())
        ):
            return True
        return bool(value) and "enabled" not in value and not key.endswith("Config")

    # What the control switches took out is recorded as applied, whether the run stated them or the project did.
    names = {k for k, v in options.items() if k not in ("controlSwitches", "controlSwitchesApplied") and on(k, v)}
    return sorted(names | ({"controlSwitches"} if options.get("controlSwitchesApplied") else set()))


def _queue_summary(payload: RunPayload) -> dict[str, Any]:
    """Small, display-only run settings for the Queue card."""
    opts = payload.options or {}
    scen = payload.scenario or {}
    start, end = opts.get("snapshotStart"), opts.get("snapshotEnd")
    snaps = (
        end - start
        if isinstance(start, (int, float)) and isinstance(end, (int, float))
        else opts.get("snapshotCount")
    )
    return {
        "snapshots": snaps,
        "snapshotWeight": opts.get("snapshotWeight"),
        "scenarioLabel": opts.get("scenarioLabel") or scen.get("label"),
        "solver": solver_label(opts),
        # Raw solver-thread setting (0 = Auto). Drives the projected core count
        # in the Queue UI before this job is dispatched.
        "solverThreads": opts.get("solverThreads", 0),
        "carbonPrice": scen.get("carbonPrice"),
        "rolling": bool((opts.get("rollingConfig") or {}).get("enabled")),
        "pathway": bool((opts.get("pathwayConfig") or {}).get("enabled")),
        "backend": opts.get("backend"),
        "filename": opts.get("filename"),
        "chain": bool(opts.get("chainRun")),
        "solved": use("scenarios.run_choices").solved(opts),
        "optionsOn": _options_on(opts),
        "overrideSheets": sorted({str(o.get("sheet")) for o in opts.get("modelOverrides") or [] if isinstance(o, dict)}),
        # A chain solves twice, so a stored run of either kind says nothing about its time.
        "solveProfile": None if opts.get("chainRun") else run_estimate.run_profile(payload.model or {}, opts),
    }


def _queue_position() -> int:
    return sum(1 for it in _run_queue if it.status == "queued")


def _enqueue_payload(payload: RunPayload) -> tuple[_QueueItem, int]:
    item_id = str(uuid.uuid4())
    item = _QueueItem(
        id=item_id,
        payload_path=_write_queue_payload(item_id, payload),
        label=_queue_label(payload),
        summary=_queue_summary(payload),
        submitted_at=_now_iso(),
    )
    _persist_queue_meta(item)
    _run_queue.append(item)
    return item, _queue_position()


enqueue_payload = _enqueue_payload


def _find_queue_item(item_id: str) -> _QueueItem | None:
    return next((it for it in _run_queue if it.id == item_id), None)


find_queue_item = _find_queue_item


def _finalize_queue_item(item: _QueueItem, attempt: int | None = None) -> None:
    """Guarantee a dispatched item never stays stuck at "running".

    Each job runs as a fire-and-forget task (see _queue_pump), so an exception
    thrown before the terminal-status assignment — e.g. ctx.Process(...) or
    proc.start() raising — would otherwise leave status="running" forever and
    permanently consume a concurrency slot. Force it to error here; leave
    already-terminal states (done/error/cancelled) untouched.
    """
    if attempt is not None and item.attempt != attempt:
        return  # a newer dispatch owns the item now
    solve_progress.clear(_queue_item_dir(item.id))
    if item.status == "running":
        item.status = "error"
        item.error = item.error or "Solve dispatch failed before completion."
        item.finished_at = _now_iso()
        _persist_queue_meta(item)
        _queue_logger.error("Queue item %s forced to error in finalizer", item.id)


async def _run_queue_item(item: _QueueItem) -> None:
    """Run one already-claimed (status=='running') job in a child process.

    The pump sets status/started_at/cores synchronously before scheduling this
    coroutine (so the same item is never dispatched twice); here we only spawn
    the worker, await its result, and record the terminal status. The try/finally
    guarantees the slot is released even on an unexpected failure.
    """
    attempt = item.attempt
    try:
        ctx = mp.get_context("spawn")
        result_queue = item.result_queue = ctx.Queue()
        proc = item.proc = ctx.Process(
            target=_solve_worker,
            args=(str(item.payload_path), result_queue, item.cores),
            daemon=True,
        )
        # A rerun reuses this item's dir — drop any outcome from a previous
        # attempt so restart-recovery can never adopt a stale result.
        _queue_outcome_path(item.id).unlink(missing_ok=True)
        solve_progress.clear(_queue_item_dir(item.id))
        proc.start()
        item.pid = proc.pid  # persisted so a restarted backend can find the orphan
        _persist_queue_meta(item)

        # Read the result FIRST. The worker puts a (possibly large) result dict on
        # the queue and only then exits; a multiprocessing.Queue blocks the child's
        # exit until that payload is drained by the parent, so calling join() before
        # reading deadlocks (the job appears stuck "running" forever). Poll
        # get_nowait without blocking the event loop until the message arrives.
        status: str | None = None
        data: Any = None
        while True:
            if item.status == "cancelled" or item.attempt != attempt:
                return
            try:
                status, data = result_queue.get_nowait()
                break
            except queue.Empty:
                if not proc.is_alive():
                    break  # exited without delivering a result
                await asyncio.sleep(0.3)

        # The result is drained, so the child can now finish persisting (store_run
        # runs after the put) and exit. Wait for that — process exit guarantees the
        # run + its xlsx are on disk. Bounded so a stuck child can never wedge its
        # slot indefinitely; other concurrent jobs are unaffected.
        await asyncio.to_thread(proc.join, 600)
        if proc.is_alive():
            _queue_logger.warning("Queue item %s did not exit within 600s after result", item.id)
        if item.attempt != attempt:
            return  # cancelled and re-dispatched meanwhile: not ours to record
        if item.status == "cancelled":
            _persist_queue_meta(item)
            return
        if status is None:
            # The worker persists outcome.json before it signals; if the signal
            # was lost in the exit race, the file still tells what happened.
            outcome = _read_queue_outcome(item.id)
            if outcome is not None:
                _adopt_outcome(item, outcome)
                _persist_queue_meta(item)
                _queue_logger.info("Queue item %s finished: %s", item.id, item.status)
                return
        if status == "ok":
            item.status = "done"
            item.run_name = data if isinstance(data, str) and data else None
        elif status == "err":
            item.status = "error"
            item.error = str(data)
        else:
            item.status = "error"
            item.error = (
                "Worker exited without delivering a result "
                f"(exit code {proc.exitcode}) — it likely ran out of memory or crashed."
            )
        item.finished_at = _now_iso()
        _persist_queue_meta(item)
        _queue_logger.info("Queue item %s finished: %s", item.id, item.status)
    finally:
        _finalize_queue_item(item, attempt)


async def _watch_orphan(item: _QueueItem) -> None:
    """Track a solve that survived a backend restart (alive, but not our child).

    We can't ``join()`` a process we didn't spawn, but the worker writes
    ``outcome.json`` when it finishes — poll for that (or for the pid dying) and
    flip the queue card to done/error. While this item stays "running" the pump
    won't start another job, preserving the serial-queue guarantee.
    """
    while item.status == "running":
        outcome = _read_queue_outcome(item.id)
        if outcome is not None:
            _adopt_outcome(item, outcome)
            solve_progress.clear(_queue_item_dir(item.id))
            _persist_queue_meta(item)
            _queue_logger.info("Orphan run %s finished: %s", item.id, item.status)
            return
        if not _pid_is_solver(item.pid):
            # Give a just-exited worker a moment to flush its outcome file.
            await asyncio.sleep(2.0)
            outcome = _read_queue_outcome(item.id)
            if outcome is not None:
                _adopt_outcome(item, outcome)
            else:
                item.status = "error"
                item.error = "The solver process died without delivering a result. Rerun to try again."
                item.finished_at = _now_iso()
            _persist_queue_meta(item)
            _queue_logger.info("Orphan run %s ended: %s", item.id, item.status)
            return
        await asyncio.sleep(1.0)


# Monotonic timestamp of the pump's last loop iteration — the health check uses
# it to verify the background queue worker is actually ticking. The pump now
# dispatches jobs as fire-and-forget tasks and keeps ticking while they run, so
# the heartbeat stays fresh throughout a solve.
_PUMP_HEARTBEAT: float | None = None

# Strong references to in-flight job tasks. asyncio holds only weak refs to
# tasks created with ensure_future, so without this a job task could be
# garbage-collected mid-run ("Task was destroyed but it is pending"). Discarded
# in the done-callback.
_inflight_tasks: set[asyncio.Task] = set()


def _on_queue_task_done(task: asyncio.Task) -> None:
    _inflight_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        # _run_queue_item's finally already forced a terminal status; just log.
        _queue_logger.error("Queue job task crashed", exc_info=exc)


def _share_slots() -> int:
    """Give free slots to running chains that can solve investment periods side by side. Returns the slots in use."""
    active = [it for it in _run_queue if it.status == "running"]
    wanted = [parallel_parts.wanted(_queue_item_dir(it.id)) if it.summary.get("chain") else 1 for it in active]
    shares = parallel_parts.share(_queue_concurrency, [(it.slots, it.slots if w is None else w) for it, w in zip(active, wanted)])
    for it, slots in zip(active, shares):
        it.slots = slots
        now = (slots, _queue_concurrency)
        if it.summary.get("chain") and it.granted != now and parallel_parts.grant(_queue_item_dir(it.id), *now):
            it.granted = now
    return sum(shares)


async def _queue_pump() -> None:
    """Background loop: keep up to ``_queue_concurrency`` solves running.

    Each tick fills every free slot by claiming queued items in submitted order.
    The claim (status→running, started_at, cores) is done SYNCHRONOUSLY before
    ``ensure_future`` — with no ``await`` in between — so a second pump iteration
    can never re-dispatch the same item (it already reads as "running"). With
    concurrency 1 this is exactly the original one-at-a-time behaviour.
    """
    global _PUMP_HEARTBEAT
    while True:
        try:
            _PUMP_HEARTBEAT = time.monotonic()
            dispatched = False
            free = _queue_concurrency - _share_slots()
            if free > 0:
                for it in _run_queue:
                    if free <= 0:
                        break
                    if it.status != "queued":
                        continue
                    # --- synchronous claim: no await until ensure_future ---
                    it.status = "running"
                    it.attempt += 1
                    it.slots, it.granted = 1, None
                    it.started_at = _now_iso()
                    it.finished_at = None
                    it.error = None
                    it.cores = _resolve_cores(it.summary.get("solverThreads"))
                    _persist_queue_meta(it)
                    task = asyncio.ensure_future(_run_queue_item(it))
                    _inflight_tasks.add(task)
                    task.add_done_callback(_on_queue_task_done)
                    free -= 1
                    dispatched = True
            if not dispatched:
                await asyncio.sleep(0.4)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the pump must never die
            _queue_logger.exception("Queue pump iteration failed")
            await asyncio.sleep(1.0)
