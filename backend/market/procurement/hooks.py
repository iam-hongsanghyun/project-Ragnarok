"""Hooks of procurement (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from . import bill, choice, least, resolve, risk, site, solve
from .series import realign
from .tables import ENERGIES, OPTION, SERIES, SITES, has_rows, read, rows_of
from .years import Axis

mh = use("hook_registry.module_hooks")

MODULE = "procurement"
ATTR = "_ragnarok_procurement"
_log = logging.getLogger(__name__)

#: Option -> what it is called, where a run of a site cannot be combined with it.
WITHOUT = {
    "rollingConfig": "a rolling horizon", "securityConstrainedConfig": "security-constrained (N-1)",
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
        resolve.for_run(model, ctx.options)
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
        n = ctx.network
        time = Axis.of_network(n)
        run = solve.ProcurementRun(n, resolve.on(ctx.model or {}, time), time)
        tables = read(ctx.model)
        run.off = tables.off
        if tables.risk:
            run.asked = (tables.risk, tables.cases)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    setattr(ctx.network, ATTR, run)
    ctx.notes += (ctx.options.get(OPTION) or {}).get("notes") or []


def _run(ctx: mh.RunContext) -> solve.ProcurementRun | None:
    return getattr(ctx.network, ATTR, None) if ctx.network is not None else None


def _constraints(ctx: mh.RunContext) -> Any:
    run = _run(ctx)
    if run is None:
        return None
    try:
        run.prepare()
        if run.asked:
            risk.refuse(risk.Risks(run, *run.asked))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if _chooses(run) and (ctx.oo.iterative_expansion or ctx.oo.two_stage):
        raise HTTPException(status_code=400, detail="Procurement: the choice between tariffs, and the comparison of a site with gas with its present equipment, solve the site more than once, and cannot be combined with line expansion in rounds or a run in two stages. Switch that off.")
    return run.contribute


def _chooses(run: solve.ProcurementRun) -> bool:
    """Whether the site is solved more than once."""
    return any(len(s.sold(e)) > 1 for s in run.sites for e in ENERGIES) or choice.compares_today(run)


def _hint(ctx: mh.RunContext) -> str:
    """A solve without a solution: how much of a target can be reached, when the targets are what keeps it from one."""
    run = _run(ctx)
    if run is None or not run.targets.all:
        return ""
    try:
        return run.targets.reach(solver_name=ctx.oo.solver_name)
    except Exception:  # noqa: BLE001 - advice never hides the message of the solver
        _log.exception("procurement: the reach of the targets was not found")
        return ""


def _tariffs(ctx: mh.RunContext, solve_kwargs: dict[str, Any]) -> tuple[str, str, str] | None:
    """A solve for each tariff of a group."""
    run = _run(ctx)
    return choice.solve(run, solve_kwargs) if run is not None and _chooses(run) else None


def _least(ctx: mh.RunContext, solve_kwargs: dict[str, Any]) -> dict[str, Any]:
    """The least of the sizes that cost nothing, by a second solve."""
    run = _run(ctx)
    if run is not None:
        run.solver = solve_kwargs
        if said := least.take_least(run, **solve_kwargs):
            ctx.notes.append(said)
    return {}


def _costs(ctx: mh.RunContext) -> dict[str, Any]:
    run = _run(ctx)
    if run is not None:
        run.collect()
        if run.asked:
            run.risk_found = _risk(ctx, run)
        ctx.objective_terms += run.objective_terms()
    return {}


def _risk(ctx: mh.RunContext, run: solve.ProcurementRun) -> dict[str, Any] | None:
    """The plan and the mixes in the scenarios. A finished plan is never lost to it."""
    try:
        risks = risk.Risks(run, *run.asked)  # the tariff of a group is known now
        plan = bill.results(run)
        found = risks.mixes(plan["total"], **run.solver)
        return risks.result(found, {o["offer"]: o["cost"] for s in plan["sites"] for o in s["offers"] if o["kind"] != "certificate"})
    except Exception as exc:  # noqa: BLE001
        _log.exception("procurement risk failed")
        ctx.notes.append(f"Procurement: the risk of the plan could not be worked out: {exc}")
        return None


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
    if mode == "blocks" and rows_of(sheets, SITES):
        sheets[SITES] = [{**r, "resampled": "yes"} for r in rows_of(sheets, SITES)]  # averaged hours hide the highest power: a demand charge asks for this


def _stored(ctx: mh.RunContext) -> dict[str, Any]:
    if is_on(ctx.options) and has_rows(ctx.model):
        ctx.notes.append(f"{SITES}: the stored series do not hold the result of procurement, so it is missing here.")
    return {}


# After every other hook that changes the model (scenario values, physical risk), so the site is taken from what the run would solve.
mh.register("submit", "procurement-site", _submit, module=MODULE, order=900)
mh.register("guard", "procurement", _guard, module=MODULE, order=45)
mh.register("build_step", "procurement", _build, module=MODULE, order=25)
mh.register("constraints", "procurement", _constraints, module=MODULE, order=33)
mh.register("solve_loop", "procurement-tariffs", _tariffs, module=MODULE, order=20)
mh.register("hint", "procurement", _hint, module=MODULE, order=44)
mh.register("after_solve", "procurement-least-sizes", _least, module=MODULE, order=5)
mh.register("post_solve", "procurement", _costs, module=MODULE, order=43)
mh.register("study", "procurement", _study, module=MODULE, order=62, payload_keys=("procurement",))
mh.register("time_axis", "procurement-series", _realign, module=MODULE, order=25)
mh.register("stored_results", "procurement", _stored, module=MODULE, order=15)
mh.register("run_choice", "procurement", lambda: [
    mh.RunChoice("procurement", "what", "Procurement of a site", "The cheapest purchase plan and the bill of one buyer. The grid is not solved.",
                 place="Market > Procurement > Site", item="procurementSite", option=OPTION,
                 notes=("Whether a choice between tariffs goes with line expansion in rounds or two-stage sizing is known only when the site is built; the run then stops and says so.",)),
], module=MODULE, order=40)
