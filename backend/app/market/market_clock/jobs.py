"""Starting, following, stopping and going on with runs. The work is done in a process of its own, so the server stays free."""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from ..exchange import ExchangeError, Tables
from .calendar import plan
from .files import ACTIVE, RunError, Workers
from .parts import resolve
from .settings import missing, running
from .state import opening
from .store import RunStore, runs

_workers = Workers("backend.app.market.market_clock.worker")
_started = _workers.started


def _launch(store: RunStore) -> None:
    _workers.launch(store)


def start(sheets: Tables, settings: dict[str, Any], title: str = "", session: str = "") -> dict[str, Any]:
    """Store a new run and begin it. What it needs and does not have stops here, before anything is stored."""
    gaps = missing(settings)
    if gaps:
        raise ExchangeError("; ".join(gaps))
    steps = len(plan(sheets, settings))
    resolve(sheets, settings.get("actors"), running(settings))
    opening(sheets)
    run = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    store = RunStore.create(run, sheets, {"title": title or run, "session": session, "settings": settings, "steps": steps})
    _launch(store)
    return describe(run)


def describe(run: str) -> dict[str, Any]:
    """A run and how far it is."""
    store = RunStore(run)
    meta = store.meta()
    status, error = _workers.status(store, meta)
    return {"run": run, "title": meta["title"], "session": meta["session"], "created": meta["created"], "status": status, "error": error,
            "settings": meta["settings"], "stages": list(running(meta["settings"])), "steps": meta["steps"], **store.progress()}


def listed() -> list[dict[str, Any]]:
    return [describe(run) for run in runs()]


def stop(run: str) -> dict[str, Any]:
    """Ask a run to stop after the step it is in."""
    if describe(run)["status"] not in ACTIVE:
        raise RunError(f"{run} is not running")
    RunStore(run).set(stop=True)
    return describe(run)


def go_on(run: str) -> dict[str, Any]:
    """Go on from the last whole step, with the inputs and settings the run began with."""
    now = describe(run)
    if now["status"] in ACTIVE:
        raise RunError(f"{run} is running")
    if now["status"] == "done":
        raise RunError(f"{run} is done")
    _workers.let_close(run)
    _launch(RunStore(run))
    return describe(run)


def delete(run: str) -> None:
    if describe(run)["status"] in ACTIVE:
        raise RunError(f"{run} is running; stop it first")
    _workers.let_close(run)
    RunStore(run).delete()
