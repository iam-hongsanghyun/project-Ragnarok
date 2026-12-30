"""The options of a run that cannot be read as stated. A run is refused for them, with every one named: it cannot guess what was meant."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

missing_inputs = use("required_inputs.missing_inputs")
number = use("utils.number")
schedule_problems = use("emission_charges.schedule_problems")
parse_pathway_config = use("engine.parse_pathway_config")

SAMPLING_MODES = ("count", "gap", "average")
#: ``solverType`` values: the HiGHS methods, and the spellings that leave the choice to HiGHS.
SOLVER_TYPES = ("auto", "choose", "highs", "simplex", "ipm", "pdlp", "hipo")


def option_problems(options: dict[str, Any], model: dict[str, Any] | None = None) -> list[str]:
    """What the options state and a run could not use as stated, and what they lack (empty = none). ``model``: the workbook rows, for the inputs
    that are needed only with some models."""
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
    return [*problems, *missing_inputs(options, model)]


def refuse_unreadable_options(options: dict[str, Any], model: dict[str, Any] | None = None) -> None:
    """Raise ``HTTPException(400)`` naming every option of :func:`option_problems`: a run cannot guess what was meant."""
    if problems := option_problems(options, model):
        raise HTTPException(status_code=400, detail="The run was not started: " + " ".join(problems))
