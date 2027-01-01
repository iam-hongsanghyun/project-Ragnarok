"""The network registers with the expansion calculation, and solves in rounds (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.component.network.expansion.iterative_expansion import (
    refuse_unusable_links,
    run_iterative_expansion,
)

from .run_setting import SETTINGS

Part = use("expansion_app.Part")
between_electric = use("expansion_app.between_electric")
register = use("expansion_app.register")

MODULE = "line-expansion"


def _guard(ctx: mh.RunContext) -> None:
    if ctx.model and ctx.oo is not None and ctx.oo.iterative_expansion:
        refuse_unusable_links(ctx.oo.iterative_expansion, ctx.model.get("links") or [])


def _rounds(ctx: mh.RunContext, solve_kwargs: dict[str, Any]) -> tuple[str, str, str] | None:
    if not ctx.oo.iterative_expansion:
        return None
    return run_iterative_expansion(ctx.network, ctx.oo, **{k: v for k, v in solve_kwargs.items() if k != "multi_investment_periods"})


def _owns(component: str, row: Mapping[str, Any], grid: Collection[str]) -> bool:
    return component != "links" or between_electric(row, grid)


register(Part(
    id="network", label="Network", components={"lines": "s_nom", "transformers": "s_nom", "links": "p_nom"}, owns=_owns, electric=lambda _component, _row, _grid: None,
    order=4, carriers="lines, transformers and links between two electric buses",
))
mh.register("guard", "iterative-expansion-links", _guard, module=MODULE, order=62)
mh.register("solve_loop", "iterative-expansion", _rounds, module=MODULE, order=10)
mh.register("run_choice", "line-expansion", lambda: [
    mh.RunChoice("iterative-expansion", "how", "Line expansion in rounds", "Solve again with the impedance of the lines as they were sized, until it no longer changes.",
                 place="Component > Network > Expansion > Iterative expansion", item="iterativeExpansion", option="iterativeExpansion"),
], module=MODULE, order=80)
mh.register("run_setting", "expansion", lambda: SETTINGS, module=MODULE)
