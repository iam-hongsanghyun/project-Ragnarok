"""``/api/physical-risk/*`` — native physical-climate-risk capability.

A faithful port of the user's standalone ``climaterisk`` orchestration into
Ragnarok. Transition (NGFS carbon cost) and finance (climate risk premium) are
REAL ported math; the run kinds (physical, uncertainty, cost-benefit,
supply-chain, calibration, forecast) are computed by the CLIMADA worker. A run it
cannot do ends with status ``error`` and the reason, without numbers (see
:mod:`backend.results.analysis.climate_risk.engine`).

Endpoints::

    POST /api/physical-risk/seed-from-model         -> Portfolio (from the live model)
    GET  /api/physical-risk/session/{sid}           -> Portfolio
    PUT  /api/physical-risk/session/{sid}           -> Portfolio (full-model sync)
    GET  /api/physical-risk/libraries               -> Libraries (vendored methodology data)
    POST /api/physical-risk/session/{sid}/run       -> Run (queued; body.kind selects the analysis;
                                                        executes async on a background thread)
    GET  /api/physical-risk/session/{sid}/run/{rid} -> Run (+ result when done; pure status read)
    POST /api/physical-risk/session/{sid}/transition -> TransitionResult (synchronous, REAL)
    POST /api/physical-risk/session/{sid}/finance   -> FinanceResult (synchronous, REAL)
    GET  /api/physical-risk/session/{sid}/report    -> JSON report bundle
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from .entities import (
    RUN_KINDS,
    MeasureSpec,
    PhysicalRunOutput,
    Portfolio,
    Run,
    Scenario,
)
from .finance import FinanceResult, compute_finance
from .libraries import libraries_payload, load_libraries
from .seed import portfolio_from_model
from .store import store
from .transition import TransitionResult, compute_transition_risk

project_currency = use("project_settings.currency")
limits = use("project_settings.limits")
model_store = use("session.model_store")

router = APIRouter(prefix="/api/physical-risk", tags=["physical-risk"])

# Default value-per-MW used when a unit has no ``capital_cost`` — a placeholder
# order-of-magnitude for a generic power asset, overridable per seed request.
_DEFAULT_VALUE_PER_MW = 1_000_000.0

# Report keys per run kind (camelCase JSON contract).
_REPORT_KIND_KEYS: dict[str, str] = {
    "physical": "physical",
    "uncertainty": "uncertainty",
    "cost-benefit": "costBenefit",
    "supply-chain": "supplyChain",
    "calibration": "calibration",
    "forecast": "forecast",
}


class SeedRequest(BaseModel):
    """Optional overrides for ``POST /seed-from-model``."""

    defaultValuePerMw: float = _DEFAULT_VALUE_PER_MW
    sessionId: str = "default"
    valueBasis: str = Field(
        default="auto", description="What an asset is worth: auto (overnight_cost, else capital_cost, else per MW), one of these columns, or per_mw."
    )
    classOfCarrier: dict[str, str] | None = Field(default=None, description="Vulnerability class by carrier; the others go by the words in their name.")
    components: list[str] = Field(
        default=["generators", "storage_units"], description="Sheets whose rows become assets: also stores, links, lines, transformers."
    )
    scenarioOf: str | None = Field(default=None, description="Physical-risk session whose scenario, classes and financial profile are kept.")


class RunRequest(BaseModel):
    """Body for ``POST /session/{sid}/run`` — ``kind`` selects the analysis.

    Kind-specific parameters (ignored by the other kinds): ``nSamples`` (uncertainty),
    ``measures`` + ``peril`` + ``discountRate`` (cost-benefit), ``mriotType`` +
    ``mriotYear`` (supply-chain). ``perils``/``scenario`` default to the portfolio's
    stored scenario config, except the physical kind which keeps the Phase-0 contract
    (explicit non-empty ``perils`` required).
    """

    kind: str = "physical"
    perils: list[str] = []
    scenario: Scenario | None = None
    nSamples: int = Field(default=50, ge=2, description="Monte-Carlo samples; a variance needs at least 2.")
    measures: list[MeasureSpec] = Field(default_factory=list)
    peril: str | None = Field(default=None, description="Cost-benefit peril override.")
    discountRate: float | None = Field(default=None, gt=-1.0)
    mriotType: str = "WIOD16"
    mriotYear: int = 2010


class TransitionRequest(BaseModel):
    """Optional overrides for ``POST /session/{sid}/transition``."""

    scenario: str | None = Field(default=None, description="NGFS scenario id override.")
    discountRate: float | None = Field(default=None, gt=-1.0)


class FinanceRequest(BaseModel):
    """Body for ``POST /session/{sid}/finance``."""

    runId: str = Field(description="A completed physical run whose AAI stresses the cashflow.")
    transitionCost: float = Field(
        default=0.0, description="Annual transition carbon cost to add to the stress (below 0 = an income)."
    )


@router.post("/seed-from-model", response_model=Portfolio)
def seed_from_model(body: SeedRequest | None = None) -> Portfolio:
    """Build a portfolio from the current Ragnarok model and open a session."""
    req = body or SeedRequest()
    model = model_store.load_full_model(req.sessionId, static_only=True)
    if not model:
        raise HTTPException(status_code=400, detail="No working model loaded in this session.")
    try:
        portfolio, notes = portfolio_from_model(
            model,
            default_value_per_mw=req.defaultValuePerMw,
            currency=project_currency.of_project(req.sessionId).code,
            basis=req.valueBasis,
            of_carrier=req.classOfCarrier,
            components=req.components,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not portfolio.assets:
        raise HTTPException(
            status_code=400,
            detail=" ".join(["No placeable generators or storage units (need a bus with x/y coordinates)."
                             if req.components == ["generators", "storage_units"]
                             else f"No placeable {', '.join(req.components)} (need buses with x/y coordinates).", *notes]),
        )
    before = store.get_session(req.scenarioOf) if req.scenarioOf else None
    if before is not None:
        portfolio = portfolio.model_copy(update={"scenario": before.scenario})
    return store.create_session(portfolio)


def _portfolio(sid: str) -> Portfolio:
    """The portfolio of a physical-risk session in the project's currency as it is now; 404 if unknown."""
    portfolio = store.get_session(sid)
    if portfolio is None:
        raise HTTPException(status_code=404, detail="physical-risk session not found")
    code = project_currency.of_request().code
    if portfolio.currency != code:  # the project's currency was changed after the portfolio was made
        portfolio = store.save_session(sid, portfolio.model_copy(update={"currency": code})) or portfolio
    return portfolio


def _other_currency(portfolio: Portfolio, run: PhysicalRunOutput) -> str:
    """Why the damage of a run cannot be used with this portfolio; empty when both are in one currency."""
    if run.currency == portfolio.currency:
        return ""
    return f"The physical run was made in {run.currency} and the project is in {portfolio.currency}. Run the physical analysis again."


@router.get("/session/{sid}", response_model=Portfolio)
def get_session(sid: str) -> Portfolio:
    """Return the portfolio for a physical-risk session, or 404 if unknown."""
    portfolio = _portfolio(sid)
    return portfolio


@router.put("/session/{sid}", response_model=Portfolio)
def save_session(sid: str, portfolio: Portfolio) -> Portfolio:
    """Replace the stored portfolio for a session (full-model sync). 404 if unknown."""
    portfolio.currency = project_currency.of_request().code
    saved = store.save_session(sid, portfolio)
    if saved is None:
        raise HTTPException(status_code=404, detail="physical-risk session not found")
    return saved


@router.get("/libraries")
def libraries() -> dict[str, Any]:
    """The vendored methodology libraries, camelCased for the frontend.

    Keys: ``perils, scenarios, sectors, vulnerabilityClasses, impactFunctions,
    ngfsScenarios, financeChannels, dataSources`` (finance reference framework at
    ``financeChannels.reference``).
    """
    return libraries_payload()


@router.post("/session/{sid}/run", response_model=Run)
def submit_run(sid: str, body: RunRequest) -> Run:
    """Submit an analysis run for the session's portfolio (``kind`` selects it)."""
    if body.kind not in RUN_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"unknown run kind '{body.kind}' (expected one of {', '.join(RUN_KINDS)})",
        )
    portfolio = _portfolio(sid)
    if not portfolio.assets:
        raise HTTPException(status_code=400, detail="portfolio has no assets")

    perils = list(body.perils)
    if body.kind == "physical":
        if not perils:  # Phase-0 contract: the physical kind requires an explicit selection
            raise HTTPException(status_code=400, detail="no perils selected")
    elif not perils:
        perils = list(portfolio.scenario.perils)

    scenario = body.scenario or Scenario(
        rcp=portfolio.scenario.climate, horizon=portfolio.scenario.horizonYear
    )
    options: dict[str, Any] = {
        "nSamples": body.nSamples,
        "measures": body.measures,
        "peril": body.peril,
        "discountRate": (
            body.discountRate
            if body.discountRate is not None
            else portfolio.scenario.discountRate
        ),
        "mriotType": body.mriotType,
        "mriotYear": body.mriotYear,
        "limits": {k: limits.of_request(k) for k in ("limitResultRows",)},
    }
    run = store.submit_run(sid, body.kind, perils, scenario, options)
    if run is None:  # session vanished between the checks above and submit
        raise HTTPException(status_code=404, detail="physical-risk session not found")
    return run


@router.get("/session/{sid}/run/{rid}", response_model=Run)
def get_run(sid: str, rid: str) -> Run:
    """Poll a run — a pure status read; execution happens on a background thread.

    CLIMADA runs report queued/running until the worker finishes. A run it could
    not do has status 'error' and the reason in ``error``.
    """
    run = store.poll_run(rid, session_id=sid)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return run


@router.post("/session/{sid}/transition", response_model=TransitionResult)
def run_transition(sid: str, body: TransitionRequest | None = None) -> TransitionResult:
    """Compute the portfolio's transition (carbon-cost) risk — synchronous, REAL math."""
    portfolio = _portfolio(sid)
    req = body or TransitionRequest()
    return compute_transition_risk(
        portfolio, scenario=req.scenario, discount_rate=req.discountRate
    )


@router.post("/session/{sid}/finance", response_model=FinanceResult)
def run_finance(sid: str, body: FinanceRequest) -> FinanceResult:
    """Climate Risk Premium for a completed physical run — synchronous, REAL math.

    Cashflow -> NPV/IRR/DSCR -> rating -> CRP, baseline vs climate-stressed. Mirrors
    climaterisk's finance route validations.
    """
    portfolio = _portfolio(sid)
    run = store.poll_run(body.runId, session_id=sid)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run.status != "done" or not isinstance(run.result, PhysicalRunOutput):
        reason = f" This run failed: {run.error}" if run.error else ""
        raise HTTPException(
            status_code=400, detail=f"finance needs a completed run of kind 'physical'.{reason}"
        )
    if other := _other_currency(portfolio, run.result):
        raise HTTPException(status_code=400, detail=other)
    prof = portfolio.scenario.financialProfile
    is_power = prof is not None and prof.financialModel == "power_gen"
    if prof is None or prof.capex is None:
        raise HTTPException(
            status_code=400,
            detail="set a financial profile (CAPEX) on the portfolio scenario first",
        )
    if is_power and not (
        prof.capacityMw is not None and prof.powerPrice is not None and (prof.capacityFactor is not None or prof.plantFuel)
    ):
        raise HTTPException(
            status_code=400,
            detail="power-generation model needs capacity (MW), price (per MWh) and a "
            "capacity factor (or fuel type)",
        )
    if not is_power and prof.annualEbitda is None:
        raise HTTPException(
            status_code=400,
            detail="set a financial profile (CAPEX + annual EBITDA) on the portfolio "
            "scenario first",
        )
    libs = load_libraries()
    try:
        return compute_finance(
            portfolio,
            run.result,
            body.transitionCost,
            libs["finance_reference"],
            libs["finance_channels"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/session/{sid}/report")
def report(sid: str) -> dict[str, Any]:
    """JSON report bundle: portfolio + latest done result per run kind + transition/finance.

    ``results[kind]`` is null when that kind was never computed. ``errors`` holds the reason for
    each kind whose latest run failed (a result beside it is from an earlier run), and
    ``financeDetail`` says why ``finance`` is null.

    Transition is recomputed synchronously (as climaterisk's report route does). Finance is
    included when the portfolio carries a CAPEX-bearing financial profile AND a physical run
    has completed; its transition stress is the carbon cost of the horizon year.
    """
    portfolio = _portfolio(sid)

    latest = store.latest_results(sid)
    results: dict[str, Any] = {key: None for key in _REPORT_KIND_KEYS.values()}
    for kind, result in latest.items():
        results[_REPORT_KIND_KEYS.get(kind, kind)] = result
    failed = store.latest_errors(sid)
    errors = {_REPORT_KIND_KEYS.get(kind, kind): reason for kind, reason in failed.items()}

    transition = compute_transition_risk(portfolio)

    finance = None
    finance_detail: str | None = None
    prof = portfolio.scenario.financialProfile
    physical = latest.get("physical")
    if prof is None or prof.capex is None:
        finance_detail = "Not computed: the portfolio has no financial profile with a CAPEX."
    elif not isinstance(physical, PhysicalRunOutput):
        finance_detail = "Not computed: there is no completed physical run. " + (
            failed.get("physical") or "Run the physical analysis first."
        )
    elif other := _other_currency(portfolio, physical):
        finance_detail = f"Not computed: {other}"
    else:
        at_horizon = compute_transition_risk(portfolio, only_year=portfolio.scenario.horizonYear)
        libs = load_libraries()
        try:
            finance = compute_finance(
                portfolio,
                physical,
                at_horizon.totalCostByYear[0] if at_horizon.years else 0.0,
                libs["finance_reference"],
                libs["finance_channels"],
            )
            if at_horizon.detail:
                finance.detail = f"{finance.detail} Carbon cost of {portfolio.scenario.horizonYear}: {at_horizon.detail}"
        except ValueError as exc:
            finance_detail = f"Not computed: {exc}"

    return {
        "sessionId": sid,
        "generatedAt": datetime.now(UTC).isoformat(),
        "portfolio": portfolio,
        "summary": {
            "assetCount": len(portfolio.assets),
            "totalValue": round(sum(a.value for a in portfolio.assets), 2),
            "currency": portfolio.currency,
        },
        "results": results,
        "errors": errors,
        "transition": transition,
        "finance": finance,
        "financeDetail": finance_detail,
    }
