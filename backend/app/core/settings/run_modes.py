"""Run-mode blocks as run settings: pathway, stochastic, reserve, storage (ESS) and security (N-1).

A block is checked when it is written through ``PUT /api/session/run-settings`` (:mod:`.run_settings`), with what the
run itself uses: the run-options reference for field names and types, the parsers and guards of the run for the rest.
Nothing is checked when a project is opened or saved by the screen, so a project saved earlier opens as it was.
"""
from __future__ import annotations

import json
import math
from typing import Any

from fastapi import HTTPException

from backend.app.run.scenarios import presets

#: Settings that are a whole run-mode block, named as in a run's options.
MODE_KEYS = ("pathwayConfig", "stochasticConfig", "reserveConfig", "essConfig", "securityConstrainedConfig")


def default(key: str) -> dict[str, Any]:
    """The block with the mode off, as a new project holds it."""
    return presets.CONFIG_BLOCKS[key][0]()


def _refuse(key: str, message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Run setting {key}: {message}")


def _is_type(value: Any, kind: str) -> bool:
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "string":
        return isinstance(value, str)
    if kind in ("number", "integer"):
        number = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        return number and (kind == "number" or value == int(value))
    if kind.endswith("[]"):
        return isinstance(value, list) and all(_is_type(v, kind[:-2]) for v in value)
    return isinstance(value, dict) if kind == "object" else True


def _check_fields(key: str, block: dict[str, Any]) -> None:
    """Every field is one of the run-options reference and has its type (``null`` = not set)."""
    from backend.app.run.options import reference

    prefix = f"options.{key}."
    fields = {e.path[len(prefix):]: e for e in reference.all_entries() if e.path.startswith(prefix)}

    def walk(item: dict[str, Any], at: str, where: str) -> None:
        here = {p[len(at):].removesuffix("[]"): p for p in fields if p.startswith(at) and "." not in p[len(at):]}
        unknown = sorted(set(item) - set(here))
        if unknown:
            raise _refuse(key, f"unknown field(s) {', '.join(where + u for u in unknown)}; valid: {', '.join(sorted(here))}.")
        for name, value in item.items():
            entry = fields[here[name]]
            if value is None:
                continue
            if not _is_type(value, entry.type):
                raise _refuse(key, f"{where}{name} must be of type {entry.type}, got {value!r}. {entry.meaning}")
            if entry.allowed and value not in entry.allowed:
                raise _refuse(key, f"{where}{name} must be one of {', '.join(map(str, entry.allowed))}, got {value!r}.")
            if here[name].endswith("[]"):
                for i, child in enumerate(value):
                    walk(child, here[name] + ".", f"{where}{name}[{i}].")

    walk(block, "", "")


def coerce(key: str, value: Any) -> dict[str, Any]:
    """The stated part of a block, from an object or its JSON text, with names and types checked."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise _refuse(key, "not valid JSON.") from None
    if not isinstance(value, dict):
        raise _refuse(key, "give an object.")
    _check_fields(key, value)
    return value


def merged(key: str, stored: Any, stated: dict[str, Any]) -> dict[str, Any]:
    """The stored block with the stated fields written over it (a list is replaced whole); ``{}`` = the mode off."""
    if not stated:
        return default(key)
    block = {**default(key), **(stored if isinstance(stored, dict) else {}), **stated}
    if key == "pathwayConfig":
        # The run reads either field as "on", so the one that was not stated follows the other.
        if "enabled" not in stated and "planningMode" in stated:
            block["enabled"] = stated["planningMode"] == "pathway"
        block["planningMode"] = "pathway" if block["enabled"] else "single_period"
        block["selectedPeriod"] = presets.get_default_selected_period(block)
    if key == "stochasticConfig":
        block["scenarios"] = [_with_ids(s, i) for i, s in enumerate(block.get("scenarios") or [])]
    return block


def _with_ids(scenario: dict[str, Any], index: int) -> dict[str, Any]:
    """A scenario with the ids the screen edits it by, and the values the run reads for unstated override fields."""
    overrides = [
        {"id": f"override-{index + 1}-{j + 1}", "scopeType": "all", "scopeValue": "", "operation": "multiply", "value": 1, **o}
        for j, o in enumerate(scenario.get("overrides") or [])
    ]
    return {"id": f"scenario-{index + 1}", **scenario, "overrides": overrides}


def _check_pathway(block: dict[str, Any], model: dict[str, Any] | None) -> None:
    """Put the periods on the model's snapshots as the run does; PyPSA states what does not fit."""
    import pypsa

    from backend.pypsa.network.snapshots import _apply_pathway_config, _snapshots_index
    from backend.pypsa.pathway import parse_pathway_config

    pathway = parse_pathway_config(block)
    snapshots = _snapshots_index(model or {}, pathway)
    if not len(snapshots):
        return  # no model yet: the run checks it
    network = pypsa.Network()
    try:
        network.set_snapshots(snapshots)
        _apply_pathway_config(network, pathway, [])
    except (ValueError, TypeError, NotImplementedError) as exc:
        raise _refuse("pathwayConfig", f"{exc} Periods stated: {', '.join(str(p.period) for p in pathway.periods) or 'none'}; "
                      f"snapshotMappingMode {pathway.snapshot_mapping_mode}.") from None


def _check_stochastic(block: dict[str, Any]) -> None:
    """Refuse what the run's parser would leave out without a word."""
    from backend.app.modules.stochastic import parse_stochastic_config

    parsed = parse_stochastic_config(block)
    stated = block["scenarios"]
    if not parsed.enabled:
        raise _refuse("stochasticConfig", "a stochastic run needs at least two scenarios, each with a name and a weight above 0.")
    if len(parsed.scenarios) != len(stated):
        raise _refuse("stochasticConfig", "every scenario needs a name and a weight above 0.")
    for scenario, raw in zip(parsed.scenarios, stated):
        if len(scenario.overrides) != len(raw["overrides"]):
            raise _refuse("stochasticConfig", f"every override of scenario '{scenario.name}' needs a sheet and an attribute.")


def check(written: dict[str, dict[str, Any]], scenario: dict[str, Any], options: dict[str, Any], model: dict[str, Any] | None) -> None:
    """Refuse a written block that a run would refuse.

    Args:
        written: the blocks just written, complete. One that is off is not checked further.
        scenario: the ``scenario`` a run of this project would get, after the write.
        options: its ``options``, after the write.
        model: the model's static sheets (only ``snapshots`` is read), or None when they are not at hand.

    Raises:
        HTTPException: 400 with the run's own message.
    """
    from backend.app.core.hook_registry import module_hooks
    from backend.app.modules.reserves.hooks import refuse_reserve
    from backend.pypsa.run_modes import (
        read_run_modes,
        refuse_mode_combinations,
        refuse_stochastic_constraints,
    )

    on = {k: b for k, b in written.items() if b.get("enabled")}
    if not on:
        return
    if "pathwayConfig" in on:
        _check_pathway(on["pathwayConfig"], model)
    if "stochasticConfig" in on:
        _check_stochastic(on["stochasticConfig"])
    modes = read_run_modes(options)
    refuse_mode_combinations(modes)
    refuse_stochastic_constraints(modes.stochastic, scenario)
    refuse_reserve(options.get("reserveConfig") or {}, modes.stochastic)
    # The modules' own guards, on the options alone: those about sheets need the whole model and stay with the run.
    module_hooks.run_guards(module_hooks.RunContext(
        model={}, scenario=scenario, options=options, pathway=modes.pathway, rolling=modes.rolling, stochastic=modes.stochastic,
        sampling=modes.sampling, sclopf_enabled=modes.sclopf_enabled, pf_enabled=modes.pf_enabled,
        contingency_enabled=modes.contingency_enabled, mga_enabled=modes.mga_enabled,
    ))
