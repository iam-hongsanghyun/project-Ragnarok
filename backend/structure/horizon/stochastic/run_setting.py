"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

RunSetting = use("hook_registry.RunSetting")


def _clone(config: dict[str, Any]) -> dict[str, Any]:
    return {**config, "scenarios": [{**s, "overrides": [dict(o) for o in s.get("overrides") or []]} for s in config.get("scenarios") or []]}


SETTINGS = (
    RunSetting(
        "stochasticConfig", "stochastic", "stochastic scenarios",
        default=lambda: {"enabled": False, "scenarios": []},
        clone=_clone,
        text="Two-stage stochastic run: {enabled, scenarios: [{name, weight, overrides: [{sheet, attribute, scopeType, scopeValue, "
             "operation, value}]}]}; the weights sum to 1. ",
        meaning="Two-stage stochastic planning: shared investment, per-scenario dispatch under weighted uncertainty overrides. Cannot be combined with custom constraints or reserve.",
        any_case=("scenarios[].overrides[].scopeType", "scenarios[].overrides[].operation"),
        reader="backend/structure/horizon/stochastic/scenarios.py",
        fields={
            "enabled": ("boolean", None, "Run stochastic."),
            "scenarios[]": ("object[]", None, "Uncertainty scenarios; weights are PyPSA scenario probabilities and must sum to 1 (a run with another sum is refused)."),
            "scenarios[].id": ("string", None, "Scenario id (UI)."),
            "scenarios[].name": ("string", None, "Scenario name."),
            "scenarios[].weight": ("number", "-", "Probability weight."),
            "scenarios[].overrides[]": ("object[]", None, "Attribute overrides applied in this scenario."),
            "scenarios[].overrides[].id": ("string", None, "Override id (UI)."),
            "scenarios[].overrides[].sheet": ("string", None, "Component sheet, e.g. generators or loads."),
            "scenarios[].overrides[].attribute": ("string", None, "PyPSA attribute, e.g. p_max_pu, marginal_cost, p_set."),
            "scenarios[].overrides[].scopeType": ("string", None, "Which rows: all, one name, or a carrier.", ["all", "name", "carrier"]),
            "scenarios[].overrides[].scopeValue": ("string", None, "The name or carrier when scopeType is not all."),
            "scenarios[].overrides[].operation": ("string", None, "multiply the attribute by value, or set it to value.", ["multiply", "set"]),
            "scenarios[].overrides[].value": ("number", "-", "Multiplier or new value."),
        },
        solves_again=True,
        other_problem=True,
        not_built=True,
    ),
)
