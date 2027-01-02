"""Annual-budgets module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import _num, apply_to_network, extra_functionality, migrate_e_sum
from . import on_log as _on_log  # noqa: F401 - registers its operation

Study = use("hook_registry.Study")

MODULE = "annual-budgets"


def _horizon_values(ctx: mh.RunContext) -> None:
    """Only rows of RAGNAROK_AnnualBudgets are touched; every other e_sum / constant passes through."""
    settings = ctx.options.get("annualBudgets")
    apply_to_network(
        ctx.network, ctx.model or {}, ctx.notes, check_spacing=not ctx.sampling.enabled, rolling=ctx.rolling.enabled,
        enabled=not (isinstance(settings, dict) and settings.get("enabled") is False),
    )


def _upgrade(model: dict[str, Any], report: Any) -> dict[str, Any]:
    model, moved = migrate_e_sum(model)
    kept = [f"{r.get('name')}.{a}" for r in model.get("generators") or [] if isinstance(r, dict) for a in ("e_sum_min", "e_sum_max")
            if (v := _num(r.get(a))) is not None and math.isfinite(v)]
    if kept:
        report.notes.append(
            f"{len(kept)} e_sum value(s) of 1e9 MWh or more stayed where they are, read as 'no limit' ({', '.join(kept[:4])}{' ...' if len(kept) > 4 else ''}). "
            "A yearly budget of that size belongs in RAGNAROK_AnnualBudgets."
        )
    report.budgets = moved
    if moved:
        report.notes.append(
            f"{len(moved)} e_sum value(s) had ANNUAL semantics (Ragnarok scaled them to the window); they moved to the "
            "RAGNAROK_AnnualBudgets sheet and the annual-budgets module writes the horizon total (annual x hours / 8760) into e_sum."
        )
    return model


mh.register("workbook_upgrade", "annual-budgets", _upgrade, module=MODULE, order=10)
mh.register("horizon_step", "annual-budgets", _horizon_values, module=MODULE, order=10)
# Rolling horizon: each window's share of an e_sum budget (a no-op in a single-shot solve).
mh.register("constraints", "annual-budgets", lambda ctx: extra_functionality, module=MODULE, order=20)


def _routes() -> list[APIRouter]:
    from . import routes, routes_run

    return [routes_run.router, routes.router]


mh.register("routes", "annual-budgets", _routes, module=MODULE)
mh.register("study_index", "annual-budgets", lambda: [
    Study("annual-budgets", "Annual and period budgets: use against each limit", ("annualBudgets",), option="annualBudgets", hook=None,
          enable="Budgets on the model (set_annual_budget)."),
], module=MODULE)
