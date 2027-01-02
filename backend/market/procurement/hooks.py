"""Hooks of procurement (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use

from . import bill, choice, grid, least, resolve, risk, site, solve
from .run_setting import SETTINGS
from .series import realign
from .tables import (
    CASES,
    COLUMNS,
    ENERGIES,
    KEY,
    LATER,
    OFFERS,
    OPTION,
    PROGRAMS,
    RISK,
    SERIES,
    SITES,
    TARGETS,
    TARIFFS,
    has_rows,
    line_names,
    read,
    rows_of,
)
from .years import Axis

Study = use("hook_registry.Study")
Inputs = use("hook_registry.Inputs")
stated_labels = use("hook_registry.labels")
mh = use("hook_registry.module_hooks")

MODULE = "procurement"
ATTR = "_ragnarok_procurement"
_log = logging.getLogger(__name__)


def _without() -> dict[str, str]:
    """Option -> what it is called, where a run of a site cannot be combined with it."""
    return {
        "rollingConfig": "a rolling horizon", "securityConstrainedConfig": "security-constrained (N-1)",
        "powerFlowConfig": "power flow", "contingencyConfig": "contingency analysis", "reserveConfig": "operating reserve", "capacityMarketConfig": "the capacity market", **stated_labels("solves_again"),
    }


def is_on(options: dict[str, Any] | None) -> bool:
    return bool(((options or {}).get(OPTION) or {}).get("enabled"))


#: The same for a run of the grid in which the sites stand as what they draw: what gives no price, or not one for each snapshot.
WITHOUT_IN_GRID = {
    "powerFlowConfig": "power flow", "contingencyConfig": "contingency analysis", "marketSimConfig": "market simulation", "stochasticConfig": "stochastic scenarios",
    "samplingConfig": "sampled blocks",
}
#: What the submit hook writes into the options of a run: what it did. A run that states it is not changed twice.
APPLIED = "applied"


def grid_on(options: dict[str, Any] | None) -> bool:
    return bool(((options or {}).get(grid.OPTION) or {}).get("enabled"))


def _site_model(model: dict[str, Any], options: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The sites alone, at the price of a grid run where one is stated, and what was done."""
    run, record, notes = str((options.get(OPTION) or {}).get("gridRun") or "").strip(), {}, []
    if run:
        model, record, notes = grid.priced(model, options, run)
    model, more = site.take_out(model)
    return model, {**record, "notes": [*notes, *more]}


def _submit(data: dict[str, Any]) -> dict[str, Any]:
    """Take the sites out of the model, or put what they draw in their place. What is wrong is left for the guard, which names it in the dry run and in the run."""
    options = data.get("options") or {}
    site_run, grid_run = is_on(options), grid_on(options)
    if site_run == grid_run or not data.get("model"):
        return data
    key, make = (OPTION, _site_model) if site_run else (grid.OPTION, grid.stand_in)
    stated = {k: v for k, v in options[key].items() if k not in (APPLIED, "notes")}  # what an earlier run did counts for nothing
    options = {**options, key: stated}
    try:
        model, record = make(data["model"], options)
    except ValueError:
        return {**data, "options": options}
    return {**data, "model": model, "options": {**options, key: {**stated, APPLIED: record}}}


def _on(options: dict[str, Any], table: dict[str, str]) -> list[str]:
    on = [label for key, label in table.items() if isinstance(options.get(key), dict) and options[key].get("enabled")]
    return [*on, "a chain of stages"] if options.get("chainRun") or options.get("chainStage") else on


def _guard_grid(ctx: mh.RunContext) -> None:
    faults = []
    if is_on(ctx.options):
        faults.append(f"Procurement: a run solves the site ({OPTION}.enabled) or the grid with the site in it ({grid.OPTION}.enabled), not both. Switch one of them off.")
    elif on := _on(ctx.options, WITHOUT_IN_GRID):
        faults.append(f"Procurement: the run of the grid has to give a price for each snapshot, which {', '.join(on)} does not. Switch it off.")
    if not faults and APPLIED not in ctx.options[grid.OPTION]:
        try:
            grid.stand_in(ctx.model or {}, ctx.options)
        except ValueError as exc:
            faults.append(f"Procurement: {exc}")
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(faults))


def _guard(ctx: mh.RunContext) -> None:
    if grid_on(ctx.options):
        return _guard_grid(ctx)
    if not is_on(ctx.options):
        return None
    faults = []
    if on := _on(ctx.options, _without()):
        faults.append(f"Procurement: a run of the site cannot be combined with {', '.join(on)}. Switch it off, or switch off the site run in Market > Procurement > Site ({OPTION}.enabled).")
    if ctx.options.get("backend") not in (None, "", "pypsa"):
        faults.append("Procurement: it needs the PyPSA backend.")
    try:
        model = ctx.model or {}
        if APPLIED not in ctx.options[OPTION]:  # else the submit hook has done it
            model, _ = _site_model(model, ctx.options)
        resolve.for_run(model, ctx.options)
    except ValueError as exc:
        faults.append(str(exc))
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(faults))
    return None


def _build(ctx: mh.RunContext) -> None:
    for key, names in ((OPTION, ("gridRun",)), (grid.OPTION, ("siteRun", "beforeRun"))):
        if grid.RUN_TO_COME in [(ctx.options.get(key) or {}).get(name) for name in names]:
            raise HTTPException(status_code=400, detail="Procurement: the run that this one reads is not there yet. Let the Flow run it in its turn.")
    if grid_on(ctx.options):
        ctx.notes += (ctx.options[grid.OPTION].get(APPLIED) or {}).get("notes") or []
        return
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
    record = ctx.options[OPTION].get(APPLIED) or {}
    if record.get("sites"):
        run.grid = (ctx.options[OPTION]["gridRun"], record)
    ctx.notes += record.get("notes") or []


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


def _grid_study(ctx: mh.RunContext) -> dict[str, Any]:
    try:
        return {grid.RESULT: grid.results(ctx) if grid_on(ctx.options) else None}
    except Exception as exc:  # noqa: BLE001 - as above
        _log.exception("the sites in the run of the grid could not be read")
        ctx.notes.append(f"Procurement: what the sites meet in this run of the grid could not be read: {exc}")
        return {grid.RESULT: None}


def _realign(sheets: dict[str, Any], labels: list[str], index: Any, mode: str) -> None:
    if sheets.get(SERIES):
        sheets[SERIES] = realign(sheets[SERIES], labels, index, mode=mode)
    if mode == "blocks" and rows_of(sheets, SITES):
        sheets[SITES] = [{**r, "resampled": "yes"} for r in rows_of(sheets, SITES)]  # averaged hours hide the highest power: a demand charge asks for this


def _stored(ctx: mh.RunContext) -> dict[str, Any]:
    if is_on(ctx.options) and has_rows(ctx.model):
        ctx.notes.append(f"{SITES}: the stored series do not hold the result of procurement, so it is missing here.")
    return {}


def _named(sheet: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**r, "line": name} for r, name in zip(rows, line_names(rows), strict=True)] if sheet == TARIFFS else rows


def _wrong_now(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What an edit of a case made wrong in the tables. A value that is only missing is no fault yet: the run asks for it."""
    unknown = [f"{s} has no column {c!r}. The columns are {', '.join(known)}." for s, known in COLUMNS.items()
               for c in dict.fromkeys(k for r in rows_of(after, s) for k in r) if c not in known and c not in LATER[s] and not any(c in r for r in rows_of(before, s))]
    there = {p.text for p in read(before).problems}
    return unknown or [p.text for p in read(after).problems if not p.missing and p.text not in there]


mh.register("flow_module", "procurement", lambda: mh.FlowModule(
    "procurement", "Procurement", sheets=(*KEY, SERIES), keys=KEY, settings=(OPTION,), entry="procurement", solves="procurement", option=OPTION,
    rows=site.own_rows, named=_named, check=_wrong_now), module=MODULE, order=40)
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
mh.register("study", "procurement-grid", _grid_study, module=MODULE, order=63, payload_keys=(grid.RESULT,))
mh.register("time_axis", "procurement-series", _realign, module=MODULE, order=25)
mh.register("stored_results", "procurement", _stored, module=MODULE, order=15)
mh.register("run_choice", "procurement", lambda: [
    mh.RunChoice("procurement", "what", "Procurement of a site", "The cheapest purchase plan and the bill of one buyer. The grid is not solved.",
                 place="Market > Procurement > Site", item="procurementSite", option=OPTION,
                 notes=("Whether a choice between tariffs goes with line expansion in rounds or two-stage sizing is known only when the site is built; the run then stops and says so.",)),
], module=MODULE, order=40)
mh.register("run_setting", "procurement", lambda: SETTINGS, module=MODULE)
mh.register("inputs", "procurement", lambda: [
    Inputs("procurementSite", sheets={SITES: KEY[SITES]}, series=(SERIES,), result_tables={"procurement": "RAGNAROK_ResultProcurement"}),
    Inputs("procurementEquipment", rows={sheet: "what stands on the buses of a site" for sheet in ("generators", "storage_units", "stores", "links", "loads", "buses")}),
    Inputs("procurementOffers", sheets={OFFERS: KEY[OFFERS]}),
    Inputs("procurementTariffs", sheets={TARIFFS: KEY[TARIFFS]}),
    Inputs("procurementTarget", sheets={TARGETS: KEY[TARGETS]}),
    Inputs("procurementPrograms", sheets={PROGRAMS: KEY[PROGRAMS]}),
    Inputs("procurementRisk", sheets={RISK: KEY[RISK], CASES: KEY[CASES]}),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "procurement", _routes, module=MODULE)
mh.register("study_index", "procurement", lambda: [
    Study("procurement", "Procurement of a buyer: purchase plan, bill by line, own equipment, total cost", ("procurement",), option="procurementConfig",
          enable="options.procurementConfig={enabled: true}: the run solves the site of make_procurement_site with its offers and tariff (set_procurement_rows) instead of the whole model. "
                 "gridRun = a stored run of procurementGridConfig gives the market price (set by set_procurement_loop)."),
    Study("procurement-grid", "Price loop of a large buyer, the grid side: load and price of each site, change of the price", ("procurementGrid",), option="procurementGridConfig",
          enable="Set by the Flow of set_procurement_loop; read all passes with get_procurement_loop."),
], module=MODULE)
