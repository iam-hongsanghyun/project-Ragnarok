"""Works on one stored run until it is done or asked to stop: ``python -m backend.market.structure.stages.market_clock.worker <run>``."""

from __future__ import annotations

import logging
import sys
import time

from backend.app.hook_registry.table import use

from .parts import resolve
from .runner import Simulation
from .settings import optimised, running
from .store import RunStore

ExchangeError = use("exchange.ExchangeError")

_log = logging.getLogger("pypsa_gui.market_clock")


def work(run: str) -> str:
    """Do the steps of a run that are left. Returns its status: ``done``, ``stopped`` or ``failed``."""
    store = RunStore(run)
    lock = store.lock()
    if lock is None:
        _log.warning("market run %s: another process works on it", run)
        return "running"
    try:
        store.set(status="running", error=None)
        status, error = "done", None
        try:
            meta, sheets = store.meta(), store.sheets()
            settings = meta["settings"]
            sim = Simulation(sheets, settings, resolve(sheets, settings.get("actors"), running(settings), optimised(settings)), run, store.state(), store.history)
            while not sim.finished:
                if store.meta()["stop"]:
                    status = "stopped"
                    break
                before, begun = sim.state, time.perf_counter()
                done = sim.advance()
                store.save(done, before, sim.state, time.perf_counter() - begun)
        except (ExchangeError, ValueError) as exc:
            status, error = "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - a fault of a part: the run keeps its whole steps, and the log has the trace
            _log.exception("market run %s failed", run)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        store.set(status=status, error=error, stop=False)
        return status
    finally:
        lock.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(0 if work(sys.argv[1]) in ("done", "stopped") else 1)
