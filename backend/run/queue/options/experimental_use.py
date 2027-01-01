"""A run may use an experimental function only while the switch of its project is on: the check that the submission, the dry run and the worker share.

The switch is read from the app state that the run carries (the sheet ``RAGNAROK_AppState`` of its model), which the submission takes from the project.
A run without a project states none, so it is off. A stored run that is started again takes the switch of the open project first (:func:`with_switch_of`).
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.experimental import (
    SETTINGS_KEY,
    experimental_run_uses,
    function_refusal,
    load_experimental_config,
    parsed,
    run_refusal,
    switch_is_on,
)


def experimental_problem(model: dict[str, Any] | None, options: dict[str, Any] | None) -> str | None:
    """Why this run may not start: the experimental functions it uses, by name, and where the switch is. ``None`` when it may.

    Args:
        model: the complete model of the run, with the settings of its project.
        options: the complete options of the run: those it states and those of the project.
    """
    stated = dict(options or {})
    stated.pop("chainSettings", None)  # it acts only in a chain, which is an option of its own
    if stated.get("controlSwitchesApplied"):  # what the switches of the project took out of the run
        stated["controlSwitches"] = True
    uses = experimental_run_uses(stated, {})
    app_state = use("project_settings.app_state")
    if not uses or switch_is_on(app_state.from_rows((model or {}).get(app_state.SHEET) or [])):
        return None
    return run_refusal(uses)


def refuse_while_off(session_id: str, entry_id: str) -> None:
    """Refuse a solve that does not go through the queue (the actor market) while the switch of the project is off.

    Args:
        session_id: the session whose project holds the switch. One without a project has it off.
        entry_id: the function, by its ``id`` in the register. One that is confirmed is no longer there, and is never refused.

    Raises:
        HTTPException: 400 with the function and where the switch is.
    """
    registered = any(e.get("id") == entry_id for e in load_experimental_config()["entries"])
    if registered and not switch_is_on(use("session.model_store").get_app_state(session_id)):
        raise HTTPException(400, function_refusal(entry_id))


def with_switch_of(session_id: str, model: dict[str, Any] | None) -> dict[str, Any]:
    """The model of a stored run with the switch as the project of ``session_id`` has it now; every other setting stays that of the run."""
    app_state = use("project_settings.app_state")
    now = switch_is_on(use("session.model_store").get_app_state(session_id))
    state = app_state.from_rows((model or {}).get(app_state.SHEET) or [])
    settings = parsed(state.get(SETTINGS_KEY))
    settings = {**(settings if isinstance(settings, dict) else {}), "showExperimental": now}
    return {**(model or {}), app_state.SHEET: app_state.to_rows({**state, SETTINGS_KEY: json.dumps(settings)})}
