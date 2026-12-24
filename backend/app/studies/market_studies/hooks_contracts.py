"""Hook of the PPA study (see :mod:`backend.app.core.hook_registry.module_hooks`). It reads the solved network and never mutates it."""
from __future__ import annotations

from typing import Any

from backend.app.core.hook_registry import module_hooks as mh

MODULE = "market-studies"


def _ppa(ctx: mh.RunContext) -> dict[str, Any]:
    """Value a fixed-price PPA against the LMP (PP1) and rank alternative contract shapes at the same strike (DW4)."""
    cfg = ctx.options.get("ppaConfig") or {}
    if not bool(cfg.get("enabled", False)):
        return {"ppa": None, "ppaExplorer": None}
    from .ppa import build_ppa
    from .ppa_explorer import build_ppa_explorer

    owner = str(cfg.get("owner", "") or "")
    flat_mw = float(cfg.get("flatMW", 0.0) or 0.0)
    strike = float(cfg.get("strikePrice", 0.0) or 0.0)
    ppa = build_ppa(
        ctx.network, ctx.model,
        owner=owner,
        owner_column=ctx.owner_column,
        volume_type=str(cfg.get("volumeType", "generation") or "generation"),
        flat_mw=flat_mw,
        strike_price=strike,
        currency=ctx.currency,
    )
    explorer = build_ppa_explorer(
        ctx.network, ctx.model,
        owner=owner,
        owner_column=ctx.owner_column,
        flat_mw=flat_mw,
        strike_price=strike,
        currency=ctx.currency,
    )
    return {"ppa": ppa, "ppaExplorer": explorer}


mh.register("study", "ppa", _ppa, module=MODULE, order=160, payload_keys=("ppa", "ppaExplorer"))
