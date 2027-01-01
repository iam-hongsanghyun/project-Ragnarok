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


def option_problems(options: dict[str, Any], model: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> list[str]:
    """What the options state and a run could not use as stated, and what they lack (empty = none). ``model``: the workbook rows, for the inputs
    that are needed only with some models. ``scenario``: for the choices of its constraints."""
    problems = [f"Carbon price schedule, {p}" for p in schedule_problems(options.get("carbonPriceSchedule"))] if options.get("carbonPriceSchedule") else []
    flat = (scenario or {}).get("carbonPrice")
    if flat not in (None, "") and (number(flat, None) is None or isinstance(flat, bool)):
        problems.append(f"Carbon price (scenario.carbonPrice) {flat!r} is not a number (0 is one).")
    pathway = options.get("pathwayConfig") or {}
    if parse_pathway_config(pathway).enabled:
        for i, row in enumerate(pathway.get("periods") or []):
            for key, needed in (("period", True), ("objectiveWeight", False), ("yearsWeight", False)):
                raw = row.get(key) if isinstance(row, dict) else None
                if (raw is None or raw == "") and not needed:
                    continue
                if number(raw, None) is None and (raw is None or raw == ""):  # a text is refused with the other unreadable values
                    problems.append(f"Investment periods, row {i + 1}: {key} {raw!r} is not a number.")
        rate = pathway.get("socialDiscountRate")
        if rate is not None and rate != "" and (number(rate, None) is None or number(rate) <= -1):
            problems.append(f"Investment periods: socialDiscountRate {rate!r} is not a number above -1 (0.03 is 3 %; at -100 % a later year has no finite weight).")
    stochastic = options.get("stochasticConfig") or {}
    if stochastic.get("enabled"):
        names = [str(s.get("name") or "").strip() for s in stochastic.get("scenarios") or [] if isinstance(s, dict)]
        if len(names) < 2:
            problems.append(f"Stochastic scenarios: a run needs at least two, and {len(names)} is given. Enter them in Structure > Horizon > Stochastic (stochasticConfig.scenarios).")
        if twice := sorted({n for n in names if n and names.count(n) > 1}):
            problems.append(f"Stochastic scenarios: {', '.join(twice)} is there more than once. Give each scenario a name of its own (stochasticConfig.scenarios).")
    return [*missing_inputs(options, model, scenario), *problems]


def refuse_unreadable_options(options: dict[str, Any], model: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> None:
    """Raise ``HTTPException(400)`` naming every option of :func:`option_problems`: a run cannot guess what was meant."""
    if problems := option_problems(options, model, scenario):
        raise HTTPException(status_code=400, detail="The run was not started: " + " ".join(problems))
