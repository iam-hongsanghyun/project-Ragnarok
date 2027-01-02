"""Hook of the PPA study (see :mod:`backend.app.hook_registry.module_hooks`). It reads the solved network and never mutates it."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from .options import OPTIONS
from .ppa import build_ppa, check_ppa_inputs, ppa_terms
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
number = use("utils.number")
required_inputs = use("required_inputs.package")
refuse_unknown_owner = use("bidding.refuse_unknown_owner")

MODULE = "market-studies"
mh.register("option_choices", "contracts", lambda: OPTIONS, module=MODULE)


def _guard_ppa(ctx: mh.RunContext) -> None:
    # A contract that cannot be read is refused before the solve, not after it.
    cfg = ctx.options.get("ppaConfig") or {}
    if cfg.get("enabled"):
        try:
            ppa_terms(cfg)
            check_ppa_inputs(cfg)
            model = ctx.model or {}
            if str(cfg.get("volumeType") or "generation") == "generation":
                sheets = ("generators", "storage_units") if cfg.get("includeStorage") else ("generators",)
                refuse_unknown_owner(model, cfg.get("owner"), ctx.owner_column, sheets, required_inputs.input_of("ppaConfig", "owner").where)
            if cfg.get("settlement") == "bus" and str(cfg["settlementBus"]).strip() not in {str(r.get("name")) for r in model.get("buses") or []}:
                raise ValueError(f"The settlement bus {cfg['settlementBus']!r} is not a bus of the model. Choose another in {required_inputs.input_of('ppaConfig', 'settlementBus').where}.")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _ppa(ctx: mh.RunContext) -> dict[str, Any]:
    """Value a fixed-price PPA against the LMP."""
    cfg = ctx.options.get("ppaConfig") or {}
    if not bool(cfg.get("enabled", False)):
        return {"ppa": None}
    if cfg.get("peakShare") not in (None, ""):
        ctx.notes.append("ppaConfig.peakShare is not used any more: the comparison of contract shapes is gone. To compare shapes, enter each as an offer in Market > Procurement.")
    terms = ppa_terms(cfg)
    owner = str(cfg.get("owner", "") or "")
    flat_mw = number(cfg.get("flatMW"))
    try:
        strike = check_ppa_inputs(cfg)
    except ValueError as exc:  # stated also where the run did not go through the guard
        ctx.notes.append(f"PPA: no result. {exc}")
        return {"ppa": None}
    ppa = build_ppa(
        ctx.network, ctx.model,
        owner=owner,
        owner_column=ctx.owner_column,
        volume_type=str(cfg.get("volumeType", "generation") or "generation"),
        flat_mw=flat_mw,
        strike_price=strike,
        currency=ctx.currency,
        terms=terms,
        run_notes=ctx.notes,
    )
    return {"ppa": ppa}


mh.register("guard", "ppa-terms", _guard_ppa, module=MODULE, order=51)
mh.register("study", "ppa", _ppa, module=MODULE, order=160, payload_keys=("ppa",))
mh.register("run_choice", "contracts", lambda: [
    mh.RunChoice("ppa", "add", "PPA contract", "What a power purchase agreement is worth at the prices of the run.",
                 place="Results > Contracts > PPA contract", item="ppa", option="ppaConfig"),
], module=MODULE, order=170)
mh.register("run_setting", "contracts", lambda: SETTINGS, module=MODULE)
mh.register("study_index", "ppa", lambda: [
    Study("ppa", "PPA valuation against the LMP", ("ppa",), option="ppaConfig",
          enable="options.ppaConfig={enabled: true, owner, strikePrice, flatMW, volumeType}; strikePrice is required, and flatMW with a flat volume."),
], module=MODULE)
