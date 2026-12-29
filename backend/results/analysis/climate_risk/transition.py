"""Transition-risk carbon-cost passthrough — REAL math, ported from climaterisk
``transition/carbon.py`` (field names camelCased to the shared contract).

Algorithm:
    $$E_i = \\text{reported Scope-1}, \\; \\text{else} \\; (V_i / 10^6) \\cdot f_{sector}$$
    $$C_i(t) = E_i \\cdot p(t)$$
    $$NPV_i = \\sum_t C_i(t) / (1 + r)^{t - t_0}$$
    ASCII: emissions_i = reported, else (value_i / 1e6) * sector_factor;
    carbon_cost_i(t) = emissions_i * carbon_price(t);
    NPV_i = sum_t cost_i(t) / (1 + r)^(t - base_year).

where ``E_i`` is annual Scope-1 emissions (tCO2e/yr), ``V_i`` the asset value (project currency),
``f_sector`` the emission factor of its sector (``scenario.sectorFactors``, tCO2e per million of the project currency),
``p(t)`` the carbon price in year ``t`` (``scenario.carbonPrices``, project currency per tCO2, linearly interpolated
between the stated years), ``r`` the discount rate (1/yr) and ``t_0`` the first year of the costs. Prices and factors are
the user's; the NGFS paths and the factors of the library are used only once loaded into these inputs.
"""
from __future__ import annotations

from itertools import pairwise

from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use
from backend.results.analysis import listed, missing

from .entities import Portfolio

present_value = use("discounting.present_value")


class AssetCarbon(BaseModel):
    """Per-asset transition (carbon-cost) result."""

    assetId: str
    name: str
    emissionsTco2e: float
    emissionsSource: str = Field(description="'reported' | 'sector_factor'.")
    annualCostByYear: dict[int, float]
    npv: float


class TransitionResult(BaseModel):
    """Portfolio transition-risk result for the carbon-price path of the portfolio."""

    scenario: str = Field(description="NGFS scenario whose prices were loaded last; empty when none was.")
    discountRate: float
    baseYear: int
    years: list[int]
    totalCostByYear: list[float] = Field(default_factory=list)
    totalNpv: float = 0.0
    perAsset: list[AssetCarbon] = Field(default_factory=list)
    method: str = ""
    detail: str | None = None


def _interpolate(points: dict[int, float], year: int) -> float:
    """Linear interpolation of a {year: price} series, clamped at the ends."""
    years = sorted(points)
    if year <= years[0]:
        return points[years[0]]
    if year >= years[-1]:
        return points[years[-1]]
    for lo, hi in pairwise(years):
        if lo <= year <= hi:
            frac = (year - lo) / (hi - lo)
            return points[lo] + frac * (points[hi] - points[lo])
    return points[years[-1]]


def compute_transition_risk(portfolio: Portfolio, discount_rate: float, only_year: int | None = None) -> TransitionResult:
    """Compute the portfolio's carbon-cost trajectory and NPV at the carbon prices of its scenario.

    Args:
        portfolio: The session portfolio (assets carry reported emissions or a sector).
        discount_rate: Discount rate (1/yr).
        only_year: The costs of this year alone, inside the price path or not.

    Returns:
        A :class:`TransitionResult` with per-asset and aggregate carbon costs by year.

    Raises:
        ValueError: no carbon price, or assets without emissions and without a sector factor; the message names them.
    """
    r = discount_rate
    config = portfolio.scenario
    notes: list[str] = []
    place = "Results > Climate risk > Scenarios ({}), or load the library there"
    if not config.carbonPrices:
        raise missing("The carbon price by year", place.format("carbonPrices"))
    own_factors = config.sectorFactors or {}
    if bare := [a.name for a in portfolio.assets if a.annualEmissionsTco2e is None and (a.sector or config.sector) not in own_factors]:
        raise missing(
            f"The yearly emissions of {listed(bare)}",
            "Results > Climate risk > Assets (annualEmissionsTco2e), or give the asset a sector (sector) and that sector a factor in " + place.format("sectorFactors"),
            "are",
        )
    points = {int(y): float(p) for y, p in config.carbonPrices.items()}
    if only_year is not None:
        base_year = end_year = only_year
    else:
        base_year = min(points) if config.transitionFromYear is None else config.transitionFromYear
        end_year = max(points) if config.transitionToYear is None else config.transitionToYear
    if end_year < base_year:
        return TransitionResult(
            scenario=config.transition, discountRate=r, baseYear=base_year, years=[],
            detail=f"No year to calculate: the costs end in {end_year}, before they begin in {base_year}.",
        )
    years = list(range(base_year, end_year + 1))
    if base_year < min(points):
        notes.append(f"Before {min(points)}, the first year of the price path, its first price is used.")
    if end_year > max(points):
        notes.append(f"After {max(points)}, the last year of the price path, its last price is used.")

    per_asset: list[AssetCarbon] = []
    total_by_year = [0.0 for _ in years]
    total_npv = 0.0
    for asset in portfolio.assets:
        if asset.annualEmissionsTco2e is not None:
            emissions = asset.annualEmissionsTco2e
            source = "reported"
        else:
            emissions = asset.value / 1_000_000.0 * own_factors[asset.sector or config.sector]
            source = "sector_factor"

        annual_cost: dict[int, float] = {}
        for i, year in enumerate(years):
            cost = emissions * _interpolate(points, year)
            annual_cost[year] = cost
            total_by_year[i] += cost
        npv = present_value(r, list(annual_cost.values()))  # the first year of the price path is not discounted
        total_npv += npv
        per_asset.append(
            AssetCarbon(
                assetId=asset.id,
                name=asset.name,
                emissionsTco2e=emissions,
                emissionsSource=source,
                annualCostByYear=annual_cost,
                npv=npv,
            )
        )

    return TransitionResult(
        detail=" ".join(notes) or None,
        scenario=config.transition,
        discountRate=r,
        baseYear=base_year,
        years=years,
        totalCostByYear=total_by_year,
        totalNpv=total_npv,
        perAsset=per_asset,
        method=(
            f"Carbon-cost passthrough: emissions x carbon price, NPV discounted at {r:.1%}. "
            "Emissions reported where given, else asset value x sector factor."
        ),
    )
