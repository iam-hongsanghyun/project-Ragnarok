"""The settings a project holds, read and written through its session (``docs/project-file.md``)::

    GET    /api/session/app-state        -> {state: {key: value} | null}
    PUT    /api/session/app-state        -> {state: {key: value}} (every app setting of the project)
    GET    /api/session/run-settings     -> {settings: [{setting, value, unit, default, choices, description}]}
    PUT    /api/session/run-settings     -> the same, after writing {values: {setting: value}, reset: [setting]}
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ..session import model_store

router = APIRouter(prefix="/api/session", tags=["session"])


class AppStatePayload(BaseModel):
    """Body for ``PUT /api/session/app-state``.

    ``state`` maps a setting key to its value, verbatim (the browser's ``localStorage`` strings).
    ``replace`` (default) stores exactly this set; ``replace=false`` merges these keys in, and a
    ``null`` value removes that key. ``source`` names the writer: anything but ``"browser"`` (an
    agent, a script) also tells open browsers to re-apply the project's settings.
    """

    state: dict[str, str | None]
    replace: bool = True
    sessionId: str = "default"
    source: str = "browser"


@router.get("/app-state")
def get_app_state(session_id: str = Query("default", alias="session_id")) -> dict:
    """Every app setting the project holds (``docs/project-file.md`` §5); ``state`` is ``null`` with no project."""
    return {"state": model_store.get_app_state(session_id)}


@router.put("/app-state")
def put_app_state(payload: AppStatePayload) -> dict:
    """Store the project's app settings (see :class:`AppStatePayload`). 409 when no project is loaded."""
    state = model_store.set_app_state(payload.sessionId, payload.state, replace=payload.replace)  # type: ignore[arg-type]
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    if payload.source != "browser":
        from ..events import events_bus

        events_bus.publish(payload.sessionId, "session.appState", {"keys": sorted(payload.state)})
    return {"state": state}


class RunSettingsPayload(BaseModel):
    """Body for ``PUT /api/session/run-settings``: ``values`` maps a setting (see ``GET``) to its value; ``null``
    leaves a setting as it is. ``reset`` lists settings to put back to blank or their default (the window to every
    snapshot). Open browsers re-apply the project's settings."""

    values: dict[str, Any] = {}
    reset: list[str] = []
    sessionId: str = "default"


def _run_settings_context(session_id: str) -> tuple[dict[str, str], dict[str, Any], float, str]:
    from . import run_modes, run_settings

    state = model_store.get_app_state(session_id)
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    static = run_modes.session_model(session_id)
    meta = model_store.get_meta(session_id) or {}
    return state, static, run_settings.step_hours_of(static), str(meta.get("filename") or "")


@router.get("/run-settings")
def get_run_settings(session_id: str = Query("default", alias="session_id")) -> dict:
    """The project's run settings as one table (``docs/project-file.md`` §8): what the run uses when it is started,
    and the ``problems`` a run would refuse them for."""
    from . import run_modes, run_settings

    state, static, _step, _name = _run_settings_context(session_id)
    return {"settings": run_settings.table(state, run_settings.snapshot_labels(static)), "sheet": run_settings.SHEET,
            "problems": run_modes.problems(*run_settings.payload_defaults(state), static)}


@router.get("/run-settings/problems")
def get_run_settings_problems(session_id: str = Query("default", alias="session_id")) -> dict:
    """The run modes of the project that a run would refuse, ``{problems: [{setting, reason}]}``. A project that is
    opened and a setting the screen saves are stored as they are; this says what is wrong with them."""
    from . import run_modes

    return {"problems": run_modes.session_problems(session_id)}


@router.put("/run-settings")
def put_run_settings(payload: RunSettingsPayload) -> dict:
    """Write run settings into the project (validated; 400 names the valid input) and tell open browsers."""
    from ..events import events_bus
    from . import run_settings

    state, static, step, name = _run_settings_context(payload.sessionId)
    labels = run_settings.snapshot_labels(static)
    new_state = run_settings.apply(state, payload.values, labels=labels, step_hours=step, filename=name or None, model=static,
                                   reset=payload.reset)
    model_store.set_app_state(payload.sessionId, new_state)
    if payload.values.get("backend") == "mago":
        from backend.mago import market_sheets

        market_sheets.ensure(payload.sessionId)
    events_bus.publish(payload.sessionId, "session.appState", {"keys": sorted({*payload.values, *payload.reset})})
    return {"settings": run_settings.table(new_state, labels), "sheet": run_settings.SHEET}
