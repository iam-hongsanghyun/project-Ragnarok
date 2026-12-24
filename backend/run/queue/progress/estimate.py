r"""Approximate duration of a run, from the stored runs most like it.

Solve time cannot be derived from a model: iteration counts depend on its numbers, and a MILP may take any time at
all. Re-running nearly the same model is the common case, though, and there the past is a good guide. A run is
therefore compared only with runs of the same kind (solver, unit commitment, run modes) and about the same size, and
gets no estimate when there are none.
"""

from __future__ import annotations

import logging
import math
from statistics import median
from typing import Any

from backend.app.hook_registry.table import use

run_store = use("history.run_store")

logger = logging.getLogger("pypsa_gui.progress")

#: Snapshots and components may each differ by this factor for two runs to count as the same size.
SIZE_FACTOR = 1.25
#: The estimate uses at most this many runs, the nearest in size first.
MAX_RUNS = 5

_COMPONENT_SHEETS = (
    "buses", "generators", "loads", "lines", "links", "transformers", "storage_units", "stores", "processes",
)
_TRUTHY = {"true", "1", "1.0", "yes", "y", "t", "on"}

#: ``(key, [(profile, seconds, finished at), ...])`` of the last read, reused while the run folder is unchanged.
_history_cache: tuple[Any, list[tuple[dict[str, Any], float, str]]] | None = None


def run_profile(model: dict[str, Any], options: dict[str, Any]) -> dict[str, Any] | None:
    """What decides how long a run takes, as far as it is known before solving.

    Args:
        model: the workbook (``{sheet: rows}``).
        options: the run options.

    Returns:
        ``{"kind", "snapshots", "components"}``: ``kind`` names the backend, solver, unit-commitment treatment and
        enabled run modes; only runs with an equal ``kind`` are comparable. ``None`` when it cannot be read from the
        options (the run then has no estimate and is none for others).
    """
    try:
        return _profile(model, options)
    except Exception:  # called while submitting and storing a run: it must not stop either
        logger.warning("Run profile failed", exc_info=True)
        return None


def _profile(model: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    rows = {sheet: model.get(sheet) for sheet in (*_COMPONENT_SHEETS, "snapshots")}
    counts = {sheet: len(value) if isinstance(value, list) else 0 for sheet, value in rows.items()}
    start, end = options.get("snapshotStart"), options.get("snapshotEnd")
    if isinstance(start, (int, float)) and isinstance(end, (int, float)):
        snapshots = int(end - start)
    else:
        snapshots = int(options.get("snapshotCount") or counts["snapshots"])
    if counts["snapshots"]:
        snapshots = min(snapshots, counts["snapshots"])

    committed = any(
        str(row.get("committable", "")).strip().lower() in _TRUTHY
        for sheet in ("generators", "links", "processes")
        for row in (rows[sheet] if isinstance(rows[sheet], list) else [])
        if isinstance(row, dict)
    )
    linear = bool(options.get("forceLp") or options.get("linearizedUnitCommitment"))
    commitment = "none" if not committed else "linear" if linear else "integer"

    modes = []
    for key in sorted(options):
        value = options[key]
        if isinstance(value, dict) and value.get("enabled"):
            modes.append(key.removesuffix("Config") + _mode_detail(key, value))
    kind = [
        str(options.get("backend") or "pypsa"),
        str(options.get("solverName") or "highs"),
        str(options.get("solverType") or "auto"),
        f"uc={commitment}",
        *modes,
    ]
    return {"kind": "|".join(kind), "snapshots": snapshots, "components": sum(counts[s] for s in _COMPONENT_SHEETS)}


def _mode_detail(key: str, value: dict[str, Any]) -> str:
    """The setting of a mode that changes the number or size of the problems solved."""
    if key == "rollingConfig":
        if value.get("window") == "month":
            return f"(month+{value.get('lookaheadDays') or 0}d)"
        if value.get("horizonHours") not in (None, ""):
            return f"({value['horizonHours']}h/{value.get('overlapHours') or 0}h)"
        return f"({value.get('horizonSnapshots')}/{value.get('overlapSnapshots')})"
    if key == "dayAheadConfig":  # the number of real-time solves, and the size of each
        return f"({value.get('intervalHours') or 'row'}/{'end' if value.get('lookaheadHours') in (None, '') else value['lookaheadHours']}/{value.get('pricing', True)})"
    if key == "pathwayConfig" and isinstance(value.get("periods"), list):
        return f"({len(value['periods'])})"
    return ""


def size_distance(a: dict[str, Any], b: dict[str, Any]) -> float | None:
    r"""Distance in size between two profiles, or ``None`` when they are not comparable.

    Algorithm:
        $$ d = \left|\ln \frac{S_a}{S_b}\right| + \left|\ln \frac{C_a}{C_b}\right| $$
        ASCII: d = |ln(S_a / S_b)| + |ln(C_a / C_b)|, each term at most ln(SIZE_FACTOR)

        S: snapshots solved (count); C: network components (count).
    """
    if a.get("kind") != b.get("kind"):
        return None
    total = 0.0
    for key in ("snapshots", "components"):
        x, y = a.get(key) or 0, b.get(key) or 0
        if x <= 0 or y <= 0:
            return None
        step = abs(math.log(x / y))
        if step > math.log(SIZE_FACTOR) + 1e-9:
            return None
        total += step
    return total


def estimate_from(profile: dict[str, Any], history: list[tuple[dict[str, Any], float]]) -> dict[str, Any] | None:
    """Median duration of the runs in ``history`` (newest first) nearest to ``profile``.

    Returns:
        ``{"seconds", "lowSeconds", "highSeconds", "runs"}``, or ``None`` when no run is comparable.
    """
    near = [(d, seconds) for other, seconds in history if (d := size_distance(profile, other)) is not None]
    near.sort(key=lambda item: item[0])  # stable: the newest of equally near runs comes first
    used = [seconds for _, seconds in near[:MAX_RUNS]]
    if not used:
        return None
    return {
        "seconds": round(median(used), 1), "lowSeconds": min(used), "highSeconds": max(used), "runs": len(used),
    }


def _history() -> list[tuple[dict[str, Any], float, str]]:
    """Profile, duration and finish time (ISO-8601 UTC) of every stored solve that has both, newest first."""
    global _history_cache
    folder = run_store.RUNS_DIR
    key = (str(folder), folder.stat().st_mtime_ns)
    if _history_cache is None or _history_cache[0] != key:
        _history_cache = (key, [
            (meta["solveProfile"], float(meta["durationSeconds"]), str(meta.get("finishedAt") or ""))
            for meta in run_store.list_runs()
            if isinstance(meta.get("solveProfile"), dict) and meta.get("durationSeconds")
        ])
    return _history_cache[1]


def estimate(profile: dict[str, Any] | None, before: str | None = None) -> dict[str, Any] | None:
    """:func:`estimate_from` the stored runs; ``None`` without a profile, a comparable run or a readable store.

    Args:
        profile: the run's :func:`run_profile`.
        before: ISO-8601 UTC start of the run itself. Only runs finished by then count, so a run that has just been
            stored is not its own precedent and the estimate does not move while it runs.
    """
    if not profile:
        return None
    try:
        past = [(p, seconds) for p, seconds, finished in _history() if not before or finished < before]
        return estimate_from(profile, past)
    except FileNotFoundError:  # nothing stored yet
        return None
    except Exception:  # an estimate must never break the queue listing
        logger.debug("Run estimate failed", exc_info=True)
        return None
