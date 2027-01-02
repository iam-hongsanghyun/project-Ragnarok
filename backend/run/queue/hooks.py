"""The run queue: its block of ``GET /api/health``."""
from __future__ import annotations

import time
from typing import Any

from backend.app.hook_registry.table import use

from . import queue
from .options import reference

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
mh = use("hook_registry.module_hooks")


def _health() -> tuple[str, dict[str, Any], bool]:
    """Job counts and whether the pump lives. The pump keeps ticking while solves run (they are fire-and-forget tasks), so the
    heartbeat alone is authoritative; ``running > 0`` is kept as a harmless extra signal."""
    running = sum(1 for it in queue._run_queue if it.status == "running")
    pump_fresh = queue._PUMP_HEARTBEAT is not None and (time.monotonic() - queue._PUMP_HEARTBEAT) < 10.0
    pump_alive = pump_fresh or running > 0
    block = {
        "jobs": len(queue._run_queue),
        "running": running,
        "queued": sum(1 for it in queue._run_queue if it.status == "queued"),
        "pumpAlive": pump_alive,
    }
    return "queue", block, not pump_alive


# The words that every documented option may hold (backend/app/required_inputs/choices.py).
mh.register("option_choices", "reference", lambda: [e.to_dict() for e in reference.all_entries()], module="run-queue")
mh.register("health", "queue", _health, module="run-queue", order=20)
mh.register("inputs", "queue", lambda: [
    Inputs("queue", settings=("forceLp", "dryRun")),
    Inputs("solver", settings=(
        "backend", "solverName", "solverType", "solverThreads", "solveAcceptance", "crossover", "objectiveAutoScale", "fixedLimitsAsBounds", "transmissionLosses",
        "linearizedUnitCommitment", "committableBigM", "cycleBasisMethod", "computeInfeasibilities", "piecewiseOptions", "queuePollSeconds",
    )),
], module="queue")
mh.register("study_index", "piecewise", lambda: [
    Study("piecewise", "Piecewise-linear cost / efficiency curves as solved", ("piecewise",), option="piecewiseOptions", hook=None,
          enable="Curves on the model (set_piecewise_curve)."),
], module="run-queue")
