"""Bifrost MCP server — Ragnarok's tool catalog for any MCP-capable agent.

Read-only tools run freely. Mutating / expensive / live-network tools are
"GATE" tools: under the ``RAGNAROK_MCP_AUTONOMY`` guard they return a *preview*
unless called with ``confirm=true`` (see ``_needs_confirm``). Build/transform
tools that the API returns *without persisting* are applied back into the
session here, so their effect shows up live in the Ragnarok web UI when it is on the same session.

Everything is a thin wrapper over the REST API via :class:`RagnarokClient`; this
module imports nothing from ``backend.app``.
"""

from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .catalogue import AREAS, build_instructions, declare_areas, render_catalogue  # noqa: F401
from .client import RagnarokClient
from .tool_order import TOOL_ORDER

_INSTRUCTIONS = build_instructions()  # routing map + recipes, generated from catalogue.AREAS

# ── shared client (created in lifespan; lazily in tests / introspection) ────────
_client: RagnarokClient | None = None


def get_client() -> RagnarokClient:
    global _client
    if _client is None:
        _client = RagnarokClient()
    return _client


@asynccontextmanager
async def _lifespan(_server: FastMCP):
    global _client
    _client = RagnarokClient()
    try:
        yield {}
    finally:
        await _client.aclose()
        _client = None


mcp = FastMCP("ragnarok", instructions=_INSTRUCTIONS, lifespan=_lifespan)

_RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
# Shared annotation for in-session mutating tools (edits, transforms, model
# swaps). Live-network and physical-risk tools keep their own inline annotations.
_MUT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
)
# Writes one named setting or record: the same call twice gives the same state.
_EDIT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
# Puts work in the queue.
_SUBMIT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)


# ── autonomy guard ──────────────────────────────────────────────────────────────
def _autonomy() -> str:
    lvl = os.environ.get("RAGNAROK_MCP_AUTONOMY", "guided").lower()
    return lvl if lvl in ("auto", "guided", "manual") else "guided"


def _needs_confirm(cheap: bool) -> bool:
    """Whether a GATE tool must be called with confirm=true first.

    auto → never; manual → always; guided (default) → only non-cheap tools
    (imports, transforms, solves) — cheap in-session edits run.
    """
    lvl = _autonomy()
    if lvl == "auto":
        return False
    if lvl == "manual":
        return True
    return not cheap  # guided


def _preview(effect: str, would_send: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "preview",
        "effect": effect,
        "wouldSend": would_send,
        "autonomy": _autonomy(),
        "confirmHint": "Re-invoke this tool with confirm=true to apply.",
    }


def _gated_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """``_preview`` for a tool whose preview is the backend's own dry run: its result, marked as a preview."""
    return {
        "status": "preview",
        "autonomy": _autonomy(),
        "confirmHint": "Re-invoke with confirm=true to apply.",
        **preview,
    }


@mcp.tool(
    annotations=_RO,
    description="Full analytics for a stored run: summary, carrier mix, cost, emissions, adequacy. Cite these numbers in reports rather than composing figures.",
)
async def get_analytics(run_name: str) -> Any:
    return await get_client().get_analytics(run_name)


@mcp.tool(
    annotations=_RO,
    description="List the report perspectives (policy maker, investor, PPA buyer, lender, procurement) with their audience and section outline. A perspective defines which sections a report contains and the key question each answers.",
)
async def list_report_perspectives() -> Any:
    return await get_client().list_report_perspectives()


@mcp.tool(
    annotations=_RO,
    description="Assemble the deterministic report document for a stored run under a perspective (run_name may be 'latest'). Sections carry KPI, chart, table and templated-narrative blocks read verbatim from the stored solve payload. When authoring prose around a report, keep every figure exactly as this document states it — write narrative, never numbers.",
)
async def get_report(run_name: str, perspective: str) -> Any:
    return await get_client().get_report(run_name, perspective)


@mcp.tool(
    annotations=_RO,
    description="A specific derived metric for a stored run: hourly dispatch by carrier (dispatch_by_carrier), duration curve, generation series. Windowed + downsampled.",
)
async def get_derived(
    run_name: str,
    metric: str,
    start: int = 0,
    end: int | None = None,
    max_points: int | None = None,
) -> Any:
    params: dict[str, Any] = {"start": start}
    if end is not None:
        params["end"] = end
    if max_points is not None:
        params["maxPoints"] = max_points
    return await get_client().get_derived(run_name, metric, **params)


_ANALYTICS_REFERENCE: list[dict[str, Any]] = [
    {
        "optionKey": "reserveConfig",
        "resultKey": "reserve",
        "purpose": "Operating-reserve co-optimization — units keep headroom to cover a contingency; surfaces a reserve price alongside the energy price.",
        "config": {
            "enabled": "bool",
            "requirementType": "'fraction' | 'largestUnit' | 'both'",
            "fraction": "share of demand held as spinning reserve (0.1 = 10%)",
            "providers": "'all' | 'thermal' (thermal excludes variable renewables)",
            "reserveCost": "currency/MW added to the objective (usually 0)",
        },
    },
    {
        "optionKey": "outageMcConfig",
        "resultKey": "outageMc",
        "purpose": "Thermal forced-outage Monte Carlo — samples random up/down states (EFOR + repair time) across synthetic years; reports the LOLE / EUE distribution.",
        "config": {
            "enabled": "bool",
            "nMembers": "Monte-Carlo samples (synthetic years)",
            "seed": "int",
            "forcedOutageRate": "EFOR fallback when a generator has no explicit rate",
            "mttrHours": "mean time to repair, hours",
            "includeRenewableEnsemble": "bool",
            "physicalRiskUplift": "bool — raise each generator's FOR by its Physical Risk portfolio damage ratio before sampling",
            "physicalRiskSessionId": "Physical Risk session id to source the damage ratios from (see the physical_risk_* tools)",
        },
    },
    {
        "optionKey": "rampConfig",
        "resultKey": "ramp",
        "purpose": "Default ramp rate (fraction of p_nom per HOUR) for units without their own: written into RAGNAROK_TimeUnits terms, converted for the run's weights (min(1, rate x hours per snapshot)) and enforced by PyPSA's native ramp constraint (also across rolling windows).",
        "config": {
            "enabled": "bool",
            "rampLimitUp": "max upward ramp, fraction of p_nom per hour (0.5 = 50%/h)",
            "rampLimitDown": "max downward ramp, fraction of p_nom per hour",
            "appliesTo": "'all' | 'thermal' (thermal excludes variable renewables)",
        },
    },
    {
        "optionKey": "correlatedSamplingConfig",
        "resultKey": "correlatedSampling",
        "purpose": "Correlated multi-driver Monte Carlo — a common weather stress pushes demand up while renewable output and hydro inflow drop together (cold-calm event).",
        "config": {
            "enabled": "bool",
            "nMembers": "Monte-Carlo samples (synthetic years)",
            "seed": "int",
            "loadSensitivity": "demand sensitivity to the common stress factor",
            "renewableSensitivity": "renewable-output sensitivity to the stress factor",
            "inflowSensitivity": "hydro-inflow sensitivity to the stress factor",
            "loadStd": "idiosyncratic demand noise, std dev",
            "renewableStd": "idiosyncratic renewable noise, std dev",
            "inflowStd": "idiosyncratic hydro-inflow noise, std dev",
        },
    },
    {
        "optionKey": "elccConfig",
        "resultKey": "elcc",
        "purpose": "Effective Load-Carrying Capability (capacity credit) — the firm MW each resource can replace at equal reliability (LOLE), by binary search on the outage-inclusive LOLE.",
        "config": {
            "enabled": "bool",
            "nMembers": "Monte-Carlo samples for the outage-inclusive LOLE",
            "seed": "int",
            "forcedOutageRate": "EFOR fallback when a generator has no explicit rate",
            "mttrHours": "mean time to repair, hours",
            "carriers": "carriers to evaluate; empty = auto (variable renewables + storage)",
        },
    },
    {
        "optionKey": "convergenceConfig",
        "resultKey": "convergenceSampling",
        "purpose": "Convergence-controlled sampling — draws the forced-outage Monte Carlo in batches until the target metric's standard error falls below a tolerance; optional maintenance placement.",
        "config": {
            "enabled": "bool",
            "targetMetric": "'eue' | 'lole'",
            "tolerance": "relative standard error at which sampling stops",
            "batchSize": "samples drawn per batch",
            "maxMembers": "hard cap on total samples even if not converged",
            "seed": "int",
            "forcedOutageRate": "EFOR fallback when a generator has no explicit rate",
            "mttrHours": "mean time to repair, hours",
            "maintenanceEnabled": "bool — schedule planned outages into low-load windows",
            "maintenanceWeeks": "length of each planned maintenance outage, weeks",
            "maintenanceCarriers": "carriers to schedule maintenance for; empty = auto",
        },
    },
    {
        "optionKey": "lmpDecompositionConfig",
        "resultKey": "lmpDecomposition",
        "purpose": "LMP decomposition — splits each bus's locational marginal price into energy vs congestion components and reports congestion rent per line/link. Post-process only; does not change the solve.",
        "config": {
            "enabled": "bool",
            "referenceMode": "'load-weighted' | 'min' | 'bus'",
            "referenceBus": "bus used as the energy-price reference (only when referenceMode == 'bus')",
        },
    },
]


@mcp.tool(
    annotations=_RO,
    description="Reliability and adequacy (loss of load, LOLE, EENS) and market analytics: the seven solve-mode reliability/market analytics (reserves, forced-outage Monte Carlo, ramping, correlated sampling, ELCC, convergence sampling, LMP decomposition): for each, the options.* key that enables it, its purpose, key config fields, and where its result lands in get_analytics(run). Enable them via submit_solve's options; no separate call.",
)
async def describe_analytics() -> Any:
    return {
        "note": (
            "Enable any of these by passing options.<optionKey> = {enabled: true, ...} "
            "to submit_solve, then read get_analytics(run).<resultKey>. submit_solve "
            "already forwards arbitrary options unchanged, so no extra step is needed."
        ),
        "analytics": _ANALYTICS_REFERENCE,
    }


_BUILD_ANN = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, openWorldHint=False
)


@mcp.tool(
    annotations=_RO,
    description="Optimise a power-procurement hedging mix: CVaR-constrained least-cost blend of PPA / forward / retail instruments over a price series, plus the cost-vs-risk efficient frontier. Stateless — supply prices (hourly currency/MWh; e.g. from get_run_series on a system-price sheet) and loadMw (flat MW or hourly series). Each instrument is a dict, e.g. ppa={'enabled':true,'strike':60,'maxMw':100}. alpha is the CVaR tail level in [0.5,1). Set cvar_budget to solve the actual CVaR-CONSTRAINED optimum (least expected cost subject to tail risk ≤ budget); omit it and you get the min-CVaR portfolio plus the frontier. bootstrap/block_hours control the block-bootstrap scenario generator (sample count and block length).",
)
async def optimize_procurement(
    prices: list[float],
    load_mw: float | list[float],
    ppa: dict[str, Any] | None = None,
    forward: dict[str, Any] | None = None,
    retail: dict[str, Any] | None = None,
    alpha: float = 0.95,
    cvar_budget: float | None = None,
    bootstrap: int | None = None,
    block_hours: int | None = None,
    stress: list[dict[str, Any]] | None = None,
    frontier_points: int = 8,
    currency: str = "€",
) -> Any:
    req: dict[str, Any] = {
        "prices": prices,
        "loadMw": load_mw,
        "alpha": alpha,
        "frontierPoints": frontier_points,
        "currency": currency,
    }
    for key, val in (
        ("cvarBudget", cvar_budget),
        ("bootstrap", bootstrap),
        ("blockHours", block_hours),
    ):
        if val is not None:
            req[key] = val
    for key, val in (("ppa", ppa), ("forward", forward), ("retail", retail), ("stress", stress)):
        if val is not None:
            req[key] = val
    return await get_client().optimize_procurement(req)


# ══════════════════════════════════════════════════════════════════════════════
# File export / import — the workbook I/O family (xlsx · package · netCDF · HDF5 ·
# project). The GUI's Save/Export/Import buttons; the tool catalog previously had
# no way to get a file OUT of Ragnarok or load a PyPSA-native / project file IN.
# Files land on / are read from the MCP server process's filesystem (the embedded
# agent's sandboxed workdir; for a stdio client, the client machine). Set
# RAGNAROK_MCP_FILE_DIR to redirect the default directory.
# ══════════════════════════════════════════════════════════════════════════════
_FILE_DIR = Path(os.environ.get("RAGNAROK_MCP_FILE_DIR", ".")).expanduser()
# Exports write a local artefact but leave the Ragnarok model untouched — safe to
# run freely (classified read-only in the agent's approval policy).
_EXPORT_ANN = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


def _resolve_out(dest: str | None, default_name: str) -> Path:
    """Resolve an export destination path (relative → under _FILE_DIR); a
    directory (or trailing-slash) target gets default_name appended."""
    p = Path(dest).expanduser() if dest else _FILE_DIR / default_name
    if not p.is_absolute():
        p = _FILE_DIR / p
    if p.is_dir() or (dest is not None and dest.endswith(("/", os.sep))):
        p = p / default_name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _resolve_in(path: str) -> Path:
    """Resolve an import source path (relative → under _FILE_DIR)."""
    p = Path(path).expanduser()
    return p if p.is_absolute() else _FILE_DIR / p


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    description=(
        "Siting scan: sample candidate solar/wind sites in a bbox [minLon, minLat, maxLon, maxLat], fetch their weather "
        "(open-meteo | pvgis | nasa-power, keyless) and build extendable candidate generators + grid-connection links "
        "to the nearest existing buses (capital_cost_per_mw / connection_cost_per_mw_km are OVERNIGHT prices, written as PyPSA's "
        "overnight_cost with lifetime and the discount_rate you pass, e.g. 0.07 - required); the capacity-expansion solve then picks the winners. Buses and target snapshots "
        "default to the working model's, so CF series land on its window. apply=false (default) only returns the "
        "candidates; apply=true merges them into the model like the GUI's 'Add candidates to model' (needs confirm=true)."
    ),
)
async def siting_scan(
    bbox: list[float],
    technologies: list[str] | None = None,
    grid_points: int = 25,
    date_from: str = "2019-01-01",
    date_to: str = "2019-01-31",
    utc_offset: int = 0,
    weather_source: str = "open-meteo",
    site_capacity_mw: float = 100.0,
    capital_cost_per_mw: dict[str, float] | None = None,
    connection_cost_per_mw_km: float = 0.0,
    discount_rate: float | None = None,
    marginal_cost: float = 0.0,
    performance_ratio: float = 0.9,
    use_model_snapshots: bool = True,
    apply: bool = False,
    confirm: bool = False,
) -> Any:
    client = get_client()
    model = await client.load_full_model(static_only=True)
    buses = [
        {"name": str(b["name"]), "x": float(b["x"]), "y": float(b["y"])}
        for b in (model.get("buses") or [])
        if b.get("name") and _is_number(b.get("x")) and _is_number(b.get("y"))
    ]
    if not buses:
        return {"error": "the working model has no buses with x/y coordinates to connect candidates to."}
    req: dict[str, Any] = {
        "bbox": bbox,
        "technologies": technologies or ["solar", "wind"],
        "gridPoints": grid_points,
        "dateFrom": date_from,
        "dateTo": date_to,
        "utcOffset": utc_offset,
        "weatherSource": weather_source,
        "performanceRatio": performance_ratio,
        "buses": buses,
        "siteCapacityMw": site_capacity_mw,
        "capitalCostPerMw": capital_cost_per_mw or {},
        "connectionCostPerMwKm": connection_cost_per_mw_km,
        "discountRate": discount_rate,
        "marginalCost": marginal_cost,
    }
    if use_model_snapshots:
        page = await client.get_sheet_page("snapshots", 0, 10_000_000)
        snaps = [r.get("snapshot") for r in (page or {}).get("rows", []) if r.get("snapshot")]
        if snaps:
            req["targetSnapshots"] = snaps
    if apply and _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Scan {grid_points} candidate sites (fetches live weather) and add them to the model.",
            {k: v for k, v in req.items() if k not in ("buses", "targetSnapshots")},
        )
    resp = await client.siting_scan(req)
    out = {"candidates": resp.get("candidates"), "preview": resp.get("preview")}
    if apply:
        await client.apply_fragment(resp.get("fragment") or {})
        out["status"] = "applied"
    else:
        out["status"] = "scanned"
        out["hint"] = "Re-run with apply=true (and confirm=true) to add these candidates to the model."
    return out


def _is_number(v: Any) -> bool:
    try:
        float(v)
        return v is not None and v != ""
    except (TypeError, ValueError):
        return False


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


@mcp.tool(
    annotations=_RO,
    description="The physical-risk methodology libraries: perils, climate/NGFS scenarios, vulnerability classes, impact functions and finance reference — the ids you pass to physical_risk_set_scenario / physical_risk_run.",
)
async def physical_risk_libraries() -> Any:
    return await get_client().physical_risk_libraries()


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description="Start a physical climate-risk analysis (flood, heatwave, wildfire damage to assets): seed a physical-risk portfolio from the CURRENT working model (one exposure per generator / storage unit with coordinates). Mints a physical-risk session, caches it for the other physical_risk_* tools, and returns the session id, asset count and a few sample assets. Non-destructive to the model.",
)
async def physical_risk_seed(
    default_value_per_mw: float | None = None, currency: str = "USD"
) -> Any:
    client = get_client()
    portfolio = await client.physical_risk_seed(
        default_value_per_mw=default_value_per_mw, currency=currency
    )
    assets = portfolio.get("assets", []) if isinstance(portfolio, dict) else []
    return {
        "sessionId": portfolio.get("sessionId") if isinstance(portfolio, dict) else None,
        "assetCount": len(assets),
        "sampleAssets": assets[:5],
        "notes": (
            "This physical-risk session is now the default for the other "
            "physical_risk_* tools. Set a scenario with physical_risk_set_scenario, "
            "then physical_risk_run."
        ),
    }


@mcp.tool(
    annotations=_RO,
    description="The physical-risk portfolio (assets + scenario config) for a session. Defaults to the seeded session.",
)
async def physical_risk_get_portfolio(session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_get_portfolio(sid)


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description="Update the portfolio's scenario in place: set any of perils (peril ids), climate (RCP/SSP id), horizon_year, sector. Reads the portfolio, patches only the provided fields, writes it back, and returns the updated scenario. Defaults to the seeded session.",
)
async def physical_risk_set_scenario(
    perils: list[str] | None = None,
    climate: str | None = None,
    horizon_year: int | None = None,
    sector: str | None = None,
    session_id: str | None = None,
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
    portfolio["scenario"] = scenario
    updated = await client.physical_risk_put_portfolio(sid, portfolio)
    return {
        "sessionId": sid,
        "scenario": updated.get("scenario") if isinstance(updated, dict) else scenario,
    }


@mcp.tool(
    annotations=_PR_RUN_ANN,
    description="Submit a physical-risk analysis (kind defaults to 'physical') for the seeded portfolio and POLL to completion up to poll_seconds. Uses the portfolio's scenario for climate/horizon; `perils` overrides the scenario perils. Returns the result when done, else {status:'running', runId, ...} to keep polling with physical_risk_get_run. Computed by the CLIMADA worker: a run it cannot do (not installed, turned off, failed, no forecast published) returns status 'error' with the reason and no numbers; a peril it failed on has aaiAgg null and the reason in its detail, which means unknown damage, not zero. samples (kind 'uncertainty', default 50) has no upper limit. A supply-chain run carries the expected yearly direct loss of each asset once through an input-output table, in the asset's own country and sector: every loss in it is in `unit` (currency per year), amplification = totalIndirect / directPropagated, and `assumption` (one unit of damage = one unit of lost final demand) must be told with the numbers. `detail` names assets that could not be placed and what limitResultRows left out of the sector list.",
)
async def physical_risk_run(
    kind: str = "physical",
    perils: list[str] | None = None,
    session_id: str | None = None,
    poll_seconds: float = 90.0,
    samples: int | None = None,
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
        "rcp": scenario_cfg.get("climate", "rcp45"),
        "horizon": scenario_cfg.get("horizonYear", 2050),
    }
    submitted = await client.physical_risk_submit_run(
        sid, kind, perils=run_perils, scenario=scenario, samples=samples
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
    description="Compute the portfolio's transition (NGFS carbon-cost) risk — synchronous, real math. Defaults to the seeded session.",
)
async def physical_risk_transition(session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_transition(sid)


@mcp.tool(
    annotations=_PR_WRITE_ANN,
    description="Compute the Climate Risk Premium (finance) for a DONE physical run — needs a CAPEX-bearing financial profile on the portfolio scenario. Pass the run_id from physical_risk_run. Defaults to the seeded session.",
)
async def physical_risk_finance(run_id: str, session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_finance(sid, run_id)


@mcp.tool(
    annotations=_RO,
    description="The physical-risk report bundle for a session: portfolio, latest result per run kind, transition and (when available) finance. A null result was never computed; errors has the reason for each kind whose latest run failed, and financeDetail why finance is null. Defaults to the seeded session.",
)
async def physical_risk_report(session_id: str | None = None) -> Any:
    sid = _pr_session(session_id)
    if not sid:
        return _PR_NO_SESSION
    return await get_client().physical_risk_report(sid)


# ── tool areas (single source of truth for tool_catalogue, the routing instructions and the docs) ──
declare_areas({
    "get_analytics": "results",
    "list_report_perspectives": "results",
    "get_report": "results",
    "get_derived": "results",
    "describe_analytics": "studies",
    "optimize_procurement": "studies",
    "siting_scan": "siting",
    "physical_risk_libraries": "physical_risk",
    "physical_risk_seed": "physical_risk",
    "physical_risk_get_portfolio": "physical_risk",
    "physical_risk_set_scenario": "physical_risk",
    "physical_risk_run": "physical_risk",
    "physical_risk_get_run": "physical_risk",
    "physical_risk_transition": "physical_risk",
    "physical_risk_finance": "physical_risk",
    "physical_risk_report": "physical_risk",
})

# The tools, one file per feature. The files import the shared parts above, so this stays at the end.
from .tools import catalogue as _tool_catalogue  # noqa: F401
from .tools.core import engines, extensions, journal, server, session, settings  # noqa: F401
from .tools.model import (  # noqa: F401
    demand_forecast,
    forge,
    importers,
    master,
    model_check,
    p2x,
    piecewise,
    plants,
    project_file,
    pypsa_io,
    temporal,
    workbook,
)
from .tools.modules import (  # noqa: F401
    annual_budgets,
    carbon_pricing,
    constraints,
    control_panel,
    demand_response,
    ev_fleet,
    fuel_costs,
)
from .tools.risk import screening  # noqa: F401
from .tools.run import chain, options, queue, scenarios, store  # noqa: F401
from .tools.studies import company, results  # noqa: F401


def _put_in_list_order() -> None:
    """List the tools in the order of :data:`TOOL_ORDER`, whatever file they come from; tools it does not name come last."""
    tools = mcp._tool_manager._tools
    place = {name: i for i, name in enumerate(TOOL_ORDER)}
    ordered = sorted(tools.items(), key=lambda item: place.get(item[0], len(place)))
    tools.clear()
    tools.update(ordered)


_put_in_list_order()
