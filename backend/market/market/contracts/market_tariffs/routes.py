"""``/api/market/tariffs``: grid finance, tariffs that follow cost and refunds, and an edit of their sheets. Nothing is written."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from ..market_contracts import edit
from . import view

model_store = use("session.model_store")
run_settings = use("market_clock.settings")

router = APIRouter(prefix="/api/market/tariffs", tags=["market"])

_SHEETS = "Rows used in place of the project's sheets of the same name, as the screen has them now."


class TariffsRequest(BaseModel):
    sessionId: str = "default"
    year: int | None = Field(None, description="Year the finance of the grid is checked for; blank = the first year of the run settings.")
    policy: str | None = Field(None, description="Policy set; blank = none, null = that of the run settings.")
    sheets: Tables = Field({}, description=_SHEETS)


class PlanRequest(BaseModel):
    sessionId: str = "default"
    kind: Literal["state", "remove"] = Field(..., description="state: cells of a row, new or there already. remove: a row.")
    choice: dict[str, Any] = Field(..., description="state: sheet, values, row (blank = the row with the same key, or a new one). remove: sheet, row.")
    sheets: Tables = Field({}, description=_SHEETS)


def _tables(session: str, given: Tables) -> Tables:
    return {**(model_store.load_full_model(session, static_only=True) or {}), **given}


@router.post("")
def get_tariffs(body: TariffsRequest) -> dict[str, Any]:
    """The sheets with the meaning of their columns, their rows with what is wrong in each, and what is missing for a run."""
    try:
        stored = run_settings.stored(model_store.get_app_state(body.sessionId))
        policy = body.policy if body.policy is not None else str(stored.get("policy") or "")
        return view.tariffs(_tables(body.sessionId, body.sheets), body.year if body.year is not None else stored.get("fromYear"), policy)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/plan")
def plan(body: PlanRequest) -> dict[str, Any]:
    """An edit as the operations on the sheet (``ops`` for ``PATCH /api/session/sheet/{name}``), with each row before and after. Nothing is changed."""
    try:
        return {"state": edit.state, "remove": edit.remove}[body.kind](_tables(body.sessionId, body.sheets), body.choice, view.FORMS)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
