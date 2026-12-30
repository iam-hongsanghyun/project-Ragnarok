"""The user's limits (Settings -> Limits): how much work one request or study may do.

Every limit is a user setting of the project and starts blank, which means no limit. The values are the ``limits``
object of the Settings object (``project_ragnarok_settings``, :mod:`.run_settings`), under the keys of
:data:`LIMITS`; an agent reads and writes them as run settings. A request reads its session's value (:func:`of_session`; a
route without a session in its body reads the one in the request header, :func:`of_request`);
a study inside a solve reads the run's options (:func:`of_run`), filled from the same setting when the run is submitted.

A limit that applies is never silent: the place either refuses the request or does the limited work and adds a note,
and both name the setting (:func:`name_of`).
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

#: key -> (label on the screen, unit, meaning)
LIMITS: dict[str, tuple[str, str, str]] = {
    "limitSitingCandidates": ("Siting weather points", "points", "Most points Siting fetches weather for at once: a larger grid is cut to this many and says so; without a grid, more places are refused."),
    "limitEssSteps": ("ESS sweep steps", "steps", "Most battery sizes the ESS business case solves; a longer sweep is cut to this and the result says so."),
    "limitBidSteps": ("Bid sweep steps", "steps", "Most markups the optimal-bid sweep solves; a longer sweep is cut to this and the result says so."),
    "limitFinanceYears": ("Company finance horizon", "years", "Longest cash flow in company finance; a longer asset lifetime is cut to this and the result says so."),
    "limitCompareRuns": ("Runs compared side by side", "runs", "Most stored runs in one comparison; more are refused."),
    "limitDemandYears": ("Demand database years", "years", "Most years read from the demand database in one request; more are refused."),
    "limitDatasetSites": ("Screening dataset sites", "sites", "Most sites (or regions) in one uploaded screening dataset; more are refused."),
    "limitMatrixSites": ("Screening analysis sites", "sites", "Most sites in one correlation, cluster or portfolio analysis; more are refused."),
    "limitStructureSites": ("Screening region structure sites", "sites", "Most sites in one region-structure analysis; more are refused."),
    "limitLagHours": ("Screening longest lag", "h", "Longest lag of the lagged correlation; a longer one is refused."),
    "limitMatrixBranches": ("Network matrix size", "branches", "Network analysis leaves out a matrix with more branches or buses than this and says so; maxBranches in the request wins."),
    "limitMgaCarriers": ("Near-optimal carriers", "carriers", "Most carriers the near-optimal study (MGA) explores, two solves each; the rest are left out and named in the result."),
    "limitResultRows": ("Result table rows", "rows", "Most rows of a ranked result table (LMP lines, worst adequacy periods, fuel-cost notes, frequent column values, climate-risk cells and sectors); a shorter table says so."),
    "limitStatisticsTimes": ("Statistics time steps", "steps", "Most time columns of one n.statistics time series; a longer one is averaged into this many and says so."),
    "limitChartSeries": ("Series in one chart", "series", "Most lines or bar groups drawn in one chart (buses, companies, sites, input columns); the chart says how many it leaves out. Screen only."),
    "limitUploadMb": ("Uploaded file size", "MB", "Largest screening dataset, Siting potential, plugin, plugin data file or tab module accepted; a larger file is refused."),
    "limitUnzippedMb": ("Unzipped plugin size", "MB", "Largest size a plugin or tab module may unzip to; a larger one is refused. Blank keeps the guard of the server (500 MB for a plugin, 200 MB for a tab module)."),
    "limitRunFileMb": ("Run file loaded whole", "MB", "Largest stored run a result card loads whole; a card of a larger run is refused. Keeps a server with little memory running."),
    "limitJournalEntries": ("Edit history entries", "entries", "Most edits kept in the Journal; the oldest are removed when a new edit is made."),
    "limitJournalMb": ("Edit history size", "MB", "Most disk space of the Journal's undo copies; the oldest edits can then no longer be undone."),
    "limitUndoSteps": ("Undo steps on the screen", "steps", "Most edits the screen's Undo button goes back. Screen only."),
}


def clean(limits: Any, key: str) -> int | None:
    """The limit ``key`` of a ``limits`` object; ``None`` (blank, 0 or unreadable) = no limit."""
    try:
        value = int(limits[key])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def of_session(session_id: str, key: str) -> int | None:
    """The limit as the session's project holds it."""
    model_store = use("session.model_store")
    run_settings = use("project_settings.run_settings")
    return clean(run_settings.reader().read(model_store.get_app_state(session_id)), key)


def of_run(options: dict[str, Any] | None, key: str) -> int | None:
    """The limit a run was submitted with (``options.limits``)."""
    return clean((options or {}).get("limits"), key)


def of_request(key: str) -> int | None:
    """The limit of the session the running request names (``X-Ragnarok-Session``), for a route that takes no session."""
    actor_context = use("events.actor_context")

    return of_session(actor_context.current().session_id or "default", key)


def unzipped_bytes(server_guard: int) -> tuple[int, str]:
    """Most bytes a package may unzip to and what sets it: the user's ``limitUnzippedMb``, else the guard of the server (0 = none)."""
    cap = of_request("limitUnzippedMb")
    if cap is not None:
        return cap * 1024 * 1024, f"{name_of('limitUnzippedMb')} is {cap} MB"
    return server_guard, f"the server's guard is {server_guard // (1024 * 1024)} MB; {name_of('limitUnzippedMb')} sets another one"


def head(rows: list[Any], cap: int | None, key: str, what: str) -> tuple[list[Any], str]:
    """The first ``cap`` of ``rows`` and the note that says so (``""`` when nothing is cut)."""
    if cap is None or len(rows) <= cap:
        return rows, ""
    return rows[:cap], f"{what}: {cap} of {len(rows)} shown, {name_of(key)} is {cap}."


def name_of(key: str) -> str:
    """How a message names the setting."""
    return f"Settings > Limits > {LIMITS[key][0]} ({key})"
