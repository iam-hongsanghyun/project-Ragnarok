"""The settings of a stochastic run (``options.stochasticConfig``): scenarios with a probability and their overrides.

The engine reads them, because they decide the shape of the problem. What it does with the scenarios (the overrides, the results of each) is in
:mod:`backend.market.structure.horizon.stochastic`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from pypsa.constants import RE_INVARIANT_ATTRS

from backend.app.hook_registry.table import use

number = use("utils.number")


@dataclass(frozen=True)
class ScenarioOverride:
    """Per-scenario override.

    Targets a sheet's attribute on either all rows, rows matching a name,
    or rows matching a carrier; then either multiplies or replaces the
    existing value.
    """
    sheet: str
    attribute: str
    scope_type: str        # 'all' | 'name' | 'carrier'
    scope_value: str       # ignored when scope_type == 'all'
    operation: str         # 'multiply' | 'set'
    value: float


@dataclass(frozen=True)
class StochasticScenario:
    name: str
    weight: float
    overrides: tuple[ScenarioOverride, ...]


_WEIGHT_SUM_TOLERANCE = 1e-6


@dataclass(frozen=True)
class StochasticConfig:
    enabled: bool
    scenarios: tuple[StochasticScenario, ...]


def is_scenario_invariant(attribute: str) -> bool:
    """True when PyPSA requires ``attribute`` to be identical across scenarios.

    These attributes (bus/port wiring, ``carrier``, ``*_nom_set``, ``*_extendable``,
    ``build_year``, ``lifetime``, ``delay`` ...) fix the topology or the
    mathematical structure, so PyPSA >= 1.4 raises ``ConsistencyError`` when a
    scenario changes them. The pattern is PyPSA's own (``RE_INVARIANT_ATTRS``),
    never a copy of it, so it follows the installed version.
    """
    return RE_INVARIANT_ATTRS.fullmatch(attribute) is not None


def parse_stochastic_config(raw: dict[str, Any] | None) -> StochasticConfig:
    """Build a :class:`StochasticConfig` from the JSON payload posted by the GUI.

    Disabled if there are fewer than two valid scenarios, since a single
    scenario is just a deterministic solve.

    Raises:
        HTTPException: 400 when an override targets a scenario-invariant
            attribute (see :func:`is_scenario_invariant`), or when the scenario
            weights do not sum to 1 (PyPSA's requirement; nothing is rescaled).
    """
    raw = raw or {}
    if not bool(raw.get("enabled")):
        return StochasticConfig(enabled=False, scenarios=())

    scenarios: list[StochasticScenario] = []
    for item in raw.get("scenarios") or []:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        weight = float(number(item.get("weight"), 0.0))
        if weight <= 0:
            continue
        raw_overrides = item.get("overrides") or []
        overrides: list[ScenarioOverride] = []
        for raw_override in raw_overrides:
            sheet = str(raw_override.get("sheet") or "").strip()
            attribute = str(raw_override.get("attribute") or "").strip()
            if not sheet or not attribute:
                continue
            if is_scenario_invariant(attribute):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Stochastic scenario '{name}': override of '{sheet}.{attribute}' is not "
                        "allowed. PyPSA requires that attribute to be identical across scenarios "
                        "(it defines the network topology or the optimisation problem). "
                        "Override an operating attribute instead (e.g. marginal_cost, p_set, p_max_pu)."
                    ),
                )
            scope_type = str(raw_override.get("scopeType") or "all").strip().lower()
            if scope_type not in ("all", "name", "carrier"):
                scope_type = "all"
            scope_value = str(raw_override.get("scopeValue") or "").strip()
            operation = str(raw_override.get("operation") or "multiply").strip().lower()
            if operation not in ("multiply", "set"):
                operation = "multiply"
            value = float(number(raw_override.get("value"), 1.0))
            overrides.append(ScenarioOverride(
                sheet=sheet,
                attribute=attribute,
                scope_type=scope_type,
                scope_value=scope_value,
                operation=operation,
                value=value,
            ))
        scenarios.append(StochasticScenario(
            name=name,
            weight=weight,
            overrides=tuple(overrides),
        ))

    if len(scenarios) < 2:
        return StochasticConfig(enabled=False, scenarios=())

    # PyPSA's ``set_scenarios`` requires probabilities that sum to 1; Ragnarok no longer rescales them.
    total = sum(s.weight for s in scenarios)
    if abs(total - 1.0) > _WEIGHT_SUM_TOLERANCE:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Stochastic scenario weights must sum to 1 (PyPSA's scenario probabilities); "
                f"they sum to {total:g}. Set the weights to probabilities, e.g. "
                + ", ".join(f"{s.name}={s.weight / total:.6g}" for s in scenarios)
                + "."
            ),
        )
    return StochasticConfig(enabled=True, scenarios=tuple(scenarios))
