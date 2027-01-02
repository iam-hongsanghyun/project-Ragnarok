"""Hooks of the capacity market (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import market
from .config import CREDIT_COLUMN, FIXED, OPTION_KEY, PEAK, PEAK_KEY, Config, is_on, parse, settled
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
stated_labels = use("hook_registry.labels")

MODULE = "capacity_market"
PAYLOAD_KEY = "capacityMarket"
STATE = "capacityMarketSolved"
_FIRM_ROW = "chain-firm-capacity"


def _bad(text: object) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Capacity market: {text}")


def _config(options: dict[str, Any]) -> Config:
    try:
        return parse(options.get(OPTION_KEY))
    except ValueError as exc:
        raise _bad(exc) from None


def _check_submit(data: dict[str, Any]) -> None:
    """What a run without a chain cannot decide; a chain checks it in its own hook, where its stages are known."""
    options = data.get("options") or {}
    if not is_on(options) or options.get("chainRun") or (options.get("chainStage") or {}).get("stepHours"):
        return
    config = _config(options)
    if config.by_target:
        raise _bad("the requirement of a reliability target needs a chain with LT and PASA and its target on (adequacyLoop). State the requirement in MW or by the highest load instead.")
    if config.clears and (options.get("rollingConfig") or {}).get("enabled"):
        raise _bad("a rolling run chooses no capacity, so nothing can clear. Switch rolling off, use a chain with LT, or a fixed payment.")


def _submit(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the highest load of the run window with the run, before a stage of the chain takes means over longer steps."""
    options = data.get("options") or {}
    if not is_on(options) or (options.get("chainStage") or {}).get("stepHours"):
        return data
    config = _config(options)
    _check_submit(data)
    if not (config.clears and config.requirement == PEAK):
        return data
    return {**data, "options": {**options, PEAK_KEY: market.peak_mw(data.get("model") or {}, options)}}


def _guard(ctx: mh.RunContext) -> None:
    """Combinations that no run of a project can honour, chain or not."""
    if not is_on(ctx.options) or settled(ctx.options) is not None:
        return
    _config(ctx.options)
    modes = {
        "pathwayConfig": "investment periods", **stated_labels("solves_again"), "securityConstrainedConfig": "security-constrained (N-1)",
        "powerFlowConfig": "power flow", "contingencyConfig": "contingency", "iterativeExpansion": "iterative transmission expansion", "twoStage": "two-stage solve",
    }
    if on := [label for key, label in modes.items() if isinstance(ctx.options.get(key), dict) and ctx.options[key].get("enabled")]:
        raise _bad(f"it cannot be combined with {', '.join(on)}.")
    if ctx.options.get("backend") not in (None, "", "pypsa"):
        raise _bad("it needs the PyPSA backend.")


def _of_target(n: Any, model: dict[str, Any], firm: dict[str, Any] | None) -> market.Solved:
    """The units with PASA's credits: those LT can size (``credits``) and those that stand (``fixed``)."""
    solved = market.Solved(firm=firm)
    if not firm:
        return solved
    given = {(c["component"], c["name"]): float(c["credit"]) for c in [*firm["credits"], *firm.get("fixed", [])]}
    for component in market.COMPONENTS:
        for name, s in n.components[component].static.iterrows():
            credit = given.get((component, str(name)))
            if credit is None:
                continue
            if credit > 0:
                solved.units.append(market.Unit(component, str(name), str(s.get("carrier") or ""), credit, credit, bool(s["p_nom_extendable"])))
            else:
                solved.left.append({"component": component, "name": str(name), "reason": "PASA found no firm capacity in it"})
    return solved


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """Constraints hook: the requirement, or the payment. MT, and the ST run of a chain that LT cleared, have neither."""
    if not is_on(ctx.options) or settled(ctx.options) is not None:
        return None
    config, stage, n = _config(ctx.options), ctx.options.get("chainStage") or {}, ctx.network
    if stage.get("kind") == "dispatch":
        return None
    if config.by_target:
        ctx.state[STATE] = _of_target(n, ctx.model or {}, stage.get("firm"))
        return None
    try:
        units, left = market.units_of(n, ctx.model or {}, config)
        solved = ctx.state[STATE] = market.Solved(units, left)
        if config.mode == FIXED:
            market.check_bounded(n, config, units)
            ctx.notes.append(f"Capacity market: {config.payment:g} {ctx.currency} per credited MW and year to {len(units)} unit(s). The solver sees it as less cost for the capacity the "
                             "run builds or keeps, so the solver's own objective value contains it. It is a transfer and is in no line of the cost breakdown.")
            return lambda net, _snapshots: market.add_payment(net, config, solved)
        if not any(u.sized for u in units):
            raise ValueError("no unit with a credit has a size to choose, so nothing can clear. Make units extendable, let units retire, or use a fixed payment.")
        solved.requirement, solved.peak = market.requirement_mw(n, ctx.model or {}, ctx.options, config)
    except ValueError as exc:
        raise _bad(exc) from None
    ctx.notes.append(f"Capacity market: {solved.requirement:,.6g} MW of credited capacity required"
                     + (f" ({solved.peak:,.6g} MW highest load, {100 * config.margin:g} % margin)" if solved.peak is not None else "") + f", from {len(units)} unit(s) with a credit.")
    return lambda net, _snapshots: market.add_requirement(net, config, solved)


def _read(ctx: mh.RunContext) -> dict[str, Any]:
    """Price and income. A result read again from its outputs has none of its own: the dual is not among them."""
    given = settled(ctx.options)
    if given is not None:
        years = float(ctx.network.nyears)
        rows = [{**r, "incomeRun": None if r["incomePerYear"] is None else r["incomePerYear"] * years} for r in given["rows"]]
        return {PAYLOAD_KEY: {**given, "rows": rows, "years": years, "paidRun": None if given["paidPerYear"] is None else given["paidPerYear"] * years, "from": "LT"}}
    solved = ctx.state.get(STATE)
    if solved is None:
        return {PAYLOAD_KEY: None}
    out = market.report(ctx.network, _config(ctx.options), solved, _FIRM_ROW)
    if out["shortfallCostRun"]:
        ctx.objective_terms.append({"label": "Missing capacity at the shortfall price", "value": out["shortfallCostRun"]})
    return {PAYLOAD_KEY: out}


def _publish(ctx: mh.RunContext) -> dict[str, Any]:
    """Leave the income of each unit for the company results."""
    out = _read(ctx)
    ctx.state[PAYLOAD_KEY] = out[PAYLOAD_KEY]
    return out


def _hint(ctx: mh.RunContext) -> str | None:
    if not is_on(ctx.options) or settled(ctx.options) is not None:
        return None
    config = _config(ctx.options)
    if not config.clears or config.shortfall_price is not None:
        return None
    return "The capacity market requires more credited capacity than may be available. State a shortfall price, lower the requirement, or raise the upper limits of new units."


mh.register("submit", "capacity-market", _submit, module=MODULE, order=94)
mh.register("guard", "capacity-market", _guard, module=MODULE, order=61)
mh.register("constraints", "capacity-market", _prepare, module=MODULE, order=39)  # after the row of the reliability target (38), whose dual it may read
mh.register("post_solve", "capacity-market", _publish, module=MODULE, order=42, payload_keys=(PAYLOAD_KEY,))
mh.register("hint", "capacity-market", _hint, module=MODULE, order=42)
mh.register("submit_check", "capacity-market", _check_submit, module=MODULE, order=94)
mh.register("run_choice", "capacity-market", lambda: [
    mh.RunChoice("capacity-market", "add", "Capacity market", "Payment for capacity, or a requirement with a price for it.",
                 place="Market > Capacity > Capacity market", item="capacityMarket", option=OPTION_KEY,
                 notes=("Whether a unit with a credit has a size to choose is known only when the network is built; without one the run stops and says so.",)),
], module=MODULE, order=110)
mh.register("run_setting", "capacity", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "capacity", lambda: [
    Inputs("capacityMarket", columns={sheet: (CREDIT_COLUMN,) for sheet in market.COMPONENTS}),
], module=MODULE)
mh.register("study_index", "capacity-market", lambda: [
    Study("capacity-market", "Capacity market: price, requirement, credited MW and income per unit, total payment", ("capacityMarket",), option="capacityMarketConfig",
          enable="options.capacityMarketConfig={enabled: true, mode: clearing | fixed, requirement: peak | mw | target, marginPct, requirementMw, shortfallPrice, payment, credits: "
                 "[{carrier, credit}]} in a run that chooses capacity (new units or retirementConfig). price is in currency per credited MW and year; null = none, priceReason says why. The"
                 " payment is a transfer and not in the system cost. capacityIncome of each company is in the company results."),
], module=MODULE)
