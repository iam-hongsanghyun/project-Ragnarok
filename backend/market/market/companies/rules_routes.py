"""``/api/market/rules/companies`` and ``/plan``: the rules of companies, what each asks for, and a choice as edits of the sheets. Nothing is written.

``/plan`` is one address for the sheet of the market and those of companies.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from . import rules_edit, rules_view

market_edit = use("rules.market_edit")
project_sheets = use("rules.project_sheets")

router = APIRouter(prefix="/api/market/rules", tags=["market"])

KIND = {"market": market_edit.market, "rule": rules_edit.rule, "values": rules_edit.values}


class CompaniesRequest(BaseModel):
    sessionId: str = "default"
    sheets: Tables | None = Field(None, description="Rows used in place of the project's: the actors, rules, values and rule documents as the screen has them now.")


class PlanRequest(BaseModel):
    sessionId: str = "default"
    kind: Literal["market", "rule", "values"] = Field(..., description="market: a name of RAGNAROK_SimMarket. rule: the rule of an actor or type. values: what that rule asks for.")
    choice: dict[str, Any] = Field(..., description="What is chosen; the fields are those of the columns.")


@router.post("/companies")
def get_companies(body: CompaniesRequest) -> dict[str, Any]:
    """The rules companies can decide by, those they do, and what is missing. Nothing is changed."""
    return rules_view.companies(project_sheets(body.sessionId) if body.sheets is None else body.sheets)


@router.post("/plan")
def plan(body: PlanRequest) -> dict[str, Any]:
    """A choice as the edits of its sheet (``ops`` for ``PATCH /api/session/sheet/{name}``), with each row before and after. Nothing is changed."""
    try:
        return KIND[body.kind](project_sheets(body.sessionId), body.choice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
