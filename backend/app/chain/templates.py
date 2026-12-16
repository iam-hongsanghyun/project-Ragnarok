"""Chains to start from (docs/optimisation-chain.md §3.3): which stages, and how fine.

A template only gives a definition. The project keeps a copy, so a template that changes later does not change a project, and every number in
it is an ordinary setting of a stage. The numbers are the starting values of the design's table.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from . import definition as chain_definition

#: Stages of a template: id -> name. The ids of the stages are those of the standard chain.
STAGES = {
    "lt-pasa-mt-st": "LT, PASA, MT, ST", "lt-mt-st": "LT, MT, ST", "pasa-mt-st": "PASA, MT, ST", "mt-st": "MT, ST",
}
#: How fine: id -> (name, meaning, settings by stage id).
LEVELS: dict[str, tuple[str, str, dict[str, dict[str, Any]]]] = {
    "project": ("project settings", "No stage states a number: all come from the settings of the project.", {}),
    "fast": ("fast", "Coarse steps, and outages as an average loss.", {
        "lt": {"ltStepHours": 6}, "pasa": {"placeMethod": "rule", "maxRounds": 1}, "mt": {"stepHours": 6},
        "st": {"window": "month", "lookaheadDays": 3, "outages": "average"}}),
    "standard": ("standard", "Medium steps, and one outage sample in ST.", {
        "lt": {"ltStepHours": 4}, "pasa": {"placeMethod": "rule", "maxRounds": 4}, "mt": {"stepHours": 3},
        "st": {"window": "month", "lookaheadDays": 3, "outages": "samples", "outageSamples": 1}}),
    "detailed": ("detailed", "Fine steps, exact placement of maintenance, and ten outage samples: ST is solved ten times.", {
        "lt": {"ltStepHours": 3}, "pasa": {"placeMethod": "exact", "maxRounds": 4}, "mt": {"stepHours": 2},
        "st": {"window": "month", "lookaheadDays": 7, "outages": "samples", "outageSamples": 10}}),
}


def _build(stages: str, level: str) -> dict[str, Any]:
    ids, stated = stages.split("-"), LEVELS[level][2]
    chain = chain_definition.standard()
    return chain_definition.check({
        "version": chain_definition.VERSION, "links": chain_definition.plan_links(chain),
        "stages": [{**s, "settings": stated.get(s["id"], {})} for s in chain["stages"] if s["id"] in ids],
    })


#: Every template: id -> definition.
DEFINITIONS = {f"{stages}/{level}": _build(stages, level) for stages in STAGES for level in LEVELS}


def get(template: str) -> dict[str, Any]:
    """The definition a template gives."""
    if template not in DEFINITIONS:
        raise HTTPException(status_code=400, detail=f"Chain: no template {template!r}. Known: {', '.join(DEFINITIONS)}.")
    stages, level = template.split("/")
    return _build(stages, level)  # a copy


def listed() -> list[dict[str, str]]:
    return [
        {"id": f"{stages}/{level}", "name": f"{name}: {label}", "stages": name, "level": label, "meaning": meaning}
        for stages, name in STAGES.items() for level, (label, meaning, _) in LEVELS.items()
    ]


def _compared(definition: dict[str, Any]) -> dict[str, Any]:
    return {**definition, "links": sorted(definition["links"], key=lambda k: (k["quantity"], k["from"], k["to"]))}


def recognise(definition: dict[str, Any]) -> str | None:
    """The template a checked definition equals; the order of its links does not matter."""
    return next((t for t, d in DEFINITIONS.items() if _compared(d) == _compared(definition)), None)
