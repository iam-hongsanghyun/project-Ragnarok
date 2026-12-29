r"""MT optimised: how full the long storages should be and how much of each long limit should be used by when, over the coming months.

The stretch is solved once on coarse steps by the stage MT of the chain (:mod:`backend.market.structure.stages.chain.stages`; rows in :mod:`backend.market.structure.stages.chain.handoff`), with
the fleet, the outages, the load, the storage levels and the use of limits that the run has reached. The plan is ``RAGNAROK_ChainPaths``, which a simulated day
(:mod:`backend.market.structure.stages.market_dispatch.limits`) and an optimised ST follow by the same rule.

Algorithm:
    $$ \min_p \sum_t w_t \Big( \sum_g c_{g,t}\,p_{g,t} + V\,\ell_t \Big) \quad \text{s.t.} \quad \sum_{t \in T_b} w_t \sum_g a_{b,g}\,p_{g,t} \le (B_b - U_b)\,\frac{H_b^{now}}{H_b^{left}}, \qquad e_0 = E $$
    ASCII: min sum_t w*(sum_g c*p + V*l)  s.t. for each limit b: use in the stretch <= (B - U) * (hours of its period in the stretch / hours of its period left);  storage starts at E

    :math:`p`: output (MW), :math:`w`: length of a step (h), :math:`c`: running cost with charges and the carbon price of the policy (currency/MWh), :math:`\ell`: lost load (MW)
    at its price :math:`V` (currency/MWh), :math:`a`: use per MWh, :math:`B`: the limit over its period, :math:`U`: used before (MWh or t), :math:`E`: stored energy (MWh).

    The price of a limit in the plan is its dual, that of a storage level the dual of the energy balance.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain import paths, stages
from backend.market.structure.stages.chain import settings as chain_settings
from backend.market.structure.stages.market_dispatch import limits
from backend.market.structure.stages.market_dispatch import settings as day_rules
from backend.market.structure.stages.market_dispatch.supply import (
    LIMIT_SHEETS,
    LONG_LIMITS,
    OTHER_DEMAND,
    PLANTS,
    charge,
    options_of,
)
from backend.market.structure.stages.market_dispatch.window import of_step

from . import notes, policy
from .sheets import chain_values, levels, solved

mh = use("hook_registry.module_hooks")
ExchangeError = use("exchange.ExchangeError")
period_budgets = use("limits.period_budgets")
electric_buses = use("utils.electric_buses")
build_network = use("network_engine.build_network")
parse_rolling_config = use("engine.parse_rolling_config")
rolling_cyclic_problem = use("engine.rolling_cyclic_problem")

_JUMP = pd.Timedelta(microseconds=1)


def mt(tables: Tables, step: Row, lookahead_hours: float, settings: Mapping[str, Any] | None = None) -> Tables:
    """Plan the storage levels and the use of long limits from the start of the step to the end of its look-ahead.

    Args:
        tables: the project's sheets, ``state_assets``, ``state_operation`` (levels, and what limits have used) and the outages in ``decisions``.
        step: any stretch of time.
        lookahead_hours: hours after the step that are planned too. It must reach as far as the last ST step that follows the plan looks ahead.
        settings: settings of the chain by name (``stepHours``, ``commitment``, ``minStorageHours``, ``method``, ``band`` ...) over those of the project.

    Returns:
        ``RAGNAROK_ChainPaths``: the plans, which take the place of all plans there were. ``state_memory``: notes, also what got no plan and why.

    Raises:
        ExchangeError: a value is missing or wrong, or no plan keeps the limits.
    """
    window = of_step(tables, step, lookahead_hours)
    market = day_rules.read(tables.get("RAGNAROK_SimMarket") or [], window.day[0], priced=False)
    values, asked = chosen(tables, settings)
    texts = policy.notes(tables, step, "MT")
    model, state = solved(tables, step, window, idle=True)
    limits.add_sheets(tables, model, None)
    options = {**options_of(market), chain_settings.OPTION_KEY: values, stages.OPTION_KEY: {"kind": stages.KIND}}
    try:
        data = stages.prepare({"model": model, "scenario": {}, "options": options})
        data["options"][stages.OPTION_KEY]["windowHours"] = 0.0  # no window keeps a limit by itself: a day holds what has a plan
        ctx = mh.RunContext(model=data["model"], options=data["options"], rolling=parse_rolling_config(None), snapshot_count=len(data["model"]["snapshots"]))
        mh.run_guards(ctx)
        n, said = build_network(ctx.model, {}, ctx.options)
        ctx.network, ctx.notes = n, said
        if problem := rolling_cyclic_problem(n):
            raise ExchangeError(f"MT cannot plan for windows like this. {problem}")
        _listed(n, model, state)
        texts += _levels(n, tables)
        end = paths.end_instants(window.times)[-1]
        parts = [part for b in limits.of_network(n, ctx.model) for part in limits.share(b, n, tables, window, window.day[0], end)]
        n.meta[period_budgets.META_KEY] = [period_budgets.to_meta(p.budget) for p in parts]
        ctx.model.pop(period_budgets.SHEET, None)
        if len(n.global_constraints):
            texts.append(f"These limits cannot be followed over windows and get no plan: {', '.join(map(str, n.global_constraints.index))}.")
            n.remove("GlobalConstraint", list(n.global_constraints.index))
        charge(n, tables, step, state, window.day, period=True)
        extra = mh.compose_constraints(ctx)
        relaxed = {"linearized_unit_commitment": True} if ctx.options.get("forceLp") and asked.commitment != "off" else {}
        status, condition = n.optimize(
            extra_functionality=extra, include_objective_constant=False, assign_all_duals=True, solver_name="highs", io_api="direct",
            solver_options={"output_flag": False}, **relaxed,
        )
        if status != "ok":
            named = f" with the limits {', '.join(p.budget.name for p in parts)}" if parts else ""
            lost = "" if market.shortage_value is not None else " No load may be lost: state shortage_value in RAGNAROK_SimMarket to see where it is short."
            raise ExchangeError(f"MT from {step['start']}: the plan has no solution ({condition}){named}.{lost}")
        made = stages.make_plan(ctx)[stages.PAYLOAD_KEY]
    except HTTPException as exc:
        raise ExchangeError(f"MT: {exc.detail}") from exc
    if out := [k for k in (*LONG_LIMITS, *OTHER_DEMAND) if tables.get(k) and k not in LIMIT_SHEETS]:
        texts.append(f"The plan does not hold these sheets, and neither do the days: {', '.join(out)}.")
    texts += _left_out(made["leftOut"])
    return {paths.SHEET: _rows(made["rows"], parts, asked), "state_memory": notes.rows("MT", step, texts)}


def _left_out(items: list[str]) -> list[str]:
    """What got no plan, ``name: reason``, with one line for each reason."""
    names: dict[str, list[str]] = {}
    for item in items:
        name, _, reason = item.partition(": ")
        names.setdefault(reason, []).append(name)
    return [f"No plan for {own[0]}{f' and {len(own) - 1} more' if len(own) > 1 else ''}: {reason}." for reason, own in names.items()]


def chosen(tables: Tables, settings: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], paths.Settings]:
    """The settings of the chain a plan is made with. One that a run of the market cannot follow stops."""
    values = chain_values(tables, settings)
    asked = chain_settings.to_settings(values)
    if asked.inflow_scenarios != "off":
        raise ExchangeError(f"Chain settings: inflowScenarios is {asked.inflow_scenarios!r}. MT within the market run plans with the inflow of the model only; set it to off")
    return values, asked


def _listed(n: Any, model: dict[str, Any], state: list[Row]) -> None:
    """A plant that runs in the plan must run in the days, which need its row."""
    known, electric = {(str(r["component"]), str(r["asset"])) for r in state}, electric_buses(n)
    for sheet in PLANTS:
        static = n.components[sheet].static
        of_sheet = {str(r.get("name")) for r in model.get(sheet) or []}
        for name in static.index[static["active"].astype(bool) & static["bus"].isin(list(electric)) & static.index.isin(list(of_sheet))]:
            if (sheet, str(name)) not in known:
                raise ExchangeError(f"MT: state_assets has no row for {name} ({sheet})")


def _levels(n: Any, tables: Tables) -> list[str]:
    """Storages start where the run is; a new one starts as its sheet says. Returns a note on those that hold more than they can now."""
    held, said = levels(tables), []
    room = {**(n.storage_units["p_nom"] * n.storage_units["max_hours"]).to_dict(), **n.stores["e_nom"].to_dict()}
    for name, most in room.items():
        if name in held and held[name] > most + 1e-6 * max(1.0, most):
            said.append(f"{name} held {held[name]:g} MWh, which is more than it can hold now ({most:g} MWh): the plan begins with it full.")
    for name in n.storage_units.index.intersection(list(held)):
        n.storage_units.at[name, "state_of_charge_initial"] = min(held[name], float(n.storage_units.at[name, "p_nom"] * n.storage_units.at[name, "max_hours"]))
    for name in n.stores.index.intersection(list(held)):
        n.stores.at[name, "e_initial"] = min(held[name], float(n.stores.at[name, "e_nom"]))
    return said


def _rows(made: list[Row], parts: list[limits.Part], asked: paths.Settings) -> list[Row]:
    """The plans with the user's way to follow them. A limit counts from the start of its period, with what was used before, and on over its next periods."""
    how = {"method": asked.method, "band": asked.band}
    out = [{**r, **how} for r in made if r["kind"] == paths.STORAGE]
    reached: dict[str, float] = {}
    for part in parts:
        own = [r for r in made if r["kind"] == paths.LIMIT and r["name"] == part.budget.name]
        if not own:
            continue
        before = reached.get(part.name)
        at = part.used if before is None else before
        first = {} if before is None else {"time": (pd.Timestamp(own[0]["time"]) + _JUMP).isoformat()}  # the period before ends at the same instant
        out += [{**r, **how, "name": part.name, "value": r["value"] + at, **(first if i == 0 else {})} for i, r in enumerate(own)]
        reached[part.name] = own[-1]["value"] + at
    return out
