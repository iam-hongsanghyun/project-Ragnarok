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
import time
import zlib
from contextlib import closing
from pathlib import Path
from typing import Any, ClassVar

import numpy as np

from backend.app.hook_registry.table import use

REPO_ROOT = use("paths.REPO_ROOT")

data_root = use("project_settings.data_root")

_ID = re.compile(r"^[0-9A-Za-z_-]+$")
#: How long a process may take to close its files after it wrote the last status (s).
_CLOSING_SECONDS = 10.0
ACTIVE = ("queued", "starting", "running", "stopping")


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


def hold(path: Path) -> sqlite3.Connection | None:
    """Hold a lock file for this process until the connection is closed; ``None`` when another process has it."""
    db = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        db.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        db.close()
        return None
    return db


def is_held(path: Path) -> bool:
    """Whether a process holds a lock file now."""
    if not path.exists():
        return False
    db = hold(path)
    if db is None:
        return True
    db.close()
    return False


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
        return hold(self._lock_path())

    def is_held(self) -> bool:
        """Whether a process works on the job now."""
        return is_held(self._lock_path())

    @classmethod
    def queue_path(cls, name: str) -> Path:
        """The lock file of the process that starts the jobs of a queue one after the other."""
        return cls.path_of(name).with_suffix(".queue")

    def delete(self) -> None:
        """Remove the files of the job. The log and the lock go first: when a process still has one open, the job is left whole."""
        try:
            for suffix in (".log", ".lock", ".db-wal", ".db-shm", ".db"):
                self.path.with_suffix(suffix).unlink(missing_ok=True)
        except PermissionError as exc:
            raise RunError(f"{self.run}: another process still has its files open; try again") from exc


def surroundings() -> dict[str, Any]:
    """How a worker is started: from the repository, without a window and without input."""
    return {"cwd": REPO_ROOT, "stdin": subprocess.DEVNULL, "env": os.environ | {"PYTHONUTF8": "1"}, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


class Workers:
    """The processes this server started for one kind of job: ``python -m <module> <run>``. A new one is not yet in the lock file."""

    def __init__(self, module: str) -> None:
        self._module = module
        self.started: dict[str, subprocess.Popen[bytes]] = {}
        #: Jobs of a queue: ``started`` has the one process that starts them all, which lives on after each.
        self._queued: dict[str, JobFile] = {}

    def launch(self, job: JobFile) -> None:
        job.set(status="starting", error=None, stop=False)
        with job.path.with_suffix(".log").open("ab") as log:
            self.started[job.run] = subprocess.Popen([sys.executable, "-m", self._module, job.run], stdout=log, stderr=log, **surroundings())

    def launch_in_turn(self, jobs: list[JobFile], module: str) -> None:
        """Start jobs one after the other, so that two never need memory at once: ``python -m <module> <queue> <run> ..``."""
        name = jobs[0].run
        for job in jobs:
            job.set(status="queued", queue=name, turn="waits", error=None, stop=False)
        # It writes nothing of its own: each job has its log, and what it did stands in their status.
        process = subprocess.Popen([sys.executable, "-m", module, name, *(j.run for j in jobs)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **surroundings())
        self.started |= {j.run: process for j in jobs}
        self._queued |= {j.run: j for j in jobs}

    def status(self, job: JobFile, meta: dict[str, Any]) -> tuple[str, str | None]:
        """The status that is true now, and the error. A job whose process is gone was interrupted."""
        mine = self.started.get(job.run)
        if meta["status"] == "queued":
            if (mine is not None and mine.poll() is None) or is_held(job.queue_path(meta["queue"])):
                return "queued", None
            meta = job.meta()  # it may have begun between the two reads
            if meta["status"] == "queued":
                return "interrupted", "the process that would have started it is gone; continue starts it"
        if meta["status"] not in ("starting", "running"):
            return meta["status"], meta["error"]
        if (mine is not None and mine.poll() is None) or job.is_held():
            return ("stopping" if meta["stop"] else meta["status"]), None
        meta = job.meta()  # it may have ended between the two reads
        if meta["status"] not in ("starting", "running"):
            return meta["status"], meta["error"]
        return "interrupted", "the process that worked on it is gone; continue goes on from the last whole step"

    def let_close(self, run: str) -> None:
        """Wait for the process of a job that has ended: it holds the job and its log a moment longer than it takes to write its status."""
        mine, queued = self.started.pop(run, None), self._queued.pop(run, None)
        if queued is not None:
            until = time.monotonic() + _CLOSING_SECONDS
            while queued.meta()["turn"] == "at work" and mine is not None and mine.poll() is None:
                if time.monotonic() > until:
                    self.started[run], self._queued[run] = mine, queued
                    raise RunError(f"{run} has ended and its process is still closing; try again")
                time.sleep(0.05)
        elif mine is not None:
            try:
                mine.wait(_CLOSING_SECONDS)
            except subprocess.TimeoutExpired:
                self.started[run] = mine
                raise RunError(f"{run} has ended and its process is still closing; try again") from None
