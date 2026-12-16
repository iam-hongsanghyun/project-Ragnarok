"""One run: LT chooses the capacities that are free, PASA places maintenance that has no dates, MT makes the plans, ST follows them.

The run is submitted with ``options.chainRun`` (``true`` = the project's definition, or a definition). The submit hook
:func:`prepare` checks it and keeps it with the run; the solve worker hands the run to :func:`solve`. It stays one item of the
queue. Both results go to History. The plans live in the ST run's copy of the model; the project is not changed.

``chainRun`` of a stored ST run: ``definition``, ``rolling`` (the run's rolling settings before the definition), ``id`` (shared with
the LT and MT runs), ``mtRun``, ``about``, ``capacities`` (what LT chose, with its run ``ltRun``; they are fixed in the run's model), ``maintenance`` (what PASA placed; the dates are in the run's copy of the schedule) and ``replaced`` (rows of the project's own plans that gave way to MT's). :func:`st_only` uses them
to solve ST again; that run is submitted with the MT ``plan`` in ``chainRun``, and :func:`solve` then leaves MT out.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from backend.app import app_state, run_estimate, run_store, solve_progress
from backend.app import module_hooks as mh
from backend.pypsa import maintenance_schedule
from backend.pypsa.chain.paths import SHEET
from backend.pypsa.rolling import make_noncyclic

from . import capacities, maintenance, plans, stages
from . import definition as chain_definition
from . import settings as chain_settings

OPTION_KEY = "chainRun"
#: Tag of an ST run in History.
TAG = "ST on an MT plan"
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
    settings = chain_settings.for_run(model, options)
    pasa = chain_definition.has(definition, "adequacy")
    stages.check(model, options, places_maintenance=pasa, sizes=chain_definition.has(definition, "invest"))
    if pasa and maintenance.needs(model):
        maintenance.rule_rows(model)  # a limit that cannot be read stops here, not in the queue
    _, cyclic = make_noncyclic(model)
    if cyclic:  # ST would stop on it, after MT has been solved
        names = ", ".join(f"{c['sheet']} {c['name']}" for c in cyclic[:4])
        raise HTTPException(status_code=400, detail=f"Chain: a rolling stage needs non-cyclic storage: {names}{' ...' if len(cyclic) > 4 else ''}. "
                                                    "Use Make non-cyclic for rolling (Forge -> Operations).")
    return {**data, "options": {
        **options, chain_settings.OPTION_KEY: settings,
        "rollingConfig": chain_definition.rolling_config(definition, options.get("rollingConfig")),
        OPTION_KEY: {"definition": definition, "rolling": options.get("rollingConfig")},
    }}


def st_only(
    model: dict[str, Any], options: dict[str, Any], mt_run: str | None, rows: list[dict[str, Any]], definition: dict[str, Any] | None,
    settings: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(model, options)`` that solve the ST stage of a stored chain again. ``model`` / ``options``: those of its stored ST run;
    ``rows``: the plans of its MT run; ``definition`` / ``settings``: what changes."""
    old = options[OPTION_KEY]
    stated = chain_settings.clean(settings)
    wrong = [k for k in stated if chain_settings.BY_KEY[k].group in ("lt", "pasa", "mt")]
    if wrong:
        raise HTTPException(status_code=400, detail=f"{', '.join(wrong)} belong to LT, PASA or MT, which are not solved again. Run the chain instead.")
    definition = old["definition"] if definition is None else chain_definition.check(definition)
    passed = {link["quantity"] for link in chain_definition.plan_links(old["definition"])}
    followed = {(r["kind"], r["name"]) for r in rows if r["kind"] in passed}
    sheet = [r for r in model.get(SHEET) or [] if plans.key(r) not in followed] + (old.get("replaced") or [])
    rolling = old.get("rolling", options.get("rollingConfig"))
    return {**model, SHEET: sheet}, {
        **options, chain_settings.OPTION_KEY: {**(options.get(chain_settings.OPTION_KEY) or {}), **stated},
        "rollingConfig": chain_definition.rolling_config(definition, rolling),
        OPTION_KEY: {"definition": definition, "rolling": rolling, "id": old.get("id") or old.get("mtRun"), "mtRun": mt_run, "plan": rows,
                     "capacities": old.get("capacities"), "maintenance": old.get("maintenance")},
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


def solve(
    run: Callable[..., dict[str, Any]], model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """Choose capacities, place maintenance, solve MT, store it, then solve ST on its plans. With the plans already in ``chainRun``, solve ST only.

    Args:
        run: ``run(model, scenario, options) -> result``.
        model: the run's model, after the submit hooks.
        scenario: the run's scenario.
        options: the run's options with a prepared ``chainRun``.

    Returns:
        ``(model, options, result, start time)`` of the ST run, for the caller to store.
    """
    chain = dict(options[OPTION_KEY])
    plan = chain.pop("plan", None)

    def coarse(kind: str) -> tuple[str | None, dict[str, Any]]:
        """Solve and store one coarse stage: ``(run name, result)``."""
        # Only this stage is prepared here: the other submit hooks have already changed this model once.
        rest = {k: v for k, v in options.items() if k != OPTION_KEY}
        data = stages.prepare({"model": model, "scenario": scenario, "options": {**rest, stages.OPTION_KEY: {"kind": kind}}})
        data["options"][stages.OPTION_KEY]["chain"] = chain["id"]
        started = _now()
        result = run(data["model"], scenario, data["options"])
        name = None
        try:
            meta = run_store.store_run(data["model"], scenario, data["options"], result, started_at=started, finished_at=_now(),
                                       solve_profile=run_estimate.run_profile(data["model"], data["options"]))
            name = (meta or {}).get("name")
        except Exception:  # noqa: BLE001 - what the next stage needs is in memory: go on
            _log.exception("The %s run could not be stored", kind)
        return name, result

    if plan is None:
        chain["id"] = uuid.uuid4().hex

        if chain_definition.has(chain["definition"], "invest") and capacities.free(model):
            lt_run, result = _stage("LT", lambda: coarse(stages.INVEST))
            chosen = result[capacities.PAYLOAD_KEY]
            model = capacities.drop_investment_limits(capacities.fix(model, chosen["rows"]))
            chain["capacities"] = {"run": lt_run, **chosen}

        if chain_definition.has(chain["definition"], "adequacy") and maintenance.needs(model):
            placed = _stage("PASA", lambda: maintenance.make(model, chain_settings.of_run(options), keep_placed=True))
            model = {**model, maintenance_schedule.SHEET: placed.pop("rows")}
            chain["maintenance"] = placed

    if plan is None:
        mt_run, result = _stage("MT", lambda: coarse(stages.KIND), sized=bool(chain.get("capacities")))
        made = result[stages.PAYLOAD_KEY]
    else:
        mt_run, made = chain.get("mtRun"), {"rows": plan}

    def st() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
        links = {link["quantity"]: link for link in chain_definition.plan_links(chain["definition"])}
        rows = [r for r in made["rows"] if r["kind"] in links]
        settings = chain_settings.of_run(options)
        sheet, written = plans.apply_rows(model, settings, rows)
        replaced = [r for r in model.get(SHEET) or [] if isinstance(r, dict) and plans.key(r) in written]
        about = chain_definition.about(chain["definition"], options["rollingConfig"], settings.band, settings.method)
        for kind, name in written:
            link = links[kind]
            if "method" in link or "band" in link:
                sheet = plans.edit({SHEET: sheet}, settings, kind=kind, name=name, method=link.get("method"), band=link.get("band"))
        kept = {**chain, "mtRun": mt_run, "about": about, "replaced": replaced}
        data = chain_settings.freeze({"model": {**model, SHEET: sheet}, "options": {**options, OPTION_KEY: kept}})
        started = _now()
        result = run(data["model"], scenario, data["options"])
        result.setdefault("narrative", []).append(
            f"Chain: this rolling run follows {len(written)} plan(s) made by the MT run {mt_run or '(not stored)'}"
            + (": " + ", ".join(name for _, name in written) if written else "") + ". The project's own plans were not changed."
        )
        if chain.get("capacities"):
            result["narrative"].append(
                f"Chain: LT chose the capacities of {len(chain['capacities']['rows'])} asset(s) (run {chain['capacities']['run'] or 'not stored'}). They are fixed "
                "here, so their investment cost is in the LT run and not in this one. The project was not changed."
            )
        if chain.get("maintenance"):
            result["narrative"].append(
                f"Chain: PASA gave dates to {chain['maintenance']['placed']} outage(s). MT and ST both keep them. The project's own schedule was not changed."
            )
        return data["model"], data["options"], result, started

    return _stage("ST", st, sized=bool(chain.get("capacities")))


# After the MT stage's own hook (95): the last word on the run's options.
mh.register("submit", "chain-run", prepare, module="chain", order=96)
