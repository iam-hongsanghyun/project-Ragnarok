"""Outages and maintenance by part of the system (:mod:`backend.app.outages.view`). They stand here and not in ``app/outages``, because the engine imports
that folder and a session imports the engine: a route there would close an import cycle.

* ``GET  /api/outages`` - the assets of each part (or of ``part``), what can be set for each, its values and dates, and the settings that act on it.
* ``POST /api/outages`` - outage and maintenance columns of assets of one part (``apply: false`` only checks).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use
from backend.app.session.loaded import SessionBody

parts = use("outages_app.parts")
view = use("outages_app.view")
model_store = use("session.model_store")
loaded_model = use("session.loaded_model")

router = APIRouter(tags=["outages"])


class OutagesBody(SessionBody):
    """``rows``: ``{component, name, <column>: value}``; a column that is not named stays, null clears it."""

    part: str
    rows: list[dict[str, Any]]
    apply: bool = True


def _seen(session_id: str, model: dict[str, Any], part: str | None) -> dict[str, Any]:
    settings = parts.reader("settings")
    try:
        return view.seen(model, settings(model_store.get_app_state(session_id)) if settings else [], part)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Outages: {exc}") from None


@router.get("/api/outages")
def outages_get(session_id: str = "default", part: str | None = None) -> dict[str, Any]:
    return _seen(session_id, loaded_model(session_id, name_session=True), part)


@router.post("/api/outages")
def outages_set(body: OutagesBody) -> dict[str, Any]:
    model = loaded_model(body.sessionId, name_session=True)
    try:
        sheets = view.write(model, body.part, body.rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Outages: {exc}") from None
    if sheets and body.apply:
        model_store.merge_static_model(body.sessionId, sheets)
    return {**_seen(body.sessionId, {**model, **sheets}, body.part), "applied": body.apply}
