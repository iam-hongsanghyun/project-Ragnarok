"""Starting, following, stopping and going on with runs. The work is done in a process of its own, so the server stays free."""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from .calendar import plan
from .files import ACTIVE, RunError, Workers
from .parts import resolve
from .settings import missing, optimised, running
from .state import opening
from .store import RunStore, runs

ExchangeError = use("exchange.ExchangeError")

_workers = Workers(f"{__package__}.worker")
_started = _workers.started


def _launch(store: RunStore) -> None:
    _workers.launch(store)


def _steps(sheets: Tables, settings: dict[str, Any]) -> int:
    """The steps of a run. What it needs and does not have stops here, before anything is stored."""
    gaps = missing(settings)
    if gaps:
        raise ExchangeError("; ".join(gaps))
    steps = len(plan(sheets, settings))
    resolve(sheets, settings.get("actors"), running(settings), optimised(settings))
    opening(sheets)
    return steps


def _name() -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def start(sheets: Tables, settings: dict[str, Any], title: str = "", session: str = "") -> dict[str, Any]:
    """Store a new run and begin it."""
    steps, run = _steps(sheets, settings), _name()
    store = RunStore.create(run, sheets, {"title": title or run, "session": session, "settings": settings, "steps": steps})
    _launch(store)
    return describe(run)


def start_together(sheets: Tables, each: list[dict[str, Any]], title: str = "", session: str = "") -> dict[str, Any]:
    """Store a run for each of the settings, on the same inputs, and begin them one after the other. Returns the first; ``together`` names all."""
    steps, name = [_steps(sheets, s) for s in each], _name()
    names = [f"{name}-{i}" for i in range(1, len(each) + 1)]
    stores = []
    for run, settings, n in zip(names, each, steps):
        policy = settings.get("policy") or "no policy"
        stores.append(RunStore.create(run, sheets, {"title": f"{title}: {policy}" if title else policy, "session": session, "settings": settings, "steps": n,
                                                    "together": names}))
    _workers.launch_in_turn(list(stores), f"{__package__}.in_turn")
    return describe(names[0])


def describe(run: str) -> dict[str, Any]:
    """A run and how far it is."""
    store = RunStore(run)
    meta = store.meta()
    status, error = _workers.status(store, meta)
    return {"run": run, "title": meta["title"], "session": meta["session"], "created": meta["created"], "status": status, "error": error,
            "settings": meta["settings"], "stages": list(running(meta["settings"])), "optimised": list(optimised(meta["settings"])), "together": meta.get("together"), "steps": meta["steps"], **store.progress()}


def listed() -> list[dict[str, Any]]:
    return [describe(run) for run in runs()]


def stop(run: str) -> dict[str, Any]:
    """Ask a run to stop after the step it is in. One that waits for its turn does not begin."""
    status = describe(run)["status"]
    if status not in ACTIVE:
        raise RunError(f"{run} is not running")
    RunStore(run).set(**({"stop": True} | ({"status": "stopped"} if status == "queued" else {})))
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
