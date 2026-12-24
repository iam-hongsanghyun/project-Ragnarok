r"""Live progress of a queued solve: which phase it is in and how far the solver has come.

Two small files in the job's queue folder carry it, so progress survives a backend restart and costs the solve
nothing beyond HiGHS writing its own log:

* ``progress.json`` - written by the solve worker at phase changes only (:class:`ProgressReporter`);
* ``solver.log`` - written by HiGHS itself (its ``log_file`` option, flushed line by line).

``GET /api/queue`` reads both (:func:`read_progress`). Nothing here may fail or slow a solve: every write and read is
guarded, and an unreadable file only means no progress is shown. HiGHS cannot open a log path with characters outside
the system code page on Windows; such a job shows its phase without solver detail.
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import logging
import math
import re
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use

STAGE_BUILDING = use("engine.STAGE_BUILDING")
STAGE_RESULTS = use("engine.STAGE_RESULTS")
STAGE_SOLVING = use("engine.STAGE_SOLVING")

logger = logging.getLogger("pypsa_gui.progress")

PROGRESS_FILE = "progress.json"
SOLVER_LOG_FILE = "solver.log"
#: A run with parts solved side by side (:mod:`.parallel_parts`): their status, and a folder for each with its own two files.
PARTS_FILE = "parts.json"
PARTS_DIR = "parts"

#: HiGHS' optimality tolerance of the interior-point methods: the relative error at which they stop.
IPM_TOLERANCE = 1e-8
#: Bytes read from the end of the solver log per poll (about 800 iteration lines).
_TAIL_BYTES = 64 * 1024
#: Slack when comparing the log's modification time with the start of the current solve (seconds).
_MTIME_SLACK = 0.05

_FLOAT = r"[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?"
#: ``  12*  3.17e+05  3.17e+05  1.5e-15  3.7e-15  9.1e-09  13.3`` - iter, objectives, pinf, dinf, gap, time.
_IPM_ROW = re.compile(
    rf"^\s*(\d+)\*?\s+{_FLOAT}\s+{_FLOAT}\s+({_FLOAT})\s+({_FLOAT})\s+({_FLOAT})\s+{_FLOAT}s?\s*$"
)
#: ``  30123  3.175e+05 Pr: 0(0) 1.1s`` - iteration, objective, infeasibilities.
_SIMPLEX_ROW = re.compile(rf"^\s*(\d+)\s+{_FLOAT}\s+(?:Pr|Du|Ph1)\b")
#: `` R  0  0  0  0.00%  963057.5  968202.4  0.53%  2514 ...`` - source, nodes, explored %, bound, solution, gap.
_MIP_ROW = re.compile(r"^\s*[A-Za-z]?\s*\d\S*\s+\d\S*\s+\d\S*\s+[\d.]+%\s+(\S+)\s+(\S+)\s+(\S+)\s+\d")
#: The end of an LP (``Model status        : Optimal``) or of a MIP. PDLP writes ``Model status is ...`` earlier.
_FINISHED = re.compile(r"^(?:Model status\s*:|Solving report)")


# ── worker side ──────────────────────────────────────────────────────────────


class ProgressReporter:
    """Writes ``progress.json`` for one job. Used by the solve worker only."""

    def __init__(self, job_dir: Path) -> None:
        self.job_dir = job_dir
        self._state: dict[str, Any] = {"stage": STAGE_BUILDING, "solveIndex": 0, "solveCount": None}

    def stage(self, stage: str) -> None:
        """Enter ``stage`` (one of the ``STAGE_*`` values)."""
        self._state["stage"] = stage
        self._write()

    def part(self, name: str) -> None:
        """Enter part ``name`` of the run."""
        self._state = {"stage": STAGE_BUILDING, "solveIndex": 0, "solveCount": None, "part": name}
        self._write()

    def enter_aside(self, name: str) -> dict[str, Any]:
        """Show ``name`` behind the current part; the state to go back to."""
        before = self._state
        self._state = {**before, "stage": STAGE_BUILDING, "part": f"{before['part']}, {name}" if before.get("part") else name}
        self._write()
        return before

    def leave_aside(self, before: dict[str, Any]) -> None:
        self._state = before
        self._write()

    def detail(self, text: str) -> None:
        """Show ``text`` behind the current part until the next call; empty = the part alone."""
        base = self._state.get("of", self._state.get("part"))
        self._state = {**self._state, "of": base, "part": ", ".join(t for t in (base, text) if t) or None}
        if not text:
            del self._state["of"]
        self._write()

    def set_solve_count(self, count: int) -> None:
        """The number of problems this run solves one after another (rolling-horizon windows)."""
        self._state["solveCount"] = int(count)
        self._write()

    def solve_started(self) -> None:
        """The next problem is built and goes to the solver."""
        now = time.time()
        self._state["stage"] = STAGE_SOLVING
        self._state["solveIndex"] += 1
        self._state.setdefault("firstSolveAt", now)
        self._state["solveStartedAt"] = now
        self._write()

    def _write(self) -> None:
        path = self.job_dir / PROGRESS_FILE
        try:
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._state), encoding="utf-8")
            for attempt in range(3):
                try:
                    tmp.replace(path)
                    return
                except PermissionError:  # Windows: the backend is reading the file this instant
                    if attempt < 2:
                        time.sleep(0.02)
        except Exception:  # progress must never fail a solve
            logger.debug("Progress could not be written to %s", path, exc_info=True)


#: The reporter of this process. A worker process runs exactly one solve; ``None`` everywhere else.
_active: ProgressReporter | None = None


def activate(job_dir: Path | None) -> None:
    """Report this process's solve into ``job_dir`` (``None`` switches reporting off)."""
    global _active
    _active = ProgressReporter(job_dir) if job_dir is not None else None


def job_dir() -> Path | None:
    """The folder this process reports into; ``None`` when nothing is reporting."""
    return _active.job_dir if _active is not None else None


def part(name: str) -> None:
    """Start part ``name`` of a run that solves several problems of its own (MT, then ST): its progress counts from zero."""
    if _active is not None:
        _active.part(name)


def detail(text: str) -> None:
    """Say how far a long step that is not one solve has come; empty = it is over. A no-op when nothing is reporting."""
    if _active is not None:
        _active.detail(text)


def stage(name: str) -> None:
    """Enter a phase; a no-op when nothing is reporting."""
    if _active is not None:
        _active.stage(name)


@contextlib.contextmanager
def aside(name: str) -> Iterator[None]:
    """A run of its own inside a run, between two of its problems: shown as ``name``; the counts of the outer run go on after it."""
    global _active
    reporter = _active
    if reporter is None:
        yield
        return
    before = reporter.enter_aside(name)
    _active = None
    try:
        yield
    finally:
        _active = reporter
        reporter.leave_aside(before)


def set_solve_count(count: int) -> None:
    """Announce the number of rolling-horizon windows; a no-op when nothing is reporting."""
    if _active is not None:
        _active.set_solve_count(count)


def reporting(run: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """A backend's ``run`` that says here how far it is. A backend without the argument ``progress`` runs as it is and shows no progress."""
    if "progress" not in inspect.signature(run).parameters:
        return run
    return functools.partial(run, progress=sys.modules[__name__])


def with_solver_log(solver_options: dict[str, Any], solver_name: str) -> dict[str, Any]:
    """``solver_options`` plus HiGHS' ``log_file`` in the job folder.

    Unchanged when nothing is reporting, for another solver, or when the run sets its own ``log_file``.
    """
    if _active is None or solver_name != "highs" or "log_file" in solver_options:
        return solver_options
    return {**solver_options, "log_file": str(_active.job_dir / SOLVER_LOG_FILE)}


def track_solves(extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
    """``extra_functionality`` that also reports each problem as it goes to the solver.

    PyPSA calls the hook once per problem, after building it: once for a plain solve, once per rolling window.
    """
    if _active is None:
        return extra_functionality
    reporter = _active

    def hook(n: Any, snapshots: Any) -> None:
        extra_functionality(n, snapshots)
        reporter.solve_started()

    return hook


# ── backend side ─────────────────────────────────────────────────────────────


def ipm_fraction(pinf: float, dinf: float, gap: float, tolerance: float = IPM_TOLERANCE) -> float:
    r"""How far an interior-point solve has come, from its three relative errors.

    Algorithm:
        $$ f = \frac{1}{3} \sum_{e \in \{e_p, e_d, e_g\}} \min\!\left(1, \max\!\left(0,
           \frac{\log_{10} e}{\log_{10} \varepsilon}\right)\right) $$
        ASCII: f = mean over e in (pinf, dinf, gap) of clamp(log10(e) / log10(tol), 0, 1)

        e_p, e_d, e_g: relative primal infeasibility, dual infeasibility and objective gap (dimensionless);
        epsilon: the tolerance at which the method stops (dimensionless, 1e-8). An error of 1 counts 0, an
        error at the tolerance counts 1; errors fall roughly geometrically, so decades are the natural scale.

    Returns:
        The fraction in [0, 1]. It measures accuracy reached, not time: late iterations can be slower.
    """
    scale = math.log10(tolerance)
    parts = [1.0 if e <= 0 else min(1.0, max(0.0, math.log10(e) / scale)) for e in (pinf, dinf, gap)]
    return sum(parts) / len(parts)


def parse_solver_log(text: str) -> dict[str, Any]:
    """Where HiGHS is, from its log (or the end of it).

    Returns a dict with ``method`` (``"presolve"``, ``"ipm"``, ``"crossover"``, ``"simplex"``, ``"mip"`` or ``None``),
    ``finished``, and for ``ipm`` ``iteration`` / ``error`` / ``fraction``, for ``simplex`` ``iteration``, for
    ``mip`` ``gap`` (a fraction, ``None`` until a solution is found). PDLP prints nothing while it runs.
    """
    out: dict[str, Any] = {"method": None, "finished": False}
    mip = False
    for line in text.splitlines():
        if line.startswith("Solving MIP model"):
            mip = True
            out = {"method": "mip", "finished": False, "gap": None}
            continue
        if _FINISHED.match(line):
            out["finished"] = True
            continue
        m = _MIP_ROW.match(line)
        if m:
            mip = True
            out = {"method": "mip", "finished": False, "gap": _percent(m.group(3))}
            continue
        if mip:
            continue  # the LPs inside a MIP say nothing about the MIP
        if line.startswith("Presolving model"):
            out = {"method": "presolve", "finished": False}
        elif line.startswith("Solving the presolved LP"):
            out = {"method": None, "finished": False}
        elif line.startswith("Running crossover"):
            out = {"method": "crossover", "finished": False}
        elif m := _IPM_ROW.match(line):
            errors = [float(m.group(k)) for k in (2, 3, 4)]
            best = out.get("fraction", 0.0) if out.get("method") == "ipm" else 0.0
            out = {
                "method": "ipm",
                "finished": False,
                "iteration": int(m.group(1)),
                "error": max(errors),
                "fraction": max(best, ipm_fraction(*errors)),  # errors may rise for a step; the bar does not go back
            }
        elif m := _SIMPLEX_ROW.match(line):
            out = {"method": "simplex", "finished": False, "iteration": int(m.group(1))}
    return out


def _percent(token: str) -> float | None:
    """``"0.53%"`` -> 0.0053; ``None`` for ``inf``, ``Large`` or anything else."""
    try:
        value = float(token.rstrip("%")) / 100.0
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def windows_remaining_seconds(state: dict[str, Any], now: float) -> float | None:
    r"""Time left in a rolling-horizon run, from the windows already done.

    Algorithm:
        $$ r = \max\!\left(0,\ \frac{t_k - t_1}{k - 1}\,(N - k + 1) - (t - t_k)\right) $$
        ASCII: r = max(0, (t_k - t_1) / (k - 1) * (N - k + 1) - (t - t_k))

        t_1, t_k: start of the first and the current window (s); k: current window; N: windows; t: now (s).

    ``None`` before the third window, when one window is all there is to go by.
    """
    k, n = state.get("solveIndex") or 0, state.get("solveCount") or 0
    first, current = state.get("firstSolveAt"), state.get("solveStartedAt")
    if k < 3 or n < k or first is None or current is None:
        return None
    return max(0.0, (current - first) / (k - 1) * (n - k + 1) - (now - current))


def read_progress(job_dir: Path, now: float | None = None) -> dict[str, Any] | None:
    """Progress of a running job for ``GET /api/queue``; ``None`` when the job reports none.

    Keys: ``phase`` (``building``, ``solving``, ``crossover``, ``results``), ``method``, ``iteration``, ``error``,
    ``gap``, ``fraction`` (0..1, only where it means something), ``solveIndex`` / ``solveCount`` (rolling windows) and
    ``remainingSeconds`` (rolling windows only); ``part`` (``MT``, ``ST``) in a run of several parts. While parts are solved
    side by side: ``parts``, one ``{name, status, progress}`` each (``status``: ``waiting``, ``running``, ``done`` or ``error``),
    and ``fraction`` is the share of them that is finished.
    """
    try:
        if (job_dir / PARTS_FILE).exists():
            listed = json.loads((job_dir / PARTS_FILE).read_text(encoding="utf-8"))["parts"]
            parts = [
                {**p, "progress": read_progress(job_dir / PARTS_DIR / p["name"], now) if p["status"] == "running" else None} for p in listed
            ]
            over = sum(p["status"] in ("done", "error") for p in parts)
            return {"phase": STAGE_SOLVING if over < len(parts) else STAGE_RESULTS, "solveIndex": None, "solveCount": None,
                    "fraction": over / len(parts), "parts": parts}
        state = json.loads((job_dir / PROGRESS_FILE).read_text(encoding="utf-8"))
        now = time.time() if now is None else now
        phase = str(state["stage"])
        index, count = int(state.get("solveIndex") or 0), state.get("solveCount")
        out: dict[str, Any] = {"phase": phase, "solveIndex": index or None, "solveCount": count}
        if state.get("part"):
            out["part"] = state["part"]
        if phase != STAGE_SOLVING:
            return out
        log = parse_solver_log(_log_tail(job_dir / SOLVER_LOG_FILE, float(state.get("solveStartedAt") or 0.0)))
        if log["finished"]:
            # Solved; the next window is being built, or the worker is about to announce the results phase.
            out["phase"] = STAGE_BUILDING if count and index < count else STAGE_RESULTS
        elif log["method"] == "crossover":
            out["phase"] = "crossover"
        else:
            out.update({k: v for k, v in log.items() if k not in ("finished", "fraction")})
        if count and count > 1:
            out["fraction"] = (index - (0 if log["finished"] else 1)) / count
            out["remainingSeconds"] = windows_remaining_seconds(state, now)
        elif "fraction" in log:
            out["fraction"] = log["fraction"]
        return out
    except FileNotFoundError:
        return None
    except Exception:  # a half-written or foreign file only means no progress this poll
        logger.debug("Progress of %s could not be read", job_dir, exc_info=True)
        return None


def _log_tail(path: Path, since: float) -> str:
    """The end of the solver log; empty when absent or left over from the previous window (older than ``since``)."""
    try:
        with path.open("rb") as fh:
            if path.stat().st_mtime < since - _MTIME_SLACK:
                return ""
            size = fh.seek(0, 2)
            fh.seek(max(0, size - _TAIL_BYTES))
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def clear(job_dir: Path) -> None:
    """Remove a job's progress files (before a run starts and after it ends)."""
    shutil.rmtree(job_dir / PARTS_DIR, ignore_errors=True)
    for name in (PROGRESS_FILE, f"{PROGRESS_FILE}.tmp", SOLVER_LOG_FILE, PARTS_FILE):
        try:
            (job_dir / name).unlink(missing_ok=True)
        except OSError:  # a killed worker may hold the log for a moment; the next run or delete removes it
            pass
