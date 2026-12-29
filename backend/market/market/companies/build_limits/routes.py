"""``/api/market/capacity-limits``: the limits on new capacity with the room used and left, and a choice as edits of their sheet. Nothing is written."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from . import edit, view

model_store = use("session.model_store")
run_settings = use("market_clock.settings")

router = APIRouter(prefix="/api/market/capacity-limits", tags=["market"])


def _sheets(session: str) -> Tables:
    """The project's sheets without its series, which no limit reads; empty where there is no project yet."""
    return model_store.load_full_model(session, static_only=True) or {}


class LimitsRequest(BaseModel):
    sessionId: str = "default"
    year: int | None = Field(None, description="Year whose room is shown; blank = the first year of the run settings.")


class LimitRequest(BaseModel):
    sessionId: str = "default"
    choice: dict[str, Any] = Field(..., description="kind (total, building or connection; needed), applies_to, bus or region and from_year name the row; mw (null removes it), to_year, source and queue (in_order or next_that_fits, of a yearly limit) are its values.")


@router.post("")
def get_limits(body: LimitsRequest) -> dict[str, Any]:
    """The rows of RAGNAROK_SimBuildLimits with what is wrong, and for each total the MW that stand, are being built and wait at the start of a run, and what is left."""
    try:
        year = body.year if body.year is not None else run_settings.stored(model_store.get_app_state(body.sessionId)).get("fromYear")
        return view.limits(_sheets(body.sessionId), year)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/plan")
def plan(body: LimitRequest) -> dict[str, Any]:
    """A limit as the edits of the sheet (``ops`` for ``PATCH /api/session/sheet/{name}``). Nothing is changed."""
    try:
        return edit.state(_sheets(body.sessionId), body.choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
