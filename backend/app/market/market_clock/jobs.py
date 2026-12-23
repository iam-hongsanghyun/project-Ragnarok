"""Starting, following, stopping and going on with runs. The work is done in a process of its own, so the server stays free."""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from datetime import datetime
from typing import Any

from backend.paths import REPO_ROOT

from ..exchange import ExchangeError, Tables
from .calendar import plan
from .parts import resolve
from .settings import missing
from .state import opening
from .store import RunError, RunStore, runs

#: Processes this server started: a new one is not yet in the lock file.
_started: dict[str, subprocess.Popen[bytes]] = {}
#: How long a process may take to close its files after it wrote the last status (s).
_CLOSING_SECONDS = 10.0


def _launch(store: RunStore) -> None:
    store.set(status="starting", error=None, stop=False)
    with store.path.with_suffix(".log").open("ab") as log:
        _started[store.run] = subprocess.Popen(
            [sys.executable, "-m", "backend.app.market.market_clock.worker", store.run], cwd=REPO_ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            env=os.environ | {"PYTHONUTF8": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def start(sheets: Tables, settings: dict[str, Any], title: str = "", session: str = "") -> dict[str, Any]:
    """Store a new run and begin it. What it needs and does not have stops here, before anything is stored."""
    gaps = missing(settings)
    if gaps:
        raise ExchangeError("; ".join(gaps))
    steps = len(plan(sheets, settings))
    resolve(sheets, settings["actors"])
    opening(sheets)
    run = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    store = RunStore.create(run, sheets, {"title": title or run, "session": session, "settings": settings, "steps": steps})
    _launch(store)
    return describe(run)


def _status(store: RunStore, meta: dict[str, Any]) -> tuple[str, str | None]:
    """The status that is true now. A run whose process is gone was interrupted."""
    status, error = meta["status"], meta["error"]
    if status not in ("starting", "running"):
        return status, error
    mine = _started.get(store.run)
    if (mine is not None and mine.poll() is None) or store.is_held():
        return ("stopping" if meta["stop"] else status), None
    meta = store.meta()  # it may have ended between the two reads
    if meta["status"] not in ("starting", "running"):
        return meta["status"], meta["error"]
    return "interrupted", "the process that worked on it is gone; continue goes on from the last whole step"


def describe(run: str) -> dict[str, Any]:
    """A run and how far it is."""
    store = RunStore(run)
    meta = store.meta()
    status, error = _status(store, meta)
    return {"run": run, "title": meta["title"], "session": meta["session"], "created": meta["created"], "status": status, "error": error,
            "settings": meta["settings"], "steps": meta["steps"], **store.progress()}


def listed() -> list[dict[str, Any]]:
    return [describe(run) for run in runs()]


def stop(run: str) -> dict[str, Any]:
    """Ask a run to stop after the step it is in."""
    if describe(run)["status"] not in ("starting", "running", "stopping"):
        raise RunError(f"{run} is not running")
    RunStore(run).set(stop=True)
    return describe(run)


def _let_close(run: str) -> None:
    """Wait for the process of a run that has ended: it holds the run and its log a moment longer than it takes to write its status."""
    mine = _started.pop(run, None)
    if mine is not None:
        try:
            mine.wait(_CLOSING_SECONDS)
        except subprocess.TimeoutExpired:
            _started[run] = mine
            raise RunError(f"{run} has ended and its process is still closing; try again") from None


def go_on(run: str) -> dict[str, Any]:
    """Go on from the last whole step, with the inputs and settings the run began with."""
    now = describe(run)
    if now["status"] in ("starting", "running", "stopping"):
        raise RunError(f"{run} is running")
    if now["status"] == "done":
        raise RunError(f"{run} is done")
    _let_close(run)
    _launch(RunStore(run))
    return describe(run)


def delete(run: str) -> None:
    if describe(run)["status"] in ("starting", "running", "stopping"):
        raise RunError(f"{run} is running; stop it first")
    _let_close(run)
    RunStore(run).delete()
