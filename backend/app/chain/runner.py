"""One run, two solves: MT makes the plans, ST follows them.

The run is submitted with ``options.chainRun`` (``true`` = the project's definition, or a definition). The submit hook
:func:`prepare` checks it and keeps it with the run; the solve worker hands the run to :func:`solve`. It stays one item of the
queue. Both results go to History. The plans live in the ST run's copy of the model; the project is not changed.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException

from backend.app import app_state, run_estimate, run_store, solve_progress
from backend.app import module_hooks as mh
from backend.pypsa.chain.paths import SHEET
from backend.pypsa.rolling import make_noncyclic

from . import definition as chain_definition
from . import plans, stages
from . import settings as chain_settings

OPTION_KEY = "chainRun"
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
    chain_settings.clean(options.get(chain_settings.OPTION_KEY) or {})
    stages.check(model, options)
    _, cyclic = make_noncyclic(model)
    if cyclic:  # ST would stop on it, after MT has been solved
        names = ", ".join(f"{c['sheet']} {c['name']}" for c in cyclic[:4])
        raise HTTPException(status_code=400, detail=f"Chain: a rolling stage needs non-cyclic storage: {names}{' ...' if len(cyclic) > 4 else ''}. "
                                                    "Use Make non-cyclic for rolling (Forge -> Operations; POST /api/model/make-noncyclic).")
    return {**data, "options": {
        **options, "rollingConfig": chain_definition.rolling_config(definition, options.get("rollingConfig")), OPTION_KEY: {"definition": definition},
    }}


def _stage(name: str, action: Callable[[], Any]) -> Any:
    solve_progress.part(name)
    try:
        return action()
    except Exception as exc:
        raise RuntimeError(f"{name}: {getattr(exc, 'detail', None) or exc}") from exc


def _now() -> str:
    return datetime.now(UTC).isoformat()


def solve(
    run: Callable[..., dict[str, Any]], model: dict[str, Any], scenario: dict[str, Any], options: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    """Solve MT, store it, then solve ST on its plans.

    Args:
        run: ``run(model, scenario, options) -> result``.
        model: the run's model, after the submit hooks.
        scenario: the run's scenario.
        options: the run's options with a prepared ``chainRun``.

    Returns:
        ``(model, options, result, start time)`` of the ST run, for the caller to store.
    """
    chain = options[OPTION_KEY]

    def mt() -> tuple[str | None, dict[str, Any]]:
        # Only the MT stage is prepared here: the other submit hooks have already changed this model once.
        rest = {k: v for k, v in options.items() if k != OPTION_KEY}
        data = stages.prepare({"model": model, "scenario": scenario, "options": {**rest, stages.OPTION_KEY: {"kind": stages.KIND}}})
        started = _now()
        result = run(data["model"], scenario, data["options"])
        name = None
        try:
            meta = run_store.store_run(data["model"], scenario, data["options"], result, started_at=started, finished_at=_now(),
                                       solve_profile=run_estimate.run_profile(data["model"], data["options"]))
            name = (meta or {}).get("name")
        except Exception:  # noqa: BLE001 - the plan is in memory: ST can go on
            _log.exception("The MT run could not be stored")
        return name, result[stages.PAYLOAD_KEY]

    mt_run, made = _stage("MT", mt)

    def st() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
        links = {link["quantity"]: link for link in chain["definition"]["links"]}
        rows = [r for r in made["rows"] if r["kind"] in links]
        settings = chain_settings.of_run(options)
        sheet, written = plans.apply_rows(model, settings, rows)
        for kind, name in written:
            link = links[kind]
            if "method" in link or "band" in link:
                sheet = plans.edit({SHEET: sheet}, settings, kind=kind, name=name, method=link.get("method"), band=link.get("band"))
        data = chain_settings.freeze({"model": {**model, SHEET: sheet}, "options": {**options, OPTION_KEY: {**chain, "mtRun": mt_run}}})
        started = _now()
        result = run(data["model"], scenario, data["options"])
        result.setdefault("narrative", []).append(
            f"Chain: this rolling run follows {len(written)} plan(s) made by the MT run {mt_run or '(not stored)'}"
            + (": " + ", ".join(name for _, name in written) if written else "") + ". The project's own plans were not changed."
        )
        return data["model"], data["options"], result, started

    return _stage("ST", st)


# After the MT stage's own hook (95): the last word on the run's options.
mh.register("submit", "chain-run", prepare, module="chain", order=96)
