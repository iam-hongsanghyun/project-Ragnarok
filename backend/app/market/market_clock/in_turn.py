"""Starts stored runs one after the other: ``python -m backend.app.market.market_clock.in_turn <queue> <run> ..``.

Each run gets a process of its own, which gives its memory back at the end. A run that fails or is stopped does not keep the next one from starting.
"""

from __future__ import annotations

import logging
import subprocess
import sys

from .files import RunError, hold, surroundings
from .store import RunStore

_log = logging.getLogger("pypsa_gui.market_clock")
WORKER = "backend.app.market.market_clock.worker"


def work_through(queue: str, runs: list[str]) -> None:
    """Do the runs that still wait. One that was stopped, continued by itself or deleted meanwhile is passed over."""
    path = RunStore.queue_path(queue)
    lock = hold(path)
    if lock is None:
        _log.warning("market runs %s: another process works through them", queue)
        return
    try:
        for run in runs:
            try:
                store = RunStore(run)
            except RunError:
                continue
            if store.meta()["status"] != "queued":
                continue
            store.set(status="starting", turn="at work")
            with store.path.with_suffix(".log").open("ab") as log:
                subprocess.run([sys.executable, "-m", WORKER, run], stdout=log, stderr=log, check=False, **surroundings())
            if store.meta()["status"] in ("starting", "running"):  # it ended without a word
                store.set(status="interrupted", error="the process that worked on it is gone; continue goes on from the last whole step")
            store.set(turn="over")  # its files are closed, so it can be deleted or continued
    finally:
        lock.close()
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    work_through(sys.argv[1], sys.argv[2:])
