"""Run-mode blocks as run settings: every block of a run's options that a mode or a study is switched on with.

A block is checked when it is written through ``PUT /api/session/run-settings`` (:mod:`.run_settings`), with what the
run itself uses: the run-options reference for field names and types, the parsers and guards of the run for the rest.
A project that is opened and a setting the screen saves are never refused or changed: :func:`problems` states what a run
would refuse in them, for ``get_world_state`` and ``check_model``. The screen says it when a dry run or a run is started.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable
from typing import Any

from fastapi import HTTPException

from backend import experimental
from backend.app.hook_registry.table import use
from backend.run.scenarios import presets

#: Settings that are a whole run-mode block, named as in a run's options.
#: ``rollingConfig`` is not one: it has a setting per field, with the window in hours.
MODE_KEYS = ("pathwayConfig", "stochasticConfig", "reserveConfig", "dayAheadConfig", "retirementConfig", "capacityMarketConfig", "marketSimConfig", "essConfig", "securityConstrainedConfig",
             "samplingConfig", "rampConfig", "demandResponseConfig", "contingencyConfig", "powerFlowConfig", "mgaConfig", "outageMcConfig",
             "correlatedSamplingConfig", "elccConfig", "convergenceConfig", "lmpDecompositionConfig", "merchantConfig", "bidStrategyConfig",
             "assetSwapConfig", "ppaConfig", "procurementConfig", "financeConfig")
#: Settings that are a table: rows with the fields of the run-options entry of this path.
ROW_KEYS = {"constraints": "scenario.constraints[]", "carbonPriceSchedule": "options.carbonPriceSchedule[]"}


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


def _check_fields(key: str, block: dict[str, Any], *, unknown_too: bool = True, path: str = "", label: str = "") -> None:
    """Every field is one of the run-options reference and has its type (``null`` = not set). Without ``unknown_too`` a
    field the reference does not know is left to the check before a run, which names it in every block. ``label``: how the block is named, else ``key``."""
    reference = use("options.reference")

    prefix = f"{path or f'options.{key}'}."
    fields = {e.path[len(prefix):]: e for e in reference.all_entries() if e.path.startswith(prefix)}

    def walk(item: dict[str, Any], at: str, where: str) -> None:
        here = {p[len(at):].removesuffix("[]"): p for p in fields if p.startswith(at) and "." not in p[len(at):]}
        unknown = sorted(set(item) - set(here))
        if unknown and unknown_too:
            raise _refuse(key, f"unknown field(s) {', '.join(where + u for u in unknown)}; valid: {', '.join(sorted(here))}.")
        for name, value in item.items():
            if value is None or name not in here:
                continue
            entry = fields[here[name]]
            if not _is_type(value, entry.type):
                raise _refuse(key, f"{where}{name} must be of type {entry.type}, got {value!r}. {entry.meaning}")
            if entry.allowed and value not in entry.allowed:
                raise _refuse(key, use("required_inputs.choice_refusal")(entry.path, f"{label or key}.{where}{name}", value, entry.allowed))
            if here[name].endswith("[]"):
                for i, child in enumerate(value):
                    walk(child, here[name] + ".", f"{where}{name}[{i}].")
            elif entry.type == "object" and any(p.startswith(here[name] + ".") for p in fields):  # a block of settings, not a table by name
                walk(value, here[name] + ".", f"{where}{name}.")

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


def coerce_rows(key: str, value: Any) -> list[dict[str, Any]]:
    """The rows of a table setting (:data:`ROW_KEYS`), from a list or its JSON text, with names and types checked.

    A constraint is on unless it says ``enabled: false``, and gets the id, label and unit the screen shows it by.
    """
    reference = use("options.reference")

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise _refuse(key, "not valid JSON.") from None
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise _refuse(key, "give a list of rows, [] = none.")
    for i, row in enumerate(value):
        _check_fields(key, row, path=ROW_KEYS[key], label=f"{key}[{i}]")
        needed = ("metric", "value") if key == "constraints" else ("year", "price")
        missing = [n for n in needed if row.get(n) is None]
        if missing:
            raise _refuse(key, f"row {i + 1} needs {' and '.join(missing)}.")
    if key != "constraints":
        return sorted(value, key=lambda row: (row["year"], row.get("month") or 1))
    metrics = reference.build_reference()["metrics"]
    rows = []
    for i, row in enumerate(value):
        metric = metrics[row["metric"]]
        if metric["needsCarrier"] and not row.get("carrier"):
            raise _refuse(key, f"row {i + 1}: {row['metric']} needs a carrier (a value of generators.carrier).")
        rows.append({"id": f"c{i + 1}", "enabled": True, "label": f"{row['metric']} {row.get('carrier') or ''}".strip(), "carrier": "",
                     "unit": metric["unit"], **row})
    return rows


def merged(key: str, stored: Any, stated: dict[str, Any]) -> dict[str, Any]:
    """The stored block with the stated fields written over it (a list is replaced whole, a block in the block field by field); ``{}`` = the mode off."""
    if not stated:
        return default(key)
    before = {**default(key), **(stored if isinstance(stored, dict) else {})}
    block = {**before, **stated}
    for part in ("auction", "strategic") if key == "marketSimConfig" else ():
        if stated.get(part):
            block[part] = {**(before.get(part) or {}), **stated[part]}
    if key == "retirementConfig" and isinstance(stated.get("parts"), dict):  # part by part and field by field; null takes a field, or a part, back to the common value
        own = dict(before.get("parts") or {})
        for name, fields in stated["parts"].items():
            own[name] = {k: v for k, v in {**(own.get(name) or {}), **(fields or {})}.items() if v is not None and fields is not None}
        block["parts"] = {k: v for k, v in own.items() if v}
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
        {"id": f"override-{index + 1}-{j + 1}", "scopeType": "all", "scopeValue": "", "operation": "multiply", **o}
        for j, o in enumerate(scenario.get("overrides") or [])
    ]
    return {"id": f"scenario-{index + 1}", **scenario, "overrides": overrides}


def _check_pathway(block: dict[str, Any], model: dict[str, Any] | None) -> None:
    """Put the periods on the model's snapshots as the run does; PyPSA states what does not fit."""
    import pypsa

    _apply_pathway_config = use("network_engine._apply_pathway_config")
    snapshots_index = use("network_engine.snapshots_index")
    parse_pathway_config = use("engine.parse_pathway_config")

    pathway = parse_pathway_config(block)
    snapshots = snapshots_index(model or {}, pathway)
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
    parse_stochastic_config = use("engine.parse_stochastic_config")

    parsed = parse_stochastic_config(block)
    stated = block.get("scenarios") or []
    if not parsed.enabled:
        raise _refuse("stochasticConfig", "a stochastic run needs at least two scenarios, each with a name and a weight above 0.")
    if len(parsed.scenarios) != len(stated):
        raise _refuse("stochasticConfig", "every scenario needs a name and a weight above 0.")
    for scenario, raw in zip(parsed.scenarios, stated):
        if len(scenario.overrides) != len(raw.get("overrides") or []):
            raise _refuse("stochasticConfig", f"every override of scenario '{scenario.name}' needs a sheet and an attribute.")


def _check_branches(outages: Any, model: dict[str, Any]) -> None:
    """Every named outage is a line or transformer the network of ``model`` will have."""
    _has_name = use("network_engine._has_name")
    parse_branch_outages = use("engine.parse_branch_outages")
    refuse_unknown_branches = use("engine.refuse_unknown_branches")

    known = {(cls, str(r["name"])) for cls, sheet in (("Line", "lines"), ("Transformer", "transformers"))
             for r in model.get(sheet) or [] if _has_name(r)}
    refuse_unknown_branches(parse_branch_outages(outages) or (), known)


def _check_types(options: dict[str, Any]) -> None:
    for key in MODE_KEYS:
        block = options.get(key)
        if isinstance(block, dict) and block.get("enabled"):
            _check_fields(key, block, unknown_too=False)


def model_errors(scenario: dict[str, Any], options: dict[str, Any], model: dict[str, Any]) -> list[str]:
    """The errors of the check every run must pass (``/api/validate``)."""
    RunPayload = use("session.RunPayload")
    guards = use("options.guards")
    validate_model = use("network_engine.validate_model")

    # consistencyCheck would build the network: not for a settings check.
    payload = RunPayload.model_construct(model=model, scenario=scenario, options={k: v for k, v in options.items() if k != "consistencyCheck"})
    errors = validate_model(payload)["errors"]
    return [*errors, *guards.run_input_problems(model, scenario, options, after=errors)]


def refusals(scenario: dict[str, Any], options: dict[str, Any], model: dict[str, Any] | None, *, stage: bool = False, checked: bool = False) -> list[str]:
    """Every reason a run of ``model`` with these settings would be refused for before it is solved.

    What the ``submit`` hooks refuse is asked first (hook kind ``submit_check``). A chain is then checked as the runs it is made of.

    Args:
        scenario: a run's ``scenario``.
        options: its ``options``.
        model: the session's model (:func:`session_model`), or None when it is not at hand; the checks that read it are
            then left to the run.
        stage: this is one run of a chain, whose submission is checked already.
        checked: the caller made the checks of :func:`model_errors` itself.
    """
    module_hooks = use("hook_registry.module_hooks")
    guards = use("options.guards")
    refuse_stochastic_piecewise = use("network_engine.refuse_stochastic_piecewise")
    parse_optimise_options = use("engine.parse_optimise_options")
    mode_conflicts = use("engine.mode_conflicts")
    read_run_modes = use("engine.read_run_modes")
    refuse_stochastic_constraints = use("engine.refuse_stochastic_constraints")

    engine = use("engines.engine_problem")(options)
    found: list[str] = [engine] if engine else []
    parts: list[dict[str, Any]] = []
    for hook in [] if stage else module_hooks.hooks("submit_check"):
        try:
            parts += hook.fn({"model": model or {}, "scenario": scenario, "options": dict(options)}) or []
        except HTTPException as exc:
            found.append(str(exc.detail))
        except ValueError as exc:
            found.append(str(exc))
    if options.get("chainRun") and not stage:
        # A chain that may not run has no stages yet: what else is on is then checked as one run over the whole window.
        off = {k: {**(options.get(k) or {}), "enabled": False} for k in ("rollingConfig", "dayAheadConfig", "pathwayConfig")}
        parts = parts or [{**options, **off, "chainRun": {"definition": {}}}]
        return list(dict.fromkeys([*found, *(r for part in parts for r in refusals(scenario, part, model, stage=True, checked=checked))]))

    def attempt(step: Callable[..., Any], *args: Any) -> Any:
        try:
            return step(*args)
        except HTTPException as exc:
            found.append(str(exc.detail))
        except (ValueError, TypeError, AttributeError, KeyError) as exc:  # a value the run cannot read either
            found.append(f"The run cannot read this setting: {exc}")
        return None

    scenario, options = presets.fill_unset(scenario, options)
    scenario = guards.apply_model_dsl_fallback(model, scenario)
    attempt(_check_types, options)
    modes = attempt(read_run_modes, options)
    if modes is None:
        return list(dict.fromkeys(found))
    if modes.pathway.enabled:
        attempt(_check_pathway, options["pathwayConfig"], model)
    if (options.get("stochasticConfig") or {}).get("enabled"):
        attempt(_check_stochastic, options["stochasticConfig"])
    found += mode_conflicts(modes)
    if modes.mga_enabled:
        attempt(use("engine.mga_slack"), options["mgaConfig"])
    found += guards.option_name_problem(options, scenario)
    found += use("required_inputs.missing_inputs")(options, model)
    attempt(refuse_stochastic_constraints, modes.stochastic, scenario)
    attempt(lambda: parse_optimise_options(options, require_installed=False))
    context = module_hooks.RunContext(
        model=model or {}, scenario=scenario, options=options, pathway=modes.pathway, rolling=modes.rolling,
        stochastic=modes.stochastic, sampling=modes.sampling, sclopf_enabled=modes.sclopf_enabled, pf_enabled=modes.pf_enabled,
        contingency_enabled=modes.contingency_enabled, mga_enabled=modes.mga_enabled,
    )
    for hook in module_hooks.hooks("guard"):
        attempt(hook.fn, context)
    if model:
        for key, on in (("securityConstrainedConfig", modes.sclopf_enabled), ("contingencyConfig", modes.contingency_enabled)):
            if on:
                attempt(_check_branches, options[key].get("branchOutages"), model)
        if modes.stochastic.enabled:
            attempt(refuse_stochastic_piecewise, model)
        if model.get("snapshots") and not checked:
            found += attempt(model_errors, scenario, options, model) or []
    return list(dict.fromkeys(found))


def new_reasons(found: list[str], known: Iterable[str]) -> list[str]:
    """What ``found`` says beside ``known``, each thing once. Some checks join the sentences of others, so a text made only of texts
    that are there already is left out, and so is one that stands whole in another."""
    known = set(known)
    fresh = [r for r in found if r not in known]

    def joined(text: str) -> bool:
        for part in sorted({*known, *fresh} - {text}, key=len, reverse=True):
            text = text.replace(part, "")
        return not text.strip()

    left = [r for r in fresh if not joined(r)]
    return [r for r in left if not any(r != other and r in other for other in left)]


def without_hidden(options: dict[str, Any], state: dict[str, Any] | None) -> dict[str, Any]:
    """The options without the experimental functions, while the switch of the project (``state``: its app state) is off: no page shows them, so they give no warning."""
    if experimental.switch_is_on(state):
        return options
    hidden = {key for key, _ in experimental.enabled_experimental_options(options)}
    return {k: {**v, "enabled": False, "parts": {}} if k in hidden and isinstance(v, dict) else v for k, v in options.items() if k not in hidden or isinstance(v, dict)}


def modes_on(options: dict[str, Any]) -> list[str]:
    """The options that are a block switched on (every run mode and study has ``enabled``)."""
    return [k for k, v in options.items() if isinstance(v, dict) and v.get("enabled") is True]


def problems(scenario: dict[str, Any], options: dict[str, Any], model: dict[str, Any] | None) -> list[dict[str, str]]:
    """What a run would refuse because of a mode that is on, or of an engine that is gone: ``[{setting, reason}]``.

    A reason belongs to a mode when it goes away with that mode switched off, so faults of the model itself are not
    listed here (``/api/validate`` has them) and a clash of two modes is listed at both. Some checks join the sentences
    of others: what is refused without the mode too is taken out of its reasons.
    """
    engine_problem = use("engines.engine_problem")

    engine = engine_problem(options)
    out: list[dict[str, str]] = [{"setting": "backend", "reason": engine}] if engine else []
    on = modes_on(options)
    if not on:
        return out
    all_reasons = refusals(scenario, options, model)
    if not all_reasons:
        return out
    for key in on:
        off = {**options, key: {**options[key], "enabled": False}}
        if key == "pathwayConfig":
            off[key]["planningMode"] = "single_period"
        left = refusals(scenario, off, model)
        own = []
        for reason in new_reasons(all_reasons, left):
            for other in sorted(left, key=len, reverse=True):
                reason = reason.replace(other, "")
            own.append(" ".join(reason.split()))
        out += [{"setting": key, "reason": r.removeprefix(f"Run setting {key}: ")} for r in new_reasons(own, ())]
    return out


def check(written: dict[str, dict[str, Any]], scenario: dict[str, Any], options: dict[str, Any], model: dict[str, Any] | None) -> None:
    """Refuse a written block that a run would refuse.

    Args:
        written: the blocks just written, complete. One that is off is not checked further.
        scenario: the ``scenario`` a run of this project would get, after the write.
        options: its ``options``, after the write.
        model: the session's model (:func:`session_model`), or None when it is not at hand.

    Raises:
        HTTPException: 400 with the run's own messages, all of the first block that has any.
    """
    if not any(block.get("enabled") for block in written.values()):
        return
    found = problems(scenario, options, model)
    for setting in written:
        if reasons := [p["reason"] for p in found if p["setting"] == setting]:
            raise _refuse(setting, " ".join(reasons))


def session_problems(session_id: str) -> list[dict[str, str]]:
    """:func:`problems` of the project in a session, as it is stored (empty without a project), without what it does not show (:func:`without_hidden`)."""
    model_store = use("session.model_store")
    from backend.run.scenarios import run_settings

    state = model_store.get_app_state(session_id)
    scenario, options = run_settings.payload_defaults(state)
    options = without_hidden(options, state)
    return problems(scenario, options, session_model(session_id) if modes_on(options) else None)


def session_model(session_id: str) -> dict[str, Any]:
    """What the checks read of the session's model: its static sheets and the modules' own series sheets."""
    model_store = use("session.model_store")
    MODULE_SERIES_SHEETS = use("session.MODULE_SERIES_SHEETS")

    model = dict(model_store.load_full_model(session_id, static_only=True) or {})
    for entry in (model_store.get_meta(session_id) or {}).get("sheets") or []:
        name = entry.get("name") if isinstance(entry, dict) else None
        if name in MODULE_SERIES_SHEETS and name not in model:
            page = model_store.get_sheet_page(session_id, name)
            model[name] = page["rows"] if page else []
    return model
