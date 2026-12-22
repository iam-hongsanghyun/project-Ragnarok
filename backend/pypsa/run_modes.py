"""The run modes of a run's options, and which of them exclude each other.

One place for both callers: :func:`backend.pypsa.results.run_pypsa` before it builds a network, and the run settings
(:mod:`backend.app.core.settings.run_modes`) when a mode is written into a project.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from ..app.modules.stochastic import StochasticConfig, parse_stochastic_config
from .pathway import PathwayConfig, parse_pathway_config
from .rolling import RollingHorizonConfig, parse_rolling_config
from .sampling import SamplingConfig, parse_sampling_config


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


def _enabled(options: dict[str, Any], block: str) -> bool:
    return bool((options.get(block) or {}).get("enabled", False))


def read_run_modes(options: dict[str, Any]) -> RunModes:
    """The modes ``options`` asks for. Raises ``HTTPException(400)`` where a block cannot be read (stochastic weights)."""
    return RunModes(
        pathway=parse_pathway_config(options.get("pathwayConfig")),
        rolling=parse_rolling_config(options.get("rollingConfig")),
        stochastic=parse_stochastic_config(options.get("stochasticConfig")),
        sampling=parse_sampling_config(options.get("samplingConfig")),
        sclopf_enabled=_enabled(options, "securityConstrainedConfig"),
        pf_enabled=_enabled(options, "powerFlowConfig"),
        contingency_enabled=_enabled(options, "contingencyConfig"),
        mga_enabled=_enabled(options, "mgaConfig"),
    )


def refuse_mode_combinations(modes: RunModes) -> None:
    """Raise ``HTTPException(400)`` when two modes that cannot run together are both on."""
    if modes.stochastic.enabled and modes.rolling.enabled:
        raise HTTPException(
            status_code=400,
            detail="Stochastic mode and rolling horizon cannot be combined.",
        )
    if modes.sampling.enabled and modes.pathway.enabled:
        raise HTTPException(
            status_code=400,
            detail="Sampled snapshot blocks cannot be combined with multi-investment pathway mode.",
        )
    if modes.sampling.enabled and modes.rolling.enabled:
        raise HTTPException(
            status_code=400,
            detail="Sampled snapshot blocks cannot be combined with rolling horizon.",
        )
    if modes.sclopf_enabled and (modes.rolling.enabled or modes.stochastic.enabled):
        raise HTTPException(
            status_code=400,
            detail="Security-constrained (SCLOPF) cannot be combined with rolling horizon or stochastic mode.",
        )
    # SCLOPF + multi-investment pathway: lifted (P23). PyPSA 1.4 fixed multi-period
    # SCLOPF; the N-1 constraints are added per investment period and sub-network.
    if modes.pf_enabled and (
        modes.rolling.enabled or modes.stochastic.enabled or modes.sclopf_enabled or modes.pathway.enabled or modes.sampling.enabled
    ):
        raise HTTPException(
            status_code=400,
            detail="Power-flow study mode cannot be combined with rolling horizon, stochastic, "
            "security-constrained, multi-investment pathway, or sampled-block modes.",
        )
    if modes.contingency_enabled and (
        modes.rolling.enabled or modes.stochastic.enabled or modes.sclopf_enabled or modes.pathway.enabled
        or modes.sampling.enabled or modes.pf_enabled
    ):
        raise HTTPException(
            status_code=400,
            detail="N-1 contingency analysis cannot be combined with rolling horizon, stochastic, "
            "security-constrained, multi-investment pathway, sampled-block, or power-flow modes.",
        )
    # MGA layers on top of a full optimise (it needs the optimum to set the cost
    # budget), so it is incompatible with the modes that change *how* the LP is
    # solved or that skip the LP entirely. It may combine with multi-investment
    # pathway runs (optimize_mga takes multi_investment_periods).
    if modes.mga_enabled and (
        modes.rolling.enabled or modes.stochastic.enabled or modes.sclopf_enabled
        or modes.sampling.enabled or modes.pf_enabled or modes.contingency_enabled
    ):
        raise HTTPException(
            status_code=400,
            detail="MGA near-optimal exploration cannot be combined with rolling horizon, stochastic, "
            "security-constrained, sampled-block, power-flow, or contingency modes.",
        )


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
