"""Result tools: KPIs, comparison, statistics and analytics tables.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The maths lives in ``backend/results/results/``, so the UI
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
"""
from __future__ import annotations

from typing import Any

from backend import module_register
from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description=(
        "Compare scenarios: side-by-side comparison (base vs alternative) of two or more stored runs - the Analytics -> Comparison matrix as data. "
        "'topics' picks columns of detail: kpi (summary KPIs with the generator/storage capacity split), "
        "generation-mix, installed-capacity (solved p_nom_opt by carrier), cost, emissions, capacity "
        "(expansion installed vs optimised), generation-time (carrier dispatch series; every n-th snapshot so that each has at most max_points, 600 unless stated, 0 = every snapshot), "
        "statistics (n.statistics of all runs in one call: metrics = optimal_capacity, installed_capacity, expanded_capacity, supply, withdrawal, energy_balance, transmission, "
        "curtailment, capacity_factor, capex, opex, installed_capex, expanded_capex, revenue, market_value; default optimal_capacity, supply, capex, opex; groupby = carrier, bus_carrier, bus, ...). "
        "Default kpi + generation-mix. Cite these figures rather than recomputing them."
    ),
)
async def compare_runs(run_names: list[str], topics: list[str] | None = None, metrics: list[str] | None = None,
                       groupby: str | None = None, max_points: int | None = None) -> Any:
    return await get_client().compare_runs(run_names, topics, metrics, groupby, max_points)


@mcp.tool(
    annotations=_RO,
    description=(
        "Headline results of a stored run: total system cost, emissions, dispatch MWh, load-weighted average price (n.statistics.prices), min/max price, peak load MW, "
        "load factor, renewable share % (zero-emission carriers excluding nuclear and storage), emissions, "
        "snapshot count and weight. Numbers match the Analytics KPI card. 'period' picks one investment period "
        "of a pathway run (money x the period's objective weight, inactive assets masked); omitted = the whole horizon."
    ),
)
async def get_kpis(run_name: str, period: int | None = None) -> Any:
    return await get_client().get_kpis(run_name, period)


@mcp.tool(
    annotations=_RO,
    description=(
        "Per-asset details of a stored run. kind is one of generators, buses, storageUnits, stores, branches, "
        "processes, shuntImpedances (default all). Without 'names' it returns each asset's summary (energy, "
        "operating cost, emissions, ratings, peaks); with 'names' (or series=true) it also returns the "
        "per-snapshot series. 'period' selects one investment period of a pathway run. Paginated "
        "{items, total, offset, limit}; 'notInRun' lists the names the run does not hold (an error when it holds none of them)."
    ),
)
async def get_asset_details(
    run_name: str,
    kind: str | None = None,
    names: list[str] | None = None,
    series: bool = False,
    period: int | None = None,
    offset: int = 0,
    limit: int = 200,
) -> Any:
    return await get_client().get_asset_details(
        run_name, kind=kind, names=",".join(names) if names else None, series=series or None,
        period=period, offset=offset, limit=limit,
    )


@mcp.tool(
    annotations=_RO,
    description="One PyPSA n.statistics metric on a stored run with PyPSA's own parameters. metric: energy_balance|supply|withdrawal|curtailment|capacity_factor|optimal_capacity|installed_capacity|expanded_capacity|capex|opex|installed_capex|expanded_capex|overnight_cost|fom|system_cost|revenue|market_value|prices|transmission. groupby e.g. ['bus_carrier','carrier'] (also bus, name, location, country, unit); bus_carrier filters; aggregate_time 'sum'|'mean'|false (default: PyPSA's own of the metric, mean for capacity_factor, prices and market_value, sum for the others; false = time series, every snapshot unless the run setting limitStatisticsTimes is set; then averaged to that many and notes says so); at_port evaluates multi-port Links/Processes per port.",
)
async def get_statistics(
    run_name: str,
    metric: str = "energy_balance",
    groupby: list[str] | None = None,
    bus_carrier: list[str] | None = None,
    aggregate_time: str | bool | None = None,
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
        "of {component, carrier, value} rows (carrier holds the label of the group, e.g. the bus name) plus the units and whether the collection ('collection') or a "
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
        "investment period; 'start' and 'end' cut the snapshots (positions, 'end' not included) and 'timeframe' (hourly, daily, weekly, monthly, yearly, aggregated) sets the time step, as on the chart card. Returns {run, focus, items, total, notInRun}: "
        "'notInRun' lists the keys and filter values the run does not hold (an error when it holds none of those given)."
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
        "{scope: 'value', op: '>', value: 50}], op one of in, not in (with values), > >= < <= = != (with value). 'start' / 'end' are snapshot positions, both included; "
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
) -> Any:
    return await get_client().get_run_period(
        run_name, period, fields=",".join(fields or _PERIOD_DEFAULT_FIELDS),
    )


@mcp.tool(
    annotations=_RO,
    description=(
        "Analytics-card metrics of a stored run, computed on the server (the UI cards show the same numbers). "
        "'topic' is one of: load-analysis (system peak MW, energy MWh, load factor = mean/peak, coincidence = system peak / "
        "sum of bus peaks, per-bus peak / energy / load factor / share), carrier-performance (per carrier: generator count, "
        "nameplate MW, generated MW, energy MWh, shares, capacity factor from n.statistics.capacity_factor, curtailment MWh, plus "
        "totals), transition-risk (each company's net margin year by year while the carbon price rises; needs base_year, years and "
        "base_price; escalation_pct, stranded_threshold, demand_growth_pct and fuel_growth_pct are 0 when not stated; returns stranded year and margin at "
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
) -> Any:
    return await get_client().get_run_analysis(
        run_name, topic, period=period, source=source, baseYear=base_year, years=years, basePrice=base_price,
        escalationPct=escalation_pct, strandedThreshold=stranded_threshold, demandGrowthPct=demand_growth_pct,
        fuelGrowthPct=fuel_growth_pct,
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


ROW_CAP = 100


def cap_lists(value: Any, max_rows: int, path: str, cut: list[str]) -> Any:
    """``value`` with every list longer than ``max_rows`` cut to its head; ``cut`` records where and how long it was."""
    if isinstance(value, list):
        head = value[:max_rows]
        if len(value) > max_rows:
            cut.append(f"{path or 'result'} ({len(value)} items)")
        return [cap_lists(v, max_rows, f"{path}[]", cut) for v in head]
    if isinstance(value, dict):
        return {k: cap_lists(v, max_rows, f"{path}.{k}" if path else str(k), cut) for k, v in value.items()}
    return value


@mcp.tool(
    annotations=_RO,
    description=(
        "Full analytics for a stored run: summary, carrier mix, cost, emissions, adequacy. Cite these numbers in reports rather than "
        "composing figures. The full answer holds every hourly system series, so it is large for a long run: fields=[...] returns only those "
        "keys of its 'result', e.g. ['meritOrder'], ['generatorEconomics'], ['co2Shadow'], ['energyBalance'], ['narrative'], "
        "['systemEmissionsSeries'], ['carrierMix', 'costBreakdown'], ['dispatchByUnit'] (MWh of every unit, with load shedding and demand reductions; without the load shedding it adds up to carrierMix, which is supply only); fields=[] returns the list of the keys this run has, with the length of "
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
        out["result"] = cap_lists(out.get("result"), max(1, int(max_rows)), "", cut)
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
            "carrierErrors": "{carrier: share}: the same for any carrier by its name; goes before windError and solarError",
            "largestUnitCount": "how often the largest unit counts (2 = N-2 with two units of that size); blank = 1",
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
        "purpose": "Convergence-controlled sampling — draws the forced-outage Monte Carlo in batches until the target metric's standard error falls below a tolerance; optional maintenance placement. The result says converged, noShortfall (no member had any) and notSampled (why nothing was drawn, else null).",
        "config": {
            "enabled": "bool",
            "targetMetric": "'eue' | 'lole'",
            "tolerance": "relative standard error at which sampling stops",
            "batchSize": "samples drawn per batch",
            "maxMembers": "hard cap on total samples even if not converged",
            "seed": "int",
            "forcedOutageRate": "EFOR fallback when a generator has no explicit rate",
            "mttrHours": "mean time to repair, hours",
            "maintenanceEnabled": "bool — schedule planned outages into low-load windows; a unit with maintenance of its own gets no second one",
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
        "analytics": [a for a in _ANALYTICS_REFERENCE if a["optionKey"] not in module_register.gone()],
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
    "get_analytics": "results",
    "get_derived": "results",
    "describe_analytics": "studies",
})
