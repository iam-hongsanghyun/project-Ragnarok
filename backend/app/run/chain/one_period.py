"""The process of one investment period of a chain (:func:`.runner._each_period`): ``python -m backend.app.run.chain.one_period <folder>``."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from backend.app.core.engines import get_backend
from backend.app.run.store import run_store
from backend.app.run.progress import parallel_parts, solve_progress
from backend.app.run.chain import runner
from backend.app.run.queue.worker import log_to_terminal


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
