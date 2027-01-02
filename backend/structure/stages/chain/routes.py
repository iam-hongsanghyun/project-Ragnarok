"""Chain module endpoints: the plans a rolling run follows (sheet ``RAGNAROK_ChainPaths``) and the module's settings.

* ``GET  /api/chain/paths``        - every plan with its method, band and prices, the settings, and what a plan can name.
* ``POST /api/chain/paths/set``    - write one plan: its points, method, band or prices (``apply: false`` previews).
* ``POST /api/chain/paths/delete`` - remove one plan.
* ``GET  /api/chain/plan``         - the plans an MT run made (an ordinary run with ``options.chainStage``), not yet in the project.
* ``POST /api/chain/plan/apply``   - write them into the project, with the cuts of SDDP (sheet ``RAGNAROK_WaterCuts``).
* ``GET  /api/chain``              - the chain of the project, what is wrong with it, what a chain can be made of, and the templates.
* ``POST /api/chain/definition``   - store a chain or a template (``apply: false`` only checks it).
* ``POST /api/chain/preview``      - check the chain against the model without running it. It runs as a queue item with ``options.chainRun``.
* ``GET  /api/chain/runs``         - the ST runs of every chain. ``/compare``: MT against ST, with warnings.
* ``POST /api/chain/runs/st-again`` - solve ST again on the plans of the same MT run.
* ``POST /api/chain/maintenance/place`` - dates for every unit that needs maintenance (``apply: false`` previews).
* ``POST /api/chain/pasa-regions`` - the regions of PASA (setting ``pasaNetwork``), what can pass between them, and how much work they are. Changes nothing.
* ``GET  /api/chain/inflow-scenarios`` - the inflow scenarios of MT, what a run would refuse, and the water in each. ``POST`` replaces them, or starts or
  removes the columns of one in ``RAGNAROK_InflowSeries``.
* ``GET  /api/chain/water-values`` - the value of water of each scenario and the mean, from an MT run or the MT run of an ST run; with SDDP also its convergence,
  levels and the future cost as a function of the level.
* ``GET  /api/chain/maintenance``  - the schedule and the limits; ``POST`` replaces either.
* ``POST /api/chain/capacities/apply`` - the capacities LT chose in a chain, into the project, through the log (``apply: false`` previews).
* ``POST /api/chain/settings``     - store module settings in the project; ``null`` returns one to its starting value.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use
from backend.structure.stages.chain import settings as chain_settings

from . import (
    adequacy_loop,
    capacities,
    inflow_scenarios,
    on_log,
    pasa_network,
    plans,
    report,
    runner,
    stages,
    templates,
    water_cuts,
)
from . import definition as chain_definition

paths = use("engine.plan_paths")
periods = use("engine.plan_periods")
maintenance_schedule = use("outages_app.maintenance_schedule")
outage_samples = use("outages_app.samples")
events_bus = use("events.events_bus")
store = use("log_app.store")
model_store = use("session.model_store")
run_settings = use("scenarios.run_settings")
retirement = use("retirement_app.config")
run_queue = use("queue.queue")
submit = use("queue.submit")
run_store = use("history.run_store")
maintenance = use("outages_app.maintenance")
outages = use("outages_app.units")
outage_view = use("outages_app.view")
partial_outages = use("outages_app.partial_outages")
parts = use("outages_app.parts")
RunOption = use("options.RunOption")
register_options = use("options.register_options")

router = APIRouter(tags=["chain"])

_READER = "backend/structure/stages/chain/"
#: What the app itself writes into the option of a chain, for the run and for the results; a run does not state it.
_WRITTEN = {
    stages.OPTION_KEY: ("stepHours", "commitment", "minStorageHours", "windowHours", "runStart", "runEnd", "skipped", "said", "unusedLimit", "negativeWaterValues",
                        "splitLimits", "cascades", "inflow", "sddp", "firm", "state", "chain", "period", "scenario"),
    runner.OPTION_KEY: ("definition", "rolling", "id", "about", "mtRun", "plan", "planCuts", "capacities", "maintenance", "adequacy", "period", "periods", "plansLeftOut",
                        "received", "retirement", "capacityMarket", "outages", "replaced", "replacedCuts"),
}


def _part(path: str, typ: str, meaning: str, source: str = "api") -> RunOption:
    return RunOption(f"options.{path}", typ, meaning, None, None, None, _READER, source, "chain")


register_options([
    RunOption(f"options.{chain_settings.OPTION_KEY}", "object", f"Chain-module settings for this run only, over the project's ({chain_settings.STATE_KEY}): "
              + "; ".join(f"{s.key} ({s.unit or ' | '.join(s.choices)}): {s.label}" for s in chain_settings.SPECS)
              + ". Used when the model holds plans (RAGNAROK_ChainPaths). The values a run used are kept with it.", None, None, None,
              "backend/structure/stages/chain/settings.py", "api", "chain"),
    RunOption(f"options.{stages.OPTION_KEY}", "object", "{\"kind\": \"invest\"} makes this run an LT run: extendable capacities are chosen on coarse blocks "
              "(chain settings ltStepHours, ltCommitment) and kept with the run (chainCapacities). {\"kind\": \"dispatch\"} makes it an MT run: the run window is solved once on "
              "coarse blocks (chain settings stepHours, commitment), and the run stores the plans of yearly limits and long storage, with prices, that "
              "a rolling run can follow (GET /api/chain/plan, then POST /api/chain/plan/apply). The project's workbook is not changed.", None, None, None,
              "backend/structure/stages/chain/stages.py", "api", "chain"),
    RunOption(f"options.{runner.OPTION_KEY}", "boolean|object", "Run LT, PASA, MT and ST as one: LT chooses extendable capacities, PASA dates maintenance, an MT run makes the plans, then a rolling run follows them, without "
              "changing the project. With options.pathwayConfig on, LT solves all investment periods together and PASA, MT and ST then run for each period as a year of its own. true = the chain definition of the project; or a definition {version, stages, links} (GET "
              "/api/chain). A setting that a stage states goes over options.chainSettings.", None, None, None, "backend/structure/stages/chain/runner.py", "api", "chain"),
    RunOption(f"options.{outage_samples.OPTION_KEY}", "number", f"The run obeys the forced outages of this sample in the sheet {outage_samples.SHEET} (0 = the rows with "
              "the average loss). Run chain sets it when the chain setting outages is not off. Without it the sheet does nothing.", None, None, None,
              "backend/app/outages/samples.py", "api", "chain"),
    *(_part(f"{chain_settings.OPTION_KEY}.{s.key}", "string" if s.choices or s.text else "integer" if s.whole else "number", f"{s.label}. {s.meaning}") for s in chain_settings.SPECS),
    *(_part(f"{chain_settings.OPTION_KEY}.{key}", "number", f"Gone: {why}.", "unread") for key, why in chain_settings.REMOVED.items()),
    _part(f"{stages.OPTION_KEY}.kind", "string", "invest (LT) or dispatch (MT)."),
    _part(f"{runner.OPTION_KEY}.version", "integer", "Version of the definition, 1."),
    _part(f"{runner.OPTION_KEY}.stages[]", "object[]", "The stages in the order they run."),
    _part(f"{runner.OPTION_KEY}.stages[].id", "string", "Name of the stage, each one its own."),
    _part(f"{runner.OPTION_KEY}.stages[].kind", "string", "Kind of the stage (GET /api/chain lists them)."),
    _part(f"{runner.OPTION_KEY}.stages[].settings", "object", "{setting: value} of this stage, over the chain settings; the definition checks the names."),
    _part(f"{runner.OPTION_KEY}.links[]", "object[]", "What passes from one stage to another."),
    _part(f"{runner.OPTION_KEY}.links[].from", "string", "Stage that gives it."),
    _part(f"{runner.OPTION_KEY}.links[].to", "string", "Stage that takes it."),
    _part(f"{runner.OPTION_KEY}.links[].quantity", "string", "What passes."),
    _part(f"{runner.OPTION_KEY}.links[].method", "string", "How the stage follows it."),
    _part(f"{runner.OPTION_KEY}.links[].band", "number", "Price band of this link (share of the price)."),
    _part(f"{runner.OPTION_KEY}.loops[]", "object[]", "Not built; a definition that states any is refused."),
    *(_part(f"{option}.{name}", "any", "Written by the app; do not send.", "unread") for option, names in _WRITTEN.items() for name in names),
])


class _Body(BaseModel):
    sessionId: str = "default"


class PathRef(_Body):
    kind: str
    name: str
    period: int | None = None


class PathBody(PathRef):
    rows: list[dict[str, Any]] | None = None
    method: str | None = None
    band: float | str | None = None
    unit: str | None = None
    price: float | None = None
    apply: bool = True


class PlanBody(_Body):
    run: str
    names: list[str] | None = None
    apply: bool = True


class DefinitionBody(_Body):
    """``definition`` = null returns to the standard one. ``template``: the id of a template instead. ``apply`` = false stores nothing, and a
    definition that cannot run comes back with its problems."""

    definition: dict[str, Any] | None = None
    template: str | None = None
    apply: bool = True


class PreviewBody(_Body):
    definition: dict[str, Any] | None = None
    scenario: dict[str, Any] = {}
    options: dict[str, Any] = {}


class AgainBody(_Body):
    """``run`` = an ST run of a chain. ``definition`` = null keeps its own. ``apply`` = false only says what would run."""

    run: str
    definition: dict[str, Any] | None = None
    settings: dict[str, Any] = {}
    apply: bool = True


class PlaceBody(_Body):
    """``settings`` go over the project's for this call. ``part``: show only the units of this part (network, generation, renewables, storage); the
    placement is always of all units together, so with a part nothing can be written."""

    settings: dict[str, Any] = {}
    part: str | None = None
    apply: bool = True


class RegionsBody(_Body):
    """``settings`` go over the project's for this call."""

    settings: dict[str, Any] = {}


class MaintenanceBody(_Body):
    """``null`` leaves a sheet as it is; ``[]`` empties it. ``part``: ``schedule`` is that of this part, and the dates of the others stay."""

    part: str | None = None
    schedule: list[dict[str, Any]] | None = None
    rules: list[dict[str, Any]] | None = None


class PartialOutagesBody(_Body):
    """``rows``: all partial outages of the project, or of ``part``; a unit that is not named has none."""

    part: str | None = None
    rows: list[dict[str, Any]]
    apply: bool = True


class InflowBody(_Body):
    """``rows``: all inflow scenarios of the project; ``null`` leaves them. ``startSeries``: a scenario that gets columns with the inflow of the model.
    ``removeSeries``: scenarios whose columns go."""

    rows: list[dict[str, Any]] | None = None
    startSeries: str | None = None
    removeSeries: list[str] = []
    apply: bool = True


class CapacitiesBody(_Body):
    """``run``: the ST or LT run of a chain. ``names``: only these assets."""

    run: str
    names: list[str] | None = None
    apply: bool = True


class SettingsBody(_Body):
    values: dict[str, Any]


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


def _settings(session_id: str) -> dict[str, Any]:
    return chain_settings.stored(model_store.get_app_state(session_id))


@router.get("/api/chain/paths")
def chain_paths(session_id: str = "default", kind: str | None = None, name: str | None = None, rows: bool = False) -> dict[str, Any]:
    model, values = _model(session_id), _settings(session_id)
    found: list[dict[str, Any]] = []
    problem = None
    try:
        found = plans.summary(model, chain_settings.to_settings(values), kind=kind, name=name, rows=rows)
    except HTTPException as exc:
        problem = exc.detail  # a sheet edited by hand that a run would refuse
    return {
        "sheet": paths.SHEET, "paths": found, "problem": problem, "settings": chain_settings.table(values),
        "methods": list(paths.METHODS), "canFollow": plans.candidates(model),
        "rolling": bool(run_settings.read(model_store.get_app_state(session_id)).get("rolling")),
    }


@router.post("/api/chain/paths/set")
def chain_path_set(body: PathBody) -> dict[str, Any]:
    model, settings = _model(body.sessionId), chain_settings.to_settings(_settings(body.sessionId))
    sheet = plans.edit(model, settings, kind=body.kind, name=body.name, rows=body.rows, method=body.method, band=body.band,
                       unit=body.unit, price=body.price, period=body.period)
    kind, name = body.kind.strip().lower(), body.name.strip()
    known = any(c["name"] == name for c in plans.candidates(model)[kind])
    if body.apply:
        model_store.merge_static_model(body.sessionId, {paths.SHEET: sheet})
    return {
        "path": next(p for p in plans.summary({paths.SHEET: sheet}, settings, kind=kind, name=name) if p["period"] == body.period), "applied": body.apply,
        "warning": None if known else f"No limit or storage of the workbook is named '{name}'. A rolling run stops on it, unless it is the label of a "
        "custom constraint of the scenario.",
    }


@router.post("/api/chain/paths/delete")
def chain_path_delete(body: PathRef) -> dict[str, Any]:
    sheet = plans.remove(_model(body.sessionId), kind=body.kind, name=body.name, period=body.period)
    model_store.merge_static_model(body.sessionId, {paths.SHEET: sheet})
    return {"deleted": {"kind": body.kind, "name": body.name, "period": body.period}, "rowsLeft": len(sheet)}


def _made(run: str) -> dict[str, Any]:
    """The plan stored with an MT run."""
    bundle = run_store.get_run_analytics(run)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"No run named {run!r}.")
    plan = (bundle.get("result") or {}).get(stages.PAYLOAD_KEY)
    if not plan:
        raise HTTPException(status_code=400, detail=f"Run {run!r} made no plan. Make one with options.{stages.OPTION_KEY}.")
    return plan


def _not_found(model: dict[str, Any], written: list[tuple[str, str]]) -> str | None:
    known = plans.candidates(model)
    gone = [name for kind, name in written if all(c["name"] != name for c in known[kind])]
    return None if not gone else (
        f"No limit or storage of the workbook is named {', '.join(gone)}. A rolling run stops on it, unless it is the label of a custom constraint "
        "of the scenario."
    )


@router.get("/api/chain/plan")
def chain_plan(session_id: str = "default", run: str | None = None, rows: bool = False) -> dict[str, Any]:
    if run is None:
        run = next((m["name"] for m in run_store.list_runs() if m.get("chainStage") == stages.KIND), None)
        if run is None:
            return {"run": None, "paths": [], "leftOut": []}
    plan = _made(run)
    settings = chain_settings.to_settings(_settings(session_id))
    made = plans.summary({paths.SHEET: plan["rows"]}, settings, rows=rows)
    seen = {k: v for k, v in plan.items() if k not in ("rows", "water", "cuts", "sddp")}  # the values of water have an endpoint of their own
    return {"run": run, "paths": made, **seen, "hasWaterValues": bool(plan.get("water")), "cuts": (plan.get("sddp") or {}).get("cuts", 0)}


@router.post("/api/chain/plan/apply")
def chain_plan_apply(body: PlanBody) -> dict[str, Any]:
    plan, model, settings = _made(body.run), _model(body.sessionId), chain_settings.to_settings(_settings(body.sessionId))
    period = next(((m.get("chain") or {}).get("period") for m in run_store.list_runs() if m["name"] == body.run), None)  # of a pathway
    sheet, written = plans.apply_rows(model, settings, plan["rows"], body.names, period)
    cuts = plans.apply_cuts(model, sheet, plan.get("cuts"), plan["rows"], written, period)
    if body.apply:
        model_store.merge_static_model(body.sessionId, {paths.SHEET: sheet, **({water_cuts.SHEET: cuts} if cuts or model.get(water_cuts.SHEET) else {})})
    return {
        "cuts": len({(r["time"], r["group"], r["cut"]) for r in cuts if paths.period_of(r) == period}),
        "paths": [p for p in plans.summary({paths.SHEET: sheet}, settings) if (p["kind"], p["name"]) in written and p["period"] == period],
        "applied": body.apply, "warning": _not_found(model, written),
    }


def _seen(raw: Any) -> dict[str, Any]:
    """A definition, checked when it can run and as it is when not, with its problems and the template it equals."""
    definition, problems = chain_definition.examine(raw)
    return {
        "definition": raw if definition is None else definition, "problems": problems, "isStandard": definition == chain_definition.standard(),
        "template": None if definition is None else templates.recognise(definition),
    }


@router.get("/api/chain")
def chain_get(session_id: str = "default", settings: bool = False) -> dict[str, Any]:
    """``settings``: describe every setting of each kind, not only its key."""
    state = model_store.get_app_state(session_id)
    return {**_seen(chain_definition.written(state)), "templates": templates.listed(), **chain_definition.tables(chain_settings.stored(state), settings=settings)}


@router.post("/api/chain/definition")
def chain_definition_set(body: DefinitionBody) -> dict[str, Any]:
    if body.template is not None and body.definition is not None:
        raise HTTPException(status_code=400, detail="Chain: state a definition or a template, not both.")
    raw = templates.get(body.template) if body.template is not None else chain_definition.standard() if body.definition is None else body.definition
    if not body.apply:
        return {**_seen(raw), "applied": False}
    definition, key = chain_definition.check(raw), chain_definition.STATE_KEY
    if model_store.set_app_state(body.sessionId, {key: json.dumps(definition)}, replace=False) is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    events_bus.publish(body.sessionId, "session.appState", {"keys": [key]})
    return {**_seen(definition), "applied": True}


@router.post("/api/chain/preview")
def chain_preview(body: PreviewBody) -> dict[str, Any]:
    """What a submit would do, without solving: the same hooks and the same checks."""
    RunPayload = use("session.RunPayload")

    model = _model(body.sessionId)
    found = plans.candidates(model)
    asked = body.definition or chain_definition.written(model_store.get_app_state(body.sessionId))
    out: dict[str, Any] = {"canRun": False, "problem": None, "problems": chain_definition.examine(asked)[1], "canPlan": {k: len(v) for k, v in found.items()}, "waiting": maintenance.needs(model),
                           "free": [f"{s} {name}" for s, name in capacities.free(model)]}
    options = {**body.options, runner.OPTION_KEY: body.definition or True}
    try:
        payload = submit._resolve_payload_model(RunPayload(sessionId=body.sessionId, scenario=body.scenario, options=options))
        submit._refuse_invalid_model(payload)
    except HTTPException as exc:
        return {**out, "problem": exc.detail}
    made = payload.options or {}
    used = chain_settings.with_starting_values(_settings(body.sessionId) | chain_settings.clean(made.get(chain_settings.OPTION_KEY) or {}))
    failing = [] if used["outages"] == "off" else outages.table(outages.units(payload.model or model))
    return {
        **out, "canRun": True, "definition": made[runner.OPTION_KEY]["definition"],
        "lt": {k: used[k] for k in ("ltStepHours", "ltCommitment")},
        "retirement": retirement.is_on(made),
        "mt": {**{k: used[k] for k in ("stepHours", "commitment", "minStorageHours", "cascadePlans")},
               "inflowScenarios": len(inflow_scenarios.read(payload.model or model)) if used["inflowScenarios"] != "off" else 0,
               "sddp": stages.sddp_size(payload.model or model, made, chain_settings.to_settings(used))},
        "st": {k: made["rollingConfig"].get(f) for k, f in chain_definition.ROLLING_FIELDS.items()},
        "outages": {"mode": used["outages"], "samples": used["outageSamples"], "pick": used["outagePick"], "seed": used["outageSeed"], "units": failing},
        "periods": [{"period": p.period, "weight": p.weight, "years": p.years} for p in periods.of(made)],
        "adequacy": {k: used[k] for k in ("adequacyLoop", "loleTarget", "loleSamples", "maxRounds", "pasaReserve", "pasaNetwork")},
    }


@router.get("/api/chain/runs")
def chain_runs() -> dict[str, Any]:
    return {"runs": report.listed()}


@router.get("/api/chain/runs/compare")
def chain_run_compare(run: str | None = None, session_id: str = "default") -> dict[str, Any]:
    """MT against ST for one ST run, or for the newest."""
    if run is None:
        run = next((r["run"] for r in report.listed()), None)
        if run is None:
            raise HTTPException(status_code=404, detail="No chain has been run yet.")
    return report.compare(run, chain_settings.to_settings(_settings(session_id)))


@router.post("/api/chain/runs/st-again")
def chain_run_st_again(body: AgainBody) -> dict[str, Any]:
    """Queue the ST stage of a stored chain again. Its submit hooks have already changed the stored model, so they do not run twice."""
    RunPayload = use("session.RunPayload")

    data = report.st_again(body.run, body.definition, body.settings)
    data["model"] = use("options.with_switch_of")(body.sessionId, data["model"])
    payload = RunPayload(**data)
    submit._refuse_invalid_model(payload)
    chain, used = data["options"][runner.OPTION_KEY], chain_settings.of_run(data["options"])
    out = {"mtRun": chain["mtRun"], "about": chain_definition.about(chain["definition"], data["options"]["rollingConfig"], used.band, used.method)}
    if not body.apply:
        return {**out, "queued": False}
    item, position = run_queue._enqueue_payload(payload)
    return {**out, "queued": True, "id": item.id, "status": item.status, "position": position}


@router.post("/api/chain/capacities/apply")
def chain_capacities_apply(body: CapacitiesBody) -> dict[str, Any]:
    """Write chosen capacities into the workbook, as fixed values. They go through the log: the originals are kept, and applying again replaces what was applied."""
    bundle = run_store.get_run_analytics(body.run)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"No run named {body.run!r}.")
    chosen = ((bundle.get("options") or {}).get(runner.OPTION_KEY) or {}).get("capacities") or (bundle.get("result") or {}).get(capacities.PAYLOAD_KEY)
    rows = [r for r in (chosen or {}).get("rows") or [] if body.names is None or r["name"] in body.names]
    if not rows:
        raise HTTPException(status_code=400, detail=f"Run {body.run!r} holds no capacities chosen by LT{' under these names' if body.names else ''}.")
    if body.apply:
        store.change(body.sessionId, f"Capacities chosen by LT in {body.run}", lambda book: on_log.write(book, body.run, rows))
    else:
        capacities.fix(_model(body.sessionId), rows)  # says what is missing
    return {"run": body.run, "capacities": rows, "applied": body.apply}


def _of_part(model: dict[str, Any], part: str | None, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        return outage_view.of_part(model, part, rows)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Outages: {exc}") from None


@router.get("/api/chain/maintenance")
def chain_maintenance(session_id: str = "default", part: str | None = None) -> dict[str, Any]:
    """The two sheets as they are, and the units that still wait for dates. ``part``: only the units of this part; the limits count every unit and stay whole."""
    return _maintenance(_model(session_id), part)


def _maintenance(model: dict[str, Any], part: str | None = None) -> dict[str, Any]:
    waiting = maintenance.needs(model)
    if part is not None:
        waiting = [f"{r['component']} {r['name']}" for r in _of_part(model, part, [dict(zip(("component", "name"), w.split(" ", 1))) for w in waiting])]
    return {
        "schedule": _of_part(model, part, model.get(maintenance_schedule.SHEET) or []), "rules": model.get(maintenance.RULES_SHEET) or [],
        "waiting": waiting, "ruleKinds": list(maintenance.RULES),
        "components": [c for c in maintenance_schedule.COMPONENTS if part is None or c in parts.get(part).sheets],
    }


@router.post("/api/chain/maintenance")
def chain_maintenance_set(body: MaintenanceBody) -> dict[str, Any]:
    model, sheets = _model(body.sessionId), {}
    try:
        if body.schedule is not None:
            wanted = outage_view.with_part(model, body.part, model.get(maintenance_schedule.SHEET) or [], body.schedule)
            rows = maintenance_schedule.read({maintenance_schedule.SHEET: wanted})
            names = {(s, str(r.get("name"))) for s in maintenance_schedule.COMPONENTS for r in model.get(s) or []}
            gone = [f"{o.component} {o.name}" for o in rows if (o.component, o.name) not in names]
            if gone:
                raise ValueError(f"the model has no {', '.join(gone)}.")
            sheets[maintenance_schedule.SHEET] = [o.row() for o in rows]
        if body.rules is not None and body.part is not None:
            raise ValueError("the limits count the units of every part. Send them without a part.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Maintenance: {exc}") from None
    if body.rules is not None:
        sheets[maintenance.RULES_SHEET] = maintenance.rule_rows({maintenance.RULES_SHEET: body.rules})
    if sheets:
        model_store.merge_static_model(body.sessionId, sheets)
    return _maintenance({**model, **sheets}, body.part)


def _partial_outages(model: dict[str, Any], part: str | None = None) -> dict[str, Any]:
    problem = None
    try:
        partial_outages.check(model)
    except ValueError as exc:
        problem = str(exc)
    return {"rows": _of_part(model, part, partial_outages.described(model)), "problem": problem}


@router.get("/api/chain/partial-outages")
def chain_partial_outages(session_id: str = "default", part: str | None = None) -> dict[str, Any]:
    """The units that can be partly out (of ``part``), and what a run would refuse."""
    return _partial_outages(_model(session_id), part)


@router.post("/api/chain/partial-outages")
def chain_partial_outages_set(body: PartialOutagesBody) -> dict[str, Any]:
    """Make ``rows`` the partial outages of the project, or of one part. They are columns of the sheets ``generators`` and ``links``."""
    model = _model(body.sessionId)
    try:
        sheets = partial_outages.write(model, outage_view.with_part(model, body.part, partial_outages.described(model), body.rows))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Partial outages: {exc}") from None
    if sheets and body.apply:
        model_store.merge_static_model(body.sessionId, sheets)
    return {**_partial_outages({**model, **sheets}, body.part), "applied": body.apply}


def _inflow(session_id: str, model: dict[str, Any]) -> dict[str, Any]:
    _, options = run_settings.payload_defaults(model_store.get_app_state(session_id))
    return {"sheet": inflow_scenarios.SHEET, "series": inflow_scenarios.SERIES, **inflow_scenarios.about(model, options)}


@router.get("/api/chain/inflow-scenarios")
def chain_inflow_scenarios(session_id: str = "default") -> dict[str, Any]:
    return _inflow(session_id, _model(session_id))


@router.post("/api/chain/inflow-scenarios")
def chain_inflow_scenarios_set(body: InflowBody) -> dict[str, Any]:
    """A scenario that is not complete yet is stored too; ``problem`` says what a run would refuse."""
    model = _model(body.sessionId)
    if body.rows is not None:
        model[inflow_scenarios.SHEET] = [{k: r.get(k) for k in ("name", "probability", "source", "year", "factor")} for r in inflow_scenarios.stated({inflow_scenarios.SHEET: body.rows})]
    series = bool(body.removeSeries) or body.startSeries is not None
    if body.removeSeries:
        model[inflow_scenarios.SERIES] = inflow_scenarios.without_series(model, body.removeSeries)
    if body.startSeries is not None:
        model[inflow_scenarios.SERIES] = inflow_scenarios.start_series(model, body.startSeries)
    if body.apply and series:
        model_store.resave_model(body.sessionId, model)
    elif body.apply and body.rows is not None:
        model_store.merge_static_model(body.sessionId, {inflow_scenarios.SHEET: model[inflow_scenarios.SHEET]})
    return {**_inflow(body.sessionId, model), "applied": body.apply}


@router.get("/api/chain/water-values")
def chain_water_values(run: str | None = None, storage: str | None = None, points: bool = True) -> dict[str, Any]:
    if run is None:
        run = next((m["name"] for m in run_store.list_runs() if m.get("chainStage") == stages.KIND), None)
        if run is None:
            raise HTTPException(status_code=404, detail="No MT run is in History yet.")
    return report.water(run, points=points, storage=storage)


@router.post("/api/chain/maintenance/place")
def chain_maintenance_place(body: PlaceBody) -> dict[str, Any]:
    settings = chain_settings.to_settings(_settings(body.sessionId) | chain_settings.clean(body.settings))
    _, options = run_settings.payload_defaults(model_store.get_app_state(body.sessionId))
    if body.part is not None and body.apply:
        raise HTTPException(status_code=400, detail="Maintenance: the dates of all parts are placed together. Apply without a part.")
    model = _model(body.sessionId)
    plan = maintenance.make(model, settings, options=options)
    if body.part is not None:
        return {**plan, **{k: _of_part(model, body.part, plan[k]) for k in ("rows", "units")}, "applied": False}
    if body.apply:
        model_store.merge_static_model(body.sessionId, {maintenance_schedule.SHEET: plan["rows"]})
    return {**plan, "applied": body.apply}


@router.post("/api/chain/pasa-regions")
def chain_pasa_regions(body: RegionsBody) -> dict[str, Any]:
    """Capacities are those of the workbook: what LT may still build is not in them."""
    state = model_store.get_app_state(body.sessionId)
    settings = chain_settings.to_settings(_settings(body.sessionId) | chain_settings.clean(body.settings))
    if settings.pasa_network == pasa_network.OFF:
        return {"method": pasa_network.OFF, "column": None, "cuts": 0, "values": 0, "regions": [], "ties": [],
                "note": "PASA counts no transmission limits (setting pasaNetwork is off): power can go anywhere, as on one bus."}
    _, options = run_settings.payload_defaults(state)
    system = adequacy_loop.System(_model(body.sessionId), options, settings, measure=False)
    assert system.regions is not None
    return system.regions.about(int(settings.lole_samples))


@router.post("/api/chain/settings")
def chain_settings_set(body: SettingsBody) -> dict[str, Any]:
    cleared = {k for k, v in body.values.items() if v is None or v == ""}
    if gone := [k for k in body.values if k in chain_settings.REMOVED and k not in cleared]:
        raise HTTPException(status_code=400, detail=f"Chain setting {gone[0]} is gone: {chain_settings.REMOVED[gone[0]]}.")
    values = {k: v for k, v in _settings(body.sessionId).items() if k not in cleared} | chain_settings.clean(body.values)
    state = model_store.set_app_state(body.sessionId, {chain_settings.STATE_KEY: json.dumps(values)}, replace=False)
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    events_bus.publish(body.sessionId, "session.appState", {"keys": [chain_settings.STATE_KEY]})
    return {"settings": chain_settings.table(values)}
