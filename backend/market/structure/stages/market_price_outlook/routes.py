"""``POST /api/market/price-outlook`` - the price a yearly decision can expect from costs and the market structure. Nothing is written."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_clock.calendar import year_sheets
from ..market_clock.settings import stored
from ..market_clock.state import opening
from .ahead import OutlookFound, look_ahead
from .figures import figures
from .remarks import remarks

model_store = use("session.model_store")
refuse_while_off = use("options.refuse_while_off")
refuse_unknown_tables = use("exchange.refuse_unknown_tables")
refuse_unknown_set = use("support.refuse_unknown_set")
ExchangeError = use("exchange.ExchangeError")
run_part = use("exchange.run_part")
finance = use("project_finance.run")
PROJECTS = use("project_finance.PROJECTS")

router = APIRouter(prefix="/api/market/price-outlook", tags=["market"])


class OutlookRequest(BaseModel):
    sessionId: str = "default"
    year: int = Field(..., description="Year of the decision: its plants, and its snapshots and series.")
    years: list[int] = Field([], description="Years whose price is wanted. Empty = the start-up years of the projects that need a price, or the year of the decision when none does.")
    policy: str | None = Field(None, description="Name in RAGNAROK_SimPolicies; empty text = none. Left out = the policy of the market settings.")
    hourly: bool = Field(False, description="Give the price of each snapshot too.")
    tables: Tables = Field({}, description="Tables used instead of the sheets of the same name, to try values without saving them, such as RAGNAROK_SimOutlookDays.")


def _projects(tables: Tables, step: Row, found: OutlookFound) -> tuple[list[Row], list[str]]:
    """Needed and expected price of each project as its companies would see them, and why there are none."""
    if left := [str(y) for y in found.needed if y not in found.fleets]:
        return [], [f"projects: they begin to sell in {', '.join(left)} too, which was not asked for, so their expected price is not given"]
    if not found.needed:
        return [], []
    now = tables | found.tables | {"step": [*found.tables["step"], step]}
    try:
        seen = run_part("project_finance", finance, now, step)["seen"]
    except ExchangeError as exc:
        return [], [f"finance: {exc}"]
    out: dict[tuple[str, str], Row] = {}
    for r in seen:
        if r["name"] in ("needed_price", "expected_price", "buildable_mw"):
            row = out.setdefault((r["item"], r["actor"]), {"project": r["item"], "actor": r["actor"], "start_year": r["time"]})
            row[r["name"]] = r["value"]
    return list(out.values()), []


@router.post("")
def price_outlook(req: OutlookRequest) -> dict[str, Any]:
    """Dispatch the years ahead at cost and give prices, who sets them, what each technology sells, and what the projects can expect."""
    refuse_while_off(req.sessionId, "actor-market-stages")
    begun = time.perf_counter()
    model = model_store.load_full_model(req.sessionId) or {}
    if not model and not req.tables:
        raise HTTPException(409, f"No model in session {req.sessionId!r}.")
    sheets: Tables = {k: v for k, v in model.items() if isinstance(v, list) and v} | req.tables
    try:
        refuse_unknown_tables(req.tables, model)
        settings = stored(model_store.get_app_state(req.sessionId))
        tables = year_sheets(sheets, req.year, settings.get("seriesYear"))
        tables |= {k: v for k, v in opening(tables)["tables"].items() if k not in req.tables}
        policy = settings.get("policy") if req.policy is None else req.policy or None
        refuse_unknown_set(sheets, policy)
        labels = [str(r["snapshot"]) for r in tables["snapshots"]]
        step: Row = {"step": 1, "stage": "LT", "start": labels[0], "end": labels[-1], "run": "outlook", "policy": policy, "seed": 0, "weight": 1.0}
        found = look_ahead(tables, step, req.years)
        if not found.fleets and not req.years:
            found = look_ahead(tables, step, [req.year])
        projects, notes = _projects(tables, step, found) if tables.get(PROJECTS) else ([], [])
        return {"decided": req.year, "policy": policy or "", "years": figures(tables, found, hourly=req.hourly), "projects": projects,
                "notes": remarks(tables, found) + notes, "seconds": round(time.perf_counter() - begun, 3)}
    except ValueError as exc:  # a missing or unfitting value: the text names table, row and column
        raise HTTPException(422, str(exc)) from exc
