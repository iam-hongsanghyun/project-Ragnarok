"""``/api/market/policies``: the policy sets with what holds for each project, and a choice as edits of their sheet. Nothing is written."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.session import model_store
from backend.app.exchange import Tables
from backend.structure.stages.market_clock import settings as run_settings
from ..policy_choice import describe
from backend.market.companies.project_finance.routes import tables_of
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
    kind: Literal["values", "switch", "move", "copy", "rename", "delete", "rules", "order", "pair", "limit"] = Field(
        ..., description="rules: how a policy applies and how its limit is shared out, or the most policies of a project. order: which automatic one goes first. pair: whether two go together. limit: of a year. values: state or remove instruments. switch: on or off. move: another target, region, years or what is left out, or (also) the same values there too. copy, rename, delete: the whole set.")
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


class OptionsRequest(BaseModel):
    sessionId: str = "default"
    project: str = Field(..., description="Name in RAGNAROK_SimProjects.")
    policy: str = Field(..., description="The policy set.")
    year: int | None = Field(None, description="Year of the decision; blank = the first year of the run settings.")
    actor: str | None = Field(None, description="Who would build it; needed when more than one may.")
    mw: float | None = Field(None, gt=0, description="Size; blank = max_mw.")
    sheets: Tables = Field({}, description="Sheets used in place of the project's of the same name.")


@router.post("/options")
def policy_options(body: OptionsRequest) -> dict[str, Any]:
    """Every combination of policies a project may have, with its needed price, equity profit and loan terms. Nothing is changed."""
    try:
        year = body.year if body.year is not None else run_settings.stored(model_store.get_app_state(body.sessionId)).get("fromYear")
        if year is None:
            raise ValueError("year: state the year of the decision; the run settings have no first year")
        return describe(tables_of(body.sessionId, body.sheets), body.project, year, body.policy, body.actor, body.mw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/plan")
def plan(body: PlanRequest) -> dict[str, Any]:
    """A choice as the edits of the sheet (``ops`` for ``PATCH /api/session/sheet/{name}``), with each row before and after. ``also``: the same for other sheets of the set. Nothing is changed."""
    try:
        return edit.KIND[body.kind](_sheets(body.sessionId, body.sheets), body.choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
