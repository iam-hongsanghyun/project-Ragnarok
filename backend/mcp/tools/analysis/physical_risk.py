"""Physical-risk tools: the climate-damage subsystem with its OWN server-minted session id (distinct from the model session).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

Seed a portfolio from the current model, tune its scenario, run the CLIMADA analysis, and read transition / finance / report
results. Non-destructive to the model: no tool here edits the working network, so they run without the confirm gate (except
physical_risk_edit_assets, which can remove assets of the portfolio); the run
tool is open-world since it may drive the real CLIMADA worker.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

# Side-effecting on the physical-risk store but NOT destructive to the model.
_PR_WRITE_ANN = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, openWorldHint=False
)


# The run invokes the CLIMADA worker (external compute) → open-world.
_PR_RUN_ANN = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, openWorldHint=True
)


_PR_NO_SESSION = {
    "error": "no physical-risk session — call physical_risk_seed first.",
    "hint": "physical_risk_seed builds a portfolio from the current model and caches its session id.",
}


def _pr_session(session_id: str | None) -> str | None:
    """Resolve a physical-risk session id: the arg, else the client's cached one."""
    return session_id or get_client().physical_risk_session_id


def _merge_profile(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """``new`` over ``old``; a null value clears the field."""
    return {k: v for k, v in {**(old or {}), **new}.items() if v is not None}


@mcp.tool(
    annotations=_RO,
    description="The physical-risk methodology libraries: perils, climate/NGFS scenarios, vulnerability classes, impact functions, hazard curves, carbon prices, sector factors and finance reference. No calculation reads a value from them: physical_risk_load_library writes the ones you choose into the portfolio.",
)
async def physical_risk_libraries() -> Any:
    return await get_client().physical_risk_libraries()


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description="Start a physical climate-risk analysis (flood, heatwave, wildfire damage to assets): seed a physical-risk portfolio from the CURRENT working model (one exposure per generator / storage unit with coordinates; components names other sheets: stores, links, lines, transformers, the last three as the line between their buses). value_basis says what an asset is worth: auto (overnight_cost, else capital_cost, else default_value_per_mw; a unit without any of them is refused by name), overnight_cost, capital_cost or per_mw. class_of_carrier {carrier: vulnerability class id} gives the class of the assets; the others get a class named like their carrier. keep_scenario=true keeps the scenario, curves and financial profile of the seeded session; otherwise they start empty. The notes say what each value was read from and which units were left out. Mints a physical-risk session, caches it for the other physical_risk_* tools, and returns the session id, asset count and a few sample assets. Non-destructive to the model.",
)
async def physical_risk_seed(
    default_value_per_mw: float | None = None, confirm: bool = False, value_basis: str | None = None,
    class_of_carrier: dict[str, str] | None = None, components: list[str] | None = None, keep_scenario: bool = False,
) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Start a physical-risk portfolio from the working model.", {
            "default_value_per_mw": default_value_per_mw, "value_basis": value_basis, "class_of_carrier": class_of_carrier,
            "components": components, "keep_scenario": keep_scenario,
        })
    client = get_client()
    portfolio = await client.physical_risk_seed(
        default_value_per_mw=default_value_per_mw, valueBasis=value_basis, classOfCarrier=class_of_carrier, components=components,
        scenarioOf=client.physical_risk_session_id if keep_scenario else None,
    )
    assets = portfolio.get("assets", []) if isinstance(portfolio, dict) else []
    return {
        "sessionId": portfolio.get("sessionId") if isinstance(portfolio, dict) else None,
        "assetCount": len(assets),
        "currency": portfolio.get("currency") if isinstance(portfolio, dict) else None,
        "sampleAssets": assets[:5],
        "portfolioNotes": portfolio.get("notes") if isinstance(portfolio, dict) else None,
        "notes": (
            "This physical-risk session is now the default for the other "
            "physical_risk_* tools. Set the scenario and the damage curves with physical_risk_set_scenario "
            "(or physical_risk_load_library), then physical_risk_run."
        ),
    }


@mcp.tool(
    annotations=_RO,
    description="The physical-risk portfolio (assets + scenario config) for a session. session_id: the portfolio open on the screen is app state key ui:physical-risk-session-id (get_app_state); every physical_risk_* tool takes it. Defaults to the seeded session.",
)
async def physical_risk_get_portfolio(session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_get_portfolio(sid)


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description=(
        "Update the portfolio's scenario in place: set any of perils (peril ids), climate (RCP/SSP id), horizon_year, sector, "
        "transition (NGFS scenario id, a name only: the prices are carbon_prices), anchor_years (climate years up to the horizon, passed to the CLIMADA worker), discount_rate (a share per year), "
        "vulnerability_overrides {class id: {tcVHalf (m/s), wfMaxMdd (0-1), floodMdr [damage ratio per depth point], eqMdr [per MMI point]}} "
        "(fields not stated stay as they are, null clears a field or a class; a run needs the curves of its perils for every class of the assets and names what is missing), "
        "catalog_curves {peril: {intensity [..], damage [0-1 of the largest damage of the class]}} (hail, landslide, tc_rain, drought, crop_yield, low_flow, heatwave; null clears one), "
        "supplier_country (ISO3 country of the suppliers of every asset without its own supplierCountry), mriot_type and mriot_year (input-output table) for a supply-chain run, "
        "usd_rate (project currency for one USD; physical_risk_load_library converts library values with it), carbon_prices {year: project currency per tCO2} "
        "(needed by physical_risk_transition), sector_factors {sector id: tCO2e per million of the project currency}, transition_from_year / transition_to_year, "
        "hazard (options of the CLIMADA worker, merged, null clears one: returnPeriods [years], tcFutureMethod 'data' | 'knutson', tcRefYear 2040 | 2060 | 2080, "
        "rfScenario rcp26 | rcp60 | rcp85, rfYearRange as 2030_2050, windstormImpf schwierz | welker, windstormGcm, seaLevelRiseM, lineResolutionDeg, linePoints, wfSteepness (1/K) and wfMidpointK (wildfire curve), nSamples, calibrationMaxVHalf (m/s), "
        "exposureRange / vulnerabilityRange / frequencyRange: shares up and down of the uncertainty run) and financial_profile (needed by physical_risk_finance; keys are merged, null "
        "clears one): capex, annualEbitda, horizonYears, debtFraction, debtTenorYears, riskFreeRate, baselineSpreadBps, baselineEquityRate, "
        "taxRate, depreciationYears, ebitdaGrowth, repayment 'annuity' | 'equal', ratingGrids {id: {label, source, thresholds [{dscrMin, rating}]}}, ratingMethod, ratingMethods (ids of the grids to use), customRatingThresholds [{dscrMin, rating}] (method 'custom'), ratingSpreads {rating: bps} (needed for every rating the result can have), "
        " financialModel 'generic' | 'power_gen'; for power_gen also "
        "capacityMw, powerPrice (per MWh), capacityFactor, plantFuel, fixedOpex, opexPerMwh and the stress channels dispatchPenalty, "
        "outageRate, capacityDerate, efficiencyLoss (0-1). Ids and curve points are in physical_risk_libraries. Reads the portfolio, patches "
        "only the provided fields, writes it back, and returns the updated scenario. Defaults to the seeded session."
    ),
)
async def physical_risk_set_scenario(
    perils: list[str] | None = None,
    climate: str | None = None,
    horizon_year: int | None = None,
    sector: str | None = None,
    session_id: str | None = None,
    transition: str | None = None,
    anchor_years: list[int] | None = None,
    discount_rate: float | None = None,
    vulnerability_overrides: dict[str, dict[str, Any] | None] | None = None,
    financial_profile: dict[str, Any] | None = None,
    confirm: bool = False,
    usd_rate: float | None = None,
    carbon_prices: dict[str, float] | None = None,
    sector_factors: dict[str, float] | None = None,
    transition_from_year: int | None = None,
    transition_to_year: int | None = None,
    hazard: dict[str, Any] | None = None,
    catalog_curves: dict[str, dict[str, Any] | None] | None = None,
    supplier_country: str | None = None,
    mriot_type: str | None = None,
    mriot_year: int | None = None,
) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    client = get_client()
    portfolio = await client.physical_risk_get_portfolio(sid)
    if not isinstance(portfolio, dict):
        return {"error": "physical-risk session not found", "sessionId": sid}
    scenario = dict(portfolio.get("scenario") or {})
    if perils is not None:
        scenario["perils"] = perils
    if climate is not None:
        scenario["climate"] = climate
    if horizon_year is not None:
        scenario["horizonYear"] = horizon_year
    if sector is not None:
        scenario["sector"] = sector
    if transition is not None:
        scenario["transition"] = transition
    if anchor_years is not None:
        scenario["anchorYears"] = anchor_years
    if discount_rate is not None:
        scenario["discountRate"] = discount_rate
    if vulnerability_overrides is not None:
        merged = dict(scenario.get("vulnerabilityOverrides") or {})
        for name, patch in vulnerability_overrides.items():  # field by field; null clears a field or a whole class
            fields = {} if patch is None else {**(merged.get(name) or {}), **patch}
            merged[name] = {k: v for k, v in fields.items() if v is not None}
        scenario["vulnerabilityOverrides"] = {k: v for k, v in merged.items() if v}
    for name, stated in (
        ("usdRate", usd_rate), ("carbonPrices", carbon_prices), ("sectorFactors", sector_factors),
        ("transitionFromYear", transition_from_year), ("transitionToYear", transition_to_year), ("mriotYear", mriot_year),
    ):
        if stated is not None:
            scenario[name] = stated or None  # an empty table, or 0, clears it
    for name, text in (("supplierCountry", supplier_country), ("mriotType", mriot_type)):
        if text is not None:
            scenario[name] = text
    if catalog_curves is not None:
        scenario["catalogCurves"] = {k: v for k, v in {**(scenario.get("catalogCurves") or {}), **catalog_curves}.items() if v}
    if hazard is not None:
        scenario["hazard"] = _merge_profile(scenario.get("hazard"), hazard)
    if financial_profile is not None:
        scenario["financialProfile"] = _merge_profile(scenario.get("financialProfile"), financial_profile)
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Change the scenario of the physical-risk portfolio.", {"sessionId": sid, "scenario": scenario})
    portfolio["scenario"] = scenario
    updated = await client.physical_risk_put_portfolio(sid, portfolio)
    return {
        "sessionId": sid,
        "scenario": updated.get("scenario") if isinstance(updated, dict) else scenario,
    }


@mcp.tool(
    annotations=_MUT,
    description=(
        "Edit the assets of the physical-risk portfolio (not the model): change, add or remove. 'assets' is a list of objects; one with "
        "the id (or the exact name) of an existing asset changes only the fields given, any other is added and needs name, lat, lon and value. "
        "Fields: name, kind 'generator' | 'storage' | 'store' | 'link' | 'line' | 'transformer', lat, lon, value (value at risk, in the project's currency), vulnerabilityClass (its curves are vulnerability_overrides of "
        "physical_risk_set_scenario), carrier, sector, supplierCountry (ISO3), geometry (GeoJSON LineString or Polygon, null = the point), annualEmissionsTco2e (null = value x the factor of the sector), financialProfile (the asset's own project "
        "economics, same keys as in physical_risk_set_scenario; null = the portfolio's). 'remove' lists asset ids or names. "
        "Without confirm=true returns what would change. Defaults to the seeded session."
    ),
)
async def physical_risk_edit_assets(
    assets: list[dict[str, Any]] | None = None,
    remove: list[str] | None = None,
    session_id: str | None = None,
    confirm: bool = False,
) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    client = get_client()
    portfolio = await client.physical_risk_get_portfolio(sid)
    if not isinstance(portfolio, dict):
        return {"error": "physical-risk session not found", "sessionId": sid}
    rows: list[dict[str, Any]] = [dict(a) for a in portfolio.get("assets") or []]

    def find(key: Any) -> list[int]:
        by_id = [i for i, a in enumerate(rows) if a.get("id") == key]
        return by_id or [i for i, a in enumerate(rows) if a.get("name") == key]

    added: list[Any] = []
    changed: list[Any] = []
    removed: list[Any] = []
    for key in remove or []:
        hits = find(key)
        if len(hits) != 1:
            return {"error": f"{len(hits)} assets match {key!r}; pass one asset id from physical_risk_get_portfolio."}
        removed.append(rows.pop(hits[0]).get("name"))
    for patch in assets or []:
        if "currency" in patch:
            return {"error": "an asset has no currency of its own: every value is in the project's currency (get_run_settings: currencyCode)."}
        key = patch.get("id", patch.get("name"))
        hits = find(key) if key is not None else []
        if len(hits) > 1:
            return {"error": f"{len(hits)} assets match {key!r}; pass the asset id from physical_risk_get_portfolio."}
        if hits:
            rows[hits[0]].update(patch)
            changed.append(rows[hits[0]].get("name"))
            continue
        missing = [k for k in ("name", "lat", "lon", "value") if patch.get(k) is None]
        if missing:
            return {"error": f"no asset matches {key!r}, and a new one also needs {', '.join(missing)}."}
        rows.append(dict(patch))
        added.append(patch["name"])
    plan = {"added": added, "changed": changed, "removed": removed, "assetCount": len(rows)}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Edit the assets of the physical-risk portfolio.", {**plan, "assets": assets or [], "remove": remove or []})
    portfolio["assets"] = rows
    await client.physical_risk_put_portfolio(sid, portfolio)
    return {"status": "applied", "sessionId": sid, **plan}


@mcp.tool(
    annotations=_PR_RUN_ANN,
    description="Submit a physical-risk analysis (kind: physical (default) | uncertainty | cost-benefit | supply-chain | calibration | forecast) for the seeded portfolio and POLL to completion up to poll_seconds. Uses the portfolio's scenario; perils, climate (RCP/SSP id) and horizon_year state others for this run only. Returns the result when done, else {status:'running', runId, ...} to keep polling with physical_risk_get_run. A run that lacks an input stops at once and names it and where to enter it. Computed by the CLIMADA worker: a run it cannot do (not installed, turned off, failed, no forecast published) returns status 'error' with the reason and no numbers; a peril it failed on has aaiAgg null and the reason in its detail, which means unknown damage, not zero. samples (kind 'uncertainty', default hazard.nSamples of the scenario, else 50, at least 2, no upper limit) is the base number of the Sobol design: the run evaluates samples x (ranges stated + 2) points, the nSamples of the result. Kind 'cost-benefit' (adaptation) takes measures [{name, cost, damageReduction (0-1), hazardFreqCutoff (events per year), riskTransfAttach (insurance deductible), riskTransfCover (insurance limit)}] (required), peril (measures and uncertainty are calculated for tropical cyclone only; detail says so when another is asked) and discount_rate (default the scenario's, else the project's). Kind 'calibration' compares the tropical-cyclone damage curve with recorded losses of the region; kind 'forecast' reads the storms forecast now. Kind 'supply-chain' needs mriot_type, mriot_year and the country of the suppliers (supplier_country of the scenario or supplierCountry of an asset; the first two default to the scenario's). A supply-chain run carries the expected yearly direct loss of each asset once through an input-output table, in the country of its suppliers and its sector, one unit of damage as one unit of lost final demand: every loss in it is in `unit` (currency per year), amplification = totalIndirect / directPropagated. `detail` names assets that could not be placed and what limitResultRows left out of the sector list.",
)
async def physical_risk_run(
    kind: str = "physical",
    perils: list[str] | None = None,
    session_id: str | None = None,
    poll_seconds: float = 90.0,
    samples: int | None = None,
    measures: list[dict[str, Any]] | None = None,
    peril: str | None = None,
    discount_rate: float | None = None,
    mriot_type: str | None = None,
    mriot_year: int | None = None,
    climate: str | None = None,
    horizon_year: int | None = None,
) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    client = get_client()
    portfolio = await client.physical_risk_get_portfolio(sid)
    if not isinstance(portfolio, dict):
        return {"error": "physical-risk session not found", "sessionId": sid}
    scenario_cfg = portfolio.get("scenario") or {}
    run_perils = perils if perils is not None else list(scenario_cfg.get("perils") or [])
    scenario = {
        "rcp": climate or scenario_cfg.get("climate") or "",
        "horizon": horizon_year or scenario_cfg.get("horizonYear"),
    }
    submitted = await client.physical_risk_submit_run(
        sid, kind, perils=run_perils, scenario=scenario, samples=samples,
        measures=measures, peril=peril, discountRate=discount_rate, mriotType=mriot_type, mriotYear=mriot_year,
    )
    run_id = submitted.get("id") if isinstance(submitted, dict) else None
    if not run_id:
        return {"status": "error", "sessionId": sid, "detail": submitted}

    deadline = time.monotonic() + max(0.0, poll_seconds)
    run = submitted
    while True:
        status = run.get("status") if isinstance(run, dict) else None
        if status in ("done", "error"):
            break
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(2.0)
        run = await client.physical_risk_get_run(sid, run_id)

    status = run.get("status") if isinstance(run, dict) else None
    if status == "done":
        return {
            "status": "done",
            "runId": run_id,
            "sessionId": sid,
            "result": run.get("result"),
        }
    if status == "error":
        return {
            "status": "error",
            "runId": run_id,
            "sessionId": sid,
            "error": run.get("error"),
        }
    return {
        "status": "running",
        "runId": run_id,
        "sessionId": sid,
        "hint": "call physical_risk_get_run to keep polling",
    }


@mcp.tool(
    annotations=_RO,
    description="Poll one physical-risk run by id (a pure status read). Defaults to the seeded session. Use after physical_risk_run returns status 'running'.",
)
async def physical_risk_get_run(run_id: str, session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_get_run(sid, run_id)


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description="Compute the portfolio's transition (carbon-cost) risk: emissions x the carbon prices of the scenario. Needs carbon_prices, and for each asset its emissions or a factor of its sector; a missing one is named. discount_rate (0-1) replaces the portfolio's, else the project's, for this call only. Defaults to the seeded session.",
)
async def physical_risk_transition(
    session_id: str | None = None, discount_rate: float | None = None
) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_transition(sid, discount_rate=discount_rate)


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description="Compute the Climate Risk Premium (finance) for a DONE physical run — needs the financial profile of the portfolio scenario (capex, horizonYears, debtFraction with its debt terms, baselineEquityRate, annualEbitda or the power_gen fields, ratingGrids, ratingSpreads); a missing field is named. Pass the run_id from physical_risk_run. transition_cost is the yearly carbon cost added to the stress (default 0; the screen passes the last value of totalCostByYear from physical_risk_transition, physical_risk_report the one at the horizon year). Defaults to the seeded session.",
)
async def physical_risk_finance(
    run_id: str, session_id: str | None = None, transition_cost: float | None = None
) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_finance(sid, run_id, transition_cost=transition_cost)


@mcp.tool(
    annotations=_RO,
    description="The physical-risk report bundle for a session: portfolio, latest result per run kind, transition and (when available) finance. A null result was never computed; errors has the reason for each kind whose latest run failed, financeDetail why finance is null and transitionDetail why transition is. Defaults to the seeded session.",
)
async def physical_risk_report(session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_report(sid)


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description=(
        "Write the values of one shipped library into the inputs of the physical-risk portfolio, over what is there; nothing is loaded unless you call this. library: "
        "vulnerability (damage curves of the classes in 'classes', blank = those of the assets, from the library class 'item', blank = the one of the same name), "
        "hazard_curves (wildfire curve and the curves of the catalog perils; item = one peril), emission_factors (item = one sector), carbon_prices (item = NGFS scenario id, required), "
        "financing, rating_grids (item = one grid), rating_spreads, generation (item = fuel). Values in USD are converted with usd_rate of the scenario. Returns the scenario; "
        "change any value afterwards with physical_risk_set_scenario. Ids and values are in physical_risk_libraries. Defaults to the seeded session."
    ),
)
async def physical_risk_load_library(
    library: str, item: str | None = None, classes: list[str] | None = None, session_id: str | None = None, confirm: bool = False,
) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Write library values into the inputs of the physical-risk portfolio.", {"sessionId": sid, "library": library, "item": item, "classes": classes})
    updated = await get_client().physical_risk_load_library(sid, library, item=item, classes=classes)
    return {"sessionId": sid, "scenario": updated.get("scenario") if isinstance(updated, dict) else updated}


# Tool areas (see catalogue.py).
declare_areas({
    "physical_risk_libraries": "physical_risk",
    "physical_risk_seed": "physical_risk",
    "physical_risk_get_portfolio": "physical_risk",
    "physical_risk_set_scenario": "physical_risk",
    "physical_risk_edit_assets": "physical_risk",
    "physical_risk_run": "physical_risk",
    "physical_risk_get_run": "physical_risk",
    "physical_risk_transition": "physical_risk",
    "physical_risk_finance": "physical_risk",
    "physical_risk_report": "physical_risk",
    "physical_risk_load_library": "physical_risk",
})
