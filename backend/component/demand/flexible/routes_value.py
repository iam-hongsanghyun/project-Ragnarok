"""``/api/procurement/flexibility``: the value of the flexible demand of a stored run, for its buyer and for the system
(:mod:`backend.component.demand.flexible.flexibility`).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from . import flexibility

run_currency = use("utils.currency")
stored_run = use("stored_run.stored_run")

router = APIRouter(prefix="/api/procurement", tags=["procurement"])


class FlexibilityRequest(BaseModel):
    run: str = Field(..., description="Stored run that gives the prices, the loads and the flexible demand resources.")
    loads: list[str] = Field([], description="Loads and serve resources the buyer pays for; empty = those with flexible demand.")
    contract: dict[str, Any] | None = Field(None, description="Not used any more: a contract is an offer of the purchases of a site (Market > Procurement). Anything in it is refused.")
    compareRun: str = Field("", description="The same run with the other choice of flexDemandFixed. With it the answer also has the value to the system.")
    includeSeries: bool = True


@router.post("/flexibility")
def flexibility_value(req: FlexibilityRequest) -> dict[str, Any]:
    """What the flexible demand of a run saves its buyer, at one price and at the price of each bus, and the system."""
    bundle = stored_run._bundle(req.run)
    if given := [k for k, v in (req.contract or {}).items() if v not in (None, "")]:
        raise HTTPException(422, f"contract ({', '.join(given)}) is not used here any more. Enter the contract as an offer of a site in Market > Procurement (sheet RAGNAROK_BuyOffers), "
                                 "and its hourly matching as a target of the site (RAGNAROK_BuyTargets).")
    try:
        other = stored_run._bundle(req.compareRun) if req.compareRun else None
        system = flexibility.system_value(bundle, other) if other else None
        out = flexibility.value_of_flexibility(bundle, loads=req.loads)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if other:
        out["notes"] += flexibility.system_notes(bundle, other)
    if not req.includeSeries:
        out.pop("series")
    return {"run": req.run, "currency": run_currency.of_run(bundle.get("options")), "system": system, **out}
