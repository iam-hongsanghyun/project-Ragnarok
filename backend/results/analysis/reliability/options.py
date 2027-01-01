"""The settings of the reliability studies beyond those of the presets: each entry says what a blank one means."""
from __future__ import annotations

from typing import Any


def _o(path: str, kind: str, meaning: str, unit: str | None = None, reader: str = "scope") -> dict[str, Any]:
    return {"path": f"options.{path}", "type": kind, "meaning": meaning, "unit": unit, "group": path.split(".")[0],
            "reader": f"backend/results/analysis/reliability/{reader}.py"}


#: Fields of ``RunOption``; the hook ``option_choices`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    _o("outageMcConfig.electricityOnly", "boolean", "For all reliability studies, also when the outage Monte Carlo is off: count the demand and the units of the electricity buses only, with the "
       "links that bring other carriers there as units. Absent = every bus on one node."),
    _o("outageMcConfig.hoursPerYear", "number", "For all reliability studies: hours of the year that a window is scaled to. Absent = 8760.", "hours"),
    _o("outageMcConfig.upliftCap", "number", "Highest outage uplift of one unit from its physical-risk damage ratio. Absent = no limit; the result names the units it holds.", "fraction", "outage_mc"),
    _o("outageMcConfig.maxTotalOutageRate", "number", "Highest outage rate of a unit after the physical-risk uplift. Absent = no limit, and a total of 1 or more is refused; the result names the units it holds.", "fraction", "outage_mc"),
    _o("outageMcConfig.readoutMembers", "integer", "Members of the adequacy readout that every run has. Absent = 200.", None, "hooks"),
    _o("outageMcConfig.readoutVariability", "number", "Relative spread of the renewable profiles, in that readout and in the outage Monte Carlo with renewable profiles drawn. Absent = 0: the profiles as they are.", "fraction", "adequacy"),
    _o("outageMcConfig.readoutAutocorrelation", "number", "Correlation of that spread from one step to the next, 0 or above and below 1. Absent = 0: every step on its own.", "fraction", "adequacy"),
    _o("outageMcConfig.histogramBins", "integer", "Bars of the histogram of unserved energy, in this study and in the correlated sampling. Absent = 12.", None, "outage_mc"),
    _o("outageMcConfig.readoutSeed", "integer", "Seed of that readout. Absent = 11.", None, "hooks"),
    _o("elccConfig.toleranceHours", "number", "Loss of load above the baseline that still counts as the same reliability. Absent = 0.05.", "hours/year", "elcc"),
    _o("elccConfig.maxIterations", "integer", "Halvings of the search for the firm capacity; each one doubles its precision. Absent = 20.", None, "elcc"),
    _o("convergenceConfig.minMembers", "integer", "Members drawn before a stop is allowed; two batches are always drawn. Absent = 100.", None, "convergence"),
    _o("convergenceConfig.zeroEstimate", "number", "Estimate below which it counts as zero and the relative error is not asked for. Absent = 0.000001.", "MWh/year or hours/year", "convergence"),
    _o("convergenceConfig.confidenceLevel", "number", "Two-sided level of the confidence interval. Absent = 0.95.", "fraction", "convergence"),
    _o("correlatedSamplingConfig.inflowCarriers", "string[]", "Generator carriers whose output follows the hydro inflow, for example run-of-river. Absent = storage units with an inflow only.", None,
       "correlated_sampling"),
]
