"""Company module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from .asset_swap import matches_all, normal_filters
from .cashflow import finance_terms
from .company import _owner_map
from .options import OPTIONS
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
required_inputs = use("required_inputs.package")
is_given = use("required_inputs.is_given")
limits = use("project_settings.limits")
refuse_with_core_modes = use("hook_registry.refuse_with_core_modes")
number = use("utils.number")

MODULE = "company"
UNIT_SHEETS = ("generators", "storage_units", "stores", "processes", "links")
mh.register("option_choices", "company", lambda: OPTIONS, module=MODULE)


def _guard_asset_swap(ctx: mh.RunContext) -> None:
    # Asset-swap re-solves the whole system with a carrier swapped. Sampled blocks are part of the build, so both sides have them.
    refuse_with_core_modes(ctx, bool((ctx.options.get("assetSwapConfig") or {}).get("enabled", False)), "Asset-swap what-if", works_with=("sampled-block",))


def _guard_ess(ctx: mh.RunContext) -> None:
    # The ESS business case is a price taker on the prices of the run, so it needs a run with one price per hour and bus.
    refuse_with_core_modes(ctx, bool((ctx.options.get("essConfig") or {}).get("enabled", False)), "ESS business case",
                           works_with=("rolling horizon", "security-constrained", "sampled-block"))


def _stated_number(cfg: dict[str, Any], key: str) -> float | None:
    """A number of a config; ``None`` where the user left it blank."""
    return number(cfg[key]) if is_given(cfg.get(key)) else None


def _refuse_unknown_names(block: str, cfg: dict[str, Any], model: dict[str, Any]) -> None:
    """Raise ``ValueError`` for a bus that the model has not got, or a swap that would retire nothing."""
    if block == "essConfig":
        bus = str(cfg.get("bus") or "").strip()
        if bus and bus not in {str(r.get("name")) for r in model.get("buses") or []}:
            raise ValueError(f"The bus {bus!r} of the ESS business case is not a bus of the model. Correct it in {required_inputs.input_of('essConfig', 'maxHours').place} (essConfig.bus); blank = the electricity bus with the most volatile price.")
        return
    filters, rows = normal_filters(cfg.get("removeFilters"), str(cfg.get("removeCarrier") or "")), model.get("generators") or []
    if absent := [f["field"] for f in filters if not any(f["field"] in r for r in rows)]:
        raise ValueError(f"The generators sheet has no column {', '.join(absent)} to choose what is retired. Correct it in {required_inputs.input_of('assetSwapConfig', 'addCarrier').place} (assetSwapConfig.removeFilters).")
    if not any(matches_all(r, filters) for r in rows):
        asked = " and ".join(f"{f['field']} = {' or '.join(f['values'])}" for f in filters) or "nothing"
        raise ValueError(f"No generator matches what the asset swap is to retire ({asked}). Correct it in {required_inputs.input_of('assetSwapConfig', 'addCarrier').place} (assetSwapConfig.removeFilters).")


def _guard_inputs(ctx: mh.RunContext) -> None:
    """A study that is switched on and lacks a value only the user can give is refused before the solve."""
    try:
        for block in ("essConfig", "assetSwapConfig"):
            if (cfg := ctx.options.get(block) or {}).get("enabled"):
                required_inputs.check(block, cfg, ctx.model)
                _refuse_unknown_names(block, cfg, ctx.model or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _guard_finance(ctx: mh.RunContext) -> None:
    # A word no method stands for, and a loan without its rate or tenor, are refused before the solve.
    try:
        terms = finance_terms(ctx.options.get("financeConfig"))
        for column, field, sheets in ((terms.price_column, "priceColumn", ("generators",)), (terms.income_column, "incomeColumn", UNIT_SHEETS)):
            if column and not any(column in r for sheet in sheets for r in (ctx.model or {}).get(sheet) or []):
                raise ValueError(f"No row of {', '.join(sheets)} has the column {column!r}. Correct it in Results > Company > Company / ownership (financeConfig.{field}).")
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
        add_capital_cost=_stated_number(cfg, "addCapitalCost"),
        add_marginal_cost=_stated_number(cfg, "addMarginalCost"),
        replace_ratio=number(cfg.get("replaceRatio"), 1.0),
        size_replacement=bool(cfg.get("sizeReplacement", False)),
        add_storage_mw=float(cfg.get("addStorageMW", 0.0) or 0.0),
        add_storage_hours=_stated_number(cfg, "addStorageHours"),
        add_storage_capex_per_mw=_stated_number(cfg, "addStorageCapexPerMW"),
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
    from .ess import DEFAULT_STEPS, build_ess_business_case, ess_cost_kwargs

    try:
        required_inputs.check("essConfig", cfg)
    except ValueError as exc:  # stated also where the run did not go through the guard
        ctx.notes.append(f"ESS business case: no result. {exc}")
        return {"essBusinessCase": None}

    return {"essBusinessCase": build_ess_business_case(
        ctx.network,
        bus=str(cfg.get("bus", "") or ""),
        max_hours=number(cfg.get("maxHours")),
        capital_cost_per_mw=number(cfg.get("capitalCostPerMW")),
        min_size_mw=number(cfg.get("minSizeMW")),
        max_size_mw=number(cfg.get("maxSizeMW")),
        steps=int(number(cfg.get("steps"), DEFAULT_STEPS)),
        round_trip_efficiency=number(cfg.get("roundTripEfficiency"), 1.0),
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

    column = str(ctx.options.get("ownerColumn") or "owner").strip()
    if column != "owner" and not any(column in r for sheet in UNIT_SHEETS for r in (ctx.model or {}).get(sheet) or []):
        ctx.notes.append(f"No results per company: no sheet of units has the owner column {column!r} (ownerColumn).")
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
        run_notes=ctx.notes,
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
mh.register("guard", "company-inputs", _guard_inputs, module=MODULE, order=51)
mh.register("study", "asset-swap", _asset_swap, module=MODULE, order=120, payload_keys=("assetSwap",))
mh.register("study", "ess", _ess, module=MODULE, order=130, payload_keys=("essBusinessCase",))
mh.register("study", "company-breakdown", _company_breakdown, module=MODULE, order=140, payload_keys=("companies",))
mh.register("study", "company-finance", _company_finance, module=MODULE, order=170, payload_keys=("companyFinance",))
mh.register("study", "company-statement", _company_statement, module=MODULE, order=190,
            payload_keys=("companyStatement",))
mh.register("run_choice", "company", lambda: [
    mh.RunChoice("asset-swap", "add", "Asset swap (repowering)", "An owner replaces units, solved again.",
                 place="Results > Company > Asset swap (repowering)", item="assetSwap", option="assetSwapConfig"),
    mh.RunChoice("ess", "add", "ESS business case", "Income and cost of a battery at the prices of the run.",
                 place="Results > Company > ESS business case", item="ess", option="essConfig"),
], module=MODULE, order=180)
mh.register("run_setting", "company", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "company", lambda: [
    Inputs("company", settings=("ownerColumn",), columns={sheet: ("owner",) for sheet in ("generators", "storage_units")}, limits={
        "limitFinanceYears": ("Company finance horizon", "years", "Longest cash flow in company finance; a longer asset lifetime is cut to this and the result says so."),
    }),
    Inputs("ess", limits={
        "limitEssSteps": ("ESS sweep steps", "steps", "Most battery sizes the ESS business case solves; a longer sweep is cut to this and the result says so."),
    }),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "company", _routes, module=MODULE)
mh.register("study_index", "asset-swap", lambda: [
    Study("asset-swap", "Asset swap between owners", ("assetSwap",), option="assetSwapConfig",
          enable="options.assetSwapConfig={enabled: true, removeFilters: [{field, values}], addCarrier, addCapitalCost, addMarginalCost, ...}; what is retired (a column of the generators "
                 "and its values) and the carrier of the replacement are required, and the two costs for a carrier that is not in the model. options.financeConfig.hoursPerYear: the year "
                 "its amounts are of."),
    Study("ess", "Energy-storage business case", ("essBusinessCase",), option="essConfig",
          enable="options.essConfig={enabled: true, maxHours, minSizeMW, maxSizeMW, capitalCostPerMW, capitalCostPerMWh, lifetimeYears, ...}; the first three and a capital cost are "
                 "required, a blank lifetime has no end. options.financeConfig.hoursPerYear: the year its amounts are of."),
    Study("company-breakdown", "Per-owner capacity, energy, revenue and emissions", ("companies",), option="ownerColumn",
          enable="Assets tagged with an owner (options.ownerColumn names the column, default 'owner')."),
    Study("company-finance", "Company project finance (NPV, IRR, payback, DSCR)", ("companyFinance",), option="financeConfig",
          enable="Owner-tagged assets with a lifetime (an owner with an asset without one is left out and named in notes of the result; companies is empty when that is every owner) and "
                 "scenario.discountRate; options.financeConfig adds debt terms: gearing with interestRate and tenorYears; financeConfig.hoursPerYear is the year that margin and capital "
                 "charge are both of (blank 8760; the hours of the window for a window that is the whole period)."),
    Study("company-statement", "Company annual P&L (revenue to net income)", ("companyStatement",), option="financeConfig",
          enable="Owner-tagged assets on an LP run; options.financeConfig adds debt terms; financeConfig.hoursPerYear is the year that every amount is of, as in company-finance."),
], module=MODULE)
