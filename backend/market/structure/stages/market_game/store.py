"""One game in one SQLite file, ``<data>/market_games/<game>.db``: the day it is about, every profile that was dispatched, and the answer.

A profile is saved as soon as it is valued, so a game that stops at any moment goes on from there. The inputs are a copy: neither the project nor
the run they came from is changed, and later edits do not change the game.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from typing import Any

from ..market_clock.files import JobFile, pack, unpack
from .day import Source
from .game import Valued


class GameStore(JobFile):
    """Reading and writing one game."""

    KIND, FOLDER = "game of offers", "market_games"

    @classmethod
    def create(cls, run: str, source: Source, meta: dict[str, Any]) -> GameStore:
        path = cls.path_of(run)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT)")
            db.execute("CREATE TABLE _source (body BLOB)")
            db.execute("CREATE TABLE valued (position INTEGER PRIMARY KEY, at_cost INTEGER, moves TEXT, payoffs TEXT, figures TEXT, seconds REAL)")
            db.execute("INSERT INTO _source VALUES (?)", (pack({"sheets": source.sheets, "settings": source.settings, "state": source.state}),))
            cls._set(db, {"created": datetime.now(UTC).isoformat(timespec="seconds"), "status": "new", "error": None, "stop": False, "answer": None,
                          "day": source.day, "run": source.run} | meta)
        return cls(run)

    def source(self) -> Source:
        meta = self.meta()
        with closing(self._open()) as db:
            body = unpack(db.execute("SELECT body FROM _source").fetchone()["body"])
        return Source(body["sheets"], body["settings"], body["state"], meta["day"], meta["run"])

    def keep(self, one: Valued, at_cost: bool) -> None:
        with closing(self._open()) as db, db:
            db.execute("INSERT INTO valued (at_cost, moves, payoffs, figures, seconds) VALUES (?, ?, ?, ?, ?)",
                       (int(at_cost), *(json.dumps(v, ensure_ascii=False) for v in (one.moves, one.payoffs, one.figures)), one.seconds))

    def valued(self) -> tuple[list[Valued], Valued | None]:
        """The profiles in the order they were dispatched, and the day with everyone at cost."""
        known: list[Valued] = []
        base = None
        with closing(self._open()) as db:
            for r in db.execute("SELECT * FROM valued ORDER BY position"):
                one = Valued(*(json.loads(r[c]) for c in ("moves", "payoffs", "figures")), r["seconds"])
                if r["at_cost"]:
                    base = one
                else:
                    known.append(one)
        return known, base

    def progress(self) -> dict[str, Any]:
        with closing(self._open()) as db:
            done, seconds = db.execute("SELECT COUNT(*), COALESCE(SUM(seconds), 0) FROM valued").fetchone()
        return {"done": done, "seconds": round(seconds, 3)}
