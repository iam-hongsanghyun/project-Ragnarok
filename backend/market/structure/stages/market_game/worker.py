"""Works on one stored game until it has an answer or is asked to stop: ``python -m backend.market.structure.stages.market_game.worker <game>``."""

from __future__ import annotations

import logging
import sys

from backend.app.hook_registry.table import use

from .day import Day
from .game import play
from .store import GameStore

ExchangeError = use("exchange.ExchangeError")

_log = logging.getLogger("pypsa_gui.market_game")


def work(game: str) -> str:
    """Do what is left of a game. Returns its status: ``done``, ``stopped`` or ``failed``."""
    store = GameStore(game)
    lock = store.lock()
    if lock is None:
        _log.warning("offers game %s: another process works on it", game)
        return "running"
    try:
        store.set(status="running", error=None)
        status, error = "done", None
        try:
            known, base = store.valued()
            answer = play(Day(store.source()), store.meta()["settings"], known, base, store.keep, lambda: bool(store.meta()["stop"]))
            if answer is None:
                status = "stopped"
            else:
                store.set(answer=answer)
        except (ExchangeError, ValueError) as exc:
            status, error = "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - a fault of a part: what was valued is kept, and the log has the trace
            _log.exception("offers game %s failed", game)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        store.set(status=status, error=error, stop=False)
        return status
    finally:
        lock.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(0 if work(sys.argv[1]) in ("done", "stopped") else 1)
