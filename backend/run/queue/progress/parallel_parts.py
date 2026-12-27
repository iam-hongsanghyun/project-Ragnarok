"""Parts of one queued run that are solved at the same time, each in a process of its own.

The run stays one item of the queue. How many of its parts run at once is the queue's parallel-runs setting, shared with the other runs: the
queue's pump gives a run the slots that are free (:func:`share`), and the run's worker starts no more parts than it has slots (:func:`run`).
They talk through two small files in the job's queue folder, so both sides survive a backend restart:

* ``slots.json`` - written by the pump: ``{slots, limit}``, the slots of this run and the setting itself;
* ``parts.json`` - written by the worker: the parts and their status (:data:`solve_progress.PARTS_FILE`).

Each part has a folder ``parts/<name>`` for its input, its progress and its result. The only user is the chain over investment periods.
"""
from __future__ import annotations

import json
import logging
import os
import pickle
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use

from . import solve_progress

REPO_ROOT = use("paths.REPO_ROOT")

SLOTS_FILE = "slots.json"
REQUEST, RESULT, ERROR = "request.pkl", "result.pkl", "error.txt"
_REPO_ROOT = REPO_ROOT
_POLL_SECONDS = 0.2
_log = logging.getLogger("pypsa_gui.queue")


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # absent, or being replaced this instant
        return None


def _write(path: Path, data: dict[str, Any]) -> bool:
    tmp = path.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:  # Windows: the other side is reading the file this instant
        return False


# ── the queue's side ─────────────────────────────────────────────────────────


def share(limit: int, runs: list[tuple[int, int]]) -> list[int]:
    """Slots of each running run.

    A run keeps what it has as long as it has a use for it, and the free slots go to the runs in order. Every run has at least one.

    Args:
        limit: the queue's parallel-runs setting.
        runs: ``(slots now, parts not finished)`` of each running run, oldest first; ``(1, 1)`` for a run without parts.
    """
    out = [max(1, min(slots, wanted)) for slots, wanted in runs]
    spare = limit - sum(out)
    for i, (_, wanted) in enumerate(runs):
        if spare > 0:
            more = max(0, min(spare, wanted - out[i]))
            out[i] += more
            spare -= more
    for i in reversed(range(len(out))):  # the setting was lowered: parts already started go on, no new ones start
        if spare < 0:
            less = min(-spare, out[i] - 1)
            out[i] -= less
            spare += less
    return out


def wanted(job_dir: Path) -> int | None:
    """Parts of the run that are not finished; 1 without parts, ``None`` when it cannot be read now."""
    path = job_dir / solve_progress.PARTS_FILE
    if not path.exists():
        return 1
    state = _read(path)
    return None if state is None else sum(p["status"] in ("waiting", "running") for p in state["parts"])


def grant(job_dir: Path, slots: int, limit: int) -> bool:
    """Tell the worker how many parts it may run at once. ``False`` when the file could not be written now."""
    return _write(job_dir / SLOTS_FILE, {"slots": slots, "limit": limit})


# ── the worker's side ────────────────────────────────────────────────────────


def folder() -> Path | None:
    """The job folder, when this process solves a queue item and the queue runs more than one solve at a time; else ``None``."""
    job = solve_progress.job_dir()
    return job if job is not None and ((_read(job / SLOTS_FILE) or {}).get("limit") or 1) > 1 else None


def run(job_dir: Path, parts: dict[str, Callable[[], Any]], module: str) -> dict[str, Any]:
    """Solve every part in its own process, as many at once as the queue allows.

    Args:
        job_dir: the job's folder.
        parts: name -> what makes the input of the part, called when it starts. ``python -m module <folder>`` reads it with :func:`serve`.
        module: the module that solves one part.

    Returns:
        name -> what the part returned, or the exception that describes why it failed. One failed part does not stop the others.
    """
    root = job_dir / solve_progress.PARTS_DIR
    shutil.rmtree(root, ignore_errors=True)
    status = dict.fromkeys(parts, "waiting")
    going: dict[str, subprocess.Popen[bytes]] = {}
    out: dict[str, Any] = {}
    slots, unsaved = 1, True
    try:
        while len(out) < len(parts):
            for name, proc in list(going.items()):
                if proc.poll() is not None:
                    out[name] = _outcome(root / name, proc.returncode)
                    proc.stdin.close()  # type: ignore[union-attr]
                    del going[name]
                    status[name], unsaved = "error" if isinstance(out[name], Exception) else "done", True
            slots = (_read(job_dir / SLOTS_FILE) or {}).get("slots") or slots
            for name in [n for n, s in status.items() if s == "waiting"][: max(0, slots - len(going))]:
                status[name], unsaved = "running", True
                try:
                    (root / name).mkdir(parents=True, exist_ok=True)
                    (root / name / REQUEST).write_bytes(pickle.dumps(parts[name]()))
                    going[name] = subprocess.Popen([sys.executable, "-m", module, str(root / name)], cwd=str(_REPO_ROOT), stdin=subprocess.PIPE)
                except Exception as exc:  # noqa: BLE001 - the others go on
                    out[name], status[name] = exc, "error"
            if unsaved:
                unsaved = not _write(job_dir / solve_progress.PARTS_FILE, {"parts": [{"name": n, "status": s} for n, s in status.items()]})
            if going:
                time.sleep(_POLL_SECONDS)
    finally:
        for proc in going.values():
            proc.kill()
        shutil.rmtree(root, ignore_errors=True)
    return out


def _outcome(part: Path, code: int) -> Any:
    try:
        if code == 0:
            return pickle.loads((part / RESULT).read_bytes())  # written by a process this one started
        return RuntimeError((part / ERROR).read_text(encoding="utf-8"))
    except (OSError, EOFError, pickle.UnpicklingError):
        return RuntimeError(f"The solver process ended without a result (exit code {code}). It likely ran out of memory or crashed.")


def serve(solve: Callable[[Any], Any]) -> int:
    """The process of one part: ``solve(input)``, with its progress and result in the part's folder (the only argument). Returns the exit code."""
    part = Path(sys.argv[1])
    threading.Thread(target=_stop_with_parent, daemon=True).start()
    request = part / REQUEST
    data = pickle.loads(request.read_bytes())  # written by the worker that started this process
    request.unlink(missing_ok=True)
    solve_progress.activate(part)
    try:
        (part / RESULT).write_bytes(pickle.dumps(solve(data)))
        return 0
    except Exception as exc:  # noqa: BLE001
        _log.exception("Part %s failed", part.name)
        (part / ERROR).write_text(str(exc), encoding="utf-8")
        return 1


def _stop_with_parent() -> None:
    """The worker holds the other end of stdin: it closes when the worker is gone, also when Cancel ended it."""
    os.read(0, 1)  # not sys.stdin: its lock would be held when the process ends normally
    os._exit(1)
