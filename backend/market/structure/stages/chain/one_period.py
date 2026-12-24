"""The process of one investment period of a chain (:func:`.runner._each_period`): ``python -m backend.market.structure.stages.chain.one_period <folder>``."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain import runner

get_backend = use("engines.get_backend")
run_store = use("history.run_store")
parallel_parts = use("progress.parallel_parts")
solve_progress = use("progress.solve_progress")
log_to_terminal = use("queue.log_to_terminal")


def solve(request: dict[str, Any]) -> Any:
    """PASA, MT and ST of the period. The ST run is stored here, or returned when ``request["hand_back"]``."""
    log_to_terminal()
    run_store.RUNS_DIR = Path(request["runs"])  # History of the worker that started this process
    model, scenario, options = request["model"], request["scenario"], request["options"]
    st = runner.solve(solve_progress.reporting(get_backend(options.get("backend")).run), model, scenario, options)
    if request["hand_back"]:
        return st
    runner.keep_st(scenario, st)
    return None


if __name__ == "__main__":
    sys.exit(parallel_parts.serve(solve))
