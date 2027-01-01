"""``/api/procurement/*`` — power procurement portfolio optimizer (PP2).

A stateless endpoint over the CVaR-constrained instrument-mix optimizer
(:mod:`backend.results.analysis.contracts.procurement`). The browser posts the price series it already
holds (a completed run's system price, or an imported market-price series), a
contract volume, and a menu of hedging instruments; the server bootstraps price
scenarios and returns the optimal mix plus the cost-vs-risk efficient frontier.

Not tied to the solve path — procurement is a decision *on top of* prices, not
another optimisation of the network — which is why it is its own use-case
surface, not a solve-time option.
"""
from __future__ import annotations

from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app.hook_registry.table import use

from . import generate_scenarios, optimize_portfolio

project_currency = use("project_settings.currency")

router = APIRouter(prefix="/api/procurement", tags=["procurement"])


class _Body(BaseModel):
    """A request: a field it has not got is refused, as a misspelt one would be passed over."""

    model_config = ConfigDict(extra="forbid")


class StressCase(_Body):
    label: str = ""
    multiplier: float = 1.0
    adder: float = 0.0
    """Added to every price after the multiplier (currency/MWh)."""


class PpaInstrument(_Body):
    enabled: bool = False
    strike: float | None = None
    minMw: float = 0.0
    maxMw: float | None = None
    """Optional hourly capacity-factor profile (0–1); baseload (all 1s) if absent."""
    profile: list[float] | None = None


class ForwardInstrument(_Body):
    enabled: bool = False
    price: float | None = None
    minMw: float = 0.0
    maxMw: float | None = None


class RetailInstrument(_Body):
    enabled: bool = False
    price: float | None = None


class OtherInstrument(_Body):
    """Any other contract: a swap (fixed price, with a profile a peak or shaped forward), a cap or a floor. MW below 0 = sold."""

    name: str = ""
    kind: Literal["swap", "cap", "floor"] = "swap"
    strike: float | None = None
    premium: float | None = None
    """Paid for each MWh of the profile (currency/MWh), exercised or not. A cap or a floor needs one; a swap has none unless stated."""
    minMw: float = 0.0
    maxMw: float | None = None
    profile: list[float] | None = None
    """Hourly factors aligned to ``prices``; or 24 factors by hour of the day, repeated; absent = all hours."""


class OptimizeRequest(_Body):
    prices: list[float] = Field(..., description="Hourly reference price series (currency/MWh).")
    hours: list[float] | None = Field(None, description="Hours that each price stands for; absent = 1.")
    loadMw: float | list[float] = Field(..., description="Contract volume — a flat MW or an hourly series.")
    ppa: PpaInstrument = PpaInstrument()
    forward: ForwardInstrument = ForwardInstrument()
    retail: RetailInstrument = RetailInstrument()
    others: list[OtherInstrument] = []
    alpha: float = 0.95
    cvarBudget: float | None = None
    bootstrap: int = 200
    blockHours: int = 24
    seed: int = 7
    stress: list[StressCase] = []
    frontierPoints: int = 8


def _by_hour(profile: list[float] | None, hours: np.ndarray) -> list[float] | None:
    """24 factors are those of the hours of a day and are repeated; any other length is an hourly series."""
    if not profile or len(profile) != 24:
        return profile
    start = np.concatenate([[0.0], np.cumsum(hours)[:-1]])  # hours since the first price, taken as 0 h of a day
    return [profile[int(s + 1e-6) % 24] for s in start]


@router.post("/optimize")
def optimize(req: OptimizeRequest) -> dict[str, Any]:
    """Optimal hedging mix + efficient frontier for the posted price series."""
    prices = np.asarray(req.prices, dtype=float)
    if prices.size < 2:
        raise HTTPException(422, "Need a price series of at least two points.")
    if not (0.0 <= req.alpha < 1.0):
        raise HTTPException(422, "alpha (CVaR tail level) must be 0 or above and below 1: it is the share of scenarios outside the tail, and the tail is divided by 1 - alpha.")

    for name, given, least in (("bootstrap", req.bootstrap, 0), ("blockHours", req.blockHours, 1), ("frontierPoints", req.frontierPoints, 2)):
        if given < least:
            raise HTTPException(422, f"{name} {given} is below {least}, the least that can be used.")

    T = prices.size
    notes: list[str] = []
    hours = np.ones(T) if req.hours is None else np.asarray(req.hours, dtype=float)
    if hours.size != T or not bool((hours > 0).all()):
        raise HTTPException(422, f"hours needs one value above 0 for each of the {T} prices.")
    step = float(hours.mean())
    if hours.max() - hours.min() > 1e-9:
        notes.append(f"The prices stand for {hours.min():g} to {hours.max():g} hours: a block of the resampling is counted with the mean of {step:.4g}.")
    if isinstance(req.loadMw, list):
        load = np.asarray(req.loadMw, dtype=float)
        if load.size == 0:
            raise HTTPException(422, "loadMw is an empty series: give the contract volume.")
        if load.size < T:
            raise HTTPException(422, f"The load has {load.size} values and the prices {T}: give one value of loadMw for each price, or one number for all hours.")
        if load.size > T:
            notes.append(f"The load has {load.size} hours and the prices {T}: the hours after the last price are not used.")
        load = load[:T]
    else:
        load = np.full(T, float(req.loadMw))
    if float(load.sum()) < 0:
        notes.append("The volume is below 0 over the hours: energy is sold, and a cost below 0 is income.")

    scenarios, labels = generate_scenarios(
        prices,
        n_bootstrap=req.bootstrap,
        block_hours=max(1, round(int(req.blockHours) / step)),
        stress=[c.model_dump() for c in req.stress],
        seed=int(req.seed),
    )
    instruments = {
        "ppa": req.ppa.model_dump(),
        "forward": req.forward.model_dump(),
        "retail": req.retail.model_dump(),
        "others": [{**o.model_dump(), "profile": _by_hour(o.profile, hours)} for o in req.others],
    }
    try:
        result = optimize_portfolio(
            scenarios, load, instruments,
            alpha=float(req.alpha),
            cvar_budget=req.cvarBudget,
            frontier_points=req.frontierPoints,
            hours=hours,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["notes"] = notes
    result["currency"] = project_currency.of_request().symbol
    result["scenarioCount"] = int(scenarios.shape[0])
    result["horizonHours"] = round(float(hours.sum()), 2)
    result["stressLabels"] = [lbl for lbl in labels if lbl not in ("observed",) and not lbl.startswith("bootstrap_")]
    return result
