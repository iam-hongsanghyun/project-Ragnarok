"""Stored runs: their block of ``GET /api/health``, and how the composites open one by its name."""
from __future__ import annotations

import os
from typing import Any

from backend.app.hook_registry.table import use

from . import run_store

stored_run = use("composites.stored_run")
mh = use("hook_registry.module_hooks")


def _health() -> tuple[str, dict[str, Any], bool]:
    """How many runs are stored, and whether their folder can be written."""
    try:
        run_store.RUNS_DIR.mkdir(parents=True, exist_ok=True)
        writable = os.access(run_store.RUNS_DIR, os.W_OK)
        return "runs", {"count": len(run_store.list_runs()), "dirWritable": writable}, not writable
    except Exception as exc:  # noqa: BLE001 - reported as a problem of the stored runs
        return "runs", {"error": str(exc)}, True


mh.register("health", "runs", _health, module="stored-runs", order=10)
stored_run.register_opener(run_store.get_run)
