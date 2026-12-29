"""Climate-risk financial model — cashflow to NPV/IRR/DSCR to credit rating to CRP.

REAL math, ported from climaterisk ``finance/{core,channels,models,service}.py`` into one
module (section-per-source below), adapted to this package's camelCase entities. Pure
functions, no I/O, no CLIMADA. Every number (financing terms, DSCR-to-rating grids, rating-to-spread) is
the user's, from the financial profile; the shipped finance library only fills that profile when the user loads it. Discounting, IRR, annuity and WACC are in ``backend/app/discounting``.

Algorithm (annual project, the standard project-finance skeleton):
    $$NPV = \\sum_{t=1}^{N} \\frac{E_t - T_t}{(1+wacc)^t} - CAPEX, \\quad E_t = EBITDA (1+g)^{t-1}, \\quad
      T_t = \\tau \\max(E_t - D_t, 0)$$
    $$DSCR = \\min_{t \\le tenor} \\frac{E_t - T_t}{DS_t}, \\quad DS_t = \\text{annuity}(debt, r_d, tenor)
      \\text{ or } \\frac{debt}{n} + r_d\\, debt (1 - \\tfrac{t-1}{n})$$
    $$CRP_{bps} = spread(\\text{stressed}) - spread(\\text{baseline})$$
    ASCII: E[t] = EBITDA*(1+g)^(t-1); T[t] = tau*max(E[t] - D[t], 0); discount E - T at WACC minus capex;
    DSCR = min (E[t] - T[t]) / DS[t] over the tenor; debt-service coverage sets the rating; the
    Climate Risk Premium is the extra credit spread the climate cashflow shock costs.

where ``EBITDA`` is annual operating cashflow (currency/yr), ``CAPEX`` total capital outlay
(currency), ``wacc`` the weighted average cost of capital (1/yr), ``DS`` annual debt service
(currency/yr), ``r_d`` the cost of debt (1/yr), ``n`` the tenor (yr), ``g`` the yearly growth of the EBITDA (1/yr), ``tau`` the
tax rate (-), ``D`` straight-line depreciation (currency/yr) and spreads are in basis points. Interest lowers the tax through
the WACC (``r_d (1 - tau)``), so it is not deducted in ``T``. ``g`` and ``tau`` are 0 when not stated. A stressed
run reduces EBITDA by the expected annual climate loss (physical AAI + carbon cost); the
``power_gen`` model instead rebuilds EBITDA from generation with a stressed capacity factor:
    $$CF_{eff} = CF_0 (1-d)(1-o)(1-c)(1-e)$$
    ASCII: effective CF = baseline CF times (1 - channel) for dispatch d, outage o,
    water/capacity derate c and heat efficiency loss e.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use
from backend.results.analysis import listed, missing, required

from .entities import FinancialProfile, PhysicalRunOutput, Portfolio

capital_recovery_factor = use("discounting.capital_recovery_factor")
internal_rate_of_return = use("discounting.internal_rate_of_return")
present_value = use("discounting.present_value")
weighted_cost_of_capital = use("discounting.weighted_cost_of_capital")

HOURS_PER_YEAR = 8760.0

GENERIC = "generic"
POWER_GEN = "power_gen"

# Serialization guard: an unlevered project (debtFraction = 0) has no debt service, so the
# DSCR is unbounded. JSON cannot carry inf — cap at this sentinel (still reads as "no risk").
_DSCR_CAP = 1e9


# ── result models (the FinanceResult contract served to the frontend) ─────────


class FinanceOutcome(BaseModel):
    """NPV/IRR/DSCR/rating/spread for one cashflow scenario (baseline or stressed)."""

    npv: float
    irr: float | None
    minDscr: float
    rating: str
    spreadBps: float
    wacc: float


class FinanceAssessment(BaseModel):
    """Baseline-vs-stressed comparison for one entity (portfolio or asset)."""

    baseline: FinanceOutcome
    stressed: FinanceOutcome
    annualClimateLoss: float
    npvLoss: float
    npvLossPctCapex: float
    crpBps: float
    downgrade: bool


class MethodComparison(BaseModel):
    """The portfolio assessment under one DSCR-to-rating methodology."""

    method: str
    label: str
    code: str
    source: str
    scenario: FinanceAssessment


class AssetFinance(BaseModel):
    """Per-asset CRP result (only assets carrying their own financial profile)."""

    assetId: str
    name: str
    model: str | None = None
    assessment: FinanceAssessment


class FinanceResult(BaseModel):
    """The full climate-risk-premium output (climaterisk ``finance/service.py`` shape)."""

    currency: str
    totalPhysicalAai: float = 0.0
    transitionAnnualCost: float = 0.0
    ratingMethod: str = ""
    ratingMethodLabel: str = ""
    ratingMethodSource: str = ""
    ratingThresholds: list[dict[str, Any]] = Field(default_factory=list)
    methodsCompared: list[MethodComparison] = Field(default_factory=list)
    financialModel: str | None = None
    portfolioBreakdown: dict[str, Any] = Field(default_factory=dict)
    portfolio: FinanceAssessment
    perAsset: list[AssetFinance] = Field(default_factory=list)
    perilsNotModelled: list[str] = Field(
        default_factory=list,
        description="Perils of the run CLIMADA failed on: their damage is not in these figures.",
    )
    detail: str | None = None


# ── core (climaterisk finance/core.py) ────────────────────────────────────────


@dataclass
class ResolvedProfile:
    """Fully-resolved project economics for one entity (no None fields); the debt terms count only with a share of debt."""

    capex: float
    annual_ebitda: float
    horizon_years: int
    debt_fraction: float
    debt_tenor_years: int
    risk_free_rate: float
    baseline_spread_bps: float
    baseline_equity_rate: float
    tax_rate: float = 0.0
    depreciation_years: float | None = None
    ebitda_growth: float = 0.0
    repayment: str = "annuity"


def _irr(cashflows: list[float]) -> float | None:
    """Rate of return from -95 % up to 100,000 %; None where the flows have none. It stops within 1e-6 currency of a present value of 0."""
    return internal_rate_of_return(cashflows, lowest=-0.95, highest=1.0, highest_tried=1000.0, tolerance=1e-6)


def rating_from_dscr(dscr: float, thresholds: list[dict[str, Any]]) -> str:
    """Map a DSCR to a credit rating using the descending ``dscr_min`` grid; below the grid it is the lowest rating."""
    for entry in sorted(thresholds, key=lambda e: e["dscr_min"], reverse=True):
        if dscr >= entry["dscr_min"]:
            return str(entry["rating"])
    return str(min(thresholds, key=lambda e: e["dscr_min"])["rating"])


def spread_from_rating(rating: str, spreads: list[dict[str, Any]]) -> float:
    """Credit spread (bps) for a rating from the ``rating_spreads_bps`` table."""
    table = {row["rating"]: float(row["spread_bps"]) for row in spreads}
    if rating not in table:
        raise ValueError(f"The rating '{rating}' has no credit spread: "
                         "enter it in " + _PLACE.format("ratingSpreads, in bps") + ".")
    return table[rating]


def _after_tax(p: ResolvedProfile, annual_ebitda: float, years: int) -> list[float]:
    """EBITDA less tax of the years 1..``years`` (formula in the module docstring); the last, part year of depreciation takes the rest."""
    life = p.depreciation_years or float(p.horizon_years)
    flows = []
    for t in range(years):
        ebitda = annual_ebitda * (1.0 + p.ebitda_growth) ** t
        depreciation = p.capex / life * min(1.0, max(0.0, life - t))
        flows.append(ebitda - (p.tax_rate * max(ebitda - depreciation, 0.0) if p.tax_rate else 0.0))
    return flows


def _scenario(p: ResolvedProfile, annual_ebitda: float, ref: dict[str, Any]) -> FinanceOutcome:
    """NPV/IRR/DSCR/rating/spread for one EBITDA level (baseline or climate-stressed)."""
    debt = p.capex * p.debt_fraction
    debt_rate = p.risk_free_rate + p.baseline_spread_bps / 1e4
    wacc = (
        weighted_cost_of_capital(debt / p.capex, debt_rate, p.baseline_equity_rate, tax_rate=p.tax_rate)
        if p.capex > 0
        else p.baseline_equity_rate
    )
    years = max(p.horizon_years, p.debt_tenor_years)
    after_tax = _after_tax(p, annual_ebitda, years)
    cashflows = [-p.capex, *after_tax[: p.horizon_years]]
    n = p.debt_tenor_years
    if p.repayment == "equal":
        service = [debt / n + debt_rate * debt * (1.0 - t / n) for t in range(n)]
    else:
        service = [debt * capital_recovery_factor(debt_rate, n)] * n
    min_dscr = min((f / s for f, s in zip(after_tax, service) if s > 0), default=math.inf)
    rating = rating_from_dscr(min_dscr, ref["rating_dscr_thresholds"])
    spread = spread_from_rating(rating, ref["rating_spreads_bps"])
    return FinanceOutcome(
        npv=present_value(wacc, cashflows),
        irr=_irr(cashflows),
        minDscr=min(min_dscr, _DSCR_CAP),
        rating=rating,
        spreadBps=spread,
        wacc=wacc,
    )


def assess_ebitda(
    profile: ResolvedProfile,
    baseline_ebitda: float,
    stressed_ebitda: float,
    ref: dict[str, Any],
) -> FinanceAssessment:
    """Assess a (baseline, stressed) EBITDA pair — NPV/IRR/DSCR/rating plus the CRP.

    The sector-agnostic engine: an asset financial model decides how the two EBITDA levels
    are produced; this runs the same cashflow-to-rating-to-spread chain on each.
    """
    baseline = _scenario(profile, baseline_ebitda, ref)
    stressed = _scenario(profile, stressed_ebitda, ref)
    crp_bps = stressed.spreadBps - baseline.spreadBps  # counterfactual climate premium
    npv_loss = baseline.npv - stressed.npv
    return FinanceAssessment(
        baseline=baseline,
        stressed=stressed,
        annualClimateLoss=float(baseline_ebitda - stressed_ebitda),
        npvLoss=float(npv_loss),
        npvLossPctCapex=float(npv_loss / profile.capex * 100.0) if profile.capex > 0 else 0.0,
        crpBps=float(crp_bps),
        downgrade=baseline.rating != stressed.rating,
    )


# ── channels (climaterisk finance/channels.py) ────────────────────────────────


def _clamp01(x: float) -> float:
    """Clamp a fraction to the closed interval [0, 1]."""
    return max(0.0, min(1.0, x))


def outage_rate(
    event_freq_per_yr: float,
    failure_rate_per_hour: float,
    exposure_hours: float,
    outage_duration_hours: float,
) -> float:
    """Annual fraction of time the plant is forced offline by a hazard.

    Algorithm:
        $$o = f \\cdot (1 - e^{-\\lambda t_{exp}}) \\cdot t_{dur} / 8760$$
        ASCII: outage = freq * (1 - exp(-lambda*exposure)) * duration / 8760.

    where ``f`` is expected hazard events/yr, ``lambda`` the per-hour failure hazard (1/h)
    during exposure, ``t_exp`` exposure hours per event and ``t_dur`` downtime per failure (h).
    """
    if event_freq_per_yr <= 0 or failure_rate_per_hour <= 0:
        return 0.0
    p_fail = 1.0 - math.exp(-failure_rate_per_hour * max(0.0, exposure_hours))
    rate = event_freq_per_yr * p_fail * max(0.0, outage_duration_hours) / HOURS_PER_YEAR
    return _clamp01(rate)


def efficiency_loss(ambient_temp_c: float, design_temp_c: float, loss_per_degc: float) -> float:
    """Output derate fraction from ambient temperature above the design point.

    ``max(0, T - T_design) * k`` clamped to [0, 1] (no gain below design), with ``T`` in
    degrees C and ``k`` the fractional output loss per degree C.
    """
    excess = max(0.0, ambient_temp_c - design_temp_c)
    return _clamp01(excess * max(0.0, loss_per_degc))


def effective_capacity_factor(
    cf_baseline: float,
    dispatch_penalty: float = 0.0,
    outage: float = 0.0,
    capacity_derate: float = 0.0,
    efficiency: float = 0.0,
    water_constrained_cf: float | None = None,
) -> float:
    """Compose the channels into the stressed effective capacity factor.

    Each channel is a fraction in [0, 1]; they reduce the baseline CF multiplicatively. An
    optional ``water_constrained_cf`` hard-caps the result (drought cooling limit).
    """
    cf = _clamp01(cf_baseline)
    for channel in (dispatch_penalty, outage, capacity_derate, efficiency):
        cf *= 1.0 - _clamp01(channel)
    if water_constrained_cf is not None:
        cf = min(cf, _clamp01(water_constrained_cf))
    return _clamp01(cf)


# ── models (climaterisk finance/models.py) ────────────────────────────────────


@dataclass
class GenerationInputs:
    """Generation economics for a power plant (all per-year, asset currency)."""

    capacity_mw: float
    power_price: float
    capacity_factor: float
    fixed_opex: float = 0.0
    opex_per_mwh: float = 0.0


@dataclass
class ChannelMagnitudes:
    """Stressed-scenario channel fractions in [0, 1] (0 = channel inactive)."""

    dispatch_penalty: float = 0.0
    outage_rate: float = 0.0
    capacity_derate: float = 0.0
    efficiency_loss: float = 0.0
    water_constrained_cf: float | None = None


@dataclass
class EbitdaPair:
    """Baseline vs climate-stressed annual EBITDA, plus a channel breakdown for display."""

    baseline: float
    stressed: float
    breakdown: dict[str, Any] = field(default_factory=dict)


def generic_pair(annual_ebitda: float, annual_climate_loss: float) -> EbitdaPair:
    """Generic model: stressed EBITDA = baseline - expected annual climate loss."""
    loss = annual_climate_loss
    return EbitdaPair(
        baseline=annual_ebitda,
        stressed=annual_ebitda - loss,
        breakdown={"model": GENERIC, "annualClimateLoss": loss},
    )


def power_gen_pair(
    gen: GenerationInputs,
    ch: ChannelMagnitudes,
    annual_aai: float = 0.0,
    carbon_cost: float = 0.0,
) -> EbitdaPair:
    """Power-generation model: build EBITDA from generation; stress the capacity factor.

    Baseline is the unstressed plant (CF_baseline, no carbon, no damage). The stressed run
    applies the operational channels to the capacity factor, then subtracts the transition
    carbon cost and the physical-damage AAI.
    """
    cf0 = effective_capacity_factor(gen.capacity_factor)
    cf1 = effective_capacity_factor(
        gen.capacity_factor,
        dispatch_penalty=ch.dispatch_penalty,
        outage=ch.outage_rate,
        capacity_derate=ch.capacity_derate,
        efficiency=ch.efficiency_loss,
        water_constrained_cf=ch.water_constrained_cf,
    )
    gen0 = gen.capacity_mw * HOURS_PER_YEAR * cf0
    gen1 = gen.capacity_mw * HOURS_PER_YEAR * cf1
    rev0 = gen0 * gen.power_price
    rev1 = gen1 * gen.power_price
    opex0 = gen.fixed_opex + gen.opex_per_mwh * gen0
    opex1 = gen.fixed_opex + gen.opex_per_mwh * gen1
    ebitda0 = rev0 - opex0
    ebitda1 = rev1 - opex1 - carbon_cost - annual_aai
    return EbitdaPair(
        baseline=ebitda0,
        stressed=ebitda1,
        breakdown={
            "model": POWER_GEN,
            "cfBaseline": cf0,
            "cfEffective": cf1,
            "generationMwhBaseline": gen0,
            "generationMwhStressed": gen1,
            "revenueBaseline": rev0,
            "revenueStressed": rev1,
            "carbonCost": carbon_cost,
            "annualAai": annual_aai,
            "channels": {
                "dispatchPenalty": ch.dispatch_penalty,
                "outageRate": ch.outage_rate,
                "capacityDerate": ch.capacity_derate,
                "efficiencyLoss": ch.efficiency_loss,
            },
        },
    )


# ── service (climaterisk finance/service.py) ──────────────────────────────────


_PLACE = "Results > Climate risk > Finance (financialProfile.{}), or load the library there"
#: The fields a library fills (load_library.py); the others can only be entered.
_IN_A_LIBRARY = {"horizonYears", "debtFraction", "debtTenorYears", "riskFreeRate", "baselineSpreadBps", "baselineEquityRate", "capacityFactor", "opexPerMwh"}


def _place(attr: str) -> str:
    place = _PLACE.format(attr)
    return place if attr in _IN_A_LIBRARY else place.split(",")[0]
_CUSTOM = "custom"


def _pick(attr: str, *sources: FinancialProfile | None) -> Any:
    """First non-None value of ``attr`` across the profiles (asset, then portfolio)."""
    for s in sources:
        v = getattr(s, attr, None) if s else None
        if v is not None:
            return v
    return None


def resolve_profile(primary: FinancialProfile | None, fallback: FinancialProfile | None) -> ResolvedProfile:
    """Field-by-field: the asset's own value, then the portfolio's.

    Raises:
        ValueError: a field the calculation needs is in neither. The debt terms are needed only with a share of debt.
    """

    def need(attr: str, name: str) -> float:
        return required(_pick(attr, primary, fallback), name, _place(attr))

    debt = need("debtFraction", "The share of debt")
    return ResolvedProfile(
        capex=need("capex", "The CAPEX"),
        annual_ebitda=float(_pick("annualEbitda", primary, fallback) or 0.0),  # checked where the model reads it
        horizon_years=int(need("horizonYears", "The horizon in years")),
        debt_fraction=debt,
        debt_tenor_years=int(need("debtTenorYears", "The tenor of the debt in years")) if debt else 1,
        risk_free_rate=need("riskFreeRate", "The risk-free rate") if debt else 0.0,
        baseline_spread_bps=need("baselineSpreadBps", "The credit spread of the debt (bps)") if debt else 0.0,
        baseline_equity_rate=need("baselineEquityRate", "The cost of equity"),
        tax_rate=float(_pick("taxRate", primary, fallback) or 0.0),
        depreciation_years=_pick("depreciationYears", primary, fallback),
        ebitda_growth=float(_pick("ebitdaGrowth", primary, fallback) or 0.0),
        repayment=_pick("repayment", primary, fallback) or "annuity",
    )


def resolve_generation(primary: FinancialProfile | None, fallback: FinancialProfile | None) -> GenerationInputs:
    """The generation economics of the asset, then of the portfolio.

    Raises:
        ValueError: the capacity, the price, the capacity factor or an operating cost is in neither.
    """

    def need(attr: str, name: str) -> float:
        return required(_pick(attr, primary, fallback), name, _place(attr))

    return GenerationInputs(
        capacity_mw=need("capacityMw", "The capacity (MW)"),
        power_price=need("powerPrice", "The power price (per MWh)"),
        capacity_factor=need("capacityFactor", "The capacity factor"),
        fixed_opex=need("fixedOpex", "The fixed operating cost (per year)"),
        opex_per_mwh=need("opexPerMwh", "The operating cost (per MWh)"),
    )


def resolve_channels(primary: FinancialProfile | None, fallback: FinancialProfile | None) -> ChannelMagnitudes:
    """The stress channels of the asset, then of the portfolio; one that is not stated is off."""
    return ChannelMagnitudes(
        dispatch_penalty=float(_pick("dispatchPenalty", primary, fallback) or 0.0),
        outage_rate=float(_pick("outageRate", primary, fallback) or 0.0),
        capacity_derate=float(_pick("capacityDerate", primary, fallback) or 0.0),
        efficiency_loss=float(_pick("efficiencyLoss", primary, fallback) or 0.0),
    )


def ebitda_pair(
    primary: FinancialProfile | None,
    fallback: FinancialProfile | None,
    annual_aai: float,
    carbon_cost: float,
) -> EbitdaPair:
    """Produce the (baseline, stressed) EBITDA pair via the selected asset financial model.

    ``power_gen`` builds EBITDA from generation and stresses the capacity factor; ``generic`` (also when
    none is named) lowers the stated EBITDA by the yearly climate loss.
    """
    model = _pick("financialModel", primary, fallback) or GENERIC
    if model == POWER_GEN:
        return power_gen_pair(
            resolve_generation(primary, fallback), resolve_channels(primary, fallback), annual_aai=annual_aai, carbon_cost=carbon_cost,
        )
    if model != GENERIC:
        raise ValueError(f"The financial model '{model}' is not one of {GENERIC}, {POWER_GEN}.")
    ebitda = required(_pick("annualEbitda", primary, fallback), "The yearly EBITDA", "Results > Climate risk > Finance (financialProfile.annualEbitda)")
    return generic_pair(ebitda, annual_aai + carbon_cost)


def rating_methods(profile: FinancialProfile) -> list[dict[str, Any]]:
    """The DSCR-to-rating grids to compare, the primary first: those the profile selects, else every one it states.

    Raises:
        ValueError: no grid is stated, or a selected one is not.
    """
    grids: dict[str, dict[str, Any]] = {
        key: {"method": key, "label": g.label or key, "code": key, "source": g.source, "thresholds": [{"dscr_min": t.dscrMin, "rating": t.rating} for t in g.thresholds]}
        for key, g in (profile.ratingGrids or {}).items() if g.thresholds
    }
    if profile.customRatingThresholds:
        grids[_CUSTOM] = {
            "method": _CUSTOM, "label": "Custom (user-defined)", "code": "Custom", "source": "",
            "thresholds": [{"dscr_min": t.dscrMin, "rating": t.rating} for t in profile.customRatingThresholds],
        }
    if not grids:
        raise missing("The DSCR-to-rating grid", _PLACE.format("ratingGrids or customRatingThresholds"))
    chosen = [m for m in profile.ratingMethods or [] if m] or ([profile.ratingMethod] if profile.ratingMethod else list(grids))
    if unknown := [m for m in chosen if m not in grids]:
        raise missing(f"The DSCR-to-rating grid {listed(unknown)}", _PLACE.format("ratingGrids") + f"; stated are {', '.join(grids)}")
    return [grids[m] for m in chosen]


def per_asset_aai(run_output: PhysicalRunOutput) -> dict[str, float]:
    """Sum each asset's expected annual impact across the modelled perils of a run."""
    loss: dict[str, float] = {}
    for block in run_output.perils:
        if not block.modelled:
            continue
        for pa in block.perAsset:
            loss[pa.assetId] = loss.get(pa.assetId, 0.0) + float(pa.eai or 0.0)
    return loss


def _camel_thresholds(thresholds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rating-threshold rows for the response: dscr_min -> dscrMin, keep rating/source."""
    out: list[dict[str, Any]] = []
    for t in thresholds:
        row: dict[str, Any] = {"dscrMin": float(t["dscr_min"]), "rating": str(t["rating"])}
        if t.get("source"):
            row["source"] = t["source"]
        out.append(row)
    return out


def compute_finance(portfolio: Portfolio, run_output: PhysicalRunOutput, transition_annual_cost: float) -> FinanceResult:
    """Portfolio-level + per-asset climate-risk-premium assessment for a run, from the stated financial profile alone.

    Raises:
        ValueError: the profile lacks a value the calculation needs; the message names it and where to enter it.
    """
    aai = per_asset_aai(run_output)
    total_physical = sum(aai.values())
    port_ep = portfolio.scenario.financialProfile or FinancialProfile()
    transition = transition_annual_cost
    notes: list[str] = []
    spreads = [{"rating": r, "spread_bps": s} for r, s in (port_ep.ratingSpreads or {}).items()]
    port_profile = resolve_profile(port_ep, None)

    # The asset financial model decides the (baseline, stressed) EBITDA pair — generic
    # (EBITDA - AAI - carbon) or power_gen (generation through the operational channels).
    # Compute it once; the rating methodology only changes the DSCR-to-rating grid downstream.
    port_pair = ebitda_pair(port_ep, None, total_physical, transition)

    # The user may select several DSCR-to-rating "house views" to compare. Assess the
    # portfolio under each; the first one is the primary used for the headline and per-asset ratings.
    methods = rating_methods(port_ep)
    methods_compared = [
        MethodComparison(
            method=r["method"],
            label=r["label"],
            code=r["code"],
            source=r["source"],
            scenario=assess_ebitda(port_profile, port_pair.baseline, port_pair.stressed, {"rating_dscr_thresholds": r["thresholds"], "rating_spreads_bps": spreads}),
        )
        for r in methods
    ]

    primary = methods[0]
    eff_ref = {"rating_dscr_thresholds": primary["thresholds"], "rating_spreads_bps": spreads}
    portfolio_result = methods_compared[0].scenario

    not_modelled = [b.peril for b in run_output.perils if not b.modelled]
    not_in_run = [a.name for a in portfolio.assets if a.id not in aai]
    missing = ""
    if not_modelled:
        missing += f" Not modelled, so their damage is missing here: {', '.join(not_modelled)}."
    if not_in_run:
        missing += (
            f" No physical result for: {', '.join(not_in_run)}; run the physical analysis again "
            "to include them."
        )

    per_asset: list[AssetFinance] = []
    for a in portfolio.assets:
        if a.id not in aai:
            continue  # its damage is unknown: named in the detail, not assessed as zero
        if a.financialProfile is None:
            continue  # only assets with their own profile get a per-asset CRP (primary method)
        a_profile = resolve_profile(a.financialProfile, port_ep)
        # Per-asset carbon is not split out of the portfolio total yet -> 0 here.
        a_pair = ebitda_pair(a.financialProfile, port_ep, aai[a.id], 0.0)
        res = assess_ebitda(a_profile, a_pair.baseline, a_pair.stressed, eff_ref)
        per_asset.append(
            AssetFinance(
                assetId=a.id, name=a.name, model=a_pair.breakdown.get("model"), assessment=res
            )
        )

    lowest = min(primary["thresholds"], key=lambda e: e["dscr_min"])
    for word, outcome in (("baseline", portfolio_result.baseline), ("stressed", portfolio_result.stressed)):
        if outcome.minDscr < lowest["dscr_min"]:
            notes.append(f"The {word} DSCR {outcome.minDscr:.2f} is below the grid: the lowest rating, {lowest['rating']}, is used.")
    if port_profile.tax_rate or port_profile.ebitda_growth or port_profile.repayment != "annuity":
        repaid = "equal parts of the principal" if port_profile.repayment == "equal" else "a level payment"
        notes.append(f"Tax {port_profile.tax_rate:.4g}, EBITDA growth {port_profile.ebitda_growth:.4g} per year, debt repaid by {repaid}.")
    missing += "".join(f" {n}" for n in notes)

    return FinanceResult(
        currency=portfolio.currency,
        totalPhysicalAai=total_physical,
        transitionAnnualCost=transition,
        ratingMethod=primary["method"],
        ratingMethodLabel=primary["label"],
        ratingMethodSource=primary["source"],
        ratingThresholds=_camel_thresholds(primary["thresholds"]),
        methodsCompared=methods_compared,
        financialModel=port_pair.breakdown.get("model"),
        portfolioBreakdown=port_pair.breakdown,
        portfolio=portfolio_result,
        perAsset=per_asset,
        detail=(
            f"Climate risk premium {portfolio_result.crpBps:+.0f} bps "
            f"({portfolio_result.baseline.rating} to {portfolio_result.stressed.rating})"
            + (f".{missing}" if missing else "")
        ),
        perilsNotModelled=not_modelled,
    )
