"""``/api/market/policies``: the policy sets with what holds for each project, and a choice as edits of their sheet. Nothing is written."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.session import model_store
from ..exchange import Tables
from ..market_clock import settings as run_settings
from . import edit, view

router = APIRouter(prefix="/api/market/policies", tags=["market"])

_SHEETS = "Rows used in place of the project's: the policies, projects, actors, finance, contracts, market, buses and plants as the screen has them now."


def _sheets(session: str, given: Tables | None) -> Tables:
    """The project's sheets without its series, which no policy is stated in; empty where there is no project yet."""
    return given if given is not None else model_store.load_full_model(session, static_only=True) or {}


class PoliciesRequest(BaseModel):
    sessionId: str = "default"
    policy: str = Field("", description="The set to show; blank = the first.")
    year: int | None = Field(None, description="Year of the decision; blank = the first year of the run settings.")
    look: dict[str, Any] | None = Field(None, description="A target not stated yet (instrument or block, applies_to, region): whom it would reach.")
    sheets: Tables | None = Field(None, description=_SHEETS)


class PlanRequest(BaseModel):
    sessionId: str = "default"
    kind: Literal["values", "switch", "move", "copy", "rename", "delete"] = Field(
        ..., description="values: state or remove instruments. switch: on or off. move: another target, region, years or what is left out, or (also) the same values there too. copy, rename, delete: the whole set.")
    choice: dict[str, Any] = Field(..., description="What is chosen; policy names the set.")
    sheets: Tables | None = Field(None, description=_SHEETS)


@router.post("")
def get_policies(body: PoliciesRequest) -> dict[str, Any]:
    """The instruments, the policy sets, and of one set its rows, what holds for each project and what is missing. Nothing is changed."""
    try:
        year = body.year if body.year is not None else run_settings.stored(model_store.get_app_state(body.sessionId)).get("fromYear")
        return view.policies(_sheets(body.sessionId, body.sheets), body.policy, year, body.look)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/plan")
def plan(body: PlanRequest) -> dict[str, Any]:
    """A choice as the edits of the sheet (``ops`` for ``PATCH /api/session/sheet/{name}``), with each row before and after. Nothing is changed."""
    try:
        return edit.KIND[body.kind](_sheets(body.sessionId, body.sheets), body.choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
