"""The user's limits (Settings -> Limits): how much work one request or study may do.

Every limit is a user setting of the project and starts blank, which means no limit. The values are the ``limits``
object of the Settings object (``project_ragnarok_settings``, :mod:`backend.app.run_settings`), under the keys of
:data:`LIMITS`; an agent reads and writes them as run settings. A request reads its session's value (:func:`of_session`);
a study inside a solve reads the run's options (:func:`of_run`), filled from the same setting when the run is submitted.

A limit that applies is never silent: the place either refuses the request or does the limited work and adds a note,
and both name the setting (:func:`name_of`).
"""
from __future__ import annotations

from typing import Any

#: key -> (label on the screen, unit, meaning)
LIMITS: dict[str, tuple[str, str, str]] = {
    "limitSitingCandidates": ("Siting candidate sites", "sites", "Most candidate sites one siting scan samples; a scan that asks for more takes this many and says so."),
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
    from . import model_store, run_settings

    return clean(run_settings.read(model_store.get_app_state(session_id)), key)


def of_run(options: dict[str, Any] | None, key: str) -> int | None:
    """The limit a run was submitted with (``options.limits``)."""
    return clean((options or {}).get("limits"), key)


def name_of(key: str) -> str:
    """How a message names the setting."""
    return f"Settings > Limits > {LIMITS[key][0]} ({key})"
