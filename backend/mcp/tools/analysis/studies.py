"""Study tools: the index and the reader of the studies.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``describe_studies``  - every study with the option that enables it, the result key it writes and what it needs.
* ``get_study_result``  - one study's result of a stored run (``GET /api/runs/{name}/analytics`` or, for a pathway
  period, ``/period/{period}?fields=``), with long lists capped and a truncation notice.

Studies are module hooks (kind ``study``) and a few core run modes. They are switched on by options of a normal
``submit_solve`` and their results land as keys of the run payload, so there is no tool per study. ``STUDIES`` is checked
against the live hook registry by ``backend/tests/mcp/test_mcp_coverage.py``: a study hook whose payload key is not listed here
fails the test, so a new module cannot ship unreachable.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.experimental import experimental_study_ids, is_experimental_enabled
from backend.mcp.server import _RO, get_client, mcp

from ..results.results import ROW_CAP, cap_lists

# id, title, option key (None = always computed / input-sheet driven), result keys in the run payload, how to turn it on.
# ``hook`` is the registered study-hook id (None for a core run mode); the coverage test compares them with the registry.
STUDIES: tuple[dict[str, Any], ...] = (
    {"id": "adequacy", "title": "Loss of load (LOLE / EENS) readout", "optionKey": "adequacyReadout", "resultKeys": ("adequacy",), "hook": "adequacy",
     "enable": "On by default on every solve of a model with a generator that has an hourly availability (generators-p_max_pu): without one there is nothing to draw, and the result is null. options.adequacyReadout=false switches it off."},
    {"id": "reserves", "title": "Operating-reserve co-optimisation and reserve price", "optionKey": "reserveConfig", "resultKeys": ("reserve",), "hook": "reserves",
     "enable": "options.reserveConfig={enabled: true, requirementType, fraction, providers, shortfallPrice, products}. With shortfallPrice the result states the reserve that was missing (shortfallMwSeries, shortfallMwh, shortfallHours, shortfallCost). Reserve per unit and hour: get_run_series sheets generators-r and storage_units-r (MW; a unit without a column held none). More products, up and down: reserveConfig.products; their results are in products, their hourly reserve in generators-r2, generators-r3, ... (products[].series). includeFlexDemand lets flexible demand hold it, each resource only what it can still make up; series generators-r_flex (reductions) and links-r_flex (shift, serve, sites), r2_flex, ... for the products. Reserve by region: regionColumn (a column of the buses sheet), regions (what differs by region) and regionSharing (MW that others may hold for a region), in reserveConfig or in a product; the result has the sums, and in regions one block per region with requirement, held, receivedMwSeries, lentMwSeries, shortfall and price, and in sharing the MW of each pair."},
    {"id": "outage-mc", "title": "Forced-outage Monte Carlo (LOLE / EUE distribution)", "optionKey": "outageMcConfig", "resultKeys": ("outageMc",), "hook": "outage-mc",
     "enable": "options.outageMcConfig={enabled: true, nMembers, seed, forcedOutageRate, mttrHours}. The rate and the repair time are used for units without their own; a unit with neither stops the run by name."},
    {"id": "elcc", "title": "Effective load-carrying capability (capacity credit)", "optionKey": "elccConfig", "resultKeys": ("elcc",), "hook": "elcc",
     "enable": "options.elccConfig={enabled: true, ...}."},
    {"id": "correlated-sampling", "title": "Correlated weather / demand sampling", "optionKey": "correlatedSamplingConfig", "resultKeys": ("correlatedSampling",), "hook": "correlated-sampling",
     "enable": "options.correlatedSamplingConfig={enabled: true, ...}."},
    {"id": "convergence", "title": "Monte-Carlo convergence of the sampled indicators", "optionKey": "convergenceConfig", "resultKeys": ("convergenceSampling",), "hook": "convergence",
     "enable": "options.convergenceConfig={enabled: true, targetMetric: eue | lole, tolerance, batchSize, maxMembers, seed, forcedOutageRate, mttrHours}. converged is false when maxMembers came first, "
               "when no member had a shortfall (noShortfall) or when nothing was drawn (notSampled says why). Without a unit that can fail there is no result, and the notes of the run say it."},
    {"id": "lmp-decomposition", "title": "LMP decomposition (energy, congestion, loss components)", "optionKey": "lmpDecompositionConfig", "resultKeys": ("lmpDecomposition",), "hook": "lmp-decomposition",
     "enable": "options.lmpDecompositionConfig={enabled: true}."},
    {"id": "price-formation", "title": "Price vs residual demand and the price-setting carrier", "optionKey": None, "resultKeys": ("priceFormation",), "hook": "price-formation",
     "enable": "Computed on every LP solve (null on a non-LP run)."},
    {"id": "merchant", "title": "Merchant revenue of one owner's fleet", "optionKey": "merchantConfig", "resultKeys": ("merchant",), "hook": "merchant",
     "enable": "options.merchantConfig={enabled: true, owner, priceSource: lmp | series, priceSeries, flatPrice (with series: the price where the series has none)}. owner and priceSource are required: no price is assumed."},
    {"id": "bid-strategy", "title": "Bid strategy: a fixed mark-up over marginal cost", "optionKey": "bidStrategyConfig", "resultKeys": ("bidStrategy",), "hook": "bid-strategy",
     "enable": "options.bidStrategyConfig={enabled: true, mode: 'fixed', owner, markupType, markup}; markup is required."},
    {"id": "optimal-bid", "title": "Optimal bid: best mark-up of one owner against the market", "optionKey": "bidStrategyConfig", "resultKeys": ("optimalBid",), "hook": "optimal-bid",
     "enable": "options.bidStrategyConfig={enabled: true, mode: 'optimal', owner, maxMarkup, steps}; maxMarkup is required."},
    {"id": "ppa", "title": "PPA valuation against the LMP", "optionKey": "ppaConfig", "resultKeys": ("ppa",), "hook": "ppa",
     "enable": "options.ppaConfig={enabled: true, owner, strikePrice, flatMW, volumeType}; strikePrice is required, and flatMW with a flat volume."},
    {"id": "asset-swap", "title": "Asset swap between owners", "optionKey": "assetSwapConfig", "resultKeys": ("assetSwap",), "hook": "asset-swap",
     "enable": "options.assetSwapConfig={enabled: true, removeFilters: [{field, values}], addCarrier, addCapitalCost, addMarginalCost, ...}; what is retired (a column of the generators and its values) and the carrier of the replacement are required, and the two costs for a carrier that is not in the model. options.financeConfig.hoursPerYear: the year its amounts are of."},
    {"id": "ess", "title": "Energy-storage business case", "optionKey": "essConfig", "resultKeys": ("essBusinessCase",), "hook": "ess",
     "enable": "options.essConfig={enabled: true, maxHours, minSizeMW, maxSizeMW, capitalCostPerMW, capitalCostPerMWh, lifetimeYears, ...}; the first three and a capital cost are required, a blank lifetime has no end. options.financeConfig.hoursPerYear: the year its amounts are of."},
    {"id": "company-breakdown", "title": "Per-owner capacity, energy, revenue and emissions", "optionKey": "ownerColumn", "resultKeys": ("companies",), "hook": "company-breakdown",
     "enable": "Assets tagged with an owner (options.ownerColumn names the column, default 'owner')."},
    {"id": "company-finance", "title": "Company project finance (NPV, IRR, payback, DSCR)", "optionKey": "financeConfig", "resultKeys": ("companyFinance",), "hook": "company-finance",
     "enable": "Owner-tagged assets with a lifetime (an owner with an asset without one is left out and named in notes of the result; companies is empty when that is every owner) and scenario.discountRate; options.financeConfig adds debt terms: gearing with interestRate and tenorYears; financeConfig.hoursPerYear is the year that margin and capital charge are both of (blank 8760; the hours of the window for a window that is the whole period)."},
    {"id": "company-statement", "title": "Company annual P&L (revenue to net income)", "optionKey": "financeConfig", "resultKeys": ("companyStatement",), "hook": "company-statement",
     "enable": "Owner-tagged assets on an LP run; options.financeConfig adds debt terms; financeConfig.hoursPerYear is the year that every amount is of, as in company-finance."},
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
    {"id": "market-simulation", "title": "Market simulation: merit-order stack or auction (zone prices, blocks, reserve, settlement), and strategic bidding", "optionKey": "marketSimConfig", "resultKeys": ("marketSimulation", "strategicBidding"), "hook": None,
     "enable": "options.marketSimConfig={enabled: true, engine: 'stack' | 'auction', ...} (replaces the LP). Auction rows: set_auction_inputs."},
    {"id": "power-flow", "title": "Power flow and AC feasibility", "optionKey": "powerFlowConfig", "resultKeys": ("powerFlow", "acFeasibility"), "hook": None,
     "enable": "options.powerFlowConfig={enabled: true, linear} (replaces the LP), or options.nonLinearPowerFlowAfterOptimise={enabled: true} after it."},
    {"id": "contingency", "title": "N-1 contingency analysis", "optionKey": "contingencyConfig", "resultKeys": ("contingency",), "hook": None,
     "enable": "options.contingencyConfig={enabled: true, ...} (replaces the LP). At least one line or transformer needs a rating (s_nom); without any the run is refused."},
    {"id": "security-constrained", "title": "Security-constrained optimisation (SCLOPF)", "optionKey": "securityConstrainedConfig", "resultKeys": ("securityConstrained",), "hook": None,
     "enable": "options.securityConstrainedConfig={enabled: true, branchOutages}."},
    {"id": "pathway", "title": "Multi-year investment pathway", "optionKey": "pathwayConfig", "resultKeys": ("pathway", "expansionResults"), "hook": None,
     "enable": "options.pathwayConfig={enabled: true, periods, ...}; one period's results with get_period_results."},
    {"id": "rolling", "title": "Rolling horizon: windows solved", "optionKey": "rollingConfig", "resultKeys": ("rolling",), "hook": None,
     "enable": "options.rollingConfig or set_run_settings({rolling: true, ...})."},
    {"id": "day-ahead", "title": "Day-ahead plan against real time: cost, redispatch, two-stage settlement", "optionKey": "dayAheadConfig", "resultKeys": ("dayAhead",), "hook": "day-ahead-results",
     "enable": "options.dayAheadConfig={enabled: true, loadErrorPct, windErrorPct, solarErrorPct, intervalHours, lookaheadHours, slowMinUpHours, reserveHeldPct} together with options.rollingConfig (one window = one day-ahead decision). Forecasts of your own: the sheets RAGNAROK_ForecastLoad (MW per load) and RAGNAROK_ForecastAvailability (share of capacity per generator), one row per snapshot. All other results of the run are those of real time. missedLimits lists limits that a wrong forecast made impossible to keep. Not together with marketSimConfig."},
    {"id": "retirement", "title": "Economic retirement: MW kept and retired per unit, fixed cost saved", "optionKey": "retirementConfig", "resultKeys": ("retirement",), "hook": "retirement",
     "enable": "options.retirementConfig={enabled: true, units: selected | all, rules: [{component, column, values}], wholeUnits, parts: {generation | renewables | storage: the same fields for one part}} in a single run or a chain with LT. Each unit needs its yearly fixed cost in the column fom_cost (currency per MW and year); the older retirement_fixed_cost is read where that is blank or 0, and list_retirement_units shows which one counts. closings: one entry per closing with year, MW, rule (economics, or age in a run with investment periods) and fixedCostEnds (currency per year). The answer is for the modelled period, not a year of closure. left lists units that could not retire, with the reason."},
    {"id": "capacity-market", "title": "Capacity market: price, requirement, credited MW and income per unit, total payment", "optionKey": "capacityMarketConfig",
     "resultKeys": ("capacityMarket",), "hook": "capacity-market",
     "enable": "options.capacityMarketConfig={enabled: true, mode: clearing | fixed, requirement: peak | mw | target, marginPct, requirementMw, shortfallPrice, payment, credits: [{carrier, credit}]} in a run that chooses capacity (new units or retirementConfig). price is in currency per credited MW and year; null = none, priceReason says why. The payment is a transfer and not in the system cost. capacityIncome of each company is in the company results."},
    {"id": "procurement", "title": "Procurement of a buyer: purchase plan, bill by line, own equipment, total cost", "optionKey": "procurementConfig", "resultKeys": ("procurement",), "hook": "procurement",
     "enable": "options.procurementConfig={enabled: true}: the run solves the site of make_procurement_site with its offers and tariff (set_procurement_rows) instead of the whole model. gridRun = a stored run of procurementGridConfig gives the market price (set by set_procurement_loop)."},
    {"id": "procurement-grid", "title": "Price loop of a large buyer, the grid side: load and price of each site, change of the price", "optionKey": "procurementGridConfig", "resultKeys": ("procurementGrid",), "hook": "procurement-grid",
     "enable": "Set by the Flow of set_procurement_loop; read all passes with get_procurement_loop."},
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


@mcp.tool(
    annotations=_RO,
    description=(
        "Index of the studies a solve can carry (supply adequacy LOLE / EENS, reserves, forced-outage Monte Carlo, ELCC, LMP decomposition, price formation, merchant revenue, bid strategy, PPA, "
        "asset swap, ESS business case, company finance and P&L, demand response, emissions, fuel costs, stochastic, near-optimal, commitment, maintenance, ramp, market simulation, power flow, N-1 contingency, SCLOPF, pathway, rolling): per study its id, the options.* key that enables it, "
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
    exp_ids = experimental_study_ids()
    marks: dict[str, Any] = {"experimental": True}
    if not await is_experimental_enabled(get_client()):
        marks["off"] = "refused while Experimental functions are off in Settings > Project defaults"
    return {
        "studies": [
            {
                **{k: v for k, v in s.items() if k != "hook"},
                **(marks if s["id"] in exp_ids else {}),
            }
            for s in rows
        ],
        "howTo": "Enable with submit_solve(options={...}); then get_study_result(run_name, study). describe_run_options(key='options.<key>') has every field.",
    }


@mcp.tool(
    annotations=_RO,
    description=(
        "Read one study's result of a stored run, such as the loss of load or the supply reliability, without the rest of the analytics payload: study is an id from describe_studies (adequacy, reserves, outage-mc, elcc, lmp-decomposition, merchant, ppa, "
        "company-finance, fuel-costs, stochastic, ...). Returns {study, resultKeys, ran, result}; ran=false (with how to enable it) when the run did not carry that study. period reads one investment period of a "
        "pathway run. Lists longer than max_rows (default 100) are cut to their head and named in 'truncated' with their full length; raise max_rows or read the run series for more."
    ),
)
async def get_study_result(run_name: str, study: str, period: int | None = None, max_rows: int = ROW_CAP) -> Any:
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
                "hint": "The run carries no result for this study; enable it and solve again (describe_studies). Where it was on, the notes of the run say why it has none (get_analytics, narrative)."}
    cut: list[str] = []
    out: dict[str, Any] = {"study": study, "run": run_name, "resultKeys": list(keys), "ran": True,
                           "result": cap_lists(found, max(1, int(max_rows)), "", cut)}
    if cut:
        out["truncated"] = f"{len(cut)} list(s) cut to {max(1, int(max_rows))} items: {'; '.join(cut)}. Raise max_rows for more."
    return out


# Tool areas (see catalogue.py).
declare_areas({
    "describe_studies": "studies",
    "get_study_result": "studies",
})
