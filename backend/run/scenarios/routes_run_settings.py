"""The run settings a project holds, read and written through its session (``docs/project-file.md`` §8)::

    GET    /api/session/run-settings           -> {settings: [{setting, value, unit, default, choices, description}]}
    GET    /api/session/run-settings/problems  -> {problems: [{setting, reason}]}
    GET    /api/session/run-choices            -> what a run can solve and the conditions of that solve, with the reason of each row that cannot be chosen
    PUT    /api/session/run-settings           -> the settings, after writing {values: {setting: value}, reset: [setting]}
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.app.hook_registry.table import use

model_store = use("session.model_store")
snapshot_labels = use("session.snapshot_labels")
step_hours_of = use("session.step_hours_of")

router = APIRouter(prefix="/api/session", tags=["session"])


class RunSettingsPayload(BaseModel):
    """Body for ``PUT /api/session/run-settings``: ``values`` maps a setting (see ``GET``) to its value; ``null``
    leaves a setting as it is. ``reset`` lists settings to put back to blank or their default (the window to every
    snapshot). Open browsers re-apply the project's settings."""

    values: dict[str, Any] = {}
    reset: list[str] = []
    sessionId: str = "default"


def _run_settings_context(session_id: str) -> tuple[dict[str, str], dict[str, Any], float, str]:
    from . import run_modes

    state = model_store.get_app_state(session_id)
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    static = run_modes.session_model(session_id)
    meta = model_store.get_meta(session_id) or {}
    return state, static, step_hours_of(static), str(meta.get("filename") or "")


@router.get("/run-settings")
def get_run_settings(session_id: str = Query("default", alias="session_id")) -> dict:
    """The project's run settings as one table (``docs/project-file.md`` §8): what the run uses when it is started,
    and the ``problems`` a run would refuse them for."""
    from . import run_modes, run_settings

    state, static, _step, _name = _run_settings_context(session_id)
    return {"settings": run_settings.table(state, snapshot_labels(static)), "sheet": run_settings.SHEET,
            "problems": run_modes.problems(*run_settings.payload_defaults(state), static)}


@router.get("/run-settings/problems")
def get_run_settings_problems(session_id: str = Query("default", alias="session_id")) -> dict:
    """The run modes of the project that a run would refuse, ``{problems: [{setting, reason}]}``. A project that is
    opened and a setting the screen saves are stored as they are; this says what is wrong with them."""
    from . import run_modes

    return {"problems": run_modes.session_problems(session_id)}


@router.get("/run-choices")
def get_run_choices(
    session_id: str = Query("default", alias="session_id"),
    solve: list[str] | None = Query(None, description="What to solve, exactly one; absent = what the project has on."),
    chosen: list[str] | None = Query(None, alias="with", description="Conditions of that solve, one for each; a single blank = none; absent = those the project has on."),
    pairs: bool = Query(False, description="Also name for each row what it does not go with, and why."),
) -> dict:
    """What a run can solve, the conditions of the one that is chosen, and why a row cannot be chosen. Changes nothing."""
    from . import run_choices

    return run_choices.listing(session_id, solve, None if chosen is None else [c for c in chosen if c], pairs=pairs)


@router.put("/run-settings")
def put_run_settings(payload: RunSettingsPayload) -> dict:
    """Write run settings into the project (validated; 400 names the valid input) and tell open browsers."""
    events_bus = use("events.events_bus")
    from . import run_settings

    state, static, step, name = _run_settings_context(payload.sessionId)
    labels = snapshot_labels(static)
    new_state = run_settings.apply(state, payload.values, labels=labels, step_hours=step, filename=name or None, model=static,
                                   reset=payload.reset)
    model_store.set_app_state(payload.sessionId, new_state)
    events_bus.publish(payload.sessionId, "session.appState", {"keys": sorted({*payload.values, *payload.reset})})
    return {"settings": run_settings.table(new_state, labels), "sheet": run_settings.SHEET}
