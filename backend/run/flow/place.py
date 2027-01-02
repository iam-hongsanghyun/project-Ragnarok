"""The place where the pages of a module edit a case: a copy of the project with the case on it, in a session of its own.

The pages read and write a session. For a case they get this one, so the same page and the same endpoints work on it and the project is not touched. ``collect``
finds what was edited since the copy was opened (or last collected) and puts it into the case; the copy goes when it is closed. A second copy, as it was at the start,
says what is an edit: so a change of the project in the meantime is not taken for one.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from backend.app.hook_registry.table import use

from . import boxes, modules
from . import cases as case_of
from .schema import FlowValidationError

model_store = use("session.model_store")
timeseries = use("session.timeseries")

PREFIX = model_store.PLACE_PREFIX
_DAY_SECONDS = 86400


def _start_of(place: str) -> str:
    return f"{place}-start"


def _is_place(place: str) -> None:
    """Raises:
        FlowValidationError: no such copy. Any other session is refused here, so no project can be taken for one.
    """
    if not place.startswith(PREFIX) or place.endswith("-start") or not model_store.has_model(place):
        raise FlowValidationError("The window of this case is not open on the server any more. Close it and open the case again.")


def _remove_old() -> None:
    """Copies that a browser left behind (it was closed with the window open)."""
    root = model_store.session_root()
    for entry in root.iterdir() if root.is_dir() else ():
        if entry.name.startswith(PREFIX) and time.time() - entry.stat().st_mtime > _DAY_SECONDS:
            model_store.clear(entry.name)


def _read(session_id: str) -> tuple[dict[str, Any], dict[str, str]]:
    return model_store.load_full_model(session_id) or {}, model_store.get_app_state(session_id) or {}


def open_case(session_id: str, flow: dict[str, Any], box_id: str | None, case_id: str) -> dict[str, Any]:
    """Make the copy.

    Returns:
        ``place`` (its session id), ``base`` (the rows that the differences of the case are seen against, by sheet: those of the project, or those the case keeps),
        ``settings`` (the run settings of the module in the case), and the ``problems`` and ``notes`` of the case.
    """
    _remove_old()
    box = boxes.module_box(flow, box_id)
    case = boxes.case_in(box, case_id)
    project, state = _read(session_id)
    if not project:
        raise FlowValidationError("No model is loaded in this session.")
    module = modules.named(box["module"], state)
    place = f"{PREFIX}{uuid.uuid4().hex[:12]}"
    done = case_of.on(module, project, case)
    try:
        model_store.copy_session(session_id, place)
        changed = {s: rows for s, rows in done.model.items() if rows is not project.get(s)}
        if series := {s: rows for s, rows in changed.items() if case_of.is_series(s)}:
            model_store.merge_series_sheets(place, series)
        if static := {s: rows for s, rows in changed.items() if s not in series}:
            model_store.merge_static_model(place, static)
        after = boxes.put_settings(state, case_of.setting_steps(case), project, who=case["name"])
        if after != state:
            model_store.set_app_state(place, after)
        model_store.copy_session(place, _start_of(place))
    except Exception:
        close(place)
        raise
    base = case_of.based(module, project, case)
    own = {*module.sheets, *module.columns, *module.row_words, *changed}
    now = boxes.settings_now(after, timeseries.snapshot_labels(project))
    return {
        "place": place, "base": {s: base.get(s) or [] for s in sorted(own) if not case_of.is_series(s)},
        "settings": {k: now.get(k) for k in module.settings}, "problems": done.problems, "notes": done.notes,
    }


def collect(session_id: str, flow: dict[str, Any], box_id: str | None, case_id: str, place: str, settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """The Flow with what was edited in the copy put into the case. ``settings``: run settings that the pages changed."""
    _is_place(place)
    box = boxes.module_box(flow, box_id)
    case = boxes.case_in(box, case_id)
    start, end = _read(_start_of(place)), _read(place)
    model = {s: start[0][s] if rows == start[0].get(s) else rows for s, rows in end[0].items()}
    out = boxes.folded(session_id, flow, box, case, start, (model, end[1]))
    after = boxes.put_settings(end[1], [(settings or {}, [])], model, who=case["name"])
    if settings:
        box = boxes.module_box(out, box["id"])
        out = boxes.folded(session_id, out, box, boxes.case_in(box, case["id"]), (model, end[1]), (model, after), list(settings))
    if after != end[1]:
        model_store.set_app_state(place, after)
    model_store.copy_session(place, _start_of(place))
    return out


def close(place: str) -> None:
    """Remove the copy. Nothing that was not collected stays."""
    if place.startswith(PREFIX):
        model_store.clear(place)
        model_store.clear(_start_of(place))
