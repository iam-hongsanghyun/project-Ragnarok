"""``/api/market/baseline`` - what an optimiser would decide, and the three ways side by side. Nothing is written."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.exchange import Tables
from backend.app.hook_registry.table import use

from .compare import compare
from .inputs import SETTINGS, settings_of
from .results import Stored
from .side_by_side import compare_runs
from .solve import Task, check_hours
from .ways import decide_all, decide_year, decisions

model_store = use("session.model_store")
refuse_while_off = use("options.refuse_while_off")
ExchangeError = use("exchange.ExchangeError")
refuse_unknown_tables = use("exchange.refuse_unknown_tables")
refuse_unknown_set = use("support.refuse_unknown_set")

router = APIRouter(prefix="/api/market/baseline", tags=["market"])


class DecideRequest(BaseModel):
    sessionId: str = "default"
    way: Literal["whole", "yearly"] = Field(..., description="whole: all years to last_year at once; yearly: the decisions of one year with what is known then.")
    year: int = Field(..., description="Year of the decision; for whole the first year.")
    policy: str = Field("", description="Name in RAGNAROK_SimPolicies; blank = none.")
    allHours: bool = Field(False, description="Run the result through all hours too, and give the difference to the stated periods.")
    tables: Tables = Field({}, description="Tables used instead of the sheets of the same name, to try values without saving them.")


class CompareRequest(BaseModel):
    whole: str = Field("", description="Stored run of the optimisation of all years.")
    yearly: str = Field("", description="Stored run of the optimisation made again every year.")
    actors: str = Field("", description="Stored run of the actors.")


class SideBySideRequest(BaseModel):
    runs: list[str] = Field(..., description="Stored runs, two or more, in the order in which they are shown.")


def _answer(work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return work()
    except ValueError as exc:  # a missing or unfitting value: the text names table, row and column
        raise HTTPException(422, str(exc)) from exc


@router.post("/decide")
def decide(req: DecideRequest) -> dict[str, Any]:
    """What an optimiser decides from the working model: builds, closures and wider lines with their reason, and what it expects of each year."""
    refuse_while_off(req.sessionId, "actor-market-stages")
    model = model_store.load_full_model(req.sessionId) or {}
    _answer(lambda: refuse_unknown_tables(req.tables, model) or {})
    tables: Tables = {**model, **req.tables}
    _answer(lambda: refuse_unknown_set(tables, req.policy) or {})
    if not tables.get(SETTINGS):
        raise HTTPException(422, f"The model has no {SETTINGS}. State the settings of the baselines first.")

    def work() -> dict[str, Any]:
        step = {"step": "1", "stage": "LT", "start": f"{req.year}-01-01", "end": f"{req.year}-12-31", "run": "", "policy": req.policy, "seed": 0}
        if (last := settings_of(tables).whole("last_year", 1)) < req.year:
            raise ExchangeError(f"year: {req.year} is after last_year of {SETTINGS}, which is {last}, so nothing is decided")
        if req.way == "whole":
            answer = decide_all(tables, req.year, req.policy)
            answers, rows = {req.year: answer}, []
            for year in answer.years:
                rows += [{**r, "decided_year": year} for r in decisions(tables, step, answer.choice, answers, year)]
        else:
            choice, answers = decide_year(tables, req.year, req.policy)
            rows = [{**r, "decided_year": req.year} for r in (decisions(tables, step, choice, answers, req.year) if answers else [])]
        checked: dict[int, Any] = {}
        for answer in answers.values() if req.allHours else ():
            checked |= check_hours(Task(tables, req.year, sorted(answer.years), req.policy, answer.rate), answer)
        return {"way": req.way, "year": req.year, "policy": req.policy, "decisions": [{k: v for k, v in r.items() if k != "step"} for r in rows],
                "years": {y: f for a in answers.values() for y, f in a.years.items()}, "all_hours": checked,
                "notes": list(dict.fromkeys(n for a in answers.values() for n in a.notes))}

    return _answer(work)


@router.post("/compare")
def compare_ways(req: CompareRequest) -> dict[str, Any]:
    """Two or three stored runs by year: capacity, generation, emissions, cost without transfers, prices, curtailment, shortage, payments, and the differences."""
    return _answer(lambda: compare({way: Stored(run) for way, run in (("whole", req.whole), ("yearly", req.yearly), ("actors", req.actors)) if run}))


@router.post("/side-by-side")
def side_by_side(req: SideBySideRequest) -> dict[str, Any]:
    """Any stored runs over the years all of them finished: cost, price, emissions, capacity by carrier, and needed and expected price of each project."""
    return _answer(lambda: compare_runs(req.runs))
