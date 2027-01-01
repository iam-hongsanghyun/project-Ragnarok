"""An experimental function may be used only while the switch of its project is on: the check of a run that the submission, the dry run and the worker share,
and the check of a request (:func:`refuse_route`) that every route of the app goes through.

The switch is read from the app state that the run carries (the sheet ``RAGNAROK_AppState`` of its model), which the submission takes from the project.
A run without a project states none, so it is off. A stored run that is started again takes the switch of the open project first (:func:`with_switch_of`).
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, Request

from backend.app.hook_registry.table import use
from backend.experimental import (
    SETTINGS_KEY,
    entry_for_route,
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
        model: the complete model of the run, with the settings of its project. A sheet of an experimental function that has rows counts as used.
        options: the complete options of the run: those it states and those of the project.
    """
    stated = dict(options or {})
    stated.pop("chainSettings", None)  # it acts only in a chain, which is an option of its own
    if stated.get("controlSwitchesApplied"):  # what the switches of the project took out of the run
        stated["controlSwitches"] = True
    uses = experimental_run_uses(stated, {}, model)
    app_state = use("project_settings.app_state")
    if not uses or switch_is_on(app_state.from_rows((model or {}).get(app_state.SHEET) or [])):
        return None
    return run_refusal(uses)


def refuse_while_off(session_id: str, entry_id: str) -> None:
    """Refuse the use of a function while the switch of the project is off: of a route (:func:`refuse_route`), or of a stored market run that is continued.

    Args:
        session_id: the session whose project holds the switch. One without a project has it off.
        entry_id: the function, by its ``id`` in the register. One that is confirmed is no longer there, and is never refused.

    Raises:
        HTTPException: 400 with the function and where the switch is.
    """
    if not any(e.get("id") == entry_id for e in load_experimental_config()["entries"]):
        return
    state = use("session.model_store").get_app_state(session_id)
    if not switch_is_on(state):
        raise HTTPException(400, function_refusal(entry_id) + (" No project is open yet to hold this switch: open or start a model first." if state is None else ""))


async def _session_of(request: Request) -> str:
    """The session a request works on: the one its body, form or query names, else the header ``X-Ragnarok-Session``, else the address, else the default.

    The ``sid`` in the address of the climate risk routes may be a portfolio of its own, so the header goes before it, and so does what its body holds.
    """
    own = request.path_params.get("sid")
    said: Any = request.query_params.get("session_id") or request.query_params.get("sessionId")
    kind = request.headers.get("content-type", "")
    if not said and own is None and kind.startswith(("multipart/", "application/x-www-form-urlencoded")):
        said = (await request.form()).get("sessionId")
    elif not said and own is None and await request.body():
        try:
            body = await request.json()
        except ValueError:  # the route itself says what is wrong with it
            body = None
        said = body.get("sessionId") if isinstance(body, dict) else None
    return str(said or request.headers.get("x-ragnarok-session") or own or "default")


async def refuse_route(request: Request) -> None:
    """Refuse a request to a route of an experimental function while the switch of the project is off. A dependency of the whole app.

    The routes stand in the register (``routes``: method and address). Reading, listings, previews, stopping a run and everything that is not in the register pass.

    Raises:
        HTTPException: 400 with the function and where the switch is.
    """
    address = getattr(request.scope.get("route"), "path", "")
    entry = entry_for_route(request.method, address)
    if entry is not None:
        refuse_while_off(await _session_of(request), str(entry["id"]))


def with_switch_of(session_id: str, model: dict[str, Any] | None) -> dict[str, Any]:
    """The model of a stored run with the switch as the project of ``session_id`` has it now; every other setting stays that of the run."""
    app_state = use("project_settings.app_state")
    now = switch_is_on(use("session.model_store").get_app_state(session_id))
    state = app_state.from_rows((model or {}).get(app_state.SHEET) or [])
    settings = parsed(state.get(SETTINGS_KEY))
    settings = {**(settings if isinstance(settings, dict) else {}), "showExperimental": now}
    return {**(model or {}), app_state.SHEET: app_state.to_rows({**state, SETTINGS_KEY: json.dumps(settings)})}
