"""The cell changes of a scenario, and the run settings for the core (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

from . import presets, run_settings
from .overrides import apply_model_overrides, override_problems
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
mh = use("hook_registry.module_hooks")
core_run_settings = use("project_settings.run_settings")


def _apply(data: dict[str, Any]) -> dict[str, Any]:
    """Per-scenario model overrides (capacity, etc.), applied to the snapshot now so the solved and stored run
    reflects them (batch scenario runs differ here)."""
    overrides = (data.get("options") or {}).get("modelOverrides") or []
    if isinstance(overrides, list):  # one that cannot be made is left out here, so that the check before the run still sees it and refuses the run
        overrides = [o for o in overrides if not override_problems(data["model"], [o])]
        data["model"] = apply_model_overrides(data["model"], overrides)
    return data


mh.register("submit", "scenario-overrides", _apply, module="scenario-overrides", order=10)
core_run_settings.register(run_settings)
# What the core itself can solve. Every other choice is registered by its module.
mh.register("run_choice", "core", lambda: [
    mh.RunChoice("grid", "what", "Grid optimisation", "The least cost to supply the demand of the whole model.", place="Structure > Horizon > Simulation window", item="window"),
    mh.RunChoice("pathway", "how", "Investment periods", "Several years solved together, with investment in each.",
                 place="Structure > Horizon > Multi-year planning", item="planning", option="pathwayConfig"),
    mh.RunChoice("rolling", "how", "Rolling horizon", "One window after the other, each from where the last one ended.",
                 place="Structure > Horizon > Rolling horizon", item="rolling", option="rollingConfig"),
    mh.RunChoice("sampling", "how", "Sampled blocks", "Only some blocks of time, weighted to stand for all.",
                 place="Structure > Horizon > Sampled blocks", item="sampling", option="samplingConfig"),
    mh.RunChoice("two-stage", "how", "Two-stage sizing", "Sizes from the relaxed problem, then the dispatch with them.",
                 place="Structure > Horizon > Two-stage sizing", item="twoStage", option="twoStage"),
    mh.RunChoice("mga", "add", "Near-optimal alternatives (MGA)", "Other plans that cost little more than the cheapest.",
                 place="Structure > Horizon > Near-optimal (MGA)", item="mga", option="mgaConfig"),
], module="core", order=0)
mh.register("run_setting", "scenarios", lambda: SETTINGS, module="core")
mh.register("inputs", "scenarios", lambda: [
    Inputs("scenarios", sheets={presets.SCENARIO_SHEET: ("id",)}, made_by_screen=(presets.SCENARIO_SHEET,)),
    Inputs("window", settings=("windowStart", "windowEnd")),
    Inputs("planning", sheets={"RAGNAROK_Pathway": (), "RAGNAROK_PathwayPeriods": ("period",)}, made_by_screen=("RAGNAROK_Pathway",)),
    Inputs("rolling", sheets={"RAGNAROK_Rolling": ()}, made_by_screen=("RAGNAROK_Rolling",),
           settings=("rolling", "rollingWindowHours", "rollingOverlapHours", "rollingTerminalSoc", "rollingTerminalSocPenalty", "rollingWindowMode", "rollingLookaheadDays",
                     "rollingMonthStartDay", "rollingWindowAnchor")),
    Inputs("sampling", sheets={"RAGNAROK_Sampling": ()}, made_by_screen=("RAGNAROK_Sampling",)),
], module="scenarios")
mh.register("study_index", "near-optimal", lambda: [
    Study("near-optimal", "Near-optimal alternatives (modelling to generate alternatives)", ("nearOptimal",), option="mgaConfig", hook=None,
          enable="options.mgaConfig={enabled: true, slack, carriers}. Two solves per carrier; the run setting limitMgaCarriers limits how many (droppedCarriers names the rest)."),
    Study("pathway", "Multi-year investment pathway", ("pathway", "expansionResults",), option="pathwayConfig", hook=None,
          enable="options.pathwayConfig={enabled: true, periods, ...}; one period's results with get_period_results."),
    Study("rolling", "Rolling horizon: windows solved", ("rolling",), option="rollingConfig", hook=None,
          enable="options.rollingConfig or set_run_settings({rolling: true, ...})."),
], module="scenario-overrides")
