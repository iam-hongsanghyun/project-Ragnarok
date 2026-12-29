"""The run options of the reliability studies that have no default: blank keeps what a study does without them."""
from __future__ import annotations

from typing import Any


def _o(path: str, kind: str, meaning: str, unit: str | None = None, reader: str = "scope") -> dict[str, Any]:
    return {"path": f"options.{path}", "type": kind, "meaning": meaning, "unit": unit, "group": path.split(".")[0],
            "reader": f"backend/results/analysis/reliability/{reader}.py"}


#: Fields of ``RunOption``; ``backend/app/main.py`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    _o("outageMcConfig.electricityOnly", "boolean", "For all reliability studies, also when the outage Monte Carlo is off: count the demand and the units of the electricity buses only, with the "
       "links that bring other carriers there as units. Absent = every bus on one node."),
    _o("outageMcConfig.hoursPerYear", "number", "For all reliability studies: hours of the year that a window is scaled to. Absent = 8760.", "hours"),
    _o("outageMcConfig.upliftCap", "number", "Highest outage uplift of one unit from its physical-risk damage ratio. Absent = 0.5; the result names the units it holds.", "fraction", "outage_mc"),
    _o("outageMcConfig.maxTotalOutageRate", "number", "Highest outage rate of a unit after the physical-risk uplift. Absent = 0.95; the result names the units it holds.", "fraction", "outage_mc"),
    _o("outageMcConfig.readoutMembers", "integer", "Members of the adequacy readout that every run has. Absent = 200.", None, "hooks"),
    _o("outageMcConfig.readoutVariability", "number", "Relative spread of the renewable profiles in that readout. Absent = 0.15.", "fraction", "hooks"),
    _o("outageMcConfig.readoutSeed", "integer", "Seed of that readout. Absent = 11.", None, "hooks"),
    _o("elccConfig.toleranceHours", "number", "Loss of load above the baseline that still counts as the same reliability. Absent = 0.05.", "hours/year", "elcc"),
    _o("convergenceConfig.minMembers", "integer", "Members drawn before a stop is allowed; two batches are always drawn. Absent = 100.", None, "convergence"),
    _o("correlatedSamplingConfig.inflowCarriers", "string[]", "Generator carriers whose output follows the hydro inflow, for example run-of-river. Absent = storage units with an inflow only.", None,
       "correlated_sampling"),
]
