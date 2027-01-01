"""``/api/market/project-finance`` - the finance of one candidate project, and policies side by side, and the formulas behind it. Nothing is written."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from .inputs import PROJECTS
from .project import compare, describe

model_store = use("session.model_store")
refuse_unknown_tables = use("exchange.refuse_unknown_tables")
run_settings = use("market_clock.settings")
is_blank = use("exchange.is_blank")
registry = use("finance.registry")

router = APIRouter(prefix="/api/market/project-finance", tags=["market"])

_PROFILES = "generators-p_max_pu"
_ALL_ROWS = 10_000_000


class _Request(BaseModel):
    sessionId: str = "default"
    year: int | None = Field(None, description="Year of the decision; blank = the first year of the run settings.")
    actor: str | None = Field(None, description="Who would build it; needed when more than one may.")
    tables: Tables = Field({}, description="Tables used instead of the sheets of the same name, to try values without saving them.")


class FinanceRequest(_Request):
    project: str
    policy: str = Field("", description="Name in RAGNAROK_SimPolicies; blank = none.")
    mw: float | None = Field(None, gt=0, description="Size; blank = max_mw. It matters for contracts of a stated quantity.")


class CompareRequest(_Request):
    projects: list[str] = Field([], description="Blank = all.")
    policies: list[str] = Field([], description="Blank = all.")
    against: str = Field("", description="The policy to compare with; blank = no policy.")


def _tables(req: _Request) -> Tables:
    return tables_of(req.sessionId, req.tables)


def tables_of(session: str, given: Tables) -> Tables:
    """The sheets of the working model, with the given tables in their place."""
    model = model_store.load_full_model(session, static_only=True) or {}
    _answer(lambda: refuse_unknown_tables(given, model) or {})
    tables: Tables = {**model, **given}
    if not tables.get(PROJECTS):
        raise HTTPException(422, f"The model has no {PROJECTS}. Add the candidate projects first.")
    if _PROFILES not in tables and any(not is_blank(p.get("availability_like")) for p in tables[PROJECTS]):
        page = model_store.get_sheet_page(session, _PROFILES, 0, _ALL_ROWS) or {}
        tables[_PROFILES] = [dict(r) for r in page.get("rows") or []]
    return tables


def _answer(work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return work()
    except ValueError as exc:  # a missing or unfitting value: the text names table, row and column
        raise HTTPException(422, str(exc)) from exc


def _year(req: _Request) -> int:
    year = req.year if req.year is not None else run_settings.stored(model_store.get_app_state(req.sessionId)).get("fromYear")
    if year is None:
        raise HTTPException(422, "year: state the year of the decision; the run settings have no first year")
    return int(year)


@router.post("")
def project_finance(req: FinanceRequest) -> dict[str, Any]:
    """Needed price, WACC, loan and yearly cash flow of one project under one policy."""
    tables = _tables(req)
    year = _year(req)
    return _answer(lambda: describe(tables, req.project, year, req.policy, req.actor, req.mw))


@router.post("/compare")
def compare_policies(req: CompareRequest) -> dict[str, Any]:
    """Each policy against no policy, or against another one: the items each instrument moves, and what that does to WACC and needed price."""
    tables = _tables(req)
    year = _year(req)
    return _answer(lambda: compare(tables, req.projects, req.policies, year, req.actor, req.against))


@router.get("/formulas")
def finance_formulas(ids: str = Query("", description="Names of formulas, with commas; blank = all.")) -> dict[str, Any]:
    """The formulas of the finance part: meaning, kind, symbols and references, with what was seen of each reference."""
    return _answer(lambda: registry([i.strip() for i in ids.split(",") if i.strip()]))
