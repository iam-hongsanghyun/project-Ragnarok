"""The child process of a queued run. ``_solve_worker`` must stay a module-level function: multiprocessing "spawn" imports it by name."""
from __future__ import annotations

import logging
import multiprocessing as mp
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

from .files import _QUEUE_OUTCOME, _read_queue_payload, _write_json_atomic
from .options.experimental_use import experimental_problem
from .progress import estimate as run_estimate
from .progress import solve_progress

get_backend = use("engines.get_backend")
run_store = use("history.run_store")


def log_to_terminal() -> None:
    """Python-level solver logs of a child process go to the terminal, next to the output of HiGHS."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        stream = logging.StreamHandler()
        stream.setLevel(logging.INFO)
        stream.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        root.addHandler(stream)


def _solve_worker(
    payload: RunPayload | str,
    result_queue: mp.Queue[tuple[str, Any]],
    thread_override: int | None = None,
) -> None:
    """Run in a child process. Puts ("ok", result) or ("err", message) on the queue.

    Solver output (HiGHS C-stdout, plus linopy / PyPSA Python logs) streams
    straight to the launching terminal: the child inherits the parent's
    stdout/stderr, so there is no fd redirection and no temp-file capture.
    Dropping the capture removes per-solve overhead and the temp-file leak
    that occurred when a solve was cancelled mid-run; the terminal is the
    natural place for a developer to watch verbose solver progress.

    A ``StreamHandler`` is attached to the root logger so Python-level solver
    logs (linopy / PyPSA INFO) reach the terminal alongside the C-level HiGHS
    output — the import-time capture handler only mirrors into the in-process
    ring buffer, which this short-lived child discards.

    The backend is selected from ``options["backend"]`` (default PyPSA) via the
    backend registry, so the worker stays engine-agnostic.
    """
    log_to_terminal()

    # Queue runs (payload is a path) also persist their OUTCOME next to the
    # payload on disk. That makes a solve survive a backend restart: the parent
    # that spawned us may be gone, but the new backend process finds outcome.json
    # and flips the queue card to done/error instead of losing the run.
    outcome_path = Path(payload).parent / _QUEUE_OUTCOME if isinstance(payload, str) else None

    def _write_outcome(status: str, run_name: str | None = None, error: str | None = None) -> None:
        if outcome_path is None:
            return
        try:
            _write_json_atomic(
                outcome_path,
                {
                    "status": status,
                    "runName": run_name,
                    "error": error,
                    "finishedAt": datetime.now(UTC).isoformat(),
                },
            )
        except Exception:  # noqa: BLE001
            logging.getLogger("pypsa_gui.queue").exception("Failed to write queue outcome")

    try:
        if isinstance(payload, str):
            payload = _read_queue_payload(Path(payload))
        options = payload.options or {}
        if experimental := experimental_problem(payload.model, options):  # a run queued by an earlier version, or changed on disk
            raise ValueError("The run was not started: " + experimental)
        # The parent resolved this solve's core budget at dispatch (Auto =
        # cpu // concurrency); pin it so HiGHS uses exactly what the Queue UI
        # shows and concurrent solves don't oversubscribe the machine.
        if thread_override is not None and int(thread_override) > 0:
            options = {**options, "solverThreads": int(thread_override)}
        backend = get_backend(options.get("backend"))
        # Queue runs report their phase into the job folder; a backend that announces nothing shows no progress.
        solve_progress.activate(outcome_path.parent if outcome_path is not None else None)
        run = solve_progress.reporting(backend.run)
        started_at = datetime.now(UTC).isoformat()
        if options.get("chainRun"):  # MT, then ST on its plans: two solves, one queue item
            chain_runner = use("chain.runner")

            payload.model, options, result, started_at = chain_runner.solve(run, payload.model or {}, payload.scenario or {}, options)
        else:
            result = run(payload.model, payload.scenario, options)
        finished_at = datetime.now(UTC).isoformat()
        timing = {
            "started_at": started_at,
            "finished_at": finished_at,
            "solve_profile": run_estimate.run_profile(payload.model or {}, options),
            "solved": use("scenarios.run_choices").solved(options),
        }
        if outcome_path is not None:
            # Queue run: the frontend reads the result from run HISTORY, never
            # from this mp.Queue — so persist first, then signal with a tiny
            # tuple. Not piping the (huge) result dict also lets an ORPHANED
            # worker exit cleanly (a big payload with no reader wedges the
            # queue's feeder thread and the process never exits).
            meta = None
            try:
                meta = run_store.store_run(payload.model, payload.scenario or {}, options, result, **timing)
            except Exception:  # noqa: BLE001
                logging.getLogger("pypsa_gui.run_store").exception(
                    "store_run raised after a successful solve"
                )
            run_name = str(meta.get("name")) if isinstance(meta, dict) else None
            _write_outcome("done", run_name=run_name)
            result_queue.put(("ok", run_name))
        else:
            # Direct run: the caller waits on this queue for the result itself.
            # Deliver it FIRST so the frontend isn't blocked while we persist.
            result_queue.put(("ok", result))
            try:
                run_store.store_run(payload.model, payload.scenario or {}, options, result, **timing)
            except Exception:  # noqa: BLE001
                logging.getLogger("pypsa_gui.run_store").exception(
                    "store_run raised after a successful solve"
                )
    except Exception as exc:  # noqa: BLE001
        _write_outcome("error", error=str(exc))
        result_queue.put(("err", str(exc)))
    finally:
        solve_progress.activate(None)
