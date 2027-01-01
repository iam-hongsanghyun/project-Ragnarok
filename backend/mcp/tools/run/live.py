"""Live run-control tools: the settings the next run of the project uses, and moving a scenario into or out of them.

The screen keeps the live run controls in the project's app state: ``ragnarok:session:controls`` (window, carbon price, constraints,
rolling, sampling, pathway, and ``scenario`` = every run mode in the shape of a saved scenario) and ``project_ragnarok_settings``
(discount rate, load shedding). ``submit_solve`` completes a run from them, key by key. Nothing here imports ``backend.app``.

* ``get_run_controls``  - read-only: those values as one record in the field names of a saved scenario.

``set_active_scenario(load=true)``, ``save_scenario(from_current=true)``, ``promote_run`` and ``load_queue_item`` with
``restore_controls=true`` use the functions of this file.
"""
from __future__ import annotations

import json
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp

CONTROLS_KEY = "ragnarok:session:controls"
SETTINGS_KEY = "project_ragnarok_settings"
#: Fields that live in Settings, not in the controls record.
_IN_SETTINGS = ("discountRate", "enableLoadShedding", "loadSheddingCost")
#: Fields the controls record repeats beside ``scenario``; the top-level copy wins.
_TOP = ("carbonPrice", "carbonPriceSchedule", "snapshotStart", "snapshotEnd", "snapshotWeight", "forceLp", "constraints",
        "rollingConfig", "samplingConfig", "pathwayConfig")
#: Every field of a saved scenario that is a run control (all but label, notes and modelOverrides).
FIELDS = (*_TOP, *_IN_SETTINGS, "ownerColumn", "stochasticConfig", "securityConstrainedConfig", "reserveConfig", "dayAheadConfig", "retirementConfig", "capacityMarketConfig", "outageMcConfig",
          "correlatedSamplingConfig", "rampConfig", "elccConfig", "convergenceConfig", "lmpDecompositionConfig", "powerFlowConfig",
          "marketSimConfig", "contingencyConfig", "mgaConfig", "merchantConfig", "bidStrategyConfig", "assetSwapConfig", "essConfig",
          "ppaConfig", "procurementConfig", "demandResponseConfig", "financeConfig")
#: The blocks the screen reads even when a run does not name them (the defaults of backend/run/scenarios/presets.py).
NO_PATHWAY = {"planningMode": "single_period", "enabled": False, "snapshotMappingMode": "explicit_period_column", "periods": [], "selectedPeriod": None}
NO_ROLLING = {"enabled": False, "horizonSnapshots": None, "overlapSnapshots": None, "stepSnapshots": None}


def _parse(state: dict[str, str], key: str) -> dict[str, Any]:
    try:
        value = json.loads(state.get(key) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def read_controls(state: dict[str, str] | None) -> dict[str, Any]:
    """The live run controls in the field names of a saved scenario; a field the project does not hold is left out."""
    state = state or {}
    controls, settings = _parse(state, CONTROLS_KEY), _parse(state, SETTINGS_KEY)
    live = controls.get("scenario") if isinstance(controls.get("scenario"), dict) else {}
    out = {k: live[k] for k in FIELDS if live.get(k) is not None}
    out.update({k: controls[k] for k in _TOP if controls.get(k) is not None})
    out.update({k: settings[k] for k in _IN_SETTINGS if settings.get(k) is not None})
    return out


def write_controls(state: dict[str, str] | None, fields: dict[str, Any], *, snapshot_count: int, filename: str) -> dict[str, str]:
    """The app-state entries that make ``fields`` (a whole scenario or run) the live run controls.

    The window is held inside the model's snapshots, as the screen does. A run mode ``fields`` does not name goes back to its
    default (off), because the record it is replaced by does not carry it.
    """
    state = state or {}
    controls, settings = _parse(state, CONTROLS_KEY), _parse(state, SETTINGS_KEY)
    preset = {k: v for k, v in fields.items() if v is not None}
    stop = preset.get("snapshotEnd")
    end = max(1, min(snapshot_count, stop if isinstance(stop, int) else snapshot_count))
    start = max(0, min(int(preset.get("snapshotStart") or 0), end - 1))
    # The resolution is the workbook's: a stored stride other than 1 no longer applies.
    preset.update(snapshotStart=start, snapshotEnd=end, snapshotWeight=1)
    # The screen reads these without a fallback.
    preset.setdefault("carbonPrice", 0)
    preset.setdefault("carbonPriceSchedule", [])
    preset.setdefault("forceLp", False)
    preset.setdefault("constraints", [])
    preset.setdefault("pathwayConfig", dict(NO_PATHWAY))
    preset.setdefault("rollingConfig", dict(NO_ROLLING))
    for key in _IN_SETTINGS:
        if key in preset:
            settings[key] = preset[key]
        elif key in settings:
            preset[key] = settings[key]
    controls.update({k: preset[k] for k in _TOP if k in preset})
    if "samplingConfig" not in preset:
        controls.pop("samplingConfig", None)
    controls.update(scenario=preset, filename=filename, savedAt=int(controls.get("savedAt") or 0) + 1)
    return {CONTROLS_KEY: json.dumps(controls), SETTINGS_KEY: json.dumps(settings)}


async def load_into_controls(fields: dict[str, Any]) -> dict[str, Any]:
    """Make ``fields`` the live run controls of the project; returns the window that applies."""
    client = get_client()
    meta = await client.get_meta() or {}
    count = int(meta.get("snapshotCount") or 0)
    if count < 1:
        raise ValueError("the working model has no snapshots, so it has no run window; load or build a model first.")
    state = (await client.get_app_state()).get("state")
    entries = write_controls(state, fields, snapshot_count=count, filename=str(meta.get("filename") or ""))
    await client.set_app_state(entries, replace=False)
    written = json.loads(entries[CONTROLS_KEY])
    return {"snapshotStart": written["snapshotStart"], "snapshotEnd": written["snapshotEnd"], "snapshotCount": count}


def fields_of_run(scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> dict[str, Any]:
    """The run controls a stored or queued run was solved with, from its ``scenario`` and ``options``."""
    both = {**(options or {}), **(scenario or {})}
    return {k: both[k] for k in FIELDS if both.get(k) is not None}


@mcp.tool(
    annotations=_RO,
    description=(
        "The live run controls of the project, which the screen shows and submit_solve uses for every key it is not given: window, carbon "
        "price and schedule, discount rate, load shedding, constraints table and every run mode (pathwayConfig, rollingConfig, stochasticConfig, "
        "reserveConfig, essConfig, ...), in the field names of a saved scenario. Returns {controls, snapshotCount, filename, setFor}; setFor is "
        "the project name the controls were set for: when it differs from filename the window may belong to another model. A field that is "
        "absent has its default. Change them with set_run_settings, or with save_scenario and set_active_scenario(load=true); "
        "solver settings are in get_run_settings."
    ),
)
async def get_run_controls() -> Any:
    client = get_client()
    state = (await client.get_app_state()).get("state") or {}
    meta = await client.get_meta() or {}
    return {
        "controls": read_controls(state),
        "snapshotCount": meta.get("snapshotCount"),
        "filename": meta.get("filename"),
        "setFor": _parse(state, CONTROLS_KEY).get("filename"),
    }


# Tool areas (see catalogue.py).
declare_areas({"get_run_controls": "run"})
