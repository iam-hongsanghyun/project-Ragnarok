"""``/api/market/rules``: the rules of the market and of its companies, what each asks for, and a choice as edits of the sheets. Nothing is written."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.session import model_store
from ..exchange import Tables
from . import edit, view

router = APIRouter(prefix="/api/market/rules", tags=["market"])


def _sheets(session: str) -> Tables:
    """The project's sheets without its series, none of which a rule is stated in; empty where there is no project yet."""
    return model_store.load_full_model(session, static_only=True) or {}


class CompaniesRequest(BaseModel):
    sessionId: str = "default"
    sheets: Tables | None = Field(None, description="Rows used in place of the project's: the actors, rules, values and rule documents as the screen has them now.")


class PlanRequest(BaseModel):
    sessionId: str = "default"
    kind: Literal["market", "rule", "values"] = Field(..., description="market: a name of RAGNAROK_SimMarket. rule: the rule of an actor or type. values: what that rule asks for.")
    choice: dict[str, Any] = Field(..., description="What is chosen; the fields are those of the columns.")


@router.get("")
def get_market(session_id: str = "default") -> dict[str, Any]:
    """Every name the market's rules may have, with its choices, and what the project states."""
    return view.market(_sheets(session_id))


@router.post("/companies")
def get_companies(body: CompaniesRequest) -> dict[str, Any]:
    """The rules companies can decide by, those they do, and what is missing. Nothing is changed."""
    return view.companies(_sheets(body.sessionId) if body.sheets is None else body.sheets)


@router.post("/plan")
def plan(body: PlanRequest) -> dict[str, Any]:
    """A choice as the edits of its sheet (``ops`` for ``PATCH /api/session/sheet/{name}``), with each row before and after. Nothing is changed."""
    try:
        return edit.KIND[body.kind](_sheets(body.sessionId), body.choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
