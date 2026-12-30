"""Settings -> Thresholds: the numbers that decide where a check, a warning or an automatic price begins.

They are settings of the project, each with a default, kept in the ``thresholds`` object of the Settings object under the
keys of :data:`THRESHOLDS`; a blank box means the default. An agent reads and writes them as run settings. A run carries
them in ``options.thresholds`` and reads them with :func:`of_run`.
"""
from __future__ import annotations

import math
from typing import Any

#: key -> (label on the screen, unit, default, meaning)
THRESHOLDS: dict[str, tuple[str, str, float, str]] = {
    "thresholdSupplyGapShare": ("Unserved load that refuses a solve", "share of load", 0.01, "A solve is refused when the supply of a snapshot falls short of its load by more than this share plus the MW below."),
    "thresholdSupplyGapMw": ("Unserved load that refuses a solve, fixed part", "MW", 1.0, "The MW added to the share above; a snapshot with less load than this is not checked."),
    "thresholdSocPenaltyFactor": ("Automatic end-of-run storage price: factor", "times", 2.0, "Rolling horizon without a stated penalty: a stored MWh missing at the end costs this many times the dearest operating cost."),
    "thresholdSocPenaltyShedShare": ("Automatic end-of-run storage price: ceiling", "share", 0.9, "The same price is at most this share of the cost of load shedding times the discharge efficiency."),
    "thresholdSocPenaltyNoCost": ("Automatic end-of-run storage price: no costs", "currency/MWh", 1.0, "The same price in a model in which no generator has a cost."),
    "thresholdCongestedPct": ("Congested line", "% loading", 80.0, "A line, transformer or link whose highest loading is above this counts as stressed in the run summary."),
    "thresholdValueMax": ("Very large value", "", 1e7, "The model check warns of an input above this."),
    "thresholdValueMin": ("Very small value", "", 1e-6, "The model check warns of an input that is not zero and below this."),
}


def clean(stated: Any, key: str) -> float:
    """The threshold ``key`` of a ``thresholds`` object; blank or unreadable = the default."""
    try:
        value = float(stated[key])
    except (KeyError, TypeError, ValueError):
        return THRESHOLDS[key][2]
    return value if math.isfinite(value) and value >= 0 else THRESHOLDS[key][2]


def of_run(options: dict[str, Any] | None, key: str) -> float:
    """The threshold a run was submitted with (``options.thresholds``)."""
    return clean((options or {}).get("thresholds"), key)
