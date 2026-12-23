"""The file and the process of a job that works for long: a market run, or a game of a day's offers.

A job is one SQLite file with a table ``_meta``. The process that works on it holds a lock on the file beside it (``.lock``) that the system
releases when the process ends, however it ends. So what is true of a job can be told after the server or the job was killed.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import zlib
from contextlib import closing
from pathlib import Path
from typing import Any, ClassVar

import numpy as np

from backend.paths import REPO_ROOT

from ...core.settings.data_root import data_root

_ID = re.compile(r"^[0-9A-Za-z_-]+$")
#: How long a process may take to close its files after it wrote the last status (s).
_CLOSING_SECONDS = 10.0
ACTIVE = ("starting", "running", "stopping")


class RunError(ValueError):
    """A run that is not there, or cannot do what is asked."""


def plain(value: Any) -> Any:
    """A value JSON and SQLite can hold; what is not finite is blank."""
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and value - value != 0:  # not finite
        return None
    return value if isinstance(value, (int, float, str)) or value is None else str(value)


def pack(value: Any) -> bytes:
    return zlib.compress(json.dumps(value, ensure_ascii=False, default=plain).encode())


def unpack(blob: bytes) -> Any:
    return json.loads(zlib.decompress(blob))


class JobFile:
    """The part of a job's file that says how it stands. ``KIND`` is its name in messages, ``FOLDER`` its place under the data folder."""

    KIND: ClassVar[str]
    FOLDER: ClassVar[str]

    def __init__(self, run: str) -> None:
        self.run, self.path = run, self.path_of(run)
        if not self.path.exists():
            raise RunError(f"no {self.KIND} {run!r}")

    @classmethod
    def folder(cls) -> Path:
        return data_root() / cls.FOLDER

    @classmethod
    def path_of(cls, run: str) -> Path:
        """The file of a job. The name cannot leave the folder."""
        if not _ID.match(run or ""):
            raise RunError(f"no {cls.KIND} {run!r}")
        return cls.folder() / f"{run}.db"

    @classmethod
    def names(cls) -> list[str]:
        """The stored jobs, newest first."""
        return sorted((p.stem for p in cls.folder().glob("*.db")), reverse=True) if cls.folder().is_dir() else []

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

    def _lock_path(self) -> Path:
        return self.path.with_suffix(".lock")

    def lock(self) -> sqlite3.Connection | None:
        """Hold the job for this process until the connection is closed; ``None`` when another process has it."""
        db = sqlite3.connect(self._lock_path(), timeout=0, isolation_level=None)
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            db.close()
            return None
        return db

    def is_held(self) -> bool:
        """Whether a process works on the job now."""
        if not self._lock_path().exists():
            return False
        db = self.lock()
        if db is None:
            return True
        db.close()
        return False

    def delete(self) -> None:
        """Remove the files of the job. The log and the lock go first: when a process still has one open, the job is left whole."""
        try:
            for suffix in (".log", ".lock", ".db-wal", ".db-shm", ".db"):
                self.path.with_suffix(suffix).unlink(missing_ok=True)
        except PermissionError as exc:
            raise RunError(f"{self.run}: another process still has its files open; try again") from exc


class Workers:
    """The processes this server started for one kind of job: ``python -m <module> <run>``. A new one is not yet in the lock file."""

    def __init__(self, module: str) -> None:
        self._module = module
        self.started: dict[str, subprocess.Popen[bytes]] = {}

    def launch(self, job: JobFile) -> None:
        job.set(status="starting", error=None, stop=False)
        with job.path.with_suffix(".log").open("ab") as log:
            self.started[job.run] = subprocess.Popen(
                [sys.executable, "-m", self._module, job.run], cwd=REPO_ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                env=os.environ | {"PYTHONUTF8": "1"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def status(self, job: JobFile, meta: dict[str, Any]) -> tuple[str, str | None]:
        """The status that is true now, and the error. A job whose process is gone was interrupted."""
        if meta["status"] not in ("starting", "running"):
            return meta["status"], meta["error"]
        mine = self.started.get(job.run)
        if (mine is not None and mine.poll() is None) or job.is_held():
            return ("stopping" if meta["stop"] else meta["status"]), None
        meta = job.meta()  # it may have ended between the two reads
        if meta["status"] not in ("starting", "running"):
            return meta["status"], meta["error"]
        return "interrupted", "the process that worked on it is gone; continue goes on from the last whole step"

    def let_close(self, run: str) -> None:
        """Wait for the process of a job that has ended: it holds the job and its log a moment longer than it takes to write its status."""
        mine = self.started.pop(run, None)
        if mine is not None:
            try:
                mine.wait(_CLOSING_SECONDS)
            except subprocess.TimeoutExpired:
                self.started[run] = mine
                raise RunError(f"{run} has ended and its process is still closing; try again") from None
