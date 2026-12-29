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
    POST /api/physical-risk/session/{sid}/load-library -> Portfolio (one library written into its inputs)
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
from backend.results.analysis import required

from . import worker
from .entities import (
    RUN_KINDS,
    MeasureSpec,
    PhysicalRunOutput,
    Portfolio,
    Run,
    Scenario,
)
from .finance import FinanceResult, compute_finance
from .libraries import libraries_payload
from .load_library import load_into
from .seed import portfolio_from_model
from .store import store
from .transition import TransitionResult, compute_transition_risk

project_currency = use("project_settings.currency")
actor_context = use("events.actor_context")
limits = use("project_settings.limits")
run_settings = use("project_settings.run_settings")
model_store = use("session.model_store")

router = APIRouter(prefix="/api/physical-risk", tags=["physical-risk"])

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
    """Body of ``POST /seed-from-model``."""

    defaultValuePerMw: float | None = Field(
        default=None, ge=0.0, description="Value per MW (or MWh of a store) of a unit whose sheet states no cost. None = such a unit is refused by name."
    )
    sessionId: str = "default"
    valueBasis: str = Field(
        default="auto", description="What an asset is worth: auto (overnight_cost, else capital_cost, else defaultValuePerMw), one of these columns, or per_mw."
    )
    classOfCarrier: dict[str, str] | None = Field(default=None, description="Vulnerability class by carrier; the others get a class with the name of the carrier.")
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
    nSamples: int | None = Field(default=None, ge=2, description="Monte-Carlo samples; a variance needs at least 2. None = the scenario's hazard.nSamples.")
    measures: list[MeasureSpec] = Field(default_factory=list)
    peril: str | None = Field(default=None, description="Cost-benefit peril override.")
    discountRate: float | None = Field(default=None, gt=-1.0)
    mriotType: str | None = Field(default=None, description="Input-output table; None = the scenario's.")
    mriotYear: int | None = Field(default=None, description="Year of the table; None = the scenario's.")


class LoadLibraryRequest(BaseModel):
    """Body for ``POST /session/{sid}/load-library``: whose values are written into the portfolio's inputs."""

    library: str = Field(description="vulnerability, hazard_curves, emission_factors, carbon_prices, financing, rating_grids, rating_spreads or generation.")
    item: str | None = Field(default=None, description="The entry of the library, where it has several (e.g. the NGFS scenario).")
    classes: list[str] | None = Field(default=None, description="For vulnerability: the classes that get the curves; None = those of the assets.")


class TransitionRequest(BaseModel):
    """Optional overrides for ``POST /session/{sid}/transition``."""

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
            value_per_mw=req.defaultValuePerMw,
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


def _discount_rate(portfolio: Portfolio, stated: float | None = None) -> float | None:
    """The rate stated for this call, else the portfolio's, else the project's (Settings)."""
    for rate in (stated, portfolio.scenario.discountRate):
        if rate is not None:
            return rate
    reader = run_settings.reader()
    rate = reader.read(model_store.get_app_state(actor_context.current().session_id or "default")).get("discountRate")
    return reader.fill_unset({"discountRate": rate}, {})[0].get("discountRate")


def _transition(portfolio: Portfolio, stated: float | None = None, only_year: int | None = None) -> TransitionResult:
    rate = required(_discount_rate(portfolio, stated), "The discount rate", "Settings > Discount rate, or Results > Climate risk > Scenarios (discountRate)")
    return compute_transition_risk(portfolio, rate, only_year)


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


@router.post("/session/{sid}/load-library", response_model=Portfolio)
def load_library(sid: str, body: LoadLibraryRequest) -> Portfolio:
    """Write the values of one library into the inputs of the portfolio, where they can be seen and edited."""
    portfolio = _portfolio(sid)
    try:
        filled = load_into(portfolio, body.library, body.item, body.classes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return store.save_session(sid, filled) or filled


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

    asked = body.scenario or Scenario()
    scenario = Scenario(
        rcp=asked.rcp or portfolio.scenario.climate,
        horizon=portfolio.scenario.horizonYear if asked.horizon is None else asked.horizon,
    )
    options: dict[str, Any] = {
        "nSamples": body.nSamples,
        "measures": body.measures,
        "peril": body.peril,
        "discountRate": _discount_rate(portfolio, body.discountRate),
        "mriotType": body.mriotType,
        "mriotYear": body.mriotYear,
        "limits": {k: limits.of_request(k) for k in ("limitResultRows",)},
    }
    try:
        worker.build_request(body.kind, portfolio, perils, scenario, options)  # refuses a missing input here, before the queue
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
    try:
        return _transition(portfolio, req.discountRate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    try:
        return compute_finance(portfolio, run.result, body.transitionCost)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/session/{sid}/report")
def report(sid: str) -> dict[str, Any]:
    """JSON report bundle: portfolio + latest done result per run kind + transition/finance.

    ``results[kind]`` is null when that kind was never computed. ``errors`` holds the reason for
    each kind whose latest run failed (a result beside it is from an earlier run), and
    ``financeDetail`` says why ``finance`` is null, ``transitionDetail`` why ``transition`` is.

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

    transition = None
    transition_detail: str | None = None
    try:
        transition = _transition(portfolio)
    except ValueError as exc:
        transition_detail = f"Not computed: {exc}"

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
        year = portfolio.scenario.horizonYear
        try:
            at_horizon = _transition(portfolio, only_year=year) if transition and year is not None else None
            finance = compute_finance(portfolio, physical, at_horizon.totalCostByYear[0] if at_horizon else 0.0)
            if at_horizon is None:
                finance.detail = f"{finance.detail} Without a carbon cost: {transition_detail or 'no horizon year is given.'}"
            elif at_horizon.detail:
                finance.detail = f"{finance.detail} Carbon cost of {year}: {at_horizon.detail}"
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
        "transitionDetail": transition_detail,
        "finance": finance,
        "financeDetail": finance_detail,
    }
