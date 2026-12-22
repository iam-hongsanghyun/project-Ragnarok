"""``/api/procurement/*`` — power procurement portfolio optimizer (PP2).

A stateless endpoint over the CVaR-constrained instrument-mix optimizer
(:mod:`backend.app.studies.procurement`). The browser posts the price series it already
holds (a completed run's system price, or an imported market-price series), a
contract volume, and a menu of hedging instruments; the server bootstraps price
scenarios and returns the optimal mix plus the cost-vs-risk efficient frontier.

``/api/procurement/flexibility`` prices the flexible demand of a stored run for its buyer and for the system
(:mod:`backend.app.studies.procurement.flexibility`).

Not tied to the solve path — procurement is a decision *on top of* prices, not
another optimisation of the network — which is why it is its own use-case
surface, not a solve-time option.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...results.stored_run import stored_run
from . import flexibility, generate_scenarios, optimize_portfolio

router = APIRouter(prefix="/api/procurement", tags=["procurement"])


class StressCase(BaseModel):
    label: str = ""
    multiplier: float = 1.0


class PpaInstrument(BaseModel):
    enabled: bool = False
    strike: float = 0.0
    maxMw: float = 0.0
    """Optional hourly capacity-factor profile (0–1); baseload (all 1s) if absent."""
    profile: list[float] | None = None


class ForwardInstrument(BaseModel):
    enabled: bool = False
    price: float = 0.0
    maxMw: float = 0.0


class RetailInstrument(BaseModel):
    enabled: bool = False
    price: float = 0.0


class OptimizeRequest(BaseModel):
    prices: list[float] = Field(..., description="Hourly reference price series (currency/MWh).")
    loadMw: float | list[float] = Field(..., description="Contract volume — a flat MW or an hourly series.")
    ppa: PpaInstrument = PpaInstrument()
    forward: ForwardInstrument = ForwardInstrument()
    retail: RetailInstrument = RetailInstrument()
    alpha: float = 0.95
    cvarBudget: float | None = None
    bootstrap: int = 200
    blockHours: int = 24
    stress: list[StressCase] = []
    frontierPoints: int = 8
    currency: str = "€"


@router.post("/optimize")
def optimize(req: OptimizeRequest) -> dict[str, Any]:
    """Optimal hedging mix + efficient frontier for the posted price series."""
    prices = np.asarray(req.prices, dtype=float)
    if prices.size < 2:
        raise HTTPException(422, "Need a price series of at least two points.")
    if not (0.5 <= req.alpha < 1.0):
        raise HTTPException(422, "alpha (CVaR tail level) must be in [0.5, 1).")

    T = prices.size
    if isinstance(req.loadMw, list):
        load = np.asarray(req.loadMw, dtype=float)
        if load.size < T:  # pad a short load profile with its own mean
            load = np.pad(load, (0, T - load.size), constant_values=float(load.mean() if load.size else 0.0))
        load = load[:T]
    else:
        load = np.full(T, float(req.loadMw))
    if float(load.sum()) <= 0:
        raise HTTPException(422, "Contract volume (load) must be positive.")

    scenarios, labels = generate_scenarios(
        prices,
        n_bootstrap=max(0, int(req.bootstrap)),
        block_hours=max(1, int(req.blockHours)),
        stress=[c.model_dump() for c in req.stress],
    )
    instruments = {
        "ppa": req.ppa.model_dump(),
        "forward": req.forward.model_dump(),
        "retail": req.retail.model_dump(),
    }
    result = optimize_portfolio(
        scenarios, load, instruments,
        alpha=float(req.alpha),
        cvar_budget=req.cvarBudget,
        frontier_points=max(2, int(req.frontierPoints)),
    )
    result["currency"] = req.currency
    result["scenarioCount"] = int(scenarios.shape[0])
    result["horizonHours"] = int(T)
    result["stressLabels"] = [lbl for lbl in labels if lbl not in ("observed",) and not lbl.startswith("bootstrap_")]
    return result


class FlexContract(BaseModel):
    strike: float = Field(0.0, description="Price of the contract, currency/MWh.")
    mw: float = Field(0.0, description="Its size, MW.")
    generator: str = Field("", description="Generator of the run whose available output it follows; blank = the same output in every hour.")
    excessShare: float = Field(1.0, description="Share of the price paid for output beyond the own use, 0 to 1.")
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
        system = flexibility.system_value(bundle, stored_run._bundle(req.compareRun)) if req.compareRun else None
        out = flexibility.value_of_flexibility(bundle, loads=req.loads, contract=flexibility.Contract(
            strike=c.strike, mw=c.mw, generator=c.generator, excess_share=c.excessShare, unmatched_price=c.unmatchedPrice))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not req.includeSeries:
        out.pop("series")
    return {"run": req.run, "currency": str((bundle.get("options") or {}).get("currencySymbol") or "$"), "system": system, **out}
