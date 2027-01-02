"""Fuel-costs module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import (
    SHEET_PRICE_SCENARIOS,
    SHEET_PRICES,
    apply_plan,
    apply_stochastic_plans,
    build_plan,
    build_stochastic_plans,
    contract_solve,
    contracts,
    inputs,
    is_enabled,
    raise_on_efficiency_problems,
    raise_on_marginal_cost_overrides,
    read_price_scenarios,
    resolve_units,
    results,
    stochastic_price_changes,
    stochastic_results,
)
from .inputs import VomTable, read_vom
from .plan import PLAN_ATTR

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
stated_labels = use("hook_registry.labels")
limits = use("project_settings.limits")
handed_over = use("engine.handed_over")

MODULE = "fuel-costs"
PLANS_ATTR = "_ragnarok_fuel_plans"          # stochastic: {scenario: FuelPlan}
CONTRACTS_ATTR = "_ragnarok_fuel_contracts"   # contract_solve.ContractRun
CAPTURE_ATTR = "_ragnarok_fuel_scenarios"    # stochastic: per-scenario results read before the collapse
_log = logging.getLogger(__name__)


def _stochastic(ctx: mh.RunContext) -> bool:
    return ctx.stochastic is not None and bool(getattr(ctx.stochastic, "enabled", False))


def _guard(ctx: mh.RunContext) -> None:
    """Refuse before the network is built: a priced unit without a usable efficiency (the row check; a series that is <= 0 on
    a modelled snapshot, in any scenario, is caught at the build) and, in a stochastic run, a scenario override of the
    ``marginal_cost`` of a unit the module prices."""
    faults: list[str] = []  # said together
    try:
        _guard_contracts(ctx)
    except HTTPException as exc:
        faults.append(str(exc.detail))
    if is_enabled(ctx.model, ctx.options):
        faults += _unit_faults(ctx)
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(faults))


def _unit_faults(ctx: mh.RunContext) -> list[str]:
    """What is wrong with the variable O&M rows, the efficiencies of the priced units and the overrides of their cost."""
    faults: list[str] = []
    try:
        vom = read_vom(ctx.model)
    except HTTPException as exc:
        faults.append(str(exc.detail))
        vom = VomTable({}, {})  # the efficiencies are looked at without it
    specs = resolve_units(ctx.model or {}, vom)
    try:
        raise_on_efficiency_problems(specs)
    except HTTPException as exc:
        faults.append(str(exc.detail))
    if _stochastic(ctx):
        try:
            raise_on_marginal_cost_overrides(ctx.stochastic, specs)
        except HTTPException as exc:
            faults.append(str(exc.detail))
    return faults


def _contracts_off(ctx: mh.RunContext) -> bool:
    """The user switched the module off (``fuelCosts.enabled = false``), and with it the contracts."""
    return (ctx.options.get("fuelCosts") or {}).get("enabled") is False


def _guard_contracts(ctx: mh.RunContext) -> None:
    if not contracts.has_rows(ctx.model):
        return
    try:
        found = contracts.read(ctx.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if _contracts_off(ctx):
        return
    studies = [label for key, label in stated_labels("solves_again").items() if (ctx.options.get(key) or {}).get("enabled")]
    given = [label for on, label in ((ctx.pf_enabled, "power flow"), (ctx.contingency_enabled, "contingency analysis")) if on]
    if studies or given:
        raise contract_solve.refuse(f"the contracts ({', '.join(c.name for c in found)}) cannot be kept in {', '.join(studies + given)}. "
                                    "Switch it off, or clear the contracts.")
    if not is_enabled(ctx.model, ctx.options):
        raise contract_solve.refuse("no fuel has a market price. A contract replaces that price for the fuel it delivers, so the price must be known: "
                                    "state it in RAGNAROK_FuelPrices or carriers.fuel_cost_thermal.")


def _build_contracts(ctx: mh.RunContext, plan: Any) -> None:
    try:
        found = contract_solve.go_on(contracts.terms(ctx.network, plan, contracts.read(ctx.model)), handed_over(ctx.options, contract_solve.HAND_OVER))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if found:
        setattr(ctx.network, CONTRACTS_ATTR, contract_solve.ContractRun(ctx.network, plan, found))
        ctx.notes.extend(contracts.notes_of(found, plan, ctx.currency))
    else:
        ctx.notes.append(f"{contracts.SHEET}: no contract holds in the years of this run.")


def _build_step(ctx: mh.RunContext) -> None:
    """Write the fuel-priced marginal-cost series onto the built network and keep the plan for the study.

    A stochastic run is handled by :func:`_build_step_stochastic` (after the scenarios exist); this path stays as it was."""
    if ctx.network is not None and contracts.has_rows(ctx.model) and _contracts_off(ctx):
        ctx.notes.append(f"{contracts.SHEET}: the contracts are not used, because the fuel-costs module is switched off for this run.")
    if ctx.network is None or not is_enabled(ctx.model, ctx.options) or _stochastic(ctx):
        return
    model = ctx.model or {}
    if read_price_scenarios(model):
        ctx.notes.append(f"Fuel costs: {SHEET_PRICE_SCENARIOS} rows apply to stochastic scenarios only; this run has none, so they are ignored.")
    plan = build_plan(ctx.network, model, ctx.currency, limits.of_run(ctx.options, "limitResultRows"))
    if contracts.has_rows(ctx.model):
        _build_contracts(ctx, plan)
    if not plan.units:
        ctx.notes.extend(plan.notes)
        return
    apply_plan(ctx.network, plan)
    setattr(ctx.network, PLAN_ATTR, plan)
    ctx.notes.extend(plan.notes)


def _build_step_stochastic(ctx: mh.RunContext) -> None:
    """Stochastic run: after ``stochastic-overrides`` (order 90) has expanded the network to ``(scenario, name)`` and applied
    each scenario's overrides, write every scenario's own series: fuel_S(t) / eta_S(t) + VOM."""
    if ctx.network is None or not _stochastic(ctx):
        return
    if not is_enabled(ctx.model, ctx.options):
        if any(c for c in stochastic_price_changes(ctx.stochastic)):
            ctx.notes.append("Fuel costs: carriers.fuel_price overrides change nothing, because no fuel price is stated (carriers.fuel_cost_thermal or RAGNAROK_FuelPrices) or fuel costs are off.")
        return
    plans = build_stochastic_plans(ctx.network, ctx.model or {}, ctx.stochastic, ctx.currency, limits.of_run(ctx.options, "limitResultRows"))
    if not any(p.units for p in plans.values()):
        if any(c for c in stochastic_price_changes(ctx.stochastic)):
            ctx.notes.append("Fuel costs: carriers.fuel_price overrides found no priced unit; they change nothing.")
        ctx.notes.extend(n for p in plans.values() for n in p.notes)
        return
    apply_stochastic_plans(ctx.network, plans)
    setattr(ctx.network, PLANS_ATTR, plans)
    for p in plans.values():
        ctx.notes.extend(p.notes)


def _capture(ctx: mh.RunContext) -> dict[str, Any]:
    """``post_solve`` BEFORE ``stochastic-collapse``: read every scenario's breakdown and LCOE while the network still carries
    all of them, and keep it for the study (the collapse leaves only the representative scenario)."""
    plans = getattr(ctx.network, PLANS_ATTR, None) if ctx.network is not None else None
    if not plans or not _stochastic(ctx):
        return {}
    weights = {s.name: s.weight for s in ctx.stochastic.scenarios}
    rep = max(ctx.stochastic.scenarios, key=lambda s: s.weight).name
    try:
        setattr(ctx.network, CAPTURE_ATTR, stochastic_results(ctx.network, plans, weights, rep))
    except Exception as exc:  # noqa: BLE001 - a finished solve is never lost to its read-back
        _log.warning("fuel-costs scenario results failed: %s", exc)
        ctx.notes.append(f"Fuel-costs scenario results could not be computed: {exc}")
    return {}


def _study(ctx: mh.RunContext) -> dict[str, Any]:
    net = ctx.network
    plan = getattr(net, PLAN_ATTR, None) if net is not None else None
    captured = getattr(net, CAPTURE_ATTR, None) if net is not None else None
    if plan is None and captured is None:
        return {"fuelCosts": None}
    try:
        if captured is not None:
            plans = getattr(net, PLANS_ATTR)
            rep = captured["representativeScenario"]
            rows = next(sc["units"] for sc in captured["scenarios"] if sc["name"] == rep)
            block = results(net, plans[rep], ctx.currency, units=rows)
            block.update(captured)
            block["notes"] = [n for p in plans.values() for n in p.notes]
            return {"fuelCosts": block}
        return {"fuelCosts": results(net, plan, ctx.currency)}
    except Exception as exc:  # noqa: BLE001 - a finished solve is never lost to its read-back
        _log.warning("fuel-costs results failed: %s", exc)
        ctx.notes.append(f"Fuel-costs results could not be computed: {exc}")
        return {"fuelCosts": None}


def _contract_run(ctx: mh.RunContext) -> contract_solve.ContractRun | None:
    return getattr(ctx.network, CONTRACTS_ATTR, None) if ctx.network is not None else None


def _contract_constraints(ctx: mh.RunContext) -> Any:
    run = _contract_run(ctx)
    return None if run is None else contract_solve.prepare(run, ctx)


def _contract_costs(ctx: mh.RunContext) -> dict[str, Any]:
    run = _contract_run(ctx)
    if run is not None:
        ctx.objective_terms += run.objective_terms()
    return {}


def _contract_study(ctx: mh.RunContext) -> dict[str, Any]:
    run = _contract_run(ctx)
    return {"fuelContracts": None if run is None else run.results()}


# Refuse before the build; write the series after it (after demand response 10, before the stochastic broadcast 90). A stochastic
# run writes per-scenario series AFTER the broadcast and its overrides (stochastic-overrides, order 90) and reads every scenario
# before stochastic-collapse (post_solve order 10) leaves one.
mh.register("guard", "fuel-costs-guard", _guard, module=MODULE, order=40)
mh.register("build_step", "fuel-costs", _build_step, module=MODULE, order=20)
mh.register("build_step", "fuel-costs-stochastic", _build_step_stochastic, module=MODULE, order=95)
mh.register("post_solve", "fuel-costs-capture", _capture, module=MODULE, order=5)
mh.register("study", "fuel-costs", _study, module=MODULE, order=60, payload_keys=("fuelCosts",))
# Before the period budgets (36), which refuse a plan whose limit nobody keeps.
mh.register("constraints", "fuel-contracts", _contract_constraints, module=MODULE, order=34)
mh.register("post_solve", "fuel-contract-costs", _contract_costs, module=MODULE, order=42)
mh.register("study", "fuel-contracts", _contract_study, module=MODULE, order=61, payload_keys=("fuelContracts",))


def _realign_prices(sheets: dict[str, Any], labels: list[str], index: Any, mode: str) -> None:
    if sheets.get(SHEET_PRICES):
        sheets[SHEET_PRICES] = inputs.realign(sheets[SHEET_PRICES], labels, index, mode=mode)


def _stored_contracts(ctx: mh.RunContext) -> dict[str, Any]:
    if contracts.has_rows(ctx.model):
        ctx.notes.append(f"{contracts.SHEET}: the stored series do not say how much fuel came from each contract, so the contract figures are missing here.")
    return {}


mh.register("time_axis", "fuel-prices", _realign_prices, module=MODULE, order=20)
mh.register("stored_results", "fuel-contracts", _stored_contracts, module=MODULE, order=10)


def _holds(model: dict[str, Any], _scenario: dict[str, Any], options: dict[str, Any]) -> str:
    """The fuel prices of a run in words."""
    if not is_enabled(model, options):
        return ""
    sheets = ((inputs.SHEET_PRICES, "fuel prices"), (inputs.SHEET_VOM, "variable O&M"), (contracts.SHEET, "fuel contracts"))
    return ", ".join(label for sheet, label in sheets if model.get(sheet))


mh.register("run_choice", "fuel", lambda: [
    mh.RunChoice("fuel-prices", "model", "Fuel prices", place="Market > Fuel > Fuel costs", item="fuelContracts", holds=_holds),
], module=MODULE, order=310)
mh.register("inputs", "fuel", lambda: [
    Inputs("fuelContracts", settings=("fuelCosts",), series=(inputs.SHEET_PRICES,),
           sheets={contracts.SHEET: contracts.KEY, inputs.SHEET_VOM: ("component", "name", "carrier"), inputs.SHEET_PRICE_SCENARIOS: ("scenario", "carrier")},
           columns={"carriers": (inputs.FLAT_COLUMN, inputs.ELECTRIC_COLUMN, inputs.UNIT_COLUMN, inputs.UNIT_MWH_COLUMN)}),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "fuel", _routes, module=MODULE)
mh.register("study_index", "fuel-costs", lambda: [
    Study("fuel-costs", "Fuel / VOM / carbon split of each unit's marginal cost, ex-post LCOE", ("fuelCosts",), option="fuelCosts",
          enable="On when the model has fuel prices, VOM rows or carriers.fuel_cost_thermal (set_fuel_price, set_vom); options.fuelCosts.enabled=false switches it off."),
    Study("fuel-contracts", "Fuel contracts: taken, unused take-or-pay and its payment, cost, shadow price; contract and spot fuel per carrier", ("fuelContracts",),
          enable="Contract rows on the model (set_fuel_contracts)."),
], module=MODULE)
