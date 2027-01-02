"""Run settings as one readable table: the ``RAGNAROK_RunSettings`` sheet, ``/api/session/run-settings`` and the MCP
``get_run_settings`` / ``set_run_settings`` tools all speak it.

The values themselves live in the project's app state (:mod:`backend.app.project_settings.app_state`): the Settings object
(``project_ragnarok_settings``) and the live run controls (``ragnarok:session:controls``), the same strings the
browser keeps. This module only maps between those and a ``setting -> value`` table a person can fill in a
workbook (the project template) or an agent can set, so a file opens and runs with exactly the settings it states.

A ``RAGNAROK_RunSettings`` sheet in a model sent to the server is applied on top of the project's app state and
taken out of the model (:func:`split_from_model`); an exported workbook writes the sheet back from the app state,
so an edited workbook round-trips.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.run.scenarios import presets, run_modes

statements = use("hook_registry.statements")
project_currency = use("project_settings.currency")
run_currency = use("utils.currency")
app_state = use("project_settings.app_state")
limits = use("project_settings.limits")
module_configs = use("project_settings.module_configs")
THRESHOLDS = use("project_settings.THRESHOLDS")
#: Settings that live in an object of their own inside the Settings object: the object and its keys.


def _groups() -> dict[str, Any]:
    """Object of the Settings -> the settings in it."""
    return {"limits": limits.every(), "thresholds": THRESHOLDS}



fill_unset = presets.fill_unset

SHEET = "RAGNAROK_RunSettings"
SETTINGS_KEY = app_state.SETTINGS_KEY
CONTROLS_KEY = app_state.CONTROLS_KEY


@dataclass(frozen=True)
class Spec:
    key: str
    kind: str  # "number" | "bool" | "text" | "choice" | "snapshot" | "object" (a dict / list, or its JSON text)
    unit: str
    default: Any
    description: str
    choices: tuple[str, ...] = ()


_MODE_TEXT = "Fields that are not stated keep their value, a list is replaced whole, {} = off. Every field: GET /api/run-options?key=<setting>."

#: The settings that belong to no module.
_CORE: tuple[Spec, ...] = (
    Spec("backend", "choice", "", "pypsa", "Engine that runs the project. An old project can still name one that is gone: a run of it is "
         "refused until this is set to pypsa.", ("pypsa",)),
    Spec("windowStart", "snapshot", "snapshot label", None,
         "First snapshot the run solves (a label from the snapshots sheet). Blank = the first snapshot."),
    Spec("windowEnd", "snapshot", "snapshot label", None,
         "Last snapshot the run solves, inclusive. Blank = the last snapshot."),
    Spec("carbonPrice", "number", "currency/tCO2", 0.0, "Carbon price added to emitting generators' cost."),
    Spec("discountRate", "number", "fraction", 0.05, "Discount rate used to annualise overnight cost."),
    Spec("loadShedding", "bool", "true/false", False, "Allow unserved load at the load-shedding cost."),
    Spec("loadSheddingCost", "number", "currency/MWh", 2000.0, "Value of lost load."),
    Spec("forceLp", "bool", "true/false", False, "Solve unit-commitment models as an LP relaxation."),
    Spec("dryRun", "bool", "true/false", False, "Build and check the model without solving."),
    Spec("rolling", "bool", "true/false", False,
         "Rolling horizon: solve window by window. Period limits are carried over between windows "
         "(RAGNAROK_PeriodBudgets, CO2 caps, e_sum)."),
    Spec("rollingWindowHours", "number", "h", None, "Length of one rolling window. Needed while rolling is on with windows of fixed hours."),
    Spec("rollingOverlapHours", "number", "h", None, "Hours each window overlaps the next (re-solved by the next); 0 = none. Needed like the length."),
    Spec("rollingTerminalSoc", "bool", "true/false", False, "Ask the last window to end with the starting storage level."),
    Spec("rollingTerminalSocPenalty", "number", "currency/MWh", None,
         "What each MWh missing from the starting level at the end of the last window costs (rollingTerminalSoc). Blank = the run's own value."),
    Spec("rollingWindowMode", "choice", "", "hours", "Rolling windows: fixed hours (window / overlap) or one per calendar month starting on the 1st.", ("hours", "month")),
    Spec("rollingLookaheadDays", "number", "days", 0.0, "Calendar-month windows: days of the next month each window also solves (re-solved by the next)."),
    Spec("rollingMonthStartDay", "number", "day", 1.0, "Calendar-month windows: day of the month a window starts on (1 to 28)."),
    Spec("rollingWindowAnchor", "text", "date", None, "Fixed-hours windows: a date at which a window starts (2030-01-07T00:00); the others start a whole number of steps from it. Blank = at the first snapshot."),
    Spec("solverType", "choice", "", "auto", "HiGHS method.", ("auto", "simplex", "ipm", "pdlp", "hipo")),
    Spec("solverName", "text", "", "highs",
         "Solver: highs, tz-highs (HiGHS with a faster HiPO) or another installed one (describe_optimise_options lists them)."),
    Spec("crossover", "choice", "", "on",
         "HiGHS / TZ-HiGHS crossover after an interior-point solve (solverType ipm or hipo; no effect on simplex). on = always, "
         "ends on a vertex solution; off = skipped, faster on large models, dispatch and prices can be a mix between equally "
         "cheap optima; auto = only when interior point ends without proving optimality.", ("on", "off", "auto")),
    Spec("solverThreads", "number", "threads", 0, "Solver threads; 0 = let HiGHS decide."),
    Spec("solveAcceptance", "choice", "", "lenient", "Accept any valid solve, or only proven-optimal ones.",
         ("lenient", "strict")),
    Spec("objectiveAutoScale", "bool", "true/false", True, "Let HiGHS auto-scale a wide-ranging objective."),
    Spec("fixedLimitsAsBounds", "bool", "true/false", False,
         "Hand the dispatch limits of fixed capacity to HiGHS as variable bounds instead of constraint rows: less solver memory "
         "on large models (19.2 -> 10.7 GB on one full-year model), no speed gain; where several optima cost the same it may "
         "return another one. Single LP solve only; other runs ignore it."),
    Spec("transmissionLosses", "bool", "true/false", False, "Approximate line / link losses (adds constraints per branch)."),
    Spec("linearizedUnitCommitment", "bool", "true/false", False, "Relax committable binaries to an LP."),
    Spec("committableBigM", "number", "MW", None, "Big-M for units both committable and extendable; 0 = PyPSA's default."),
    Spec("cycleBasisMethod", "choice", "", "bfs-refined", "Cycle basis of Kirchhoff's voltage law.", ("bfs-refined", "paton")),
    Spec("computeInfeasibilities", "bool", "true/false", False, "On an infeasible solve, report the conflicting constraints where the solver can."),
    Spec("piecewiseOptions", "object", "", None,
         "Formulation per piecewise curve: [{component, attribute, method: auto|lp|incremental|sos2, name, sign}]. [] = PyPSA's choice."),
    Spec("queuePollSeconds", "number", "s", None, "How often the Queue screen refreshes while a run is active."),
    Spec("currencyCode", "text", "ISO 4217", run_currency.DEFAULT.code, "Currency of every cost in the model; the project has one. Its symbol follows."),
    Spec("currencySymbol", "text", "", run_currency.DEFAULT.symbol, "Symbol shown with costs. The symbol of another currency changes currencyCode with it."),
    Spec("dateFormat", "choice", "", "auto", "How dates in imported sheets are read. auto: ISO 8601, or the one order the whole column allows; a date that can be read two ways is refused, not guessed.", ("auto", "dmy", "mdy", "ymd")),
    Spec("constraints", "object", "", [], "Standard constraints, a list of rows {metric, carrier, value, enabled, label}: metric co2_cap, max_load_shed or "
         "carrier_max_gen, carrier_min_share, ... (GET /api/run-options?key=scenario.constraints lists them with units). The list is replaced whole, [] = none."),
    Spec("carbonPriceSchedule", "object", "currency/tCO2", [], "Carbon price by year, a list of {year, price}, with month (1 to 12) where a price starts later in the year; it takes the place of carbonPrice. [] = none."),
    Spec("ownerColumn", "text", "", "owner", "Column of generators and storage that names the owner, for the company studies."),
    *(Spec(key, "number", unit, default, meaning) for key, (_, unit, default, meaning) in THRESHOLDS.items()),
)


@lru_cache(maxsize=4)
def _with_stated(stated: tuple[Any, ...], _inputs: tuple[Any, ...]) -> dict[str, Spec]:
    """The settings of the core and those that the modules state. A block without a text has settings of its own for its fields (``rollingConfig``)."""
    def text(s: Any) -> str:
        if s.stored != "scenario":
            return s.text
        return s.text + (_MODE_TEXT if "enabled" in s.default() else _MODE_TEXT.replace("{} = off", "{} = the defaults"))

    return {s.key: s for s in (*_CORE, *_of_modules(), *(Spec(s.key, s.kind, s.unit, s.default(), text(s)) for s in stated if s.stored and s.text))}


def _of_modules() -> Iterator[Spec]:
    """The limits of Settings > Limits, and the numbers of Settings > Calculation."""
    yield from (Spec(key, "number", unit, None, f"{meaning} Blank = no limit; set 0 to clear it.") for key, (_, unit, meaning) in limits.every().items())
    yield from (Spec(key, "object", "", module_configs.default(key), module_configs.text(key)) for key in module_configs.every())


def by_key() -> dict[str, Spec]:
    """Every run setting by its key."""
    return _with_stated(tuple(statements.run_settings().values()), statements.inputs())


def specs() -> tuple[Spec, ...]:
    """Every run setting: those of the core, then those of the modules."""
    return tuple(by_key().values())


#: A setting that is gone: a workbook that still has its row opens, and setting it says why there is nothing to set.
_REMOVED = {"enabledModules": "enabledModules is no longer a setting: all modules are always on."}

# Settings-object fields (the rest are run controls).
_SETTINGS_FIELDS = {
    "backend": "backend",
    "discountRate": "discountRate", "loadShedding": "enableLoadShedding", "loadSheddingCost": "loadSheddingCost",
    "solverType": "solverType", "solverThreads": "solverThreads", "solveAcceptance": "solveAcceptance",
    "objectiveAutoScale": "objectiveAutoScale", "currencyCode": "currencyCode", "currencySymbol": "currencySymbol",
    "dateFormat": "dateFormat", "queuePollSeconds": "queuePollSeconds",
}
# Run -> Queue -> Solver -> Advanced (the Settings object's ``advancedSolve``), with the keys each object setting accepts.
_CORE_ADVANCED = (
    "solverName", "crossover", "fixedLimitsAsBounds", "transmissionLosses", "linearizedUnitCommitment", "committableBigM", "cycleBasisMethod",
    "computeInfeasibilities", "piecewiseOptions",
)
_PIECEWISE_KEYS = ("component", "attribute", "method", "name", "sign")


def _stated_advanced() -> dict[str, Any]:
    return {k: s for k, s in statements.run_settings().items() if s.stored == "advanced"}


def advanced_fields() -> tuple[str, ...]:
    """The settings of that page, with those that the modules state."""
    return (*_CORE_ADVANCED, *_stated_advanced())


# Fields the live scenario in the controls also carries (it is applied first on load, so it must agree).
_SCENARIO_FIELDS = {
    "discountRate": "discountRate", "loadShedding": "enableLoadShedding", "loadSheddingCost": "loadSheddingCost",
    "carbonPrice": "carbonPrice", "forceLp": "forceLp", "constraints": "constraints", "carbonPriceSchedule": "carbonPriceSchedule",
    "ownerColumn": "ownerColumn",
}
# The run controls of the rolling horizon: setting -> field of ``rollingConfig``.
_ROLLING_FIELDS = {"rolling": "enabled", "rollingWindowHours": "horizonHours", "rollingOverlapHours": "overlapHours", "rollingTerminalSoc": "terminalSoc",
                   "rollingTerminalSocPenalty": "terminalSocPenalty", "rollingWindowMode": "window", "rollingLookaheadDays": "lookaheadDays",
                   "rollingMonthStartDay": "monthStartDay", "rollingWindowAnchor": "windowAnchor"}

#: The same two in snapshots, as an older project holds them.
_ROLLING_COUNTS = {"rollingWindowHours": "horizonSnapshots", "rollingOverlapHours": "overlapSnapshots"}


def object_default(key: str) -> dict[str, Any]:
    """What a partly stated object setting takes for the rest: the one place a module reads such a default from."""
    return dict(statements.run_settings()[key].partly)


def _json(state: dict[str, str], key: str) -> dict[str, Any]:
    try:
        value = json.loads(state.get(key) or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, float) and math.isnan(v))


def _coerce_object(key: str, value: Any) -> Any:
    """An object setting from a dict / list or its JSON text; every key must be one the setting has."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Run setting {key}: not valid JSON.") from None
    wanted = list if key == "piecewiseOptions" else dict
    stated = statements.run_settings().get(key)
    keys = stated.keys if stated else _PIECEWISE_KEYS
    if not isinstance(value, wanted):
        raise HTTPException(status_code=400, detail=f"Run setting {key}: give a {'list' if wanted is list else 'object'}. {by_key()[key].description}")
    for item in value if wanted is list else [value]:
        unknown = sorted(set(item) - set(keys)) if isinstance(item, dict) else ["(not an object)"]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Run setting {key}: unknown field(s) {', '.join(unknown)}; "
                                f"valid: {', '.join(sorted(keys))}.")
    if value and stated and stated.partly:
        if not isinstance(value.get("enabled"), bool):
            raise HTTPException(status_code=400, detail=f"Run setting {key}: state enabled (true or false).")
        value = {**stated.partly, **value}
    options = advanced_options({key: value})
    if options:
        parse_optimise_options = use("engine.parse_optimise_options")

        parse_optimise_options(options, require_installed=False)  # raises a 400 naming a value out of range
    return value


def coerce(key: str, value: Any) -> Any:
    """``value`` as the setting's type. Raises ``HTTPException(400)`` naming the valid input."""
    spec = by_key().get(key)
    if spec is None:
        raise HTTPException(status_code=400, detail=_REMOVED.get(key) or f"Unknown run setting {key!r}. Known: {', '.join(by_key())}.")
    if _blank(value):
        return None
    if key in run_modes.mode_keys():
        return run_modes.coerce(key, value)
    if key in run_modes.ROW_KEYS:
        return run_modes.coerce_rows(key, value)
    if key in module_configs.every():
        return module_configs.coerce(key, value)
    if spec.kind == "object":
        return _coerce_object(key, value)
    if key == "solverName":
        parse_optimise_options = use("engine.parse_optimise_options")

        name = str(value).strip().lower()
        parse_optimise_options({"solverName": name})  # raises a 400 for an unknown or not installed solver
        return name
    if spec.kind == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("true", "1", "yes", "y", "on", "1.0"):
            return True
        if text in ("false", "0", "no", "n", "off", "0.0"):
            return False
        raise HTTPException(status_code=400, detail=f"Run setting {key}: {value!r} is not true/false.")
    if spec.kind == "number":
        try:
            x = float(value)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Run setting {key}: {value!r} is not a number ({spec.unit}).") from None
        if not math.isfinite(x) or (x < 0 and key not in _MAY_BE_NEGATIVE):
            raise HTTPException(status_code=400, detail=f"Run setting {key}: must be a finite number{'' if key in _MAY_BE_NEGATIVE else ' >= 0'} ({spec.unit}).")
        if key in limits.every() and x != int(x):
            raise HTTPException(status_code=400, detail=f"Run setting {key}: give a whole number ({spec.unit}), or 0 for no limit.")
        return int(x) if key == "solverThreads" or key in limits.every() else x
    if spec.kind == "choice":
        text = str(value).strip().lower()
        if text not in spec.choices:
            raise HTTPException(status_code=400, detail=f"Run setting {key}: {value!r} is not one of {', '.join(spec.choices)}.")
        return text
    return str(value).strip()


def _as_entered(key: str, value: Any) -> Any:
    """The value in the type of the setting, and what does not fit it as it is: a run says what is wrong with it."""
    try:
        return coerce(key, value)
    except HTTPException:
        if by_key().get(key) is None:
            raise
        return value


#: Number settings that may be below 0: a price paid for emitting, a rate that values the future above the present.
_MAY_BE_NEGATIVE = frozenset({"carbonPrice", "discountRate"})


def _label_index(labels: list[str], value: str, key: str) -> int:
    import pandas as pd

    parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

    if value in labels:
        return labels.index(value)
    try:
        target = parse_snapshot_labels([value])[0]
        parsed = parse_snapshot_labels(labels)
        hits = [i for i, t in enumerate(parsed) if pd.Timestamp(t) == pd.Timestamp(target)]
        if hits:
            return hits[0]
    except (ValueError, TypeError):
        pass
    raise HTTPException(status_code=400, detail=f"Run setting {key}: {value!r} is not a snapshot of this model "
                        f"(first {labels[0] if labels else '-'}, last {labels[-1] if labels else '-'}).")


def _stored_mode(controls: dict[str, Any], key: str) -> dict[str, Any] | None:
    """A run-mode block as a run would get it: the top-level copy (pathway) wins over the live scenario's."""
    live = controls.get("scenario") if isinstance(controls.get("scenario"), dict) else {}
    block = controls.get(key) if key in controls else live.get(key)
    return block if isinstance(block, dict) else None


def _live_scenario(settings: dict[str, Any], controls: dict[str, Any]) -> dict[str, Any]:
    """A complete live scenario for a project that has none yet: its settings, every run mode at its default."""
    stated = {name: settings[name] if settings.get(name) is not None else by_key()[key].default
              for key, name in _SCENARIO_FIELDS.items() if key in _SETTINGS_FIELDS}
    base = {"carbonPrice": 0.0, "forceLp": False, "snapshotStart": 0, "snapshotWeight": 1}
    return presets.build_scenario_preset({**base, **stated, **controls, "constraints": controls.get("constraints") or []})


def read(state: dict[str, str] | None, labels: list[str] | None = None) -> dict[str, Any]:
    """The current value of every setting (``None`` = not set: the app default applies)."""
    state = state or {}
    settings, controls = _json(state, SETTINGS_KEY), _json(state, CONTROLS_KEY)
    rolling = controls.get("rollingConfig") if isinstance(controls.get("rollingConfig"), dict) else {}
    advanced = settings.get("advancedSolve") if isinstance(settings.get("advancedSolve"), dict) else {}
    groups = {g: settings.get(g) if isinstance(settings.get(g), dict) else {} for g in _groups()}
    live = controls.get("scenario") if isinstance(controls.get("scenario"), dict) else {}
    labels = labels or []
    out: dict[str, Any] = {}
    for spec in specs():
        k = spec.key
        if k in run_modes.mode_keys():
            out[k] = _stored_mode(controls, k)
        elif group := _group_of(k):
            out[k] = groups[group].get(k)
        elif k in advanced_fields():
            out[k] = advanced.get(k)
        elif k in _SETTINGS_FIELDS:
            out[k] = settings.get(_SETTINGS_FIELDS[k])
        elif k in module_configs.every():
            out[k] = settings.get(k)
        elif k == "windowStart":
            i = controls.get("snapshotStart")
            out[k] = labels[i] if isinstance(i, int) and 0 <= i < len(labels) else None
        elif k == "windowEnd":
            i = controls.get("snapshotEnd")
            out[k] = labels[i - 1] if isinstance(i, int) and 0 < i <= len(labels) else None
        elif k in _ROLLING_FIELDS:
            out[k] = rolling.get(_ROLLING_FIELDS[k])
            if k == "rollingWindowMode":
                out[k] = out[k] or "hours"
        elif k == "ownerColumn":
            out[k] = live.get(k)
        else:
            out[k] = controls.get(k, live.get(k))
    return out


def _group_of(key: str) -> str | None:
    """The object of the Settings object that holds ``key`` (limits, thresholds), or ``None``."""
    return next((g for g, keys in _groups().items() if key in keys), None)


def _reset(names: list[str], labels: list[str]) -> tuple[dict[str, Any], set[str]]:
    """``(values, blanks)`` that put these settings back: the stated default, the whole window, else nothing stored."""
    unknown = [n for n in names if n not in by_key()]
    if unknown:
        raise HTTPException(status_code=400, detail=_REMOVED.get(unknown[0]) or f"Unknown run setting(s) in reset: {', '.join(unknown)}. Known: {', '.join(by_key())}.")
    values: dict[str, Any] = {}
    blanks: set[str] = set()
    for name in names:
        if name in ("windowStart", "windowEnd"):
            if labels:
                values[name] = labels[0 if name == "windowStart" else -1]
        elif _group_of(name) or name in advanced_fields() or by_key()[name].default is None:
            blanks.add(name)
        else:
            values[name] = {} if name in run_modes.mode_keys() else by_key()[name].default
    return values, blanks


def _blank_out(settings: dict[str, Any], blanks: set[str]) -> None:
    """Take settings without a stated default out of the Settings object, as an empty box on the screen does."""
    for name in blanks:
        group = "advancedSolve" if name in advanced_fields() else _group_of(name)
        if group is None:
            settings.pop(_SETTINGS_FIELDS.get(name, name), None)
        elif isinstance(settings.get(group), dict):
            settings[group] = {k: v for k, v in settings[group].items() if k != name}


def apply(
    state: dict[str, str] | None,
    values: dict[str, Any],
    *,
    labels: list[str] | None = None,
    step_hours: float = 1.0,
    filename: str | None = None,
    model: dict[str, Any] | None = None,
    reset: list[str] | None = None,
    check: str = "run",
) -> dict[str, str]:
    """``state`` with ``values`` written into it (a ``None`` value leaves that setting as it is). Validates first.

    ``reset`` names settings to put back to blank or their default; a value stated for the same setting wins.
    ``model`` (:func:`.run_modes.session_model`) lets a run mode, or rolling horizon, be checked against it as a run does;
    without it (a workbook being opened) only what the settings alone show is refused, and an engine that is gone is kept as
    the workbook names it: the project opens, and a run of it is refused.
    ``check``: ``run`` = also refuse what a run would; ``values`` = only names and values that the setting does not take, so a setting may be unfinished;
    ``none`` = keep everything as it was entered on a page."""
    is_removed = use("engines.is_removed")

    opened_as_is = {"backend"} if model is None and is_removed(values.get("backend")) else set()
    clean = {k: str(v).strip().lower() if k in opened_as_is else _as_entered(k, v) if check == "none" else coerce(k, v) for k, v in values.items()}
    stated = {k for k, v in clean.items() if v is not None}
    defaults, blanks = _reset([n for n in reset or [] if n not in stated], labels or [])
    clean = {**clean, **defaults}
    out = dict(state or {})
    settings, controls = _json(out, SETTINGS_KEY), _json(out, CONTROLS_KEY)
    if clean.get("currencyCode") or clean.get("currencySymbol"):
        clean |= project_currency.set_in(settings, clean)
    scenario = controls.get("scenario") if isinstance(controls.get("scenario"), dict) else None
    rolling = dict(controls.get("rollingConfig") or {}) if isinstance(controls.get("rollingConfig"), dict) else {}
    labels = labels or []
    touched_settings, touched_controls = bool(blanks), False
    _blank_out(settings, blanks)
    for k in blanks & set(_SCENARIO_FIELDS):  # a run reads what the live scenario holds where the settings are blank
        touched_controls = (scenario is not None and scenario.pop(_SCENARIO_FIELDS[k], None) is not None) or touched_controls
    for k in blanks & set(_ROLLING_FIELDS):
        for name in (_ROLLING_FIELDS[k], _ROLLING_COUNTS.get(k)):
            touched_controls = rolling.pop(name, None) is not None or touched_controls
    modes: dict[str, dict[str, Any]] = {}
    for k, v in clean.items():
        if v is None:
            continue
        if k in run_modes.mode_keys():
            modes[k] = run_modes.merged(k, _stored_mode(controls, k), v)
            touched_controls = True
        elif group := _group_of(k):
            held = dict(settings.get(group) or {}) if isinstance(settings.get(group), dict) else {}
            held.pop(k, None)
            if v or group != "limits":  # a limit of 0 = no limit: kept out of the settings, as a blank box is
                held[k] = v
            settings[group] = held
            touched_settings = True
        elif k in advanced_fields():
            advanced = dict(settings.get("advancedSolve") or {}) if isinstance(settings.get("advancedSolve"), dict) else {}
            off = v in ({}, [], 0) and by_key()[k].default is not True
            if off or (v is True and by_key()[k].default is True):  # the starting value: the screen keeps it out of the settings
                advanced.pop(k, None)
            else:
                advanced[k] = v
            settings["advancedSolve"] = advanced
            touched_settings = True
        elif k in module_configs.every():  # only what differs from the default is kept
            merged = {**module_configs.complete(k, settings.get(k)), **v} if v else {}
            settings[k] = {n: x for n, x in merged.items() if x != module_configs.default(k)[n]}
            if not settings[k]:
                del settings[k]
            touched_settings = True
        elif k in _SETTINGS_FIELDS:
            settings[_SETTINGS_FIELDS[k]] = v
            touched_settings = True
        elif k in ("windowStart", "windowEnd"):
            if not labels:
                raise HTTPException(status_code=400, detail=f"Run setting {k}: the model has no snapshots yet.")
            i = _label_index(labels, str(v), k)
            controls["snapshotStart" if k == "windowStart" else "snapshotEnd"] = i if k == "windowStart" else i + 1
            if scenario is not None:
                scenario["snapshotStart" if k == "windowStart" else "snapshotEnd"] = i if k == "windowStart" else i + 1
            touched_controls = True
        elif k == "ownerColumn":  # only the live scenario holds it
            scenario = scenario if scenario is not None else _live_scenario(settings, controls)
            touched_controls = True
        elif k == "rollingWindowMode" and v == by_key()[k].default and _ROLLING_FIELDS[k] not in rolling:
            continue  # the default is read as the default when nothing is stored: a workbook always states it
        elif k in _ROLLING_FIELDS:
            rolling[_ROLLING_FIELDS[k]] = v
            touched_controls = True
        else:
            controls[k] = v
            touched_controls = True
        if scenario is not None and k in _SCENARIO_FIELDS:
            scenario[_SCENARIO_FIELDS[k]] = v
    if rolling:
        step = step_hours if step_hours > 0 else 1.0
        for hours, count in (("horizonHours", "horizonSnapshots"), ("overlapHours", "overlapSnapshots")):
            if rolling.get(hours) is None and rolling.get(count) is not None:  # an old project states snapshots
                rolling[hours] = rolling[count] * step
            if rolling.get(hours) is None:  # not stated: a run that needs it is refused
                rolling.pop(hours, None)
            else:
                rolling[hours] = float(rolling[hours])
                rolling[count] = math.ceil(rolling[hours] / step)
        if "horizonHours" in rolling and "overlapHours" in rolling and rolling["overlapHours"] >= rolling["horizonHours"] and check == "run":
            raise HTTPException(status_code=400, detail="Run setting rollingOverlapHours must be shorter than rollingWindowHours.")
        rolling.setdefault("enabled", False)
        rolling = presets.normalize_rolling_config(rolling)
        controls["rollingConfig"] = rolling
        if scenario is not None:
            scenario["rollingConfig"] = dict(rolling)
    if touched_controls or rolling:
        if filename:
            controls["filename"] = filename  # the run window belongs to THIS model (the boot restore checks it)
        controls.setdefault("carbonPrice", 0.0)
        controls.setdefault("carbonPriceSchedule", [])
        controls.setdefault("snapshotStart", 0)
        controls.setdefault("snapshotEnd", len(labels))
        controls.setdefault("snapshotWeight", 1)
        controls.setdefault("forceLp", False)
        controls["savedAt"] = int(controls.get("savedAt") or 0) + 1
        if modes:
            if scenario is None:
                scenario = _live_scenario(settings, controls)
            scenario.update(modes)
            # The controls repeat these beside the scenario.
            controls.update({k: modes[k] for k in ("pathwayConfig", "samplingConfig") if k in modes})
        if scenario is not None:
            controls["scenario"] = scenario
        out[CONTROLS_KEY] = json.dumps(controls)
    if touched_settings:
        out[SETTINGS_KEY] = json.dumps(settings)
    if model is not None and rolling.get("enabled") and any(k.startswith("rolling") and v is not None for k, v in clean.items()):
        modes["rollingConfig"] = rolling
    if modes and check == "run":
        run_modes.check(modes, *payload_defaults(out), model)
    return out


def table(state: dict[str, str] | None, labels: list[str] | None = None) -> list[dict[str, Any]]:
    """Every setting with its current value, unit, default, choices and meaning (the API / MCP shape)."""
    current = read(state, labels)
    return [
        {"setting": s.key, "value": current.get(s.key), "unit": s.unit, "default": s.default,
         "choices": list(s.choices), "description": s.description}
        for s in specs()
    ]


def sheet_rows(state: dict[str, str] | None, labels: list[str] | None = None) -> list[dict[str, Any]]:
    """The ``RAGNAROK_RunSettings`` sheet: a row per setting, the value blank where the app default applies.

    The run-mode blocks and the constraints are left out: they travel in the app state, and a stochastic block can be longer than a cell holds.
    A row for one that a person writes is read."""
    return [
        {"setting": r["setting"], "unit": r["unit"],
         "value": "" if r["value"] is None else json.dumps(r["value"]) if isinstance(r["value"], (dict, list)) else r["value"],
         "description": r["description"] + (f" Choices: {', '.join(r['choices'])}." if r["choices"] else "")}
        for r in table(state, labels) if r["setting"] not in (*run_modes.mode_keys(), "constraints")
    ]


def from_rows(rows: list[Any]) -> dict[str, Any]:
    """The sheet's ``setting -> value`` pairs (unit / description columns and settings that are gone are ignored)."""
    out: dict[str, Any] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = str(row.get("setting") or "").strip()
        if key and key not in _REMOVED:
            out[key] = row.get("value")
    return out


def split_from_model(model: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """``(model without the sheet, its values or None)``."""
    if SHEET not in model:
        return model, None
    rest = {k: v for k, v in model.items() if k != SHEET}
    rows = model.get(SHEET)
    return rest, from_rows(rows if isinstance(rows, list) else [])


def window_for_model(
    state: dict[str, str], labels: list[str], *, filename: str, previous_filename: str, previous_labels: list[str]
) -> dict[str, str]:
    """``state`` for a model that takes the place of another one in the same session.

    The run window counts snapshots of one model. It stays when the new model is the same project (the same file name;
    without a name, the same snapshot labels) and still has those snapshots. Otherwise it is taken out, and a run without
    a window solves the whole model. Every other setting stays, and so does the name the controls were set on.
    """
    controls = _json(state, CONTROLS_KEY)
    start, end = controls.get("snapshotStart"), controls.get("snapshotEnd")
    if start is None and end is None:
        return state
    owner = str(controls.get("filename") or previous_filename or "")
    same = filename == owner if filename and owner else labels == previous_labels
    if same and isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(labels):
        return state
    window = ("snapshotStart", "snapshotEnd", "snapshotCount")
    controls = {k: v for k, v in controls.items() if k not in window}
    if isinstance(controls.get("scenario"), dict):
        controls["scenario"] = {k: v for k, v in controls["scenario"].items() if k not in window}
    return {**state, CONTROLS_KEY: json.dumps(controls)}


# Run-option keys the live scenario carries under the same name (frontend buildRunPayload), besides the blocks that the modules state.
_SCENARIO_OPTION_KEYS = ("snapshotStart", "snapshotEnd", "forceLp", "enableLoadShedding", "loadSheddingCost", "ownerColumn", "carbonPriceSchedule")
_SETTINGS_OPTION_KEYS = ("backend", "solverType", "solverThreads", "solveAcceptance", "objectiveAutoScale",
                         "dateFormat", "enableLoadShedding", "loadSheddingCost")


def advanced_options(adv: Any) -> dict[str, Any]:
    """Run options of the Settings object's ``advancedSolve``: port of the screen's ``advancedSolveToOptions``
    (frontend ``run/queue/options/logic/advancedSolve.ts``). An unset option adds nothing."""
    if not isinstance(adv, dict):
        return {}
    out: dict[str, Any] = {}
    if adv.get("solverName") and adv["solverName"] != "highs":
        out["solverName"] = adv["solverName"]
    if adv.get("crossover") and adv["crossover"] != "on":
        out["crossover"] = adv["crossover"]
    for k in ("fixedLimitsAsBounds", "transmissionLosses", "linearizedUnitCommitment", "computeInfeasibilities"):
        if adv.get(k):
            out[k] = True
    if (adv.get("committableBigM") or 0) > 0:
        out["committableBigM"] = adv["committableBigM"]
    if adv.get("cycleBasisMethod") and adv["cycleBasisMethod"] != "bfs-refined":
        out["cycleBasisMethod"] = adv["cycleBasisMethod"]
    piecewise = [
        {"component": p["component"], "attribute": p["attribute"], "method": p.get("method") or "auto",
         **({"name": p["name"]} if p.get("name") else {}), **({"sign": p["sign"]} if p.get("sign") else {})}
        for p in adv.get("piecewiseOptions") or [] if p.get("component") and p.get("attribute")
    ]
    if piecewise:
        out["piecewiseOptions"] = piecewise
    for key, stated in _stated_advanced().items():
        if key in adv and (option := stated.as_option(adv[key])) is not None:
            out[key] = option
    return out


def settings_options(state: dict[str, str] | None) -> dict[str, Any]:
    """The run options that come from Settings rather than from a scenario (solver, acceptance, Advanced, currency, load shedding, limits, thresholds)."""
    settings = _json(state or {}, SETTINGS_KEY)
    return {**{k: settings[k] for k in _SETTINGS_OPTION_KEYS if settings.get(k) is not None},
            run_currency.OPTION_KEY: project_currency.of_state(state).symbol,
            **{group: settings[group] for group in _groups() if settings.get(group)},
            **{k: settings[k] for k, n in module_configs.every().items() if n.in_a_run and settings.get(k)},
            **advanced_options(settings.get("advancedSolve"))}


def complete(
    state: dict[str, str] | None, scenario: dict[str, Any] | None, options: dict[str, Any] | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(scenario, options)`` of a run: what the submitter states, and the project's own settings for the rest.

    The currency is the project's; a submitter that states another one is refused. A blank (``""``) is a value that is not stated, and so is a
    lost load of ``null``.

    ``snapshotCount`` wins over ``snapshotEnd`` in a run, so the project's count is not added to a stated window.
    """
    stated = {k: v for k, v in (options or {}).items() if v != "" and not (v is None and k in ("enableLoadShedding", "loadSheddingCost"))}
    sc_defaults, opt_defaults = payload_defaults(state)
    merged = project_currency.into_options({**opt_defaults, **stated}, project_currency.of_state(state))
    if "snapshotCount" not in stated and any(stated.get(k) is not None for k in ("snapshotStart", "snapshotEnd")):
        merged.pop("snapshotCount", None)
    return {**sc_defaults, **{k: v for k, v in (scenario or {}).items() if v != ""}}, merged


def payload_defaults(state: dict[str, str] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(scenario, options)`` of a run from the project's own settings: what the GUI would send if Run were pressed.

    A run submitted without them (an agent's ``submit_solve``, a script) is completed from these, key by key, so a
    project runs with the settings it carries; anything the submitter states wins.
    """
    state = state or {}
    settings, controls = _json(state, SETTINGS_KEY), _json(state, CONTROLS_KEY)
    live = controls.get("scenario") if isinstance(controls.get("scenario"), dict) else {}
    options: dict[str, Any] = {k: live[k] for k in (*_SCENARIO_OPTION_KEYS, *statements.blocks()) if k in live}
    for k in ("snapshotStart", "snapshotEnd", "forceLp", "rollingConfig", "samplingConfig", "pathwayConfig",
              "carbonPriceSchedule", "dryRun"):
        if k in controls:
            options[k] = controls[k]
    options.update(settings_options(state))
    if isinstance(options.get("snapshotStart"), int) and isinstance(options.get("snapshotEnd"), int):
        options["snapshotCount"] = options["snapshotEnd"] - options["snapshotStart"]
    scenario: dict[str, Any] = {}
    if "carbonPrice" in controls or "carbonPrice" in live:
        scenario["carbonPrice"] = controls.get("carbonPrice", live.get("carbonPrice"))
    if "discountRate" in settings or "discountRate" in live:
        scenario["discountRate"] = settings.get("discountRate", live.get("discountRate"))
    constraints = controls.get("constraints", live.get("constraints"))
    if isinstance(constraints, list):
        scenario["constraints"] = [c for c in constraints if isinstance(c, dict) and c.get("enabled", True)]
    return scenario, options
