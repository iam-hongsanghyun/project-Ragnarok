"""The run modes of a run's options, and which of them exclude each other.

One place for both callers: :func:`backend.run.engine.results.run_pypsa` before it builds a network, and the run settings
(:mod:`backend.run.scenarios.run_modes`) when a mode is written into a project.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import day_ahead_config
from .pathway import PathwayConfig
from .rolling import RollingHorizonConfig
from .sampling import SamplingConfig
from .stochastic_config import StochasticConfig

number = use("utils.number")
SAMPLING_MODES = use("engine.SAMPLING_MODES")
schedule_problems = use("emission_charges.schedule_problems")
parse_pathway_config = use("engine.parse_pathway_config")
parse_rolling_config = use("engine.parse_rolling_config")
parse_sampling_config = use("engine.parse_sampling_config")
parse_stochastic_config = use("engine.parse_stochastic_config")


@dataclass(frozen=True)
class RunModes:
    """The parsed modes of one run."""

    pathway: PathwayConfig
    rolling: RollingHorizonConfig
    stochastic: StochasticConfig
    sampling: SamplingConfig
    sclopf_enabled: bool
    pf_enabled: bool
    contingency_enabled: bool
    mga_enabled: bool
    day_ahead: day_ahead_config.Config = field(default_factory=day_ahead_config.Config)


def _enabled(options: dict[str, Any], block: str) -> bool:
    return bool((options.get(block) or {}).get("enabled", False))


def read_run_modes(options: dict[str, Any]) -> RunModes:
    """The modes ``options`` asks for. Raises ``HTTPException(400)`` where a block cannot be read (stochastic weights)."""
    try:
        two_stage = day_ahead_config.parse(options.get(day_ahead_config.OPTION_KEY))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return RunModes(
        pathway=parse_pathway_config(options.get("pathwayConfig")),
        rolling=parse_rolling_config(options.get("rollingConfig")),
        stochastic=parse_stochastic_config(options.get("stochasticConfig")),
        sampling=parse_sampling_config(options.get("samplingConfig")),
        sclopf_enabled=_enabled(options, "securityConstrainedConfig"),
        pf_enabled=_enabled(options, "powerFlowConfig"),
        contingency_enabled=_enabled(options, "contingencyConfig"),
        mga_enabled=_enabled(options, "mgaConfig"),
        day_ahead=two_stage,
    )


def mode_conflicts(modes: RunModes) -> list[str]:
    """Every pair of modes that are both on and cannot run together, each with its reason (empty = none)."""
    rolling, stochastic, pathway, sampling = modes.rolling.enabled, modes.stochastic.enabled, modes.pathway.enabled, modes.sampling.enabled
    sclopf, power_flow, contingency = modes.sclopf_enabled, modes.pf_enabled, modes.contingency_enabled
    # SCLOPF + multi-investment pathway: lifted (P23). PyPSA 1.4 fixed multi-period
    # SCLOPF; the N-1 constraints are added per investment period and sub-network.
    # MGA layers on top of a full optimise (it needs the optimum to set the cost
    # budget), so it is incompatible with the modes that change *how* the LP is
    # solved or that skip the LP entirely. It may combine with multi-investment
    # pathway runs (optimize_mga takes multi_investment_periods).
    two_stage = modes.day_ahead.enabled
    rules = (
        (two_stage and not rolling, "Day-ahead and real-time runs need rolling horizon: each window is one day-ahead decision."),
        (two_stage and pathway, "Day-ahead and real-time runs cannot be combined with multi-investment pathway mode."),
        (stochastic and rolling, "Stochastic mode and rolling horizon cannot be combined."),
        (sampling and pathway, "Sampled snapshot blocks cannot be combined with multi-investment pathway mode."),
        (sampling and rolling, "Sampled snapshot blocks cannot be combined with rolling horizon."),
        (sclopf and (rolling or stochastic), "Security-constrained (SCLOPF) cannot be combined with rolling horizon or stochastic mode."),
        (power_flow and (rolling or stochastic or sclopf or pathway or sampling),
         "Power-flow study mode cannot be combined with rolling horizon, stochastic, "
         "security-constrained, multi-investment pathway, or sampled-block modes."),
        (contingency and (rolling or stochastic or sclopf or pathway or sampling or power_flow),
         "N-1 contingency analysis cannot be combined with rolling horizon, stochastic, "
         "security-constrained, multi-investment pathway, sampled-block, or power-flow modes."),
        (modes.mga_enabled and (rolling or stochastic or sclopf or sampling or power_flow or contingency),
         "MGA near-optimal exploration cannot be combined with rolling horizon, stochastic, "
         "security-constrained, sampled-block, power-flow, or contingency modes."),
    )
    return [reason for clash, reason in rules if clash]


def mga_slack(config: dict[str, Any]) -> float:
    """The stated cost slack of ``mgaConfig`` (share of the least cost; 0 = as cheap as the optimum).

    Raises:
        HTTPException: 400 without a slack, with a text, or below 0 (no plan is cheaper than the cheapest one).
    """
    raw = config.get("slack")
    try:
        slack = float("nan") if raw is None or raw == "" or isinstance(raw, bool) else float(raw)
    except (TypeError, ValueError):
        slack = float("nan")
    if not math.isfinite(slack) or slack < 0:
        said = "is not set" if raw is None or raw == "" else f"is {raw!r}"
        raise HTTPException(status_code=400, detail=(
            f"Near-optimal alternatives (MGA): the cost slack {said}. State a share of the least cost, 0 or more: 0.02 = up to 2 % dearer."))
    return slack


def refuse_mode_combinations(modes: RunModes) -> None:
    """Raise ``HTTPException(400)`` when two modes that cannot run together are both on."""
    for reason in mode_conflicts(modes):
        raise HTTPException(status_code=400, detail=reason)


#: ``solverType`` values: the HiGHS methods, and the spellings that leave the choice to HiGHS.
SOLVER_TYPES = ("auto", "choose", "highs", "simplex", "ipm", "pdlp", "hipo")


def option_problems(options: dict[str, Any]) -> list[str]:
    """What the options state and a run could not use as stated: each used to be dropped or replaced without a word (empty = none)."""
    problems = [f"Carbon price schedule, {p}" for p in schedule_problems(options.get("carbonPriceSchedule"))] if options.get("carbonPriceSchedule") else []
    pathway = options.get("pathwayConfig") or {}
    if parse_pathway_config(pathway).enabled:
        for i, row in enumerate(pathway.get("periods") or []):
            for key, needed in (("period", True), ("objectiveWeight", False), ("yearsWeight", False)):
                raw = row.get(key) if isinstance(row, dict) else None
                if (raw is None or raw == "") and not needed:
                    continue
                if number(raw, None) is None:
                    problems.append(f"Investment periods, row {i + 1}: {key} {raw!r} is not a number.")
        rate = pathway.get("socialDiscountRate")
        if rate is not None and rate != "" and (number(rate, None) is None or number(rate) <= -1):
            problems.append(f"Investment periods: socialDiscountRate {rate!r} is not a number above -1 (0.03 is 3 %; at -100 % a later year has no finite weight).")
    sampling = options.get("samplingConfig") or {}
    if sampling.get("enabled"):
        mode = sampling.get("mode")
        if mode not in (None, "", *SAMPLING_MODES):
            problems.append(f"Sampled blocks: mode {mode!r} is not one of {', '.join(SAMPLING_MODES)}.")
        for key, least in (("blockSize", 1), ("blockCount", 1), ("gapSnapshots", 0)):
            raw = sampling.get(key)
            if raw is None or raw == "":
                continue
            value = number(raw, None)
            if value is None or value < least or value != int(value):
                problems.append(f"Sampled blocks: {key} {raw!r} is not a whole number of at least {least}.")
    method = options.get("solverType")
    if method not in (None, "") and str(method).lower() not in SOLVER_TYPES:
        problems.append(f"solverType {method!r} is not one of {', '.join(SOLVER_TYPES)}.")
    return problems


def refuse_unreadable_options(options: dict[str, Any]) -> None:
    """Raise ``HTTPException(400)`` naming every option of :func:`option_problems`: a run cannot guess what was meant."""
    if problems := option_problems(options):
        raise HTTPException(status_code=400, detail="The run was not started: " + " ".join(problems))


def refuse_stochastic_constraints(stochastic: StochasticConfig, scenario: dict[str, Any]) -> None:
    """Raise ``HTTPException(400)`` when a stochastic run also has custom constraints.

    RS6: the custom-constraint compilers index ``Generator-p`` by (snapshot, name); under stochastic mode linopy adds a
    scenario level, so they would crash mid-solve with a tuple-index error. Refused up front, clearly.
    """
    if not stochastic.enabled:
        return
    active = [
        what for what, present in (
            ("custom constraints", any(
                isinstance(c, dict) and c.get("enabled", False)
                for c in scenario.get("constraints") or []
            )),
            ("constraint specs", bool(scenario.get("constraintSpecs"))),
            ("DSL constraints", bool(str(scenario.get("customDsl") or "").strip())),
        ) if present
    ]
    if active:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Stochastic scenarios cannot be combined with {' / '.join(active)}: "
                "they are not scenario-aware yet and would be built on the wrong "
                "variable dimensions. Disable them, or turn stochastic mode off."
            ),
        )
