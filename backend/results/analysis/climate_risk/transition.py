"""Transition-risk carbon-cost passthrough — REAL math, ported from climaterisk
``transition/carbon.py`` (field names camelCased to the shared contract).

Algorithm:
    $$E_i = \\text{reported Scope-1}, \\; \\text{else} \\; (V_i / x / 10^6) \\cdot f_{sector}$$
    $$C_i(t) = E_i \\cdot p(s, t) \\cdot x$$
    $$NPV_i = \\sum_t C_i(t) / (1 + r)^{t - t_0}$$
    ASCII: emissions_i = reported, else proxy = (value_i / x / 1e6) * sector_factor;
    carbon_cost_i(t) = emissions_i * carbon_price(scenario, t) * x;
    NPV_i = sum_t cost_i(t) / (1 + r)^(t - base_year).

where ``E_i`` is annual Scope-1 emissions (tCO2e/yr), ``V_i`` the asset value (project currency),
``x`` the project currency for one USD (``scenario.usdRate``, 1 when not stated),
``f_sector`` the sector emission intensity (tCO2e per million USD), ``p(s, t)`` the NGFS
shadow carbon price for scenario ``s`` in year ``t`` (USD2010/tCO2, linearly interpolated
between the vendored trajectory anchors), ``r`` the discount rate (1/yr) and ``t_0`` the
first year of the costs. An own price path (``scenario.carbonPrices``, project currency per t) and own sector factors
(``scenario.sectorFactors``, t per million of the project currency) are used as they are, without ``x``.
"""
from __future__ import annotations

from itertools import pairwise

from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from .entities import Portfolio
from .libraries import load_libraries

present_value = use("discounting.present_value")


class AssetCarbon(BaseModel):
    """Per-asset transition (carbon-cost) result."""

    assetId: str
    name: str
    emissionsTco2e: float
    emissionsSource: str = Field(description="'reported' | 'sector_proxy'.")
    annualCostByYear: dict[int, float]
    npv: float


class TransitionResult(BaseModel):
    """Portfolio transition-risk result for one NGFS scenario."""

    scenario: str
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


def compute_transition_risk(
    portfolio: Portfolio,
    scenario: str | None = None,
    discount_rate: float | None = None,
    only_year: int | None = None,
) -> TransitionResult:
    """Compute the portfolio's carbon-cost trajectory and NPV under an NGFS scenario.

    Args:
        portfolio: The session portfolio (assets carry reported emissions or a sector).
        scenario: NGFS scenario id; defaults to ``portfolio.scenario.transition``.
        discount_rate: Discount rate (1/yr); defaults to ``portfolio.scenario.discountRate``.
        only_year: The costs of this year alone, inside the price path or not.

    Returns:
        A :class:`TransitionResult` with per-asset and aggregate carbon costs by year.
    """
    libraries = load_libraries()
    scenario_id = scenario or portfolio.scenario.transition
    r = portfolio.scenario.discountRate if discount_rate is None else discount_rate

    config = portfolio.scenario
    notes: list[str] = []
    price_table = libraries["carbon_prices"]["prices"]
    own_path = config.carbonPrices if scenario is None else None  # a scenario asked for by name is that scenario
    if not own_path and scenario_id not in price_table:
        return TransitionResult(
            scenario=scenario_id,
            discountRate=r,
            baseYear=0,
            years=[],
            detail=f"no carbon-price trajectory for scenario '{scenario_id}'",
        )
    usd = config.usdRate or 1.0
    if own_path:
        points = {int(y): float(p) for y, p in own_path.items()}
        notes.append(f"Own carbon-price path in {portfolio.currency} per tCO2.")
    else:
        points = {int(y): float(p) * usd for y, p in price_table[scenario_id].items()}
    if only_year is not None:
        base_year = end_year = only_year
    else:
        base_year = min(points) if config.transitionFromYear is None else config.transitionFromYear
        end_year = max(points) if config.transitionToYear is None else config.transitionToYear
    if end_year < base_year:
        return TransitionResult(
            scenario=scenario_id, discountRate=r, baseYear=base_year, years=[],
            detail=f"No year to calculate: the costs end in {end_year}, before they begin in {base_year}.",
        )
    years = list(range(base_year, end_year + 1))
    if base_year < min(points):
        notes.append(f"Before {min(points)}, the first year of the price path, its first price is used.")
    if end_year > max(points):
        notes.append(f"After {max(points)}, the last year of the price path, its last price is used.")

    factors = {
        s["id"]: float(s["emission_intensity_tco2e_per_musd"])
        for s in libraries["sectors"]["sectors"]
    }

    own_factors = config.sectorFactors or {}
    without: dict[str, list[str]] = {}
    of_usd = False

    per_asset: list[AssetCarbon] = []
    total_by_year = [0.0 for _ in years]
    total_npv = 0.0
    for asset in portfolio.assets:
        if asset.annualEmissionsTco2e is not None:
            emissions = asset.annualEmissionsTco2e
            source = "reported"
        else:
            sector = asset.sector or portfolio.scenario.sector
            if sector in own_factors:
                emissions = asset.value / 1_000_000.0 * own_factors[sector]
            else:
                emissions = asset.value / usd / 1_000_000.0 * factors.get(sector, 0.0)
                of_usd = of_usd or sector in factors
                if sector not in factors:
                    without.setdefault(sector, []).append(asset.name)
            source = "sector_proxy"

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

    for sector, names in without.items():
        notes.append(f"No emission factor for sector '{sector}', so no emissions for: {', '.join(names)}.")
    if (of_usd or not own_path) and config.usdRate is None and portfolio.currency != "USD":
        notes.append(
            f"The NGFS prices (USD of 2010) and the sector factors (per million USD) are used as if 1 USD were 1 {portfolio.currency}: "
            "state the exchange rate in the transition scenario."
        )
    elif config.usdRate is not None:
        notes.append(f"1 USD of the prices and factors = {usd:g} {portfolio.currency}.")

    return TransitionResult(
        detail=" ".join(notes) or None,
        scenario="own path" if own_path else scenario_id,
        discountRate=r,
        baseYear=base_year,
        years=years,
        totalCostByYear=total_by_year,
        totalNpv=total_npv,
        perAsset=per_asset,
        method=(
            "Carbon-cost passthrough: emissions x " + ("own carbon price" if own_path else "NGFS shadow carbon price") + ", "
            f"NPV discounted at {r:.1%}. Emissions reported where given, "
            "else proxied from sector intensity."
        ),
    )
