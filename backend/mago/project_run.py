"""A run handed to mago's power pack as a project file, and its run file read back.

The formats are Ragnarok's own (``docs/project-file.md``): ``project.db`` out, a run ``.db`` (section 6) back. Nothing is
converted here: the settings go in as the project keeps them, the sheets as they are.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from backend.app.core.settings import app_state, run_settings
from backend.app.core.session import sqlite_store
from backend.app.run.store import run_store


def settings_in_force(model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any]) -> dict[str, str]:
    """The project's settings with the run's own in place of them.

    ``options`` and ``scenario`` already are what the run uses (the submitter's over the project's), so they become the
    live run controls; of the Settings object only what is not a run option stays.
    """
    _, state = app_state.split_from_model(model)
    state = dict(state or {})
    advanced = {k: options[k] for k in run_settings.ADVANCED_FIELDS if k in options}
    controls = {k: v for k, v in {**scenario, **options}.items() if k not in advanced}
    # Already applied to the sheets when the run was submitted (the scenario-overrides hook).
    controls.pop("modelOverrides", None)
    # Custom constraints travel beside the standard ones; in the file they are constraints like them.
    controls["constraints"] = [*(scenario.get("constraints") or []), *(controls.pop("constraintSpecs", None) or [])]
    if controls.get("snapshotEnd") is None and controls.get("snapshotCount") is not None:
        controls["snapshotEnd"] = int(controls.get("snapshotStart") or 0) + int(controls["snapshotCount"])
    state[run_settings.CONTROLS_KEY] = json.dumps(controls)
    state[run_settings.SETTINGS_KEY] = json.dumps({"advancedSolve": advanced})
    return state


def write_project(path: Path, model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any]) -> None:
    """Write the run's model and settings as a project file."""
    sqlite_store.build_file(model, path, app_state=settings_in_force(model, scenario, options),
                            filename=str(options.get("filename") or ""))


def read_run(path: Path) -> dict[str, Any]:
    """The result a run file holds, its series with it; a field only an optimisation fills is there, empty."""
    from backend.pypsa.results.power_flow import EMPTY_OPTIMISE_FIELDS

    with closing(sqlite3.connect(path)) as conn:
        result = run_store._kv_get(conn, "result_light") or {}
        tables = run_store._kv_get(conn, "series_tables") or {}
        series = {sheet: run_store._read_table(conn, table) for sheet, table in tables.items()}
    outputs = {k: v for k, v in (result.get("outputs") or {}).items() if k != "seriesSheets"}
    return {**EMPTY_OPTIMISE_FIELDS, **result, "outputs": {**outputs, "series": series}}
