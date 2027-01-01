"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
is_given = use("required_inputs.is_given")
limit = use("required_inputs.numbers")
number = use("utils.number")
weather_driven = use("utils.weather_driven")
when = use("required_inputs.when")
with_lists = use("hook_registry.with_lists")

Block = dict[str, Any]


def _nothing_to_credit(_cfg: Block, model: dict[str, Any]) -> bool:
    """Neither storage nor a weather-driven generator, the carriers that are credited unless others are named."""
    if not model or model.get("storage_units") or model.get("stores"):
        return False
    weather = weather_driven(model.get("carriers"))
    return not any(weather(str(g.get("carrier") or "")) for g in model.get("generators") or [])


def _always_out(cfg: Block, model: dict[str, Any]) -> bool:
    """Climate damage on top of the outage rate of a unit leaves it no hour in service."""
    uplift = cfg.get("forRateUplift")
    if not isinstance(uplift, dict):
        return False
    weather = weather_driven(model.get("carriers"))

    def total(unit: dict[str, Any]) -> float:
        own = unit.get("forced_outage_rate")
        if not is_given(own) and weather(str(unit.get("carrier") or "")):
            return 0.0  # it has a profile and no outages
        return number(own if is_given(own) else cfg.get("forcedOutageRate")) + number(unit.get("partial_outage_rate")) + number(uplift[str(unit["name"])])

    return any(total(g) >= 1 for g in model.get("generators") or [] if number(uplift.get(str(g.get("name")))) > 0)


SETTINGS = (
    RunSetting(
        "outageMcConfig", "outageMc", "outage Monte Carlo",
        default=lambda: {
            "enabled": False,
            "nMembers": 200,
            "seed": 42,
            "forcedOutageRate": None,
            "mttrHours": None,
            "includeRenewableEnsemble": False,
            "physicalRiskUplift": False,
            "physicalRiskSessionId": "",
        },
        text="Forced-outage Monte Carlo (LOLE, unserved energy): {enabled, nMembers, seed, forcedOutageRate, mttrHours, ...}. ",
        meaning="Thermal forced-outage Monte Carlo: distribution of LOLE / EUE over synthetic years.",
        reader="backend/results/analysis/reliability/outage_mc.py",
        fields={
            "enabled": ("boolean", None, "Run the outage Monte Carlo."),
            "nMembers": ("integer", "samples", "Synthetic years drawn."),
            "seed": ("integer", None, "RNG seed (reproducible). Sample k of a seed has the same outages as in the chain (outageSeed, loleSeed) and in the other outage studies."),
            "forcedOutageRate": ("number", "fraction", "Outage rate of generators with a blank forced_outage_rate cell (generators sheet column, share of time, 0 <= rate < 1; 0 = never fails). Required when a cell is blank."),
            "mttrHours": ("number", "hours", "Mean time to repair of generators with a blank mean_time_to_repair cell (generators sheet column, hours). Required when a generator that can fail has a blank cell."),
            "includeRenewableEnsemble": ("boolean", None, "Also sample renewable profiles."),
            "physicalRiskUplift": ("boolean", None, "Raise each generator's outage rate by its Physical Risk damage ratio (needs physicalRiskSessionId with a completed run)."),
            "physicalRiskSessionId": ("string", None, "Physical-risk session id to take the damage ratios from."),
        },
        beside=(
            {"path": "options.outageMcConfig.forRateUpliftNote", "type": "string", "meaning": "Filled in by the backend beside forRateUplift; do not send.", "default": None, "source": "api", "reader": "backend/results/analysis/climate_risk/uplift.py"},
            {"path": "options.outageMcConfig.forRateUplift", "type": "object", "meaning": "Filled in by the backend from physicalRiskUplift at submit time; do not send.", "default": None, "source": "api", "reader": "backend/results/analysis/climate_risk/uplift.py"},
        ),
        required=(
            Input("outageMcConfig", ("forcedOutageRate",), "The forced outage rate (share of time, 0 = never out)", "Results > Reliability > Outage Monte Carlo", None, "the column forced_outage_rate of the generators sheet for each unit"),
            Input("outageMcConfig", ("mttrHours",), "The mean time to repair (h)", "Results > Reliability > Outage Monte Carlo", None, "the column mean_time_to_repair of the generators sheet for each unit"),
            Input("outageMcConfig", ("readoutVariability",), "The relative spread of the renewable profiles", "Results > Reliability > Outage Monte Carlo", when.on("includeRenewableEnsemble")),
            Input("outageMcConfig", ("maxTotalOutageRate",), "The highest total outage rate (the climate damage brings a unit to 1 or above: always out)",
                  "Results > Reliability > Outage Monte Carlo", _always_out),
        ),
        limits={"forcedOutageRate": limit.BELOW_1, "mttrHours": limit.ABOVE_0, "seed": limit.NOT_BELOW_0, "nMembers": limit.AT_LEAST_1, "readoutMembers": limit.AT_LEAST_1, "histogramBins": limit.AT_LEAST_1, "hoursPerYear": limit.ABOVE_0, "readoutVariability": limit.NOT_BELOW_0, "readoutSeed": limit.NOT_BELOW_0, "readoutAutocorrelation": limit.BELOW_1, "maxTotalOutageRate": limit.BETWEEN},
        always_read=("hoursPerYear", "readoutAutocorrelation", "readoutMembers", "readoutSeed", "readoutVariability"),
        after_solve=True,
    ),
    RunSetting(
        "correlatedSamplingConfig", "correlatedSampling", "correlated sampling",
        default=lambda: {
            "enabled": False,
            "nMembers": 200,
            "seed": 42,
            "loadSensitivity": None,
            "renewableSensitivity": None,
            "inflowSensitivity": None,
            "loadStd": None,
            "renewableStd": None,
            "inflowStd": None,
        },
        text="Monte Carlo with demand, renewables and inflow moving together: {enabled, nMembers, seed, ...}. ",
        meaning="Correlated multi-driver Monte Carlo: one weather stress factor moves demand up and renewables/inflow down together.",
        reader="backend/results/analysis/reliability/correlated_sampling.py",
        fields={
            "enabled": ("boolean", None, "Run correlated sampling."),
            "nMembers": ("integer", "samples", "Synthetic years."),
            "seed": ("integer", None, "RNG seed."),
            "loadSensitivity": ("number", "-", "Demand response to the common stress factor."),
            "renewableSensitivity": ("number", "-", "Renewable output response to the factor."),
            "inflowSensitivity": ("number", "-", "Hydro inflow response to the factor."),
            "loadStd": ("number", "-", "Independent demand noise, std dev."),
            "renewableStd": ("number", "-", "Independent renewable noise, std dev."),
            "inflowStd": ("number", "-", "Independent inflow noise, std dev."),
        },
        required=(
            Input("correlatedSamplingConfig", ("loadSensitivity", "renewableSensitivity", "inflowSensitivity", "loadStd", "renewableStd", "inflowStd"),
                  "Any sensitivity or spread of demand, renewables or inflow (share)", "Results > Reliability > Correlated sampling"),
        ),
        limits={"nMembers": limit.AT_LEAST_1, "seed": limit.NOT_BELOW_0, "loadStd": limit.NOT_BELOW_0, "renewableStd": limit.NOT_BELOW_0, "inflowStd": limit.NOT_BELOW_0},
        after_solve=True,
    ),
    RunSetting(
        "elccConfig", "elcc", "ELCC / capacity credit",
        default=lambda: {"enabled": False, "nMembers": 200, "seed": 42, "forcedOutageRate": None, "mttrHours": None, "carriers": []},
        clone=with_lists("carriers"),
        text="Capacity credit of wind, solar and storage: {enabled, nMembers, seed, forcedOutageRate, mttrHours, carriers}. ",
        meaning="Effective load-carrying capability (capacity credit) of wind/solar/storage via outage-inclusive LOLE.",
        reader="backend/results/analysis/reliability/elcc.py",
        fields={
            "enabled": ("boolean", None, "Compute ELCC."),
            "nMembers": ("integer", "samples", "Synthetic years for the LOLE."),
            "seed": ("integer", None, "RNG seed."),
            "forcedOutageRate": ("number", "fraction", "Outage rate of generators with a blank forced_outage_rate cell (generators sheet column). Required when a cell is blank."),
            "mttrHours": ("number", "hours", "Mean time to repair of generators with a blank mean_time_to_repair cell (generators sheet column, hours). Required when a generator that can fail has a blank cell."),
            "carriers": ("string[]", None, "Carriers to evaluate; empty = variable renewables + storage."),
        },
        required=(
            Input("elccConfig", ("forcedOutageRate",), "The forced outage rate (share of time, 0 = never out)", "Results > Reliability > ELCC / capacity credit", None, "the column forced_outage_rate of the generators sheet for each unit"),
            Input("elccConfig", ("mttrHours",), "The mean time to repair (h)", "Results > Reliability > ELCC / capacity credit", None, "the column mean_time_to_repair of the generators sheet for each unit"),
            Input("elccConfig", ("carriers",), "The carriers to credit (needed in a model without storage and without a weather-driven carrier)",
                  "Results > Reliability > ELCC / capacity credit", _nothing_to_credit, verb="are"),
        ),
        limits={"forcedOutageRate": limit.BELOW_1, "mttrHours": limit.ABOVE_0, "seed": limit.NOT_BELOW_0, "nMembers": limit.AT_LEAST_1, "maxIterations": limit.AT_LEAST_1, "toleranceHours": limit.NOT_BELOW_0},
        after_solve=True,
    ),
    RunSetting(
        "convergenceConfig", "convergence", "convergence sampling",
        default=lambda: {
            "enabled": False,
            "targetMetric": "eue",
            "tolerance": 0.05,
            "batchSize": 50,
            "maxMembers": 2000,
            "seed": 42,
            "forcedOutageRate": None,
            "mttrHours": None,
            "maintenanceEnabled": False,
            "maintenanceWeeks": None,
            "maintenanceCarriers": [],
        },
        clone=with_lists("maintenanceCarriers"),
        text="Outage sampling until the result is stable: {enabled, targetMetric, ...}. ",
        meaning="Convergence-controlled outage sampling: draw batches until the target metric's standard error is below tolerance; optional maintenance placement.",
        any_case=("targetMetric",),
        reader="backend/results/analysis/reliability/convergence.py",
        fields={
            "enabled": ("boolean", None, "Run convergence-controlled sampling."),
            "targetMetric": ("string", None, "Metric whose standard error is controlled.", ["eue", "lole"]),
            "tolerance": ("number", "relative std error", "Stop when the standard error falls below this."),
            "batchSize": ("integer", "samples", "Samples per batch."),
            "maxMembers": ("integer", "samples", "Hard cap on total samples."),
            "seed": ("integer", None, "RNG seed."),
            "forcedOutageRate": ("number", "fraction", "Outage rate of generators with a blank forced_outage_rate cell (generators sheet column). Required when a cell is blank."),
            "mttrHours": ("number", "hours", "Mean time to repair of generators with a blank mean_time_to_repair cell (generators sheet column, hours). Required when a generator that can fail has a blank cell."),
            "maintenanceEnabled": ("boolean", None, "Schedule planned maintenance into low-load windows. A unit that already has maintenance dates, or that the run placed, gets no second outage."),
            "maintenanceWeeks": ("number", "weeks", "Length of each maintenance outage."),
            "maintenanceCarriers": ("string[]", None, "Carriers to schedule maintenance for; empty = auto."),
        },
        required=(
            Input("convergenceConfig", ("forcedOutageRate",), "The forced outage rate (share of time, 0 = never out)", "Results > Reliability > Convergence sampling", None, "the column forced_outage_rate of the generators sheet for each unit"),
            Input("convergenceConfig", ("mttrHours",), "The mean time to repair (h)", "Results > Reliability > Convergence sampling", None, "the column mean_time_to_repair of the generators sheet for each unit"),
            Input("convergenceConfig", ("maintenanceWeeks",), "The weeks of planned maintenance of each unit per year", "Results > Reliability > Convergence sampling",
                  when.on("maintenanceEnabled"), verb="are"),
        ),
        limits={"forcedOutageRate": limit.BELOW_1, "mttrHours": limit.ABOVE_0, "seed": limit.NOT_BELOW_0, "batchSize": limit.AT_LEAST_1, "maxMembers": limit.AT_LEAST_1, "minMembers": limit.NOT_BELOW_0, "zeroEstimate": limit.NOT_BELOW_0, "maintenanceWeeks": limit.NOT_BELOW_0, "confidenceLevel": limit.BETWEEN},
        after_solve=True,
    ),
    RunSetting(
        "adequacyReadout", "outageMc", "adequacy readout",
        stored="advanced",
        default=lambda: True,
        text="Every run also reports LOLE and EENS from its renewable profiles; false leaves that out.",
        kind="bool",
        unit="true/false",
        as_option=lambda on: False if on is False else None,
    ),
)
