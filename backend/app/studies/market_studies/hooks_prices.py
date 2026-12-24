"""Hooks of the price studies: price formation, LMP decomposition (see :mod:`backend.app.core.hook_registry.module_hooks`).

Each study reads the solved network; the base solution is never mutated.
"""
from __future__ import annotations

import logging
from typing import Any

from backend.app.core.hook_registry import module_hooks as mh

_log = logging.getLogger(__name__)
MODULE = "market-studies"


def _price_formation(ctx: mh.RunContext) -> dict[str, Any]:
    """Price vs residual demand and the marginal (price-setting) carrier each snapshot; None on non-LP runs."""
    from .price_formation import build_price_formation

    return {"priceFormation": build_price_formation(ctx.network, currency=ctx.currency)}


def _lmp_decomposition(ctx: mh.RunContext) -> dict[str, Any]:
    """Split solved nodal prices into an energy component and a per-bus congestion residual, plus the
    congestion rent per line/link. Never raises into the solve."""
    cfg = ctx.options.get("lmpDecompositionConfig") or {}
    if not bool(cfg.get("enabled")):
        return {"lmpDecomposition": None}
    from .lmp_decomposition import build_lmp_decomposition

    try:
        return {"lmpDecomposition": build_lmp_decomposition(ctx.network, ctx.options)}
    except Exception as exc:  # noqa: BLE001 - never sink the run over a reporting extra
        ctx.notes.append(f"LMP decomposition could not be computed: {exc}")
        _log.warning("lmp_decomposition failed: %s", exc)
        return {"lmpDecomposition": None}


mh.register("study", "price-formation", _price_formation, module=MODULE, order=150, payload_keys=("priceFormation",))
mh.register("study", "lmp-decomposition", _lmp_decomposition, module=MODULE, order=185,
            payload_keys=("lmpDecomposition",))
