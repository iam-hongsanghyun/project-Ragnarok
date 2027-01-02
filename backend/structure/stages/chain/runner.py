"""One run: LT chooses the capacities that are free, PASA places maintenance that has no dates, MT makes the plans, ST follows them.

The run is submitted with ``options.chainRun`` (``true`` = the project's definition, or a definition). The submit hook
:func:`prepare` checks it and keeps it with the run; the solve worker hands the run to :func:`solve`. It stays one item of the
queue. Both results go to History. The plans live in the ST run's copy of the model; the project is not changed.

``chainRun`` of a stored ST run: ``definition``, ``rolling`` (the run's rolling settings before the definition), ``id`` (shared with
the LT and MT runs), ``mtRun``, ``about``, ``capacities`` (what LT chose, with its run ``ltRun``; they are fixed in the run's model), ``maintenance`` (what PASA placed; the dates are in the run's copy of the schedule) and ``replaced`` (rows of the project's own plans that gave way to MT's). :func:`st_only` uses them
to solve ST again; that run is submitted with the MT ``plan`` in ``chainRun``, and :func:`solve` then leaves MT out.

With the setting ``outages`` = ``samples``, ST is solved once for each outage sample, in this one process, one after the other. The stored
ST run is the sample with cost nearest the mean; ``chainRun.outages`` has the figures of all of them. ``outagePick`` says which samples these are
(:mod:`.ranking`).

With ``adequacyLoop`` = ``on``, LT and PASA take turns until the LOLE target is met (:mod:`.adequacy_loop`). Only the LT run the chain goes on with
is stored; ``chainRun.adequacy`` has the figures of every pass. In a pathway the loop runs before the periods are taken apart (:func:`_to_target`).

In a multi-year pathway, LT is one pathway run over every investment period. Each period is then a year of its own (:mod:`.pathway`): PASA, MT and ST,
each in a process of its own as far as the Queue's parallel-runs setting allows (:mod:`backend.run.queue.progress.parallel_parts`), else one after the other. A period
that fails does not stop the others. With ``carryLimits`` or ``carryStorage`` a period hands something to the next: they are then solved in order, and
one that fails ends the chain. Every period has its own MT and ST run in History, under the same ``id``; ``chainRun.period`` says which one it is and
what it counts for (``chainRun.received``: what it got from the period before), ``chainRun.periods`` has the figures of LT for all of them. The last period is the run the queue item names.
"""
from __future__ import annotations

import functools
import logging
import pickle
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.structure.stages.chain import periods, water_cuts
from backend.structure.stages.chain import settings as chain_settings
from backend.structure.stages.chain.paths import SHEET, STORAGE, Settings

from . import (
    adequacy_loop,
    capacities,
    figures,
    inflow_scenarios,
    mt_update,
    pasa_network,
    pathway,
    plans,
    ranking,
    stages,
)
from . import definition as chain_definition

app_state = use("project_settings.app_state")
retirement = use("retirement_app.config")
retirement_units = use("retirement_app.units")
run_store = use("history.run_store")
parallel_parts = use("progress.parallel_parts")
run_estimate = use("progress.estimate")
solve_progress = use("progress.solve_progress")
mh = use("hook_registry.module_hooks")
maintenance_schedule = use("outages_app.maintenance_schedule")
samples = use("outages_app.samples")
run_times = use("network_engine.run_times")
make_noncyclic = use("engine.make_noncyclic")
maintenance = use("outages_app.maintenance")
outages = use("outages_app.units")

OPTION_KEY = "chainRun"
#: Tag of an ST run in History.
TAG = "ST on an MT plan"
#: Results of LT that hold for the stages after it: what retired, and the capacity market.
_DECIDED = ("retirement", "capacityMarket")
_log = logging.getLogger("pypsa_gui.chain")


def prepare(data: dict[str, Any]) -> dict[str, Any]:
    """Submit hook: check the chain and write its ST stage into the run's rolling settings."""
    options = data.get("options") or {}
    raw = options.get(OPTION_KEY)
    if not raw:
        return data
    if options.get(stages.OPTION_KEY):
        raise HTTPException(status_code=400, detail=f"options.{OPTION_KEY} already contains the MT run; leave options.{stages.OPTION_KEY} out.")
    model = data.get("model") or {}
    if isinstance(raw, dict):
        definition = chain_definition.check(raw.get("definition", raw))
    else:
        rows = model.get(app_state.SHEET)
        definition = chain_definition.stored(app_state.from_rows(rows) if isinstance(rows, list) else {})
    settings = chain_settings.for_run(model, options) | chain_definition.own_settings(definition)
    pasa = chain_definition.has(definition, "adequacy")
    sizes = chain_definition.has(definition, "invest")
    if periods.config(options).enabled:
        pathway.check(model, data.get("scenario") or {}, options)
    single = {**options, "pathwayConfig": {"enabled": False}}  # LT, or the division by years, takes the periods apart
    stages.check(model, single, places_maintenance=pasa, sizes=sizes)
    stages.run_window(options, len(model.get("snapshots") or []))  # MT, which is in every chain, would stop on it
    _check_choices(model, options, sizes=sizes, target=settings["adequacyLoop"] == "on")
    if pasa and maintenance.needs(model):
        maintenance.rule_rows(model)  # a limit that cannot be read stops here, not in the queue
    if settings["adequacyLoop"] == "on" and not (pasa and sizes):
        raise HTTPException(status_code=400, detail="Chain: building to a reliability target (adequacyLoop) needs the LT and PASA stages. Switch both on, or the target off.")
    if settings["adequacyLoop"] == "on":
        adequacy_loop.measured(chain_settings.to_settings(settings))  # the target is stated, before anything is solved
    if settings["outages"] != "off" or settings["adequacyLoop"] == "on":
        outages.units(model)  # nor a rate
        ranking.check(chain_settings.to_settings(settings))
        if settings["adequacyLoop"] == "on" or (settings["outages"] == "samples" and settings["outagePick"] != ranking.FIRST):
            pasa_network.check(model, chain_settings.to_settings(settings))
    if settings["inflowScenarios"] != "off":
        inflow_scenarios.check(model, options)
    if settings["inflowScenarios"] == "sddp":
        stages.check_sddp(model)
        if not any(link["quantity"] == STORAGE for link in chain_definition.plan_links(definition)):
            raise HTTPException(status_code=400, detail="Chain: SDDP (inflowScenarios = sddp) values stored water, but no storage levels pass from MT to ST. Add that link, "
                                                        "or switch inflowScenarios off.")
    _, cyclic = make_noncyclic(model)
    if cyclic:  # ST would stop on it, after MT has been solved
        names = ", ".join(f"{c['sheet']} {c['name']}" for c in cyclic)
        raise HTTPException(status_code=400, detail=f"Chain: a rolling stage needs non-cyclic storage: {names}. "
                                                    "Use Make non-cyclic for rolling (Forge -> Operations).")
    return {**data, "options": {
        **options, chain_settings.OPTION_KEY: settings,
        "rollingConfig": chain_definition.rolling_config(definition, options.get("rollingConfig")),
        OPTION_KEY: {"definition": definition, "rolling": options.get("rollingConfig")},
    }}


def run_check(data: dict[str, Any]) -> list[dict[str, Any]] | None:
    """What :func:`prepare` refuses, for the list of run choices. Returns the options that LT (where it is in the chain) and ST are solved with."""
    if not (data.get("options") or {}).get(OPTION_KEY):
        return None
    options = prepare(data)["options"]
    off = {key: {**(options.get(key) or {}), "enabled": False} for key in stages.not_coarse()}
    later = {key: {**(options.get(key) or {}), "enabled": False} for key in ("pathwayConfig", "capacityMarketConfig")}
    if retirement.is_on(options):
        later[retirement.OPTION_KEY] = {"enabled": False}
    first = [{**options, **off}] if chain_definition.has(options[OPTION_KEY]["definition"], "invest") else []
    return [*first, {**options, **later}]


def _capacity_market(options: dict[str, Any]) -> Any:
    """The capacity market of the options, None when none is switched on. The module is asked for only then: a chain without one runs without it."""
    block = options.get("capacityMarketConfig") or {}
    if not block.get("enabled"):
        return None
    return use("capacity.config").parse(block)


def _check_choices(model: dict[str, Any], options: dict[str, Any], *, sizes: bool, target: bool) -> None:
    """A 400 when retirement or the capacity market cannot be decided in this chain. ``sizes``: it has an LT stage; ``target``: it builds to a reliability target."""
    if retirement.is_on(options):
        try:
            retirement_units.check(options, sizes=sizes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Retirement: {exc}") from None
    try:
        market = _capacity_market(options)
        if market is None:
            return
        if market.clears and not sizes:
            raise ValueError("nothing can clear without the LT stage, which chooses the capacities. Switch LT on, or use a fixed payment.")
        if market.by_target and not target:
            raise ValueError("requirement = target takes its price from the reliability target, which is off (adequacyLoop). Switch it on, or state the requirement in MW or by the highest load.")
        if market.clears and target and not market.by_target:
            raise ValueError("the reliability target (adequacyLoop) already sets a requirement, and two requirements have no single price. Use requirement = target, or switch the target off.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Capacity market: {exc}") from None


def st_only(
    model: dict[str, Any], options: dict[str, Any], mt_run: str | None, rows: list[dict[str, Any]], definition: dict[str, Any] | None,
    settings: dict[str, Any], cuts: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(model, options)`` that solve the ST stage of a stored chain again. ``model`` / ``options``: those of its stored ST run;
    ``rows`` and ``cuts``: the plans of its MT run; ``definition`` / ``settings``: what changes."""
    old = options[OPTION_KEY]
    stated = chain_settings.clean(settings)
    before = chain_settings.with_starting_values(options.get(chain_settings.OPTION_KEY) or {})
    if definition is not None:  # what a new definition states for ST; the stages before ST keep what they ran with
        definition = chain_definition.check(definition)
        own = chain_definition.own_settings(definition)
        stated |= {k: v for k, v in own.items() if chain_settings.BY_KEY[k].group == "outages"}
        if "loleSamples" in own and {**before, **stated}["outagePick"] != ranking.FIRST:
            stated["loleSamples"] = own["loleSamples"]
    after = {**before, **stated}
    ranks = {"loleSamples"} if after["outagePick"] != ranking.FIRST else set()  # PASA ranks for ST again; nothing before ST depends on it
    wrong = [k for k in stated if chain_settings.BY_KEY[k].group in ("lt", "pasa", "network", "mt", "water", "sddp", "loop", "periods") and k not in ranks]
    if wrong:
        raise HTTPException(status_code=400, detail=f"{', '.join(wrong)} belong to LT, PASA or MT, which are not solved again. Run the chain instead.")
    if (after["outages"] == "off") != (before["outages"] == "off"):
        raise HTTPException(status_code=400, detail=f"outages: the MT run of this chain was made with other outages "
                                                    f"({before['outages']}), and it is not solved again. Run the chain instead.")
    ranking.check(chain_settings.to_settings(after))
    definition = chain_definition.with_settings(old["definition"] if definition is None else definition, after)
    passed = {link["quantity"] for link in chain_definition.plan_links(old["definition"])}
    followed = {(r["kind"], r["name"]) for r in rows if r["kind"] in passed}
    sheet = [r for r in model.get(SHEET) or [] if plans.key(r) not in followed] + (old.get("replaced") or [])
    rolling = old.get("rolling", options.get("rollingConfig"))
    if "replacedCuts" in old:
        model = {**model, water_cuts.SHEET: old["replacedCuts"]}
    return {**model, SHEET: sheet}, {
        **options, chain_settings.OPTION_KEY: {**(options.get(chain_settings.OPTION_KEY) or {}), **stated},
        "rollingConfig": chain_definition.rolling_config(definition, rolling),
        OPTION_KEY: {"definition": definition, "rolling": rolling, "id": old.get("id") or old.get("mtRun"), "mtRun": mt_run, "plan": rows, "planCuts": cuts,
                     "capacities": old.get("capacities"), "maintenance": old.get("maintenance"), "adequacy": old.get("adequacy"),
                     **{k: old[k] for k in ("period", "periods", "plansLeftOut", "received", *_DECIDED) if k in old}},
    }


def _stage(name: str, action: Callable[[], Any], *, sized: bool = False) -> Any:
    """``sized``: LT chose the capacities, which is the first thing to look at when a later stage has no solution."""
    solve_progress.part(name)
    try:
        return action()
    except Exception as exc:
        text = str(getattr(exc, "detail", None) or exc)
        if sized and "infeasible" in text.lower():
            text += (" The capacities come from LT, which does not see peaks shorter than its time step (ltStepHours), outages without dates or "
                     "windows. Use a shorter step, or switch load shedding on to see how much is missing.")
        raise RuntimeError(f"{name}: {text}") from exc


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _keep(scenario: dict[str, Any], data: dict[str, Any], result: dict[str, Any], started: str, finished: str) -> str | None:
    """Store a coarse run, or the ST run of a period that is not the last; its name."""
    try:
        meta = run_store.store_run(data["model"], scenario, data["options"], result, started_at=started, finished_at=finished,
                                   solve_profile=run_estimate.run_profile(data["model"], data["options"]),
                                   solved=use("scenarios.run_choices").solved(data["options"]))
        return (meta or {}).get("name")
    except Exception:  # noqa: BLE001 - what the next stage needs is in memory: go on
        _log.exception("The %s run could not be stored", (data["options"].get(stages.OPTION_KEY) or {}).get("kind") or "ST")
        return None


def keep_st(scenario: dict[str, Any], st: tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]) -> str | None:
    """Store what :func:`solve` returned; its name."""
    return _keep(scenario, {"model": st[0], "options": st[1]}, st[2], st[3], _now())


def solve(
    run: Callable[..., dict[str, Any]], model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """Choose capacities, place maintenance, solve MT, store it, then solve ST on its plans. With the plans already in ``chainRun``, solve ST only.

    A year of a pathway comes here again as a run of one year, with its ``period`` in ``chainRun`` (:func:`_each_period`).

    Args:
        run: ``run(model, scenario, options) -> result``.
        model: the run's model, after the submit hooks.
        scenario: the run's scenario.
        options: the run's options with a prepared ``chainRun``.

    Returns:
        ``(model, options, result, start time)`` of the ST run, for the caller to store. Over investment periods: that of the last one; the others
        are stored here.
    """
    chain = dict(options[OPTION_KEY])
    plan, cuts = chain.pop("plan", None), chain.pop("planCuts", None)
    options = {k: v for k, v in options.items() if k != samples.OPTION_KEY}
    settings = chain_settings.of_run(options)

    def coarse(
        kind: str, model: dict[str, Any], firm: dict[str, Any] | None = None, options: dict[str, Any] = options,
    ) -> tuple[dict[str, Any], dict[str, Any], str, str]:
        """Solve one coarse stage: ``(run, result, start time, end time)``. ``firm``: the firm capacity LT must build.
        ``options``: those of a single year in a pathway."""
        # Only this stage is prepared here: the other submit hooks have already changed this model once.
        rest = {k: v for k, v in options.items() if k != OPTION_KEY}
        data = {"model": model, "options": rest}
        if settings.outages != "off":
            data = _with_outages(data, samples.average_rows(outages.units(model)), samples.AVERAGE)
        data = stages.prepare({"model": data["model"], "scenario": scenario, "options": {**data["options"], stages.OPTION_KEY: {"kind": kind, "firm": firm}}})
        data["options"][stages.OPTION_KEY]["chain"] = chain["id"]
        if chain.get("period"):
            data["options"][stages.OPTION_KEY]["period"] = chain["period"]["period"]
        started = _now()
        result = run(data["model"], scenario, data["options"])
        return data, result, started, _now()

    keep = functools.partial(_keep, scenario)
    if plan is None and not chain.get("period"):
        chain["id"] = uuid.uuid4().hex
    if plan is None and periods.of(options):
        return _each_period(run, model, scenario, options, chain, coarse, keep)
    if plan is None:
        start, loop = model, settings.adequacy_loop == "on" and not chain.get("adequacy")  # a year of a pathway comes with what was measured
        sizes = chain_definition.has(chain["definition"], "invest") and not chain.get("period") and (bool(capacities.free(start)) or retirement.is_on(options))
        pasa = chain_definition.has(chain["definition"], "adequacy")
        dated: dict[str, Any] = {}  # PASA's schedule of the pass before: LT sees it from the second pass on

        def build(k: int, firm: dict[str, Any] | None) -> adequacy_loop.Pass:
            """LT, then PASA's dates on what it chose; with the loop on, also the outage samples."""
            of = f", pass {k + 1}" if loop else ""
            solved, chosen, placed, fixed = None, {"rows": [], "investment": None}, None, start
            if sizes:
                solved = _stage(f"LT{of}", lambda: coarse(stages.INVEST, {**start, **dated}, firm))
                chosen = solved[1][capacities.PAYLOAD_KEY]
                fixed = capacities.drop_investment_limits(capacities.fix(start, chosen["rows"]))
            if pasa and maintenance.needs(fixed):
                placed = _stage(f"PASA{_of(chain)}{of}", lambda: maintenance.make(fixed, settings, keep_placed=True, options=options))
                dated[maintenance_schedule.SHEET] = placed.pop("rows")
                fixed = {**fixed, **dated}
            seen = _stage(f"PASA{of}, outage samples", lambda: adequacy_loop.System(fixed, options, settings)) if loop else None
            return adequacy_loop.Pass(seen, chosen["rows"], chosen["investment"], (solved, chosen, placed, fixed))

        if loop:
            chain["adequacy"], used = adequacy_loop.search(build, settings, pays=bool((market := _capacity_market(options)) and market.by_target))
        else:
            used = build(0, None)
        lt, chosen, placed, model = used.kept
        if loop:  # a row that fails as one block: building more of it does not make the system more reliable
            chain["adequacy"]["large"] = outages.too_large(model, options, outages.units(model), settings)
        if lt:
            chain["capacities"] = {"run": keep(*lt), **chosen}
            chain |= {k: lt[1][k] for k in _DECIDED if lt[1].get(k)}  # MT and ST take over what LT decided
        if placed:
            chain["maintenance"] = placed

    if plan is None:
        mt_run, made = _mt(model, options, chain, coarse, keep)
    else:
        mt_run, made = chain.get("mtRun"), {"rows": plan, "cuts": cuts}
    return _st(run, model, scenario, options, chain, settings, mt_run, made)


def _mt(
    model: dict[str, Any], options: dict[str, Any], chain: dict[str, Any], coarse: Callable[..., Any], keep: Callable[..., str | None],
) -> tuple[str | None, dict[str, Any]]:
    """Solve and store MT: ``(name of its run, the plans it made)``."""
    mt = _stage(f"MT{_of(chain)}", lambda: coarse(stages.KIND, model, options=options), sized=bool(chain.get("capacities")))
    return keep(*mt), mt[1][stages.PAYLOAD_KEY]


def _of(chain: dict[str, Any]) -> str:
    """`` 2040`` in a pathway, for the name of a stage."""
    return f" {chain['period']['period']}" if chain.get("period") else ""


def _each_period(
    run: Callable[..., dict[str, Any]], model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any], chain: dict[str, Any],
    coarse: Callable[..., Any], keep: Callable[..., str | None],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """LT over all investment periods, then PASA, MT and ST of each one. Returns the ST run of the last period; stores the others.
    Without an LT stage the capacities are those of the model, and the years divide the limits.

    The periods do not depend on each other, so they run side by side when the queue allows it. One that fails does not stop the others; the chain then
    fails at the end and names it, with the solved ones in History. With ``carryLimits`` or ``carryStorage`` they do: they are then solved in order, and the
    chain stops at the first that fails.
    """
    sizes, settings = chain_definition.has(chain["definition"], "invest"), chain_settings.of_run(options)
    dates: dict[int, dict[str, Any]] = {}  # PASA's maintenance, where the reliability target needed it already
    if sizes:
        if settings.adequacy_loop == "on":
            chain["adequacy"], solved, dates = _to_target(model, options, settings, coarse)
        else:
            solved = _stage("LT", lambda: coarse(stages.INVEST, model))
        chosen = solved[1][capacities.PAYLOAD_KEY]
        lt_run = keep(*solved)
        del solved
    model, options = periods.with_period_column(model, options)
    if not sizes:
        chosen = {"rows": [], "periods": _stage("Limits of each period", functools.partial(pathway.by_years, model, options, scenario))}
    fixed = capacities.drop_investment_limits(capacities.fix(model, chosen["rows"]))
    chain["periods"] = [{k: v for k, v in g.items() if k in ("period", "weight", "years", "investment", "fixedCost")} for g in chosen["periods"]]
    if left := pathway.plans_left_out(fixed, [g["period"] for g in chosen["periods"]]):
        chain["plansLeftOut"] = left
    last = len(chosen["periods"]) - 1
    settings = chain_settings.of_run(options)
    in_order = pathway.carries(settings)

    def request(i: int) -> dict[str, Any]:
        """The run of one year, for :func:`solve`."""
        given = chosen["periods"][i]
        one, own = pathway.single_year(fixed, options, given)
        part = {**chain, "period": chain["periods"][i], **({"received": given["received"]} if given.get("received") else {})}
        if sizes:
            part["capacities"] = {"run": lt_run, "rows": chosen["rows"], "investment": given["investment"]}
        if placed := dates.get(given["period"]):
            one = {**one, maintenance_schedule.SHEET: placed["rows"]}
            part["maintenance"] = {k: v for k, v in placed.items() if k != "rows"}
        return {"model": one, "scenario": scenario, "options": {**own, OPTION_KEY: part}, "hand_back": i == last, "runs": str(run_store.RUNS_DIR)}

    names = [str(g["period"]) for g in chosen["periods"]]
    job = parallel_parts.folder() if last and not in_order else None
    if job is not None:
        seen = parallel_parts.run(job, {name: functools.partial(request, i) for i, name in enumerate(names)}, f"{__package__}.one_period")
    else:
        seen = {}
        for i, name in enumerate(names):
            try:
                year = request(i)
                st = solve(run, year["model"], scenario, year["options"])
                seen[name] = st if i == last else keep_st(scenario, st)
                if in_order and i < last:
                    if stopped := figures.failed_window(st[2]):
                        raise RuntimeError(f"ST {name}: window {stopped[0]} of {stopped[1]} has no solution")
                    pathway.pass_on(fixed, chosen["periods"], i, st[2], settings)
                del st
            except Exception as exc:  # noqa: BLE001 - the other periods do not depend on this one, or the loop ends here
                _log.exception("Period %s failed", name)
                seen[name] = exc
                if in_order:
                    break
    failed = {name: seen[name] for name in names if isinstance(seen.get(name), Exception)}
    if failed and in_order:
        name, exc = next(iter(failed.items()))
        at = names.index(name)
        raise RuntimeError(
            f"Period {name}: {str(exc).rstrip('.')}."
            + (f" The later period(s) {', '.join(names[at + 1:])} were not solved, because they need what {name} hands over." if at < last else "")
            + (f" The {at} period(s) before it are solved and in History." if at else "")
        )
    if failed:
        if names[-1] not in failed:
            keep_st(scenario, seen[names[-1]])
        rest = len(names) - len(failed)
        text = " ".join(f"Period {name}: {str(exc).rstrip('.')}." for name, exc in failed.items())
        raise RuntimeError(text + (f" The other {rest} period(s) are solved and in History." if rest else ""))
    return seen[names[-1]]


def _to_target(
    model: dict[str, Any], options: dict[str, Any], settings: Settings, coarse: Callable[..., Any],
) -> tuple[dict[str, Any], tuple[Any, ...], dict[int, dict[str, Any]]]:
    """LT over all periods and PASA in each of them, in turns, until every period meets the reliability target (:func:`.adequacy_loop.search`).

    Returns:
        ``(report, LT run to go on with, {period: maintenance PASA placed})``. From the second pass on, LT sees the dates of every period.
    """
    every, own = periods.with_period_column(model, options)
    sheet = maintenance_schedule.SHEET
    dated: dict[str, Any] = {}

    def years(chosen: dict[str, Any]) -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
        fixed = capacities.drop_investment_limits(capacities.fix(every, chosen["rows"]))
        return [(g["period"], *pathway.single_year(fixed, own, g)) for g in chosen["periods"]]

    def build(k: int, firm: dict[str, Any] | None) -> adequacy_loop.Pass:
        of = f", pass {k + 1}"
        solved = _stage(f"LT{of}", lambda: coarse(stages.INVEST, {**model, **dated}, firm))
        chosen = solved[1][capacities.PAYLOAD_KEY]
        systems, dates, rows = {}, {}, list(model.get(sheet) or [])
        for p, one, year in years(chosen):
            if maintenance.needs(one):
                dates[p] = _stage(f"PASA {p}{of}", functools.partial(maintenance.make, one, settings, keep_placed=True, options=year))
                rows += [{**r, "period": p} for r in dates[p]["rows"] if not maintenance_schedule.covers(model, r["component"], r["name"])]
                one = {**one, sheet: dates[p]["rows"]}
            systems[p] = _stage(f"PASA {p}{of}, outage samples", functools.partial(adequacy_loop.System, one, year, settings))
        if dates:
            dated[sheet] = rows
        return adequacy_loop.Pass(systems, chosen["rows"], chosen["investment"], (solved, dates))

    seen, used = adequacy_loop.search(build, settings)
    solved, dates = used.kept
    large: dict[str, dict[str, Any]] = {}
    for p, one, year in years(solved[1][capacities.PAYLOAD_KEY]):
        for u in outages.too_large(one, year, outages.units(one), settings):
            if u["percent"] > large.get(u["name"], {"percent": 0.0})["percent"]:
                large[u["name"]] = {**u, "period": p}
    return {**seen, "large": list(large.values())}, solved, dates


def _st(
    run: Callable[..., dict[str, Any]], model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any], chain: dict[str, Any],
    settings: Settings, mt_run: str | None, made: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """Solve ST on the plans ``made`` by MT: ``(model, options, result, start time)``."""

    def follow() -> tuple[dict[str, Any], list[tuple[str, str]]]:
        """The ST run with the plans in its copy of the model, and which plans they are."""
        links = {link["quantity"]: link for link in chain_definition.plan_links(chain["definition"])}
        rows = [r for r in made["rows"] if r["kind"] in links]
        sheet, written = plans.apply_rows(model, settings, rows)
        replaced = [r for r in model.get(SHEET) or [] if isinstance(r, dict) and plans.key(r) in written]
        for kind, name in written:
            link = links[kind]
            if "method" in link or "band" in link:
                sheet = plans.edit({SHEET: sheet}, settings, kind=kind, name=name, method=link.get("method"), band=link.get("band"))
        cuts = plans.apply_cuts(model, sheet, made.get("cuts"), rows, written)
        swapped = {"replacedCuts": model.get(water_cuts.SHEET) or []} if made.get("cuts") else {}
        about = chain_definition.about(chain["definition"], options["rollingConfig"], settings.band, settings.method)
        if settings.outages != "off":
            about += "; outages: average loss" if settings.outages == "average" else f"; outages: {settings.outage_samples:g} sample(s), seed {settings.outage_seed:g}"
            if settings.outages == "samples" and settings.outage_pick != ranking.FIRST:
                about += f", chosen by PASA's ranking ({settings.outage_pick})"
        if settings.inflow_scenarios == "on":
            about += f"; mean of {len(inflow_scenarios.read(model))} inflow scenario(s)"
        if settings.inflow_scenarios == "sddp":
            about += f"; SDDP over {len(inflow_scenarios.read(model))} inflow scenario(s), stages of {settings.sddp_stage_hours:g} h"
        if settings.mt_update != "off":
            when = [f"every {settings.mt_update_windows:g} window(s)"] if settings.mt_update != "deviation" else []
            if settings.mt_update != "every":
                when.append(f"beyond {settings.mt_update_pct:g} % of a plan or {settings.mt_update_out_pct:g} % of peak load out")
            about += "; plans made again " + " and ".join(when)
        kept = {**chain, "mtRun": mt_run, "about": about, "replaced": replaced, **swapped}
        data = chain_settings.freeze({"model": {**model, SHEET: sheet, **({water_cuts.SHEET: cuts} if cuts or model.get(water_cuts.SHEET) else {})}, "options": {**options, OPTION_KEY: kept}})
        return data, written

    name = f"ST{_of(chain)}"
    data, written = _stage(name, follow)
    sized = bool(chain.get("capacities"))
    started = _now()

    if settings.outages == "samples":
        data, result = _outage_samples(run, data, scenario, settings, sized, name)
    else:
        if settings.outages == "average":
            found = outages.units(model)
            data = _with_outages(data, samples.average_rows(found), samples.AVERAGE)
            data["options"][OPTION_KEY] = {**data["options"][OPTION_KEY], "outages": {"mode": "average", "units": outages.table(found)}}
        result = _stage(name, lambda: run(data["model"], scenario, data["options"]), sized=sized)

    notes = result.setdefault("narrative", [])
    notes.append(
        f"Chain: this rolling run follows {len(written)} plan(s) made by the MT run {mt_run or '(not stored)'}"
        + (": " + ", ".join(name for _, name in written) if written else "") + ". The project's own plans were not changed."
    )
    if chain.get("period"):
        notes.append(
            f"Chain: this is the year {chain['period']['period']} of a pathway, one of {len(chain['periods'])} investment period(s). Its limits are those of one year, "
            "and only the assets active in it have a capacity. All years together are in Results of Run chain."
            + ("" if chain.get("capacities") else f" {pathway.BY_YEARS}")
        )
        if pathway.carries(settings):
            notes.append(pathway.hand_over_note(settings, chain.get("received")))
    if chain.get("plansLeftOut"):
        notes.append(
            f"Chain: {SHEET} also holds {len(chain['plansLeftOut'])} plan(s) that no period of this pathway uses: {', '.join(chain['plansLeftOut'])}. "
            "A plan is used in the investment period it states."
        )
    if chain.get("capacities"):
        notes.append(
            f"Chain: LT chose the capacities of {len(chain['capacities']['rows'])} asset(s) (run {chain['capacities']['run'] or 'not stored'}). They are fixed "
            "here, so their investment cost is in the LT run and not in this one. The project was not changed."
        )
    if chain.get("maintenance"):
        notes.append(
            f"Chain: PASA gave dates to {chain['maintenance']['placed']} outage(s). MT and ST both keep them. The project's own schedule was not changed."
            + _reserve_said(chain["maintenance"])
        )
    if chain.get("adequacy"):
        a = chain["adequacy"]
        here = next((p for p in a.get("periods") or [] if p["period"] == (chain.get("period") or {}).get("period")), a)
        notes.append(
            f"Chain: PASA measured a LOLE of {here['lole']:g} h/yr" + (f" and an EUE of {here['eue']:g} MWh/yr" if "eue" in here else "")
            + f" on these capacities ({a['samples']} outage samples), target {a['target']:g} {'MWh/yr of EUE' if a.get('measure') == 'eue' else 'h/yr'}, after "
            f"{len(a['passes'])} pass(es) of LT and PASA. The target is {'met' if here['met'] else 'not met'}."
            + _reserve_said(a) + _reserve_said({"reserve": here.get("network")})
        )
    drawn = data["options"][OPTION_KEY].get("outages") or {}
    if drawn.get("samples"):
        notes.append(
            f"Chain: ST was solved for {len(drawn['samples'])} outage sample(s). This result is sample {drawn['shown']}, {_SHOWN[drawn.get('show') or 'mean']}. "
            "Mean and range over all samples are in Results of Run chain."
        )
    return data["model"], data["options"], result, started


#: Which sample is shown, by the setting ``outageShown``.
_SHOWN = {"mean": "the one with cost nearest the mean", "median": "the one in the middle of the costs", "highest": "the dearest one", "lowest": "the cheapest one"}


def _reserve_said(found: dict[str, Any]) -> str:
    """Whether PASA counted the operating reserve; nothing in a chain made before it could."""
    return f" {found['reserve']['note']}" if found.get("reserve") else ""


def _with_outages(data: dict[str, Any], rows: list[dict[str, Any]], sample: int) -> dict[str, Any]:
    """The run with these rows of the outage sheet, obeying ``sample``."""
    return {**data, "model": {**data["model"], samples.SHEET: rows}, "options": {**data["options"], samples.OPTION_KEY: sample}}


def _outage_samples(
    run: Callable[..., dict[str, Any]], data: dict[str, Any], scenario: dict[str, Any], settings: Settings, sized: bool, name: str = "ST",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Solve ST once for each outage sample, one after the other: ``(run to store, its result)``.

    Only one sample is kept in full, by the setting ``outageShown`` (:func:`.figures.shown`; at first the one with cost nearest the mean), because a mean of dispatches is not a dispatch that can happen. The
    mean is known at the end, so the results wait on disk. The stored run holds the events of every sample and their figures. A sample
    without a solution does not stop the others; the report names it. When none has one, the chain fails.
    """
    found, number, seed = outages.units(data["model"]), int(settings.outage_samples), int(settings.outage_seed)
    times = run_times(data["model"], data["options"])
    choice = functools.partial(ranking.choose, data["model"], data["options"], settings)
    picked, ranked, reserve, network = choice() if settings.outage_pick == ranking.FIRST else _stage("PASA, ranking of the outage samples", choice)
    drawn = [samples.draw(found, times, seed=seed, sample=p["sample"]) for p in picked]
    seen: list[dict[str, Any]] = []
    last: RuntimeError | None = None
    with tempfile.TemporaryDirectory(prefix="ragnarok-chain-") as folder:
        for i, (place, rows) in enumerate(zip(picked, drawn), start=1):
            k = place["sample"]
            one = _with_outages(data, rows, k)
            try:
                result = _stage(f"{name}, outage sample {i} of {number}", functools.partial(run, one["model"], scenario, one["options"]), sized=sized)
            except RuntimeError as exc:  # a run that stops in a later window has a result, one that stops in the first has none
                if "infeasible" not in str(exc).lower():
                    raise
                seen.append({**place, "outages": len(rows), "failedWindow": 1, **dict.fromkeys(figures.KEYS)})
                last = exc
                continue
            failed = figures.failed_window(result)
            seen.append({**place, "outages": len(rows), "failedWindow": failed[0] if failed else None, **figures.of_result(result)})
            if settings.mt_update != "off":
                seen[-1]["planUpdates"] = sum(u["problem"] is None for u in result.get(mt_update.UPDATES_KEY) or [])
            (Path(folder) / str(k)).write_bytes(pickle.dumps(result))
            del result
        solved = [s for s in seen if not s["failedWindow"]] or [s for s in seen if s["cost"] is not None]
        if not solved:
            raise last or RuntimeError("ST: no outage sample was solved.")
        shown = figures.shown(solved, settings.outage_shown)
        result = pickle.loads((Path(folder) / str(shown)).read_bytes())  # written above by this process
    data = _with_outages(data, [r for rows in drawn for r in rows], shown)
    data["options"][OPTION_KEY] = {**data["options"][OPTION_KEY], "outages": {
        "mode": "samples", "seed": seed, "pick": settings.outage_pick, "show": settings.outage_shown, "rankBy": settings.outage_rank_by, "ranked": ranked, "reserve": reserve, "network": network, "shown": shown, "samples": seen, "units": outages.table(found),
        "large": outages.too_large(data["model"], data["options"], found, settings),
    }}
    return data, result


# After the MT stage's own hook (95): the last word on the run's options.
mh.register("submit", "chain-run", prepare, module="chain", order=96)
