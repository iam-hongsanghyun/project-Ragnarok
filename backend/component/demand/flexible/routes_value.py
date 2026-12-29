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


class FlexContract(BaseModel):
    strike: float | None = Field(None, description="Price of the contract, currency/MWh; required for a size above 0.")
    mw: float | None = Field(None, description="Its size, MW; null or 0 = no contract.")
    generator: str = Field("", description="Generator of the run whose available output it follows; blank = the same output in every hour.")
    excessShare: float | None = Field(None, description="Share of the price paid for output beyond the own use, 0 to 1; required for a size above 0.")
    unmatchedPrice: float | None = Field(None, description="Price of each MWh that own output does not cover in its hour, currency/MWh; null = no matching.")


class FlexibilityRequest(BaseModel):
    run: str = Field(..., description="Stored run that gives the prices, the loads and the flexible demand resources.")
    loads: list[str] = Field([], description="Loads and serve resources the buyer pays for; empty = those with flexible demand.")
    contract: FlexContract = FlexContract()
    compareRun: str = Field("", description="The same run with the other choice of flexDemandFixed. With it the answer also has the value to the system.")
    includeSeries: bool = True


@router.post("/flexibility")
def flexibility_value(req: FlexibilityRequest) -> dict[str, Any]:
    """What the flexible demand of a run saves its buyer, at one price and at the price of each bus, and the system."""
    bundle = stored_run._bundle(req.run)
    c = req.contract
    try:
        other = stored_run._bundle(req.compareRun) if req.compareRun else None
        system = flexibility.system_value(bundle, other) if other else None
        out = flexibility.value_of_flexibility(bundle, loads=req.loads, contract=flexibility.Contract(
            strike=c.strike, mw=c.mw, generator=c.generator, excess_share=c.excessShare, unmatched_price=c.unmatchedPrice))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if other:
        out["notes"] += flexibility.system_notes(bundle, other)
    if not req.includeSeries:
        out.pop("series")
    return {"run": req.run, "currency": run_currency.of_run(bundle.get("options")), "system": system, **out}
