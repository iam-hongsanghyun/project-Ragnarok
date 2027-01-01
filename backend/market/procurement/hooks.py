"""Hooks of procurement (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import bill, resolve, site, solve
from .series import realign
from .tables import OPTION, SERIES, SITES, has_rows

mh = use("hook_registry.module_hooks")

MODULE = "procurement"
ATTR = "_ragnarok_procurement"
_log = logging.getLogger(__name__)

#: Option -> what it is called, where a run of a site cannot be combined with it.
WITHOUT = {
    "pathwayConfig": "investment periods (several years come with a later step)", "rollingConfig": "a rolling horizon", "securityConstrainedConfig": "security-constrained (N-1)",
    "powerFlowConfig": "power flow", "contingencyConfig": "contingency analysis", "reserveConfig": "operating reserve", "capacityMarketConfig": "the capacity market", **mh.STUDIES_WITHOUT_RUN_LIMITS,
}


def is_on(options: dict[str, Any] | None) -> bool:
    return bool(((options or {}).get(OPTION) or {}).get("enabled"))


def _submit(data: dict[str, Any]) -> dict[str, Any]:
    """Take the sites out of the model. What is wrong is left for the guard, which names it in the dry run and in the run."""
    if not is_on(data.get("options")) or not data.get("model"):
        return data
    try:
        model, notes = site.take_out(data["model"])
    except ValueError:
        return data
    return {**data, "model": model, "options": {**data["options"], OPTION: {**data["options"][OPTION], "notes": notes}}}


def _guard(ctx: mh.RunContext) -> None:
    if not is_on(ctx.options):
        return
    faults = []
    on = [label for key, label in WITHOUT.items() if isinstance(ctx.options.get(key), dict) and ctx.options[key].get("enabled")]
    if ctx.options.get("chainRun") or ctx.options.get("chainStage"):
        on.append("a chain of stages")
    if on:
        faults.append(f"Procurement: a run of the site cannot be combined with {', '.join(on)}. Switch it off, or switch off the site run in Market > Procurement > Site ({OPTION}.enabled).")
    if ctx.options.get("backend") not in (None, "", "pypsa"):
        faults.append("Procurement: it needs the PyPSA backend.")
    try:
        model, _ = site.take_out(ctx.model or {})  # unchanged when the submit hook has done it
        resolve.on(model, resolve.window(model, ctx.options))
    except ValueError as exc:
        faults.append(str(exc))
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(faults))


def _build(ctx: mh.RunContext) -> None:
    if not is_on(ctx.options):
        if has_rows(ctx.model):
            ctx.notes.append("Procurement: the offers and tariffs of the buyer are not part of this run, which solves the whole model. Market > Procurement > Site switches to the site.")
        return
    try:
        run = solve.ProcurementRun(ctx.network, resolve.on(ctx.model or {}, ctx.network.snapshots))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    setattr(ctx.network, ATTR, run)
    ctx.notes += (ctx.options.get(OPTION) or {}).get("notes") or []


def _run(ctx: mh.RunContext) -> solve.ProcurementRun | None:
    return getattr(ctx.network, ATTR, None) if ctx.network is not None else None


def _constraints(ctx: mh.RunContext) -> Any:
    run = _run(ctx)
    return None if run is None else run.contribute


def _costs(ctx: mh.RunContext) -> dict[str, Any]:
    run = _run(ctx)
    if run is not None:
        run.collect()
        ctx.objective_terms += run.objective_terms()
    return {}


def _study(ctx: mh.RunContext) -> dict[str, Any]:
    run = _run(ctx)
    if run is None:
        return {"procurement": None}
    try:
        return {"procurement": bill.results(run)}
    except Exception as exc:  # noqa: BLE001 - a finished solve is never lost to its read-back
        _log.exception("procurement results failed")
        ctx.notes.append(f"Procurement results could not be computed: {exc}")
        return {"procurement": None}


def _realign(sheets: dict[str, Any], labels: list[str], index: Any, mode: str) -> None:
    if sheets.get(SERIES):
        sheets[SERIES] = realign(sheets[SERIES], labels, index, mode=mode)


def _stored(ctx: mh.RunContext) -> dict[str, Any]:
    if is_on(ctx.options) and has_rows(ctx.model):
        ctx.notes.append(f"{SITES}: the stored series do not hold the result of procurement, so it is missing here.")
    return {}


# After every other hook that changes the model (scenario values, physical risk), so the site is taken from what the run would solve.
mh.register("submit", "procurement-site", _submit, module=MODULE, order=900)
mh.register("guard", "procurement", _guard, module=MODULE, order=45)
mh.register("build_step", "procurement", _build, module=MODULE, order=25)
mh.register("constraints", "procurement", _constraints, module=MODULE, order=33)
mh.register("post_solve", "procurement", _costs, module=MODULE, order=43)
mh.register("study", "procurement", _study, module=MODULE, order=62, payload_keys=("procurement",))
mh.register("time_axis", "procurement-series", _realign, module=MODULE, order=25)
mh.register("stored_results", "procurement", _stored, module=MODULE, order=15)
