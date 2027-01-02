"""Hooks of the limits over a period and of the output cap and floor (see :mod:`backend.app.hook_registry.module_hooks`).

They register under the name ``constraints``, as before they had a folder of their own. The user's constraints (``market/policy/constraints/hooks.py``) hand their
energy totals over by the one call of :mod:`backend.market.policy.constraints.limits_link`, which :func:`_take_over` answers.
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.experimental import acting_rows
from backend.market.policy.constraints import limits_link

from . import annual_budgets, carrier_output_cap, investment_periods, period_budgets

Inputs = use("hook_registry.Inputs")

MODULE = "constraints"


def _take_over(ctx: mh.RunContext) -> limits_link.Handed:
    """The constraints of the run's own year, and which of them are period budgets from here on."""
    scenario = investment_periods.scenario_of(ctx.scenario or {}, ctx.options)
    ctx.notes.extend(investment_periods.notes_of(ctx.options))
    return limits_link.Handed(scenario, period_budgets.track_energy_totals(ctx, scenario.get("constraints") or []))


def _carry_whole_run_limits(ctx: mh.RunContext) -> None:
    """Rolling horizon: the model's whole-run limits (CO2 cap, carrier energy limit, e_sum) become budgets tracked window
    by window instead of being applied in full to every window. A build step, so the rolling check that follows sees
    them gone and the period-budgets constraint hook finds them in ``network.meta``."""
    if ctx.network is not None and period_budgets.tracks_limits(ctx):
        period_budgets.carry_whole_run_limits(ctx.network, ctx.notes, rolling=bool(getattr(ctx.rolling, "enabled", False)))


def _realign_limits(sheets: dict[str, Any], labels: list[str], index: Any, mode: str) -> None:
    for sheet in carrier_output_cap.SHEETS:
        if sheets.get(sheet):
            sheets[sheet] = carrier_output_cap.realign(sheets[sheet], labels, index, mode=mode, sheet=sheet)


limits_link.register(_take_over)
# The per-snapshot carrier output cap (sheet RAGNAROK_CarrierOutputCap): refused in modes it cannot honour, then a
# linopy constraint per carrier. Ordered after the custom constraints (30).
mh.register("guard", "carrier-output-cap-guard", carrier_output_cap.guard, module=MODULE, order=30)
mh.register("constraints", "carrier-output-cap", carrier_output_cap.prepare, module=MODULE, order=35)
mh.register("time_axis", "carrier-output-cap", _realign_limits, module=MODULE, order=10)
mh.register("guard", "period-budgets-guard", period_budgets.guard, module=MODULE, order=31)
mh.register("build_step", "period-budgets-rolling", _carry_whole_run_limits, module=MODULE, order=90)
mh.register("constraints", "period-budgets", period_budgets.prepare, module=MODULE, order=36)


def _holds(model: dict[str, Any], _scenario: dict[str, Any], _options: dict[str, Any]) -> str:
    """The limits of policy in a run, in words."""
    sheets = (("global_constraints", "limit(s) of the whole system"), ("RAGNAROK_AnnualBudgets", "annual budget(s)"), (period_budgets.SHEET, "budget(s) by period"),
              (carrier_output_cap.SHEET, "row(s) of output caps"), (carrier_output_cap.FLOOR_SHEET, "row(s) of output floors"))
    return ", ".join(f"{count} {label}" for sheet, label in sheets if (count := acting_rows(model, sheet)))


mh.register("run_choice", "limits", lambda: [
    mh.RunChoice("policies", "model", "Policies and limits", place="Market > Policy > Limits > Annual budgets", item="annualBudgets", holds=_holds),
], module=MODULE, order=330)
mh.register("inputs", "limits", lambda: [
    Inputs("annualBudgets", sheets={annual_budgets.SHEET: ("component", "name", "attribute"), period_budgets.SHEET: ("name",)}, series=carrier_output_cap.SHEETS,
           columns={sheet: columns for sheet, (_, columns) in annual_budgets.TARGETS.items()}),
], module=MODULE)
