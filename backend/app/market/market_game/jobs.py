"""Starting, following, stopping and going on with games. The dispatches are done in a process of its own, so the server stays free."""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from ..exchange import Row
from ..market_clock.files import ACTIVE, RunError, Workers
from .day import Day, Source
from .game import Valued, key_of, look
from .store import GameStore

_workers = Workers("backend.app.market.market_game.worker")


def _launch(store: GameStore) -> None:
    _workers.launch(store)


def start(source: Source, settings: dict[str, Any], session: str = "") -> dict[str, Any]:
    """Store a new game and begin it. What it needs and does not have stops here, before anything is stored."""
    counted = look(Day(source), settings)
    game = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    store = GameStore.create(game, source, {"session": session, "settings": settings, "count": counted})
    _launch(store)
    return describe(game)


def describe(game: str, *, full: bool = False) -> dict[str, Any]:
    """A game, how far it is, and what it found. ``full``: every profile that was dispatched too."""
    store = GameStore(game)
    meta = store.meta()
    status, error = _workers.status(store, meta)
    out = {"game": game, "session": meta["session"], "created": meta["created"], "day": meta["day"], "run": meta["run"], "status": status, "error": error,
           "settings": meta["settings"], "count": meta["count"], **store.progress()}
    known, base = store.valued()
    out["result"] = None if meta["answer"] is None else _result(meta, known, base)
    if full:
        out["valued"] = [_shown(v) for v in known]
    return out


def listed() -> list[dict[str, Any]]:
    return [describe(game) for game in GameStore.names()]


def stop(game: str) -> dict[str, Any]:
    """Ask a game to stop after the dispatch it is in."""
    if describe(game)["status"] not in ACTIVE:
        raise RunError(f"{game} is not running")
    GameStore(game).set(stop=True)
    return describe(game)


def go_on(game: str) -> dict[str, Any]:
    """Go on with a game; what was dispatched is not dispatched again."""
    status = describe(game)["status"]
    if status in ACTIVE:
        raise RunError(f"{game} is running")
    if status == "done":
        raise RunError(f"{game} is done")
    _workers.let_close(game)
    _launch(GameStore(game))
    return describe(game)


def delete(game: str) -> None:
    if describe(game)["status"] in ACTIVE:
        raise RunError(f"{game} is running; stop it first")
    _workers.let_close(game)
    GameStore(game).delete()


def _shown(one: Valued) -> dict[str, Any]:
    return {"companies": [{"company": a, "markup": float(m), "payoff": one.payoffs.get(a)} for a, m in one.moves.items()], **one.figures}


def _result(meta: dict[str, Any], known: list[Valued], base: Valued | None) -> dict[str, Any]:
    """The answer in terms of the market: each place that was found with markups, payoffs, prices and cost."""
    answer, by = meta["answer"], {v.key: v for v in known}
    tables = answer["tables"]

    def places(rows: list[Row], *names: str) -> dict[Any, dict[str, Any]]:
        found: dict[Any, dict[str, Any]] = {}
        for r in rows:
            found.setdefault(tuple(r[n] for n in names), {})[r["player"]] = r["move"]
        return {k: _shown(by[key_of(moves)]) for k, moves in found.items() if key_of(moves) in by}

    ends, rounds = places(tables["points"], "start"), places(tables["cycle"], "start", "place")
    starts = [{"start": s["start"], "result": s["result"], "rounds": s["rounds"], "gain_left": s["gain_left"], "at": ends.get((s["start"],)),
               "cycle": [v for (start, _), v in rounds.items() if start == s["start"]]} for s in tables["starts"]]
    pure = list(places(tables["equilibria"], "equilibrium").values())
    return {
        "equilibria": pure, "complete": answer["complete"], "starts": starts, "mixed": tables["mixed"], "at_cost": None if base is None else _shown(base),
        "said": answer["said"], "mixed_said": answer["mixed_said"],
        "holds": f"This holds for {meta['day']} and the markups in the lists only. It says nothing about markups between or beyond them, or about other days."
                 + ("" if answer["complete"] else " Not every combination was dispatched, so there may be other equilibria."),
    }
