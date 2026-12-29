"""Company module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from .cashflow import finance_terms
from .company import _owner_map

limits = use("project_settings.limits")
refuse_with_core_modes = use("hook_registry.refuse_with_core_modes")
number = use("utils.number")

MODULE = "company"


def _guard_asset_swap(ctx: mh.RunContext) -> None:
    # Asset-swap re-solves the whole system with a carrier swapped. Sampled blocks are part of the build, so both sides have them.
    refuse_with_core_modes(ctx, bool((ctx.options.get("assetSwapConfig") or {}).get("enabled", False)), "Asset-swap what-if", works_with=("sampled-block",))


def _guard_ess(ctx: mh.RunContext) -> None:
    # The ESS business case is a price taker on the prices of the run, so it needs a run with one price per hour and bus.
    refuse_with_core_modes(ctx, bool((ctx.options.get("essConfig") or {}).get("enabled", False)), "ESS business case",
                           works_with=("rolling horizon", "security-constrained", "sampled-block"))


def _guard_finance(ctx: mh.RunContext) -> None:
    # A word no method stands for is refused before the solve: another method is never used in its place.
    try:
        finance_terms(ctx.options.get("financeConfig"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _asset_swap(ctx: mh.RunContext) -> dict[str, Any]:
    """Retire a carrier, add a replacement (fixed 1:1, or LP-sized), re-solve, report the before-vs-after delta."""
    cfg = ctx.options.get("assetSwapConfig") or {}
    if not bool(cfg.get("enabled", False)):
        return {"assetSwap": None}
    build_network = use("network_engine.build_network")

    from .asset_swap import build_asset_swap

    return {"assetSwap": build_asset_swap(
        ctx.network,
        ctx.model,
        ctx.scenario,
        ctx.options,
        build_network,
        remove_filters=cfg.get("removeFilters") or None,
        remove_carrier=str(cfg.get("removeCarrier", "") or ""),
        add_carrier=str(cfg.get("addCarrier", "") or ""),
        add_capital_cost=float(cfg.get("addCapitalCost", 0.0) or 0.0),
        add_marginal_cost=float(cfg.get("addMarginalCost", 0.0) or 0.0),
        replace_ratio=number(cfg.get("replaceRatio"), 1.0),
        size_replacement=bool(cfg.get("sizeReplacement", False)),
        add_storage_mw=float(cfg.get("addStorageMW", 0.0) or 0.0),
        add_storage_hours=number(cfg.get("addStorageHours"), 4.0),
        add_storage_capex_per_mw=float(cfg.get("addStorageCapexPerMW", 0.0) or 0.0),
        currency=ctx.currency,
        emissions_factors=ctx.emissions_factors,
        solver_options=ctx.solver_options or {},
        io_api=ctx.io_api,
        use_entered_costs=bool(cfg.get("useEnteredCosts")),
        storage_carrier=str(cfg.get("storageCarrier") or "battery"),
        storage_efficiency=number(cfg.get("storageRoundTripEfficiency"), 1.0),
        storage_cyclic=cfg.get("storageCyclic") is not False,
        lifetime_years=number(cfg.get("lifetimeYears"), 0.0) or None,
        payback_basis=str(cfg.get("paybackBasis") or "operating"),
        terms=finance_terms(ctx.options.get("financeConfig")),
        run_notes=ctx.notes,
    )}


def _ess(ctx: mh.RunContext) -> dict[str, Any]:
    """Size sweep of a price-taker battery (DW3)."""
    cfg = ctx.options.get("essConfig") or {}
    if not bool(cfg.get("enabled", False)):
        return {"essBusinessCase": None}
    from .ess import build_ess_business_case, ess_cost_kwargs

    return {"essBusinessCase": build_ess_business_case(
        ctx.network,
        bus=str(cfg.get("bus", "") or ""),
        max_hours=number(cfg.get("maxHours"), 4.0),
        capital_cost_per_mw=float(cfg.get("capitalCostPerMW", 0.0) or 0.0),
        min_size_mw=float(cfg.get("minSizeMW", 0.0) or 0.0),
        max_size_mw=float(cfg.get("maxSizeMW", 0.0) or 0.0),
        steps=int(cfg.get("steps", 6) or 6),
        round_trip_efficiency=number(cfg.get("roundTripEfficiency"), 0.9),
        discount_rate=float(ctx.scenario.get("discountRate", 0.0) or 0.0),
        currency=ctx.currency,
        solver_options=ctx.solver_options or {},
        io_api=ctx.io_api,
        max_steps=limits.of_run(ctx.options, "limitEssSteps"),
        terms=finance_terms(ctx.options.get("financeConfig")),
        run_notes=ctx.notes,
        **ess_cost_kwargs(cfg),
    )}


def _capacity(ctx: mh.RunContext, key: str) -> dict[str, float] | None:
    """Income in the capacity market by company, from ``incomePerYear`` or ``incomeRun`` of its units; ``None`` without a market or a price."""
    market = ctx.state.get("capacityMarket")
    if not market or market["price"] is None:
        return None
    column, out = (ctx.owner_column or "owner").strip() or "owner", {}
    owners = {s: _owner_map(ctx.model or {}, s, column) for s in {r["component"] for r in market["rows"]}}
    for r in market["rows"]:
        if company := owners[r["component"]].get(r["name"]):
            out[company] = out.get(company, 0.0) + r[key]
    return out


def _reserve(ctx: mh.RunContext) -> dict[str, float] | None:
    """What reserve pays each company in the modelled window, over all products; ``None`` without reserve or without a reserve price."""
    block = ctx.state.get("reserve")
    if not block or not block["enabled"]:
        return None
    products = [block, *block.get("products", [])]
    if not any(b["priceSeries"] or any(r["priceSeries"] for r in b.get("regions", [])) for b in products):
        return None
    column, out = (ctx.owner_column or "owner").strip() or "owner", {}
    rows = [r for b in products for r in b["byGenerator"] if r["component"]]
    owners = {s: _owner_map(ctx.model or {}, s, column) for s in {r["component"] for r in rows}}
    for r in rows:
        if company := owners[r["component"]].get(r["name"]):
            out[company] = out.get(company, 0.0) + r["meanReservePriceRevenue"]
    return out


def _company_breakdown(ctx: mh.RunContext) -> dict[str, Any]:
    """Per-company KPIs whenever assets carry an owner tag (F1); reads only solved dataframes."""
    from .company import build_company_breakdown

    return {"companies": build_company_breakdown(
        ctx.network, ctx.model,
        owner_column=ctx.owner_column, currency=ctx.currency, emissions_factors=ctx.emissions_factors, capacity=_capacity(ctx, "incomeRun"),
    )}


def _company_finance(ctx: mh.RunContext) -> dict[str, Any]:
    """Company-level financial model (F2): NPV / IRR / payback / DSCR per owner."""
    from .finance import build_company_finance

    market, retired = ctx.state.get("capacityMarket"), ctx.state.get("retirement")
    return {"companyFinance": build_company_finance(
        ctx.network, ctx.model,
        owner_column=ctx.owner_column,
        discount_rate=float(ctx.scenario.get("discountRate", 0.0) or 0.0),
        currency=ctx.currency,
        debt=ctx.options.get("financeConfig") or None,
        terms=finance_terms(ctx.options.get("financeConfig")),
        max_years=limits.of_run(ctx.options, "limitFinanceYears"),
        capacity={(r["component"], r["name"]): r["incomePerYear"] for r in market["rows"]} if market and market["price"] is not None else None,
        avoidable={(r["component"], r["name"]) for r in retired["rows"]} if retired else None,
    )}


def _company_statement(ctx: mh.RunContext) -> dict[str, Any]:
    """Consolidated per-company annual P&L (revenue -> carbon/fuel -> margin -> EBIT -> net)."""
    from .company_statement import build_company_statement

    return {"companyStatement": build_company_statement(
        ctx.network, ctx.model,
        owner_column=ctx.owner_column,
        currency=ctx.currency,
        emissions_factors=ctx.emissions_factors,
        debt=ctx.options.get("financeConfig") or None,
        terms=finance_terms(ctx.options.get("financeConfig")),
        capacity=_capacity(ctx, "incomePerYear"),
        reserve=_reserve(ctx),
    )}


mh.register("guard", "asset-swap", _guard_asset_swap, module=MODULE, order=30)
mh.register("guard", "ess", _guard_ess, module=MODULE, order=40)
mh.register("guard", "finance-terms", _guard_finance, module=MODULE, order=50)
mh.register("study", "asset-swap", _asset_swap, module=MODULE, order=120, payload_keys=("assetSwap",))
mh.register("study", "ess", _ess, module=MODULE, order=130, payload_keys=("essBusinessCase",))
mh.register("study", "company-breakdown", _company_breakdown, module=MODULE, order=140, payload_keys=("companies",))
mh.register("study", "company-finance", _company_finance, module=MODULE, order=170, payload_keys=("companyFinance",))
mh.register("study", "company-statement", _company_statement, module=MODULE, order=190,
            payload_keys=("companyStatement",))
