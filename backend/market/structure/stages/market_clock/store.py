"""One market run in one SQLite file, ``<data>/market_runs/<run>.db``: its inputs, its state after every step, and every result row.

A step is saved in one transaction with the state after it, so a run that stops at any moment goes on from its last whole step. The process that
works on a run holds a lock on ``<run>.lock`` that the system releases when the process ends, however it ends.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .calendar import END, OPEN
from .files import JobFile, RunError, pack, plain, unpack
from .runner import Done
from .settings import running

definitions = use("exchange.definitions")

#: Columns that order a result by time, first one that the table has.
_TIMES = ("snapshot", "time")


def folder() -> Path:
    return RunStore.folder()


def run_path(run: str) -> Path:
    return RunStore.path_of(run)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


#: The state before every day, in parts: a part that is the same as on another day is stored once.
_DAYS = """CREATE TABLE IF NOT EXISTS _parts (hash TEXT PRIMARY KEY, body BLOB);
           CREATE TABLE IF NOT EXISTS _days (position INTEGER, part TEXT, hash TEXT, PRIMARY KEY (position, part));"""
#: Parts of a state that are kept one by one, because most of them stay as they are from one day to the next.
_KEPT_APART = ("tables", "books", "past", "past/months")


def _parts_of(state: dict[str, Any], under: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for key, value in state.items():
        name = f"{under}{key}"
        if name == "decided":
            continue  # LT of all years, which no day changes
        out += _parts_of(value, f"{name}/") if name in _KEPT_APART and value else [(name, value)]
    return out


def _whole(parts: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, value in parts:
        *way, last = name.split("/")
        at = out
        for key in way:
            at = at.setdefault(key, {})
        at[last] = value
    return out


def result_tables() -> dict[str, list[str]]:
    """Every table a run keeps row by row, with its columns: the results, what was seen, and the decisions."""
    return {name: ["step", *(c["name"] for c in t["columns"] if c["name"] != "step")]
            for name, t in definitions().items() if t["part"] == "result" or name in ("decisions", "seen")}


def _quoted(names: Iterable[str]) -> str:
    return ", ".join(f'"{n}"' for n in names)


def _has_days(db: sqlite3.Connection) -> bool:
    """Runs of an earlier version have no states by day."""
    return db.execute("SELECT 1 FROM sqlite_master WHERE name = '_days'").fetchone() is not None


def _make_table(db: sqlite3.Connection, name: str, columns: list[str]) -> None:
    db.execute(f'CREATE TABLE "{name}" ({_quoted(columns)})')
    key = next((c for c in _TIMES if c in columns), "step")
    db.execute(f'CREATE INDEX "{name}_{key}" ON "{name}" ("{key}")')
    db.execute(f'CREATE INDEX "{name}_by_step" ON "{name}" ("step")')


def _columns(db: sqlite3.Connection, name: str) -> list[str]:
    """The columns a table of the file has; none where a run of an earlier version has not the table."""
    return [r[1] for r in db.execute(f'PRAGMA table_info("{name}")')]


def _complete(db: sqlite3.Connection, name: str, columns: list[str]) -> None:
    """Give the file of a run of an earlier version the table, or the columns, that it does not have."""
    there = _columns(db, name)
    if not there:
        _make_table(db, name, columns)
    for c in (c for c in columns if there and c not in there):
        db.execute(f'ALTER TABLE "{name}" ADD COLUMN "{c}"')


class RunStore(JobFile):
    """Reading and writing one run."""

    KIND, FOLDER = "market run", "market_runs"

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
            db.executescript(_DAYS)
            db.executemany("INSERT INTO _inputs VALUES (?, ?)", [(k, pack(v)) for k, v in sheets.items() if v])
            for name, columns in result_tables().items():
                _make_table(db, name, columns)
            cls._set(db, {"created": _now(), "status": "new", "error": None, "stop": False} | meta)
        return cls(run)

    def stages(self) -> tuple[str, ...]:
        """The stages the run was started with."""
        return running(self.meta()["settings"])

    def sheets(self) -> Tables:
        """The inputs the run was started with."""
        with closing(self._open()) as db:
            return {r["name"]: unpack(r["body"]) for r in db.execute("SELECT name, body FROM _inputs")}

    def state(self, name: str = "latest") -> dict[str, Any] | None:
        """A saved state: ``latest``, or the tables at the ``open:YYYY`` and ``close:YYYY`` of a year."""
        with closing(self._open()) as db:
            found = {r["name"]: unpack(r["body"]) for r in db.execute("SELECT name, body FROM _state WHERE name IN (?, 'decided')", (name,))}
        if name == "latest" and "decided" in found:
            return found["latest"] | {"decided": found["decided"]}
        return found.get(name)

    def save(self, done: Done, before: dict[str, Any], after: dict[str, Any], seconds: float) -> None:
        """One step: its rows, its place in the plan and the state after it, all or nothing."""
        entry, columns = done.entry, result_tables()
        with closing(self._open()) as db, db:
            for name, rows in done.results.items():
                if not rows:
                    continue
                _complete(db, name, columns[name])
                names = columns[name]
                marks = ", ".join("?" * len(names))
                db.executemany(f'INSERT INTO "{name}" ({_quoted(names)}) VALUES ({marks})',
                               ([entry.number, *(plain(r.get(c)) for c in names[1:])] for r in rows))
            db.execute("INSERT INTO _steps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (done.index, entry.number, entry.stage, entry.year, entry.start, entry.end, entry.weight, seconds,
                        json.dumps(done.notes, ensure_ascii=False), json.dumps(done.info, ensure_ascii=False)))
            states = {"latest": {k: v for k, v in after.items() if k != "decided"}}
            if after.get("decided") is not before.get("decided"):
                states["decided"] = after["decided"]
            if entry.stage in ("LT", OPEN) and not entry.early:
                states[f"open:{entry.year:04d}"] = before["tables"]
            if entry.stage == END:
                states[f"close:{entry.year:04d}"] = after["tables"]
            db.executemany("INSERT OR REPLACE INTO _state VALUES (?, ?)", [(k, pack(v)) for k, v in states.items()])
            if entry.stage == "ST" and _has_days(db):
                parts = [(name, pack(value)) for name, value in _parts_of(before)]
                marks = [sha256(body).hexdigest() for _, body in parts]
                db.executemany("INSERT OR IGNORE INTO _parts VALUES (?, ?)", [(m, body) for m, (_, body) in zip(marks, parts, strict=True)])
                db.executemany("INSERT INTO _days VALUES (?, ?, ?)", [(done.index, name, m) for m, (name, _) in zip(marks, parts, strict=True)])

    def state_before(self, day: str) -> dict[str, Any]:
        """The state before the step that has a simulated day (YYYY-MM-DD), with which :class:`.runner.Simulation` can do that day again."""
        with closing(self._open()) as db:
            row = db.execute("SELECT position FROM _steps WHERE stage = 'ST' AND substr(start, 1, 10) <= ? AND substr(end, 1, 10) >= ?",
                             (day, day)).fetchone()
            if row is None and "ST" not in self.stages():
                raise RunError(f"{self.run} ran without ST ({', '.join(self.stages())}), so it has no simulated day")
            if row is None:
                raise RunError(f"{self.run} has not simulated {day or 'a day without a date'}")
            parts = db.execute("SELECT part, body FROM _days JOIN _parts USING (hash) WHERE position = ? ORDER BY _days.rowid", (row["position"],)).fetchall() \
                if _has_days(db) else []
        if not parts:
            raise RunError(f"{self.run} was made before the state of each day was kept; run it again to go back to one of its days")
        return _whole([(p["part"], unpack(p["body"])) for p in parts])

    def history(self, first: int, last: int) -> Tables:
        """Prices and dispatch of the years ``first`` to ``last``, and in ``step`` the steps of their days with the weight of each day, for the outlook of a finance part."""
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
        with closing(self._open()) as db:
            there = _columns(db, table)
        if not there:
            return {"table": table, "columns": columns, "total": 0, "offset": offset, "limit": limit, "rows": []}
        tests, values = [], []
        for column, value in (where or {}).items():
            if column not in columns:
                raise RunError(f"{table} has no column {column!r}; it has {', '.join(columns)}")
            if column not in there:  # of an earlier version, so it is blank in every row
                tests.append("1" if value in (None, "") else "0")
            elif value in (None, ""):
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
            if not _columns(db, table):
                return {"table": table, "columns": columns, "total": 0, "offset": offset, "limit": limit, "rows": []}
            total = db.execute(f'SELECT COUNT(*) FROM "{table}"{which}', values).fetchone()[0]
            rows = [dict.fromkeys(columns) | dict(r) for r in db.execute(f'SELECT * FROM "{table}"{which} ORDER BY rowid LIMIT ? OFFSET ?', [*values, limit, offset])]
        return {"table": table, "columns": columns, "total": total, "offset": offset, "limit": limit, "rows": rows}

    def payments(self, year: int) -> list[Row]:
        """The ledger of a year added up by payer, receiver and reason."""
        with closing(self._open()) as db:
            return [dict(r) for r in db.execute('SELECT "payer", "receiver", "reason", SUM("amount") AS "amount" FROM "ledger" '
                                                'WHERE substr("time", 1, 4) = ? GROUP BY 1, 2, 3 ORDER BY MIN(rowid)', (f"{year:04d}",))]

def runs() -> list[str]:
    """Names of the stored runs, newest first."""
    return RunStore.names()
