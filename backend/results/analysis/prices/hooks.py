"""Hooks of the price studies: price formation, LMP decomposition (see :mod:`backend.app.hook_registry.module_hooks`).

Each study reads the solved network; the base solution is never mutated.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from .options import OPTIONS
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
number = use("utils.number")

_log = logging.getLogger(__name__)
MODULE = "market-studies"


def _price_formation(ctx: mh.RunContext) -> dict[str, Any]:
    """Price vs residual demand and the marginal (price-setting) carrier each snapshot; None on non-LP runs."""
    from .price_formation import DEFAULT_OFF_BELOW_MW, build_price_formation

    off = number((ctx.options.get("lmpDecompositionConfig") or {}).get("offBelowMw"), DEFAULT_OFF_BELOW_MW)
    return {"priceFormation": build_price_formation(ctx.network, currency=ctx.currency, off_mw=off)}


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


def _guard_reference_bus(ctx: mh.RunContext) -> None:
    """A decomposition against one bus needs that bus, and a bus of the model."""
    from .lmp_decomposition import reference_bus_input

    cfg = ctx.options.get("lmpDecompositionConfig") or {}
    if not bool(cfg.get("enabled")) or str(cfg.get("referenceMode") or "").lower() != "bus":
        return
    bus = str(cfg.get("referenceBus") or "")
    if not bus:
        raise HTTPException(status_code=400, detail=str(reference_bus_input().error()))
    if bus not in {str(r.get("name")) for r in ctx.model.get("buses") or []}:
        raise HTTPException(status_code=400, detail=f"The reference bus {bus!r} is not a bus of the model. Choose another in {reference_bus_input().where}.")


mh.register("option_choices", "prices", lambda: OPTIONS, module=MODULE)  # the worker, which has no queue, knows the fields too
mh.register("guard", "reference-bus", _guard_reference_bus, module=MODULE, order=35)
mh.register("study", "price-formation", _price_formation, module=MODULE, order=150, payload_keys=("priceFormation",))
mh.register("study", "lmp-decomposition", _lmp_decomposition, module=MODULE, order=185,
            payload_keys=("lmpDecomposition",))
mh.register("run_choice", "prices", lambda: [
    mh.RunChoice("lmp-decomposition", "add", "LMP decomposition", "The price at each bus by energy, congestion and losses.",
                 place="Results > Prices > LMP decomposition", item="lmpDecomposition", option="lmpDecompositionConfig"),
], module=MODULE, order=160)
mh.register("run_setting", "prices", lambda: SETTINGS, module=MODULE)
mh.register("study_index", "lmp-decomposition", lambda: [
    Study("lmp-decomposition", "LMP decomposition (energy, congestion, loss components)", ("lmpDecomposition",), option="lmpDecompositionConfig",
          enable="options.lmpDecompositionConfig={enabled: true}."),
    Study("price-formation", "Price vs residual demand and the price-setting carrier", ("priceFormation",),
          enable="Computed on every LP solve (null on a non-LP run)."),
], module=MODULE)
