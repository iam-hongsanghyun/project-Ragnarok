"""Result tools: KPIs, comparison, statistics, analytics tables, and the index and reader of the studies.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The maths lives in ``backend/app/results/``, so the UI
and these tools return the same numbers. All read-only:

* ``get_analytics`` / ``get_derived`` / ``describe_analytics`` - a run's full analytics, one derived series, and what an analytics option writes.
* ``compare_runs``       - cross-run comparison matrix data (Analytics -> Comparison).
* ``get_kpis``           - the KPI strip of a run (cost, dispatch, prices, peak, load factor, renewables).
* ``get_asset_details``  - per-asset summaries, and series for named assets.
* ``get_statistics``     - one ``n.statistics`` metric of a stored run.
* ``compare_run_statistics`` - native ``n.statistics`` metrics for two or more stored runs, evaluated
  in one ``pypsa.NetworkCollection`` (``GET /api/results/compare?topics=statistics``).
* ``get_metric_options`` - chart-ready metrics (rows + series + colours) of one per-asset
  focus of a stored run (``GET /api/runs/{name}/metrics``).
* ``get_run_pivot``      - pivot table of any component attribute of a stored run, as the pivot card shows it
  (``POST /api/runs/{name}/pivot``).
* ``get_run_analysis`` - the Analytics-card metrics the browser no longer computes: load factor /
  coincidence / per-bus shares, carrier performance, transition risk, duration curves and totals
  (``GET /api/runs/{name}/analysis/{topic}``).
* ``get_run_totals``   - PyPSA-weighted per-asset totals, top-N with a truncation notice.
* ``get_period_results`` - the result payload of ONE investment period of a pathway run, from
  that period's slice of ``n.statistics`` (``GET /api/runs/{name}/period/{period}``).
  ``get_kpis``, ``compare_companies``, ``get_asset_details`` and ``get_metric_options`` take the
  same ``period`` argument.
* ``describe_studies``  - every study with the option that enables it, the result key it writes and what it needs.
* ``get_study_result``  - one study's result of a stored run (``GET /api/runs/{name}/analytics`` or, for a pathway
  period, ``/period/{period}?fields=``), with long lists capped and a truncation notice.

Studies are module hooks (kind ``study``) and a few core run modes. They are switched on by options of a normal
``submit_solve`` and their results land as keys of the run payload, so there is no tool per study. ``STUDIES`` is checked
against the live hook registry by ``backend/tests/test_mcp_coverage.py``: a study hook whose payload key is not listed here
fails the test, so a new module cannot ship unreachable.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description=(
        "Compare scenarios: side-by-side comparison (base vs alternative) of two or more stored runs - the Analytics -> Comparison matrix as data. "
        "'topics' picks columns of detail: kpi (summary KPIs with the generator/storage capacity split), "
        "generation-mix, installed-capacity (solved p_nom_opt by carrier), cost, emissions, capacity "
        "(expansion installed vs optimised), generation-time (carrier dispatch series, strided to <=600 points). "
        "Default kpi + generation-mix. Cite these figures rather than recomputing them."
    ),
)
async def compare_runs(run_names: list[str], topics: list[str] | None = None) -> Any:
    return await get_client().compare_runs(run_names, topics)


@mcp.tool(
    annotations=_RO,
    description=(
        "Headline results of a stored run: total system cost, emissions, dispatch MWh, load-weighted average price (n.statistics.prices), min/max price, peak load MW, "
        "load factor, renewable share % (zero-emission carriers excluding nuclear and storage), emissions, "
        "snapshot count and weight. Numbers match the Analytics KPI card. 'period' picks one investment period "
        "of a pathway run (money x the period's objective weight, inactive assets masked); omitted = the whole horizon."
    ),
)
async def get_kpis(run_name: str, currency: str | None = None, period: int | None = None) -> Any:
    return await get_client().get_kpis(run_name, currency, period)


@mcp.tool(
    annotations=_RO,
    description=(
        "Per-asset details of a stored run. kind is one of generators, buses, storageUnits, stores, branches, "
        "processes, shuntImpedances (default all). Without 'names' it returns each asset's summary (energy, "
        "operating cost, emissions, ratings, peaks); with 'names' (or series=true) it also returns the "
        "per-snapshot series. 'period' selects one investment period of a pathway run. Paginated "
        "{items, total, offset, limit}."
    ),
)
async def get_asset_details(
    run_name: str,
    kind: str | None = None,
    names: list[str] | None = None,
    series: bool = False,
    period: int | None = None,
    currency: str | None = None,
    offset: int = 0,
    limit: int = 200,
) -> Any:
    return await get_client().get_asset_details(
        run_name, kind=kind, names=",".join(names) if names else None, series=series or None,
        period=period, currency=currency, offset=offset, limit=limit,
    )


@mcp.tool(
    annotations=_RO,
    description="One PyPSA n.statistics metric on a stored run with PyPSA's own parameters. metric: energy_balance|supply|withdrawal|curtailment|capacity_factor|optimal_capacity|installed_capacity|expanded_capacity|capex|opex|installed_capex|expanded_capex|overnight_cost|fom|system_cost|revenue|market_value|prices|transmission. groupby e.g. ['bus_carrier','carrier'] (also bus, name, location, country, unit); bus_carrier filters; aggregate_time 'sum'|'mean'|false (false = time series, every snapshot unless the run setting limitStatisticsTimes is set; then averaged to that many and notes says so); at_port evaluates multi-port Links/Processes per port.",
)
async def get_statistics(
    run_name: str,
    metric: str = "energy_balance",
    groupby: list[str] | None = None,
    bus_carrier: list[str] | None = None,
    aggregate_time: str | bool = "sum",
    at_port: bool = False,
    nice_names: bool = False,
    drop_zero: bool = True,
    components: list[str] | None = None,
    carrier: list[str] | None = None,
) -> Any:
    return await get_client().statistics_query(
        run_name, metric, groupby=groupby, busCarrier=bus_carrier, aggregateTime=aggregate_time,
        atPort=at_port, niceNames=nice_names, dropZero=drop_zero, components=components, carrier=carrier,
    )


@mcp.tool(
    annotations=_RO,
    description=(
        "PyPSA-native statistics side by side for two or more stored runs, evaluated in ONE pypsa.NetworkCollection "
        "(n.statistics with PyPSA's own definitions, no hand-rolled maths). 'metrics' picks from "
        "optimal_capacity (MW), installed_capacity (MW), supply (MWh), withdrawal (MWh), curtailment (MWh; "
        "PyPSA's max(p_max_pu*p_nom_opt - p, 0), so a dispatchable unit running below nameplate shows headroom), "
        "capex (currency/yr), opex, revenue, capacity_factor; default optimal_capacity, supply, capex, opex. "
        "'groupby' is a PyPSA grouper (carrier, bus_carrier, bus, ...; default carrier). Returns one block per run "
        "of {component, carrier, value} rows plus the units and whether the collection ('collection') or a "
        "per-network fallback was used. For the KPI / mix / cost matrix use compare_runs."
    ),
)
async def compare_run_statistics(
    run_names: list[str],
    metrics: list[str] | None = None,
    groupby: str = "carrier",
) -> Any:
    client = get_client()
    return await client._get(
        "/api/results/compare",
        {
            "session_id": client.session_id,
            "runs": ",".join(run_names),
            "topics": "statistics",
            "metrics": ",".join(metrics) if metrics else None,
            "groupby": groupby,
        },
    )


@mcp.tool(
    annotations=_RO,
    description=(
        "Chart-ready metrics of one per-asset focus of a stored run - what the Analytics chart card offers: "
        "rows, series and colours per metric option. 'focus' is the asset type (generator, bus, storageUnit, store, "
        "branch, process or shuntImpedance; an unknown value returns the list of valid ones; system-wide series are in get_derived and get_analytics). 'keys' narrows to named assets "
        "(one = that asset's own metrics, none = every asset of the type); 'group_by' (carrier or asset) groups a multi-generator "
        "view (carrier by default); 'bus_filter' / 'carrier_filter' narrow it; 'period' picks a pathway "
        "investment period; 'start' and 'end' cut the snapshots (positions, 'end' not included) and 'timeframe' (hourly, daily, weekly, monthly, yearly, aggregated) sets the time step, as on the chart card. Returns {run, focus, items, total}."
    ),
)
async def get_metric_options(
    run_name: str,
    focus: str,
    keys: list[str] | None = None,
    group_by: str | None = None,
    bus_filter: list[str] | None = None,
    carrier_filter: list[str] | None = None,
    period: int | None = None,
    end: int | None = None,
    currency: str | None = None,
    start: int | None = None,
    timeframe: str | None = None,
) -> Any:
    return await get_client().get_metric_options(
        run_name,
        focus,
        keys=",".join(keys) if keys else None,
        groupBy=group_by,
        busFilter=",".join(bus_filter) if bus_filter else None,
        carrierFilter=",".join(carrier_filter) if carrier_filter else None,
        period=period,
        end=end,
        currency=currency,
        start=start,
        timeframe=timeframe,
    )


@mcp.tool(
    annotations=_RO,
    description=(
        "Pivot table of a stored run: any attribute of a component, grouped, filtered and aggregated - the numbers of the "
        "Analytics pivot card, for example the monthly energy of each carrier. 'sheet' is the component (generators, lines, ...); 'values' the "
        "attributes: per-snapshot outputs (p), solved values (p_nom_opt) or input columns (p_nom). 'group_by' takes model "
        "columns (carrier, bus, ...); none = one group per component. 'aggregate': sum (default), mean, max, min or count; a sum over "
        "time counts each snapshot with its own hours, so MW becomes MWh. 'chart_type' sets the shape: line, area or bar = rows over "
        "time (default), donut = one total per group, grouped-bar or hbar = first group_by column against the others, "
        "duration = values ranked, daily-profile = mean by hour of day, scatter = values[0] against 'scatter_y'. "
        "'timeframe' (hourly by default, daily, weekly, monthly, yearly, aggregated) sets the time step of rows over time; hourly returns every "
        "snapshot. 'filters': [{scope: 'component', field: 'carrier', op: 'in', values: ['wind']}, "
        "{scope: 'value', op: '>', value: 50}], op one of in > >= < <= =. 'start' / 'end' are snapshot positions, both included; "
        "'period' picks an investment period of a pathway run (omitted = the rows of every period)."
    ),
)
async def get_run_pivot(
    run_name: str,
    sheet: str,
    values: list[str],
    group_by: list[str] | None = None,
    filters: list[dict[str, Any]] | None = None,
    aggregate: str | None = None,
    chart_type: str | None = None,
    timeframe: str | None = None,
    scatter_y: str | None = None,
    start: int | None = None,
    end: int | None = None,
    period: int | None = None,
) -> Any:
    return await get_client().get_run_pivot(
        run_name, sheet=sheet, valueAttributes=values, groupBy=group_by, filters=filters, aggregate=aggregate,
        chartType=chart_type, timeframe=timeframe, scatterYAttribute=scatter_y, startIndex=start, endIndex=end, period=period,
    )


#: The compact sections ``get_period_results`` returns unless ``fields`` names others - the
#: per-snapshot series are the bulk of a payload and rarely what an agent wants for one period.
_PERIOD_DEFAULT_FIELDS = (
    "summary", "carrierMix", "costBreakdown", "emissionsBreakdown", "pollutants", "fuelContracts", "expansionResults",
    "generatorEconomics", "companies", "pathway", "runMeta", "metricDefinitions",
)


@mcp.tool(
    annotations=_RO,
    description=(
        "The result payload of ONE investment period of a stored pathway (multi-period) run, extracted from that "
        "period's slice of n.statistics: assets outside their build/lifetime window are masked, money (fuel, carbon, "
        "capex, revenue) is weighted by the period's objective weight, energy is summed, emissions carry the years "
        "weight. Same shape as the analytics 'result'. By default returns the compact sections (summary, carrierMix, "
        "costBreakdown, emissionsBreakdown, pollutants, fuelContracts, expansionResults, generatorEconomics, companies, pathway, runMeta, "
        "metricDefinitions); 'fields' names other top-level keys (e.g. dispatchSeries, systemPriceSeries, "
        "companyFinance, companyStatement) - the series are large. Errors when the run is single-period or 'period' "
        "is not one of its investment periods (the message lists them). Returns {run, period, result}."
    ),
)
async def get_period_results(
    run_name: str,
    period: int,
    fields: list[str] | None = None,
    currency: str | None = None,
) -> Any:
    return await get_client().get_run_period(
        run_name, period, fields=",".join(fields or _PERIOD_DEFAULT_FIELDS), currency=currency,
    )


@mcp.tool(
    annotations=_RO,
    description=(
        "Analytics-card metrics of a stored run, computed on the server (the UI cards show the same numbers). "
        "'topic' is one of: load-analysis (system peak MW, energy MWh, load factor = mean/peak, coincidence = system peak / "
        "sum of bus peaks, per-bus peak / energy / load factor / share), carrier-performance (per carrier: generator count, "
        "nameplate MW, generated MW, energy MWh, shares, capacity factor from n.statistics.capacity_factor, curtailment MWh, plus "
        "totals), transition-risk (each company's net margin year by year while the carbon price rises; set base_year, years, "
        "base_price, escalation_pct, stranded_threshold, demand_growth_pct, fuel_growth_pct; returns stranded year and margin at "
        "risk per company plus a summary), duration-curve (system 'source' price or load, ranked descending; load drops "
        "non-positive snapshots) and totals (sums over result rows: capacity expansion, emissions, company NPV and owner "
        "emissions, merit-order MW, stochastic expectation, maintenance hours, siting build-out) and setpoint-duals (the shadow prices of "
        "ramp and set-point limits, weighted by snapshot hours). 'period' picks a pathway investment period; "
        "omitted = the whole horizon. An unknown topic returns the valid ones. Mean nodal price per bus is "
        "get_asset_details(kind='buses') field averageSmp."
    ),
)
async def get_run_analysis(
    run_name: str,
    topic: str,
    period: int | None = None,
    source: str | None = None,
    base_year: int | None = None,
    years: int | None = None,
    base_price: float | None = None,
    escalation_pct: float | None = None,
    stranded_threshold: float | None = None,
    demand_growth_pct: float | None = None,
    fuel_growth_pct: float | None = None,
    currency: str | None = None,
) -> Any:
    return await get_client().get_run_analysis(
        run_name, topic, period=period, source=source, baseYear=base_year, years=years, basePrice=base_price,
        escalationPct=escalation_pct, strandedThreshold=stranded_threshold, demandGrowthPct=demand_growth_pct,
        fuelGrowthPct=fuel_growth_pct, currency=currency,
    )


_TOTALS_GROUPS = ("generators", "buses", "processes")


_TOTALS_CAP = 50


@mcp.tool(
    annotations=_RO,
    description=(
        "Weighted per-asset totals of a stored run, read from PyPSA's own n.statistics under the run's snapshot weightings (so a sampled or clustered run is weighted correctly): "
        "group 'generators' = per generator energyMwh, operatingCost (marginal cost plus the charges on emissions), carbonCost, pollutantCost (other pollutants and abatement), emissionsTco2, curtailmentMwh; 'buses' = loadMwh, generationMwh, averagePrice (load-weighted), carrierMwh; "
        "'processes' = throughputMwh, operatingCost. Also modeledHours (sum of the weights). sort_by names a field to rank by (descending); only the top `limit` assets (default 50) are returned, "
        "with a truncation notice that says how many were left out. The per-snapshot weights are omitted unless include_weights=true. period picks a pathway investment period."
    ),
)
async def get_run_totals(
    run_name: str, group: str = "generators", sort_by: str | None = None, limit: int = _TOTALS_CAP,
    period: int | None = None, include_weights: bool = False,
) -> Any:
    from urllib.parse import quote

    if group not in _TOTALS_GROUPS:
        return {"error": f'unknown group "{group}"; valid: {", ".join(_TOTALS_GROUPS)}.'}
    res = await get_client()._get(f"/api/runs/{quote(run_name, safe='')}/derived", {"period": period})
    assets: dict[str, dict[str, Any]] = res.get(group) or {}
    fields = sorted({k for v in assets.values() for k, x in v.items() if isinstance(x, (int, float))})
    if sort_by is not None and sort_by not in fields:
        return {"error": f'unknown sort_by "{sort_by}" for {group}; valid: {", ".join(fields) or "none (no assets)"}.'}
    key = sort_by or (fields[0] if fields else None)
    names = sorted(assets, key=(lambda n: -float(assets[n].get(key) or 0.0)) if key else None)  # type: ignore[arg-type]
    shown = names[: max(1, int(limit))]
    out: dict[str, Any] = {
        "run": res.get("run", run_name), "period": res.get("period"), "group": group, "modeledHours": res.get("modeledHours"),
        "sortedBy": key, "total": len(names), "returned": len(shown), "items": {n: assets[n] for n in shown},
    }
    if len(shown) < len(names):
        out["truncated"] = f"Showing the top {len(shown)} of {len(names)} {group} by {key}; raise limit or pick another group."
    if include_weights:
        out["weights"] = res.get("weights")
    else:
        out["weightsHint"] = f"Per-snapshot weights ({len(res.get('weights') or [])} values) omitted; call with include_weights=true to get them."
    return out


# id, title, option key (None = always computed / input-sheet driven), result keys in the run payload, how to turn it on.
# ``hook`` is the registered study-hook id (None for a core run mode); the coverage test compares them with the registry.
STUDIES: tuple[dict[str, Any], ...] = (
    {"id": "adequacy", "title": "Loss of load (LOLE / EENS) readout", "optionKey": "adequacyReadout", "resultKeys": ("adequacy",), "hook": "adequacy",
     "enable": "On by default on every solve; options.adequacyReadout=false switches it off."},
    {"id": "reserves", "title": "Operating-reserve co-optimisation and reserve price", "optionKey": "reserveConfig", "resultKeys": ("reserve",), "hook": "reserves",
     "enable": "options.reserveConfig={enabled: true, requirementType, fraction, providers, shortfallPrice, products}. With shortfallPrice the result states the reserve that was missing (shortfallMwSeries, shortfallMwh, shortfallHours, shortfallCost). Reserve per unit and hour: get_run_series sheets generators-r and storage_units-r (MW; a unit without a column held none). More products, up and down: reserveConfig.products; their results are in products, their hourly reserve in generators-r2, generators-r3, ... (products[].series). includeFlexDemand lets flexible demand hold it, each resource only what it can still make up; series generators-r_flex (reductions) and links-r_flex (shift, serve, sites), r2_flex, ... for the products. Reserve by region: regionColumn (a column of the buses sheet), regions (what differs by region) and regionSharing (MW that others may hold for a region), in reserveConfig or in a product; the result has the sums, and in regions one block per region with requirement, held, receivedMwSeries, lentMwSeries, shortfall and price, and in sharing the MW of each pair."},
    {"id": "outage-mc", "title": "Forced-outage Monte Carlo (LOLE / EUE distribution)", "optionKey": "outageMcConfig", "resultKeys": ("outageMc",), "hook": "outage-mc",
     "enable": "options.outageMcConfig={enabled: true, nMembers, seed, forcedOutageRate, mttrHours}."},
    {"id": "elcc", "title": "Effective load-carrying capability (capacity credit)", "optionKey": "elccConfig", "resultKeys": ("elcc",), "hook": "elcc",
     "enable": "options.elccConfig={enabled: true, ...}."},
    {"id": "correlated-sampling", "title": "Correlated weather / demand sampling", "optionKey": "correlatedSamplingConfig", "resultKeys": ("correlatedSampling",), "hook": "correlated-sampling",
     "enable": "options.correlatedSamplingConfig={enabled: true, ...}."},
    {"id": "convergence", "title": "Monte-Carlo convergence of the sampled indicators", "optionKey": "convergenceConfig", "resultKeys": ("convergenceSampling",), "hook": "convergence",
     "enable": "options.convergenceConfig={enabled: true, ...}."},
    {"id": "lmp-decomposition", "title": "LMP decomposition (energy, congestion, loss components)", "optionKey": "lmpDecompositionConfig", "resultKeys": ("lmpDecomposition",), "hook": "lmp-decomposition",
     "enable": "options.lmpDecompositionConfig={enabled: true}."},
    {"id": "price-formation", "title": "Price vs residual demand and the price-setting carrier", "optionKey": None, "resultKeys": ("priceFormation",), "hook": "price-formation",
     "enable": "Computed on every LP solve (null on a non-LP run)."},
    {"id": "merchant", "title": "Merchant revenue of one owner's fleet", "optionKey": "merchantConfig", "resultKeys": ("merchant",), "hook": "merchant",
     "enable": "options.merchantConfig={enabled: true, owner, priceSource: lmp | series, priceSeries, flatPrice (with series: the price where the series has none)}."},
    {"id": "bid-strategy", "title": "Bid strategy: a fixed mark-up over marginal cost", "optionKey": "bidStrategyConfig", "resultKeys": ("bidStrategy",), "hook": "bid-strategy",
     "enable": "options.bidStrategyConfig={enabled: true, mode: 'fixed', owner, markupType, markup}."},
    {"id": "optimal-bid", "title": "Optimal bid: best mark-up of one owner against the market", "optionKey": "bidStrategyConfig", "resultKeys": ("optimalBid",), "hook": "optimal-bid",
     "enable": "options.bidStrategyConfig={enabled: true, mode: 'optimal', owner, maxMarkup, steps}."},
    {"id": "ppa", "title": "PPA valuation against the LMP and alternative contract shapes", "optionKey": "ppaConfig", "resultKeys": ("ppa", "ppaExplorer"), "hook": "ppa",
     "enable": "options.ppaConfig={enabled: true, owner, strikePrice, flatMW, volumeType}."},
    {"id": "asset-swap", "title": "Asset swap between owners", "optionKey": "assetSwapConfig", "resultKeys": ("assetSwap",), "hook": "asset-swap",
     "enable": "options.assetSwapConfig={enabled: true, ...}; needs owner-tagged assets."},
    {"id": "ess", "title": "Energy-storage business case", "optionKey": "essConfig", "resultKeys": ("essBusinessCase",), "hook": "ess",
     "enable": "options.essConfig={enabled: true, ...}."},
    {"id": "company-breakdown", "title": "Per-owner capacity, energy, revenue and emissions", "optionKey": "ownerColumn", "resultKeys": ("companies",), "hook": "company-breakdown",
     "enable": "Assets tagged with an owner (options.ownerColumn names the column, default 'owner')."},
    {"id": "company-finance", "title": "Company project finance (NPV, IRR, payback, DSCR)", "optionKey": "financeConfig", "resultKeys": ("companyFinance",), "hook": "company-finance",
     "enable": "Owner-tagged assets and scenario.discountRate; options.financeConfig adds debt terms."},
    {"id": "company-statement", "title": "Company annual P&L (revenue to net income)", "optionKey": "financeConfig", "resultKeys": ("companyStatement",), "hook": "company-statement",
     "enable": "Owner-tagged assets on an LP run; options.financeConfig adds debt terms."},
    {"id": "demand-response", "title": "Demand response and price-elastic demand outcome", "optionKey": "demandResponseConfig", "resultKeys": ("demandResponse", "priceElastic"), "hook": "demand-response",
     "enable": "options.demandResponseConfig plus dr_* rows (apply_demand_response writes them)."},
    {"id": "flex-demand", "title": "Flexible demand resources: energy moved, reduced or served, what stayed unserved, and its cost", "optionKey": None, "resultKeys": ("flexDemand",), "hook": "flex-demand",
     "enable": "Flexible demand resources in the project (set_flex_demand); every run then builds them."},
    {"id": "chain-mt-plan", "title": "Plans of yearly limits and long storage made by an MT run", "optionKey": "chainStage", "resultKeys": ("chainPlan",), "hook": "chain-mt-plan",
     "enable": "build_chain_paths; read with get_built_chain_paths."},
    {"id": "chain-lt-capacities", "title": "Capacities chosen by an LT run, with their investment cost", "optionKey": "chainStage", "resultKeys": ("chainCapacities",), "hook": "chain-lt-capacities",
     "enable": "submit_chain on a model with extendable assets; read with get_chain_run, write into the project with apply_chain_capacities."},
    {"id": "chain-follow", "title": "How far a rolling run left its plans of yearly limits and long storage", "optionKey": None, "resultKeys": ("chainFollow",), "hook": "chain-paths-report",
     "enable": "A rolling run with chain paths, or submit_chain; get_chain_run compares it with its MT run."},
    {"id": "chain-updates", "title": "When MT was solved again during a rolling run, why, and which plans it replaced", "optionKey": None, "resultKeys": ("chainUpdates",), "hook": "chain-paths-report",
     "enable": "A rolling run with chain paths, or submit_chain, with the chain setting mtUpdate on (set_chain_settings); get_chain_run shows it as updates."},
    {"id": "chain-hand-over", "title": "What one investment period of a chain leaves for the next: use of each limit, storage levels at the end", "optionKey": None, "resultKeys": ("chainHandOver",), "hook": "chain-hand-over",
     "enable": "submit_chain with a pathway and the chain setting carryLimits or carryStorage on (set_chain_settings)."},
    {"id": "ev-fleet", "title": "EV fleets: charging, vehicle-to-grid and driving energy, cost and V2G revenue", "optionKey": None, "resultKeys": ("evFleets",), "hook": "ev-fleet",
     "enable": "ev_* rows in the workbook (apply_ev_fleets writes them)."},
    {"id": "emissions-breakdown", "title": "Emissions by carrier, storage and PyPSA-basis total", "optionKey": None, "resultKeys": ("emissionsBreakdown",), "hook": "emissions-breakdown",
     "enable": "Computed on every solve."},
    {"id": "fuel-costs", "title": "Fuel / VOM / carbon split of each unit's marginal cost, ex-post LCOE", "optionKey": "fuelCosts", "resultKeys": ("fuelCosts",), "hook": "fuel-costs",
     "enable": "On when the model has fuel prices, VOM rows or carriers.fuel_cost_thermal (set_fuel_price, set_vom); options.fuelCosts.enabled=false switches it off."},
    {"id": "fuel-contracts", "title": "Fuel contracts: taken, unused take-or-pay and its payment, cost, shadow price; contract and spot fuel per carrier", "optionKey": None,
     "resultKeys": ("fuelContracts",), "hook": "fuel-contracts", "enable": "Contract rows on the model (set_fuel_contracts)."},
    {"id": "stochastic", "title": "Stochastic scenarios: expected cost, per-scenario results", "optionKey": "stochasticConfig", "resultKeys": ("stochastic",), "hook": "stochastic-collapse",
     "enable": "options.stochasticConfig={enabled: true, scenarios: [{name, weight, overrides}]}; fuel prices per scenario with set_fuel_price_scenario."},
    {"id": "near-optimal", "title": "Near-optimal alternatives (modelling to generate alternatives)", "optionKey": "mgaConfig", "resultKeys": ("nearOptimal",), "hook": None,
     "enable": "options.mgaConfig={enabled: true, slack, carriers}. Two solves per carrier; the run setting limitMgaCarriers limits how many (droppedCarriers names the rest)."},
    {"id": "commitment", "title": "Unit commitment: starts, start-up costs, on / off pattern", "optionKey": None, "resultKeys": ("commitment",), "hook": None,
     "enable": "Computed when units are committable (not with force-LP / linearised unit commitment)."},
    {"id": "maintenance", "title": "Scheduled maintenance outcome", "optionKey": None, "resultKeys": ("maintenance",), "hook": None,
     "enable": "Maintenance set on units (set_maintenance)."},
    {"id": "ramp", "title": "Ramp-rate limits and which bind", "optionKey": "rampConfig", "resultKeys": ("ramp",), "hook": None,
     "enable": "options.rampConfig={enabled: true, ...} or per-unit ramp rows (set_time_units)."},
    {"id": "mago", "title": "Agent-based market on mago: prices, settlements, totals by generator, storage, link and owner, line loading", "optionKey": "backend", "resultKeys": ("mago",), "hook": None,
     "enable": "options.backend='mago' or set_run_settings({backend: 'mago'}) (instead of the LP). The market is the project's sheets RAGNAROK_MarketRules and RAGNAROK_MarketParameters (ensure_market, edit_sheet); assumed values are written when they are absent."},
    {"id": "market-simulation", "title": "Market simulation: merit-order stack or auction (zone prices, blocks, reserve, settlement), and strategic bidding", "optionKey": "marketSimConfig", "resultKeys": ("marketSimulation", "strategicBidding"), "hook": None,
     "enable": "options.marketSimConfig={enabled: true, engine: 'stack' | 'auction', ...} (replaces the LP). Auction rows: set_auction_inputs."},
    {"id": "power-flow", "title": "Power flow and AC feasibility", "optionKey": "powerFlowConfig", "resultKeys": ("powerFlow", "acFeasibility"), "hook": None,
     "enable": "options.powerFlowConfig={enabled: true, linear} (replaces the LP), or options.nonLinearPowerFlowAfterOptimise={enabled: true} after it."},
    {"id": "contingency", "title": "N-1 contingency analysis", "optionKey": "contingencyConfig", "resultKeys": ("contingency",), "hook": None,
     "enable": "options.contingencyConfig={enabled: true, ...} (replaces the LP)."},
    {"id": "security-constrained", "title": "Security-constrained optimisation (SCLOPF)", "optionKey": "securityConstrainedConfig", "resultKeys": ("securityConstrained",), "hook": None,
     "enable": "options.securityConstrainedConfig={enabled: true, branchOutages}."},
    {"id": "pathway", "title": "Multi-year investment pathway", "optionKey": "pathwayConfig", "resultKeys": ("pathway", "expansionResults"), "hook": None,
     "enable": "options.pathwayConfig={enabled: true, periods, ...}; one period's results with get_period_results."},
    {"id": "rolling", "title": "Rolling horizon: windows solved", "optionKey": "rollingConfig", "resultKeys": ("rolling",), "hook": None,
     "enable": "options.rollingConfig or set_run_settings({rolling: true, ...})."},
    {"id": "day-ahead", "title": "Day-ahead plan against real time: cost, redispatch, two-stage settlement", "optionKey": "dayAheadConfig", "resultKeys": ("dayAhead",), "hook": "day-ahead-results",
     "enable": "options.dayAheadConfig={enabled: true, loadErrorPct, windErrorPct, solarErrorPct, intervalHours, lookaheadHours, slowMinUpHours, reserveHeldPct} together with options.rollingConfig (one window = one day-ahead decision). Forecasts of your own: the sheets RAGNAROK_ForecastLoad (MW per load) and RAGNAROK_ForecastAvailability (share of capacity per generator), one row per snapshot. All other results of the run are those of real time. missedLimits lists limits that a wrong forecast made impossible to keep. Not together with marketSimConfig."},
    {"id": "retirement", "title": "Economic retirement: MW kept and retired per unit, fixed cost saved", "optionKey": "retirementConfig", "resultKeys": ("retirement",), "hook": "retirement",
     "enable": "options.retirementConfig={enabled: true, units: selected | all, rules: [{component, column, values}], wholeUnits} in a single run or a chain with LT. Each unit needs its yearly fixed cost in the column retirement_fixed_cost (currency per MW and year), or fom_cost when the run covers the whole time axis. The answer is for the modelled period, not a year of closure. left lists units that could not retire, with the reason."},
    {"id": "capacity-market", "title": "Capacity market: price, requirement, credited MW and income per unit, total payment", "optionKey": "capacityMarketConfig",
     "resultKeys": ("capacityMarket",), "hook": "capacity-market",
     "enable": "options.capacityMarketConfig={enabled: true, mode: clearing | fixed, requirement: peak | mw | target, marginPct, requirementMw, shortfallPrice, payment, credits: [{carrier, credit}]} in a run that chooses capacity (new units or retirementConfig). price is in currency per credited MW and year; null = none, priceReason says why. The payment is a transfer and not in the system cost. capacityIncome of each company is in the company results."},
    {"id": "piecewise", "title": "Piecewise-linear cost / efficiency curves as solved", "optionKey": "piecewiseOptions", "resultKeys": ("piecewise",), "hook": None,
     "enable": "Curves on the model (set_piecewise_curve)."},
    {"id": "phase-shifters", "title": "Phase-shifting transformers", "optionKey": None, "resultKeys": ("phaseShifters",), "hook": None,
     "enable": "Transformers with an optimised phase shift in the model."},
    {"id": "annual-budgets", "title": "Annual and period budgets: use against each limit", "optionKey": "annualBudgets", "resultKeys": ("annualBudgets",), "hook": None,
     "enable": "Budgets on the model (set_annual_budget)."},
    {"id": "pollutants", "title": "SOx, NOx, dust and CO2: tonnes, cost, limits with shadow price, abatement, generators not counted", "optionKey": None,
     "resultKeys": ("pollutants",), "hook": "pollutants", "enable": "Pollutant rows on the model (set_pollutants)."},
)


_BY_ID = {s["id"]: s for s in STUDIES}


_ROW_CAP = 100


def _cap(value: Any, max_rows: int, path: str, cut: list[str]) -> Any:
    """``value`` with every list longer than ``max_rows`` cut to its head; ``cut`` records where and how long it was."""
    if isinstance(value, list):
        head = value[:max_rows]
        if len(value) > max_rows:
            cut.append(f"{path or 'result'} ({len(value)} items)")
        return [_cap(v, max_rows, f"{path}[]", cut) for v in head]
    if isinstance(value, dict):
        return {k: _cap(v, max_rows, f"{path}.{k}" if path else str(k), cut) for k, v in value.items()}
    return value


@mcp.tool(
    annotations=_RO,
    description=(
        "Index of the studies a solve can carry (연구·분석 모듈: 공급 신뢰도 adequacy LOLE / EENS, reserves, forced-outage Monte Carlo, ELCC, LMP decomposition, price formation, merchant revenue, bid strategy, PPA, "
        "asset swap, ESS business case, company finance and P&L, demand response, emissions, fuel costs, stochastic, near-optimal, commitment, maintenance, ramp, market simulation, agent-based market on mago, power flow, N-1 contingency, SCLOPF, pathway, rolling): per study its id, the options.* key that enables it, "
        "the result key(s) it writes into the run payload and how to turn it on. Studies are run options of submit_solve, not separate calls; describe_run_options(key='options.<key>') lists every field of an option, "
        "get_study_result(run, study) reads one study's result. optional 'study' narrows to one id."
    ),
)
async def describe_studies(study: str | None = None) -> Any:
    if study is not None:
        if study not in _BY_ID:
            return {"error": f'unknown study "{study}"; valid: {", ".join(_BY_ID)}.'}
        rows = [_BY_ID[study]]
    else:
        rows = list(STUDIES)
    return {
        "studies": [{k: v for k, v in s.items() if k != "hook"} for s in rows],
        "howTo": "Enable with submit_solve(options={...}); then get_study_result(run_name, study). describe_run_options(key='options.<key>') has every field.",
    }


@mcp.tool(
    annotations=_RO,
    description=(
        "One study's result of a stored run (연구 결과 읽기), without the rest of the analytics payload: study is an id from describe_studies (adequacy, reserves, outage-mc, elcc, lmp-decomposition, merchant, ppa, "
        "company-finance, fuel-costs, stochastic, ...). Returns {study, resultKeys, ran, result}; ran=false (with how to enable it) when the run did not carry that study. period reads one investment period of a "
        "pathway run. Lists longer than max_rows (default 100) are cut to their head and named in 'truncated' with their full length; raise max_rows or read the run series for more."
    ),
)
async def get_study_result(run_name: str, study: str, period: int | None = None, max_rows: int = _ROW_CAP) -> Any:
    spec = _BY_ID.get(study)
    if spec is None:
        return {"error": f'unknown study "{study}"; valid: {", ".join(_BY_ID)}.'}
    keys: tuple[str, ...] = spec["resultKeys"]
    client = get_client()
    if period is not None:
        res = await client.get_run_period(run_name, period, fields=",".join(keys))
        payload = res.get("result") or {}
    else:
        payload = (await client.get_analytics(run_name)).get("result") or {}
    found = {k: payload.get(k) for k in keys if payload.get(k) is not None}
    if not found:
        return {"study": study, "resultKeys": list(keys), "ran": False, "enable": spec["enable"],
                "hint": "The run carries no result for this study; enable it and solve again (describe_studies)."}
    cut: list[str] = []
    out: dict[str, Any] = {"study": study, "run": run_name, "resultKeys": list(keys), "ran": True,
                           "result": _cap(found, max(1, int(max_rows)), "", cut)}
    if cut:
        out["truncated"] = f"{len(cut)} list(s) cut to {max(1, int(max_rows))} items: {'; '.join(cut)}. Raise max_rows for more."
    return out


@mcp.tool(
    annotations=_RO,
    description=(
        "Full analytics for a stored run: summary, carrier mix, cost, emissions, adequacy. Cite these numbers in reports rather than "
        "composing figures. The full answer holds every hourly system series, so it is large for a long run: fields=[...] returns only those "
        "keys of its 'result', e.g. ['meritOrder'], ['generatorEconomics'], ['co2Shadow'], ['energyBalance'], ['narrative'], "
        "['systemEmissionsSeries'], ['carrierMix', 'costBreakdown'], ['dispatchByUnit'] (MWh of every unit, with load shedding and demand reductions; adds up to carrierMix); fields=[] returns the list of the keys this run has, with the length of "
        "each list, and no values. max_rows cuts lists to their first rows and names the cut ones in 'truncated' (default: nothing is cut)."
    ),
)
async def get_analytics(run_name: str, fields: list[str] | None = None, max_rows: int | None = None) -> Any:
    analytics = await get_client().get_analytics(run_name)
    if (fields is None and max_rows is None) or not isinstance(analytics, dict):
        return analytics
    payload = analytics.get("result") or {}
    available = {k: len(v) if isinstance(v, list) else None for k, v in payload.items() if v is not None}
    if fields is None:
        out = dict(analytics)
    elif not fields:
        return {"run": run_name, "available": available}
    else:
        unknown = [f for f in fields if f not in available]
        if unknown:
            return {"error": f"this run's result has no {', '.join(unknown)}.", "available": available}
        out = {"run": run_name, "result": {k: payload[k] for k in fields}}
    if max_rows is not None:
        cut: list[str] = []
        out["result"] = _cap(out.get("result"), max(1, int(max_rows)), "", cut)
        if cut:
            out["truncated"] = f"{len(cut)} list(s) cut to {max(1, int(max_rows))} items: {'; '.join(cut)}. Raise max_rows for more."
    return out


@mcp.tool(
    annotations=_RO,
    description="A system chart series of a stored run: metric is dispatch_by_carrier (hourly generation per carrier), load or system_price. start / end are snapshot positions, max_points averages down to that many points. A duration curve is get_run_analysis(topic='duration-curve'); one asset's series is get_run_series.",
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
            "requirementType": "'fraction' | 'largestUnit' | 'both' | 'fixed'",
            "fraction": "share of demand held as spinning reserve (0.1 = 10%)",
            "requirementMw": "MW added at every snapshot; the whole requirement when 'fixed'",
            "providers": "'all' | 'thermal' (thermal excludes variable renewables)",
            "providerSelector": "column=value|value&column2=value: only these generators hold reserve",
            "spinning, minStableLoad": "only a generating unit holds reserve; minimum stable load in (0, 1)",
            "includeStorageUnits, reserveDurationHours": "storage units hold reserve too; hours they and flexible demand must sustain it",
            "includeFlexDemand, flexDemandNames": "flexible demand holds reserve too, all of it or the resources named (separated by commas)",
            "shortfallPrice": "penalty for missing reserve, currency per MW and hour; null = the requirement must hold",
            "reserveCost": "currency per MW and hour of reserve held, added to the objective (usually 0)",
            "windError, solarError": "shares of the available wind and solar output added to the requirement",
            "responseMinutes": "a generator holds at most what it ramps in this time; null = no such limit",
            "regionColumn": "a column of the buses sheet: one requirement and one price per region; blank = the whole system",
            "regions": "[{region, requirementType (also 'none'), fraction, requirementMw, windError, solarError, shortfallPrice}]: what differs from the product in a region",
            "regionSharing": "[{to, from (null = all others together), mostMw}]: reserve that may be held in other regions; the lines are not checked",
            "products": "further products held at the same time: [{name, direction: up | down, requirementType, requirementMw, ...the fields above}]; the result has them under reserve.products",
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


# Tool areas (see catalogue.py).
declare_areas({
    "compare_runs": "results",
    "get_kpis": "results",
    "get_asset_details": "results",
    "get_statistics": "results",
    "get_run_totals": "results",
    "compare_run_statistics": "results",
    "get_metric_options": "results",
    "get_run_pivot": "results",
    "get_period_results": "results",
    "get_run_analysis": "results",
    "describe_studies": "studies",
    "get_study_result": "studies",
    "get_analytics": "results",
    "get_derived": "results",
    "describe_analytics": "studies",
})
