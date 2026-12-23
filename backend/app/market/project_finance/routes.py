"""``/api/market/project-finance`` - the finance of one candidate project, and policies side by side. Nothing is written."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...core.session import model_store
from ..exchange import Tables, is_blank
from .inputs import PROJECTS
from .project import compare, describe

router = APIRouter(prefix="/api/market/project-finance", tags=["market"])

_PROFILES = "generators-p_max_pu"
_ALL_ROWS = 10_000_000


class _Request(BaseModel):
    sessionId: str = "default"
    year: int = Field(..., description="Year of the decision.")
    actor: str | None = Field(None, description="Who would build it; needed when more than one may.")
    tables: Tables = Field({}, description="Tables used instead of the sheets of the same name, to try values without saving them.")


class FinanceRequest(_Request):
    project: str
    policy: str = Field("", description="Name in RAGNAROK_SimPolicies; blank = none.")
    mw: float | None = Field(None, gt=0, description="Size; blank = max_mw. It matters for contracts of a stated quantity.")


class CompareRequest(_Request):
    projects: list[str] = Field([], description="Blank = all.")
    policies: list[str] = Field([], description="Blank = all.")


def _tables(req: _Request) -> Tables:
    """The sheets of the working model, with the given tables in their place."""
    model = model_store.load_full_model(req.sessionId, static_only=True) or {}
    tables: Tables = {**model, **req.tables}
    if not tables.get(PROJECTS):
        raise HTTPException(422, f"The model has no {PROJECTS}. Add the candidate projects first.")
    if _PROFILES not in tables and any(not is_blank(p.get("availability_like")) for p in tables[PROJECTS]):
        page = model_store.get_sheet_page(req.sessionId, _PROFILES, 0, _ALL_ROWS) or {}
        tables[_PROFILES] = [dict(r) for r in page.get("rows") or []]
    return tables


def _answer(work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return work()
    except ValueError as exc:  # a missing or unfitting value: the text names table, row and column
        raise HTTPException(422, str(exc)) from exc


@router.post("")
def project_finance(req: FinanceRequest) -> dict[str, Any]:
    """Needed price, WACC, loan and yearly cash flow of one project under one policy."""
    tables = _tables(req)
    return _answer(lambda: describe(tables, req.project, req.year, req.policy, req.actor, req.mw))


@router.post("/compare")
def compare_policies(req: CompareRequest) -> dict[str, Any]:
    """Each policy against no policy: the items each instrument moves, and what that does to WACC and needed price."""
    tables = _tables(req)
    return _answer(lambda: compare(tables, req.projects, req.policies, req.year, req.actor))
