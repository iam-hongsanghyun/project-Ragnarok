"""One market run in one SQLite file, ``<data>/market_runs/<run>.db``: its inputs, its state after every step, and every result row.

A step is saved in one transaction with the state after it, so a run that stops at any moment goes on from its last whole step. The process that
works on a run holds a lock on ``<run>.lock`` that the system releases when the process ends, however it ends.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import zlib
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from ...core.settings.data_root import data_root
from ..exchange import Row, Tables, definitions
from .runner import Done

_ID = re.compile(r"^[0-9A-Za-z_-]+$")
#: Columns that order a result by time, first one that the table has.
_TIMES = ("snapshot", "time")


class RunError(ValueError):
    """A run that is not there, or cannot do what is asked."""


def folder() -> Path:
    return data_root() / "market_runs"


def run_path(run: str) -> Path:
    """The file of a run. The name cannot leave the folder."""
    if not _ID.match(run or ""):
        raise RunError(f"no market run {run!r}")
    return folder() / f"{run}.db"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _plain(value: Any) -> Any:
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if isinstance(value, (int, float, str)) or value is None else str(value)


def _pack(value: Any) -> bytes:
    return zlib.compress(json.dumps(value, ensure_ascii=False, default=_plain).encode())


def _unpack(blob: bytes) -> Any:
    return json.loads(zlib.decompress(blob))


def result_tables() -> dict[str, list[str]]:
    """Every table a run keeps row by row, with its columns: the results, what was seen, and the decisions."""
    return {name: ["step", *(c["name"] for c in t["columns"] if c["name"] != "step")]
            for name, t in definitions().items() if t["part"] == "result" or name in ("decisions", "seen")}


def _quoted(names: Iterable[str]) -> str:
    return ", ".join(f'"{n}"' for n in names)


class RunStore:
    """Reading and writing one run."""

    def __init__(self, run: str) -> None:
        self.run, self.path = run, run_path(run)
        if not self.path.exists():
            raise RunError(f"no market run {run!r}")

    @classmethod
    def create(cls, run: str, sheets: Tables, meta: dict[str, Any]) -> RunStore:
        """A new run with its inputs. The inputs are a copy: later edits of the project do not change it."""
        path = run_path(run)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT)")
            db.execute("CREATE TABLE _inputs (name TEXT PRIMARY KEY, body BLOB)")
            db.execute("CREATE TABLE _state (name TEXT PRIMARY KEY, body BLOB)")
            db.execute("CREATE TABLE _steps (position INTEGER PRIMARY KEY, step INTEGER, stage TEXT, year INTEGER, start TEXT, end TEXT, weight REAL, "
                       "seconds REAL, notes TEXT, info TEXT)")
            db.executemany("INSERT INTO _inputs VALUES (?, ?)", [(k, _pack(v)) for k, v in sheets.items() if v])
            for name, columns in result_tables().items():
                db.execute(f'CREATE TABLE "{name}" ({_quoted(columns)})')
                key = next((c for c in _TIMES if c in columns), "step")
                db.execute(f'CREATE INDEX "{name}_{key}" ON "{name}" ("{key}")')
                db.execute(f'CREATE INDEX "{name}_by_step" ON "{name}" ("step")')
            cls._set(db, {"created": _now(), "status": "new", "error": None, "stop": False} | meta)
        return cls(run)

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _set(db: sqlite3.Connection, values: dict[str, Any]) -> None:
        db.executemany("INSERT OR REPLACE INTO _meta VALUES (?, ?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])

    def set(self, **values: Any) -> None:
        with closing(self._open()) as db, db:
            self._set(db, values)

    def meta(self) -> dict[str, Any]:
        with closing(self._open()) as db:
            return {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT key, value FROM _meta")}

    def sheets(self) -> Tables:
        """The inputs the run was started with."""
        with closing(self._open()) as db:
            return {r["name"]: _unpack(r["body"]) for r in db.execute("SELECT name, body FROM _inputs")}

    def state(self, name: str = "latest") -> dict[str, Any] | None:
        """A saved state: ``latest``, or the tables at the ``open:YYYY`` and ``close:YYYY`` of a year."""
        with closing(self._open()) as db:
            row = db.execute("SELECT body FROM _state WHERE name = ?", (name,)).fetchone()
        return None if row is None else _unpack(row["body"])

    def save(self, done: Done, before: dict[str, Any], after: dict[str, Any], seconds: float) -> None:
        """One step: its rows, its place in the plan and the state after it, all or nothing."""
        entry, columns = done.entry, result_tables()
        with closing(self._open()) as db, db:
            for name, rows in done.results.items():
                names = columns[name]
                marks = ", ".join("?" * len(names))
                db.executemany(f'INSERT INTO "{name}" ({_quoted(names)}) VALUES ({marks})',
                               ([entry.number, *(_plain(r.get(c)) for c in names[1:])] for r in rows))
            db.execute("INSERT INTO _steps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (done.index, entry.number, entry.stage, entry.year, entry.start, entry.end, entry.weight, seconds,
                        json.dumps(done.notes, ensure_ascii=False), json.dumps(done.info, ensure_ascii=False)))
            states = {"latest": after}
            if entry.stage == "LT":
                states[f"open:{entry.year:04d}"] = before["tables"]
            if entry.stage == "END":
                states[f"close:{entry.year:04d}"] = after["tables"]
            db.executemany("INSERT OR REPLACE INTO _state VALUES (?, ?)", [(k, _pack(v)) for k, v in states.items()])

    def history(self, first: int, last: int) -> Tables:
        """Prices and dispatch of the years ``first`` to ``last``, and in ``step`` their days with the weight of each, for the outlook of a finance part."""
        years = (f"{first:04d}", f"{last + 1:04d}")
        with closing(self._open()) as db:
            days = db.execute("SELECT step, stage, start, end, weight FROM _steps WHERE stage = 'ST' AND start >= ? AND start < ? ORDER BY position", years)
            return {"step": [dict(r) for r in days]} | {name: [{k: v for k, v in dict(r).items() if k != "step"} for r in
                           db.execute(f'SELECT * FROM "{name}" WHERE "snapshot" >= ? AND "snapshot" < ? ORDER BY rowid', years)]
                    for name in ("prices", "dispatch")}

    def steps(self) -> list[dict[str, Any]]:
        """The steps that are done, in order, with their remarks and figures."""
        with closing(self._open()) as db:
            return [{**dict(r), "notes": json.loads(r["notes"]), "info": json.loads(r["info"])} for r in db.execute("SELECT * FROM _steps ORDER BY position")]

    def progress(self) -> dict[str, Any]:
        """How many steps are done and which was last."""
        with closing(self._open()) as db:
            done, seconds = db.execute("SELECT COUNT(*), COALESCE(SUM(seconds), 0) FROM _steps").fetchone()
            last = db.execute("SELECT stage, start, year FROM _steps ORDER BY position DESC LIMIT 1").fetchone()
        return {"done": done, "seconds": round(seconds, 3), "last": None if last is None else dict(last)}

    def page(self, table: str, offset: int, limit: int, where: dict[str, Any] | None = None, since: str | None = None,
             until: str | None = None) -> dict[str, Any]:
        """Rows of a result table in the order they were written.

        ``where``: column -> value (``None`` or an empty text = blank). ``since`` and ``until``: first and last time, by as much of it as is given.
        """
        columns = result_tables().get(table)
        if columns is None:
            raise RunError(f"no table {table!r}; a run has {', '.join(result_tables())}")
        tests, values = [], []
        for column, value in (where or {}).items():
            if column not in columns:
                raise RunError(f"{table} has no column {column!r}; it has {', '.join(columns)}")
            if value in (None, ""):
                tests.append(f'("{column}" IS NULL OR "{column}" = \'\')')
            else:
                tests.append(f'CAST("{column}" AS TEXT) = ?')
                values.append(str(value))
        time = next((c for c in _TIMES if c in columns), None)
        for text, sign in ((since, ">="), (until, "<=")):
            if text:
                if time is None:
                    raise RunError(f"{table} has no time")
                tests.append(f'"{time}" {sign} ?' if sign == ">=" else f'substr("{time}", 1, {len(text)}) <= ?')
                values.append(text)
        which = f" WHERE {' AND '.join(tests)}" if tests else ""
        with closing(self._open()) as db:
            total = db.execute(f'SELECT COUNT(*) FROM "{table}"{which}', values).fetchone()[0]
            rows = [dict(r) for r in db.execute(f'SELECT * FROM "{table}"{which} ORDER BY rowid LIMIT ? OFFSET ?', [*values, limit, offset])]
        return {"table": table, "columns": columns, "total": total, "offset": offset, "limit": limit, "rows": rows}

    def payments(self, year: int) -> list[Row]:
        """The ledger of a year added up by payer, receiver and reason."""
        with closing(self._open()) as db:
            return [dict(r) for r in db.execute('SELECT "payer", "receiver", "reason", SUM("amount") AS "amount" FROM "ledger" '
                                                'WHERE substr("time", 1, 4) = ? GROUP BY 1, 2, 3 ORDER BY MIN(rowid)', (f"{year:04d}",))]

    # the process that works on it

    def _lock_path(self) -> Path:
        return self.path.with_suffix(".lock")

    def lock(self) -> sqlite3.Connection | None:
        """Hold the run for this process until the connection is closed; ``None`` when another process has it."""
        db = sqlite3.connect(self._lock_path(), timeout=0, isolation_level=None)
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            db.close()
            return None
        return db

    def is_held(self) -> bool:
        """Whether a process works on the run now."""
        if not self._lock_path().exists():
            return False
        db = self.lock()
        if db is None:
            return True
        db.close()
        return False

    def delete(self) -> None:
        """Remove the files of the run. The log and the lock go first: when a process still has one open, the run is left whole."""
        try:
            for suffix in (".log", ".lock", ".db-wal", ".db-shm", ".db"):
                self.path.with_suffix(suffix).unlink(missing_ok=True)
        except PermissionError as exc:
            raise RunError(f"{self.run}: another process still has its files open; try again") from exc


def runs() -> list[str]:
    """Names of the stored runs, newest first."""
    return sorted((p.stem for p in folder().glob("*.db")), reverse=True) if folder().is_dir() else []
