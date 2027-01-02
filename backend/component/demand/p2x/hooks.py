"""P2X module hooks (see :mod:`backend.app.hook_registry.module_hooks`): RFNBO matching, the session RFNBO settings and the plant type."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import chains, config_store
from .plant_type import P2X

Inputs = use("hook_registry.Inputs")
types = use("composites.types")

MODULE = "p2x"


def _plan(ctx: mh.RunContext) -> dict[str, Any] | None:
    """What a run matches, or ``None`` when matching is off; a setting it lacks stops it, at the submission as in the run."""
    from . import rfnbo

    try:
        return rfnbo.resolve_plan(ctx.model, ctx.options.get("rfnboConfig"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _guard(ctx: mh.RunContext) -> None:
    _plan(ctx)


def _prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    """RFNBO hourly-or-monthly matching (Delegated Reg. (EU) 2023/1184 Art. 6), resolved BEFORE the solve so
    a mis-designated chain is a 400 and not a silent zero-electrolyser run."""
    from . import rfnbo

    plan = _plan(ctx)
    if not plan:
        return None

    def contribute(n: Any, snapshots: Any) -> None:
        # electrolyser electricity <= designated RES output per period
        rfnbo.apply_rfnbo_constraints(n, plan, snapshots, ctx.notes)

    return contribute


def _session_rfnbo(data: dict[str, Any]) -> dict[str, Any]:
    """The RFNBO matching settings chosen in the P2X tab ride with a run that sets none itself."""
    data["options"] = config_store.apply_session_rfnbo(data.get("sessionId"), data.get("options"))
    return data


mh.register("guard", "p2x-rfnbo-guard", _guard, module=MODULE, order=50)
mh.register("constraints", "p2x-rfnbo", _prepare, module=MODULE, order=50)
mh.register("submit", "p2x-session-rfnbo", _session_rfnbo, module=MODULE, order=40)

types.register(P2X)
mh.register("inputs", "p2x", lambda: [
    Inputs("demand/p2x/composites", sheets={chains.REGISTRY_SHEET: ("name",)}, settings=("rfnboConfig",), kept_at={"rfnboConfig": config_store.APP_STATE_KEY}),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "p2x", _routes, module=MODULE)
