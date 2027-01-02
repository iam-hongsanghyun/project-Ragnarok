"""From what a client posts to the model a run solves: the session's model, series and settings, the submit hooks, the refusal
of an invalid model."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

from .files import _payload_to_dict
from .options.experimental_use import experimental_problem

validate_model = use("network_engine.validate_model")
module_hooks = use("hook_registry.module_hooks")
project_currency = use("project_settings.currency")
model_store = use("session.model_store")
unknown_choices = use("required_inputs.unknown_choices")


def _model_with_session_series(
    model: dict[str, list[dict[str, Any]]] | None,
    session_id: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """:func:`_session_series_only`, plus the project's app state as its ``RAGNAROK_AppState`` sheet, so an
    exported workbook or package carries every setting of the project (``docs/project-file.md``)."""
    out = _session_series_only(model, session_id)
    if session_id and app_state_sheet_missing(out):
        try:
            app_state = use("project_settings.app_state")
            snapshot_labels = use("session.snapshot_labels")

            run_settings = use("scenarios.run_settings")

            state = model_store.get_app_state(session_id)
            if state:
                out[app_state.SHEET] = app_state.to_rows(state)
            if state is not None:
                # The settings a person edits in the workbook (applied on top of the app state when it is opened again).
                out[run_settings.SHEET] = run_settings.sheet_rows(state, snapshot_labels(out))
        except Exception:  # noqa: BLE001 — an export must not fail over the settings
            logging.getLogger("pypsa_gui.exports").exception("Could not read the app state of session %s", session_id)
    return out


def app_state_sheet_missing(model: dict[str, Any]) -> bool:
    app_state = use("project_settings.app_state")

    return not model.get(app_state.SHEET)


def _session_series_only(
    model: dict[str, list[dict[str, Any]]] | None,
    session_id: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """Fill a client-posted model's MISSING time-series sheets from the session.

    The browser deliberately holds no time-series: the working model's series
    live in the session db and page into the grid on demand (see
    ``stripSeriesSheets`` in ``App.tsx``). So a model POSTed from the editor
    arrives with every ``<component>-<attr>`` sheet absent or empty, and an
    export built from it alone silently drops ``loads-p_set``,
    ``generators-p_max_pu``, ``storage_units-inflow`` … — the whole temporal
    input. Re-attach them here from the session, which IS the source of truth.

    Static sheets are left exactly as posted, so unsaved edits held only in the
    browser still win; a series sheet the client did send (a plugin hand-off, a
    legacy full-model client) is likewise never overwritten.

    A client that posts NO model at all gets the session's model whole. Hydration
    alone cannot serve that case: filling series into an absent model yields a
    model of series and nothing else — no buses, no generators, no snapshots —
    which exports as a package that imports back as almost nothing. That is what a
    thin client looks like (Bifrost posts `{sessionId, scenario, options}` and holds
    no model of its own), and it is indistinguishable from the browser case until
    you notice the static sheets are gone.
    """
    out = dict(model or {})
    if not session_id:
        return out
    if not out:
        try:
            return model_store.load_full_model(session_id) or {}
        except Exception:  # noqa: BLE001 — an export must not fail over this
            logging.getLogger("pypsa_gui.exports").exception(
                "Could not read session %s for a model-less export", session_id
            )
            return out
    try:
        stored = model_store.load_full_model(session_id) or {}
    except Exception:  # noqa: BLE001 — an export must not fail over hydration
        logging.getLogger("pypsa_gui.exports").exception(
            "Could not read session %s while hydrating export series", session_id
        )
        return out
    for sheet, rows in stored.items():
        if not model_store.is_series_sheet(sheet):
            continue
        if not out.get(sheet):
            out[sheet] = rows
    return out


def model_to_export(model: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """``model`` itself. Raises ``ValueError`` when there is none: a file of nothing is no export."""
    if not model:
        raise ValueError("no model is loaded in this session.")
    return model


def resolve_payload_model(payload: RunPayload, state: dict[str, str] | None = None) -> RunPayload:
    """Public entry point for cross-unit callers (e.g. ``run/flow``) to materialise a RunPayload. ``state``: the settings of the project as a case has them, in place of
    those that are stored."""
    return _resolve_payload_model(payload, state)


def _resolve_payload_model(payload: RunPayload, in_case: dict[str, str] | None = None) -> RunPayload:
    """Materialise the model a run will solve.

    A thin client submits only ``{sessionId, scenario, options}`` — the working
    model lives server-side. Snapshot it into the payload *now* (at submit time)
    so a later edit to the session never mutates an already-submitted or queued
    run. A legacy payload carrying an inline ``model`` is returned unchanged.
    """
    app_state = use("project_settings.app_state")
    if payload.model is not None:
        model = payload.model
        if payload.sessionId:  # the settings are those of the project, whatever the request says they are
            state = model_store.get_app_state(payload.sessionId) if in_case is None else in_case
            model = {**{k: v for k, v in model.items() if k != app_state.SHEET}, **({app_state.SHEET: app_state.to_rows(state)} if state else {})}
    elif payload.sessionId:
        model = model_store.load_full_model(payload.sessionId)
        if not model:
            raise HTTPException(
                status_code=400, detail=f"No model loaded in session {payload.sessionId!r}."
            )
        # The run keeps the settings it was solved with: the project's app state rides in the
        # snapshot as its RAGNAROK_AppState sheet (the network build skips RAGNAROK_* sheets).
        state = model_store.get_app_state(payload.sessionId)
        if state:
            model = {**model, app_state.SHEET: app_state.to_rows(state)}
    else:
        raise HTTPException(
            status_code=400, detail="Run payload must include a model or a sessionId."
        )
    data = _payload_to_dict(payload)
    data["model"] = model
    if payload.sessionId and payload.model is None:
        # A run that does not state a setting takes the project's own (run_settings.complete): an agent's
        # submit_solve or a script runs the project exactly as its settings say. What the submitter states wins.
        run_settings = use("scenarios.run_settings")

        state = model_store.get_app_state(payload.sessionId)
        data["scenario"], data["options"] = run_settings.complete(state, data.get("scenario"), data.get("options"))
    elif payload.sessionId:
        data["options"] = project_currency.into_options(data.get("options"), project_currency.of_project(payload.sessionId))
    data["options"] = use("scenarios.run_choices").into_options(app_state.from_rows(model.get(app_state.SHEET) or []), payload.options, data.get("options") or {})
    # Module submit hooks (backend/app/hook_registry/module_hooks.py, kind "submit"), in declared order: the scenario cell
    # overrides, the DSL precedence (constraintSpecs > customDsl > the RAGNAROK_CustomDSL sheet), the opt-in
    # physical-risk outage uplift and the session's P2X RFNBO settings. They run HERE, at submit time, so the
    # queued snapshot carries exactly what it will solve with; /api/queue and /api/validate both call this.
    # The hooks read the options: with a word that is no choice they are left out, and the check below or /api/validate names it.
    if not unknown_choices(data.get("options"), data.get("scenario")):
        try:
            data = module_hooks.run_submit(data)
        except HTTPException as exc:  # one module refuses: what else is missing is named with it
            said = str(exc.detail)
            raise HTTPException(status_code=exc.status_code, detail=" ".join([said, *mode_problems(data["model"], data.get("scenario"), data.get("options"), [said])])) from exc
    return RunPayload(**data)


def mode_problems(model: dict[str, Any] | None, scenario: dict[str, Any] | None, options: dict[str, Any] | None, known: list[str], *, checked: bool = False) -> list[str]:
    """What the modes that are on are refused for, beside ``known``; ``checked`` when the caller made the checks of the model itself."""
    run_modes = use("scenarios.run_modes")
    return run_modes.new_reasons(run_modes.refusals(scenario or {}, options or {}, model, checked=checked), known)


def _refuse_invalid_model(payload: RunPayload) -> None:
    """400 when ``validate_model`` reports errors — the same gate /api/validate shows.

    Runs used to start on any payload, so a model the validator already called
    broken (duplicate names, dangling bus references, …) solved into wrong
    results instead of stopping.
    """
    if unknown := unknown_choices(payload.options, payload.scenario, words_only=True):
        raise HTTPException(status_code=400, detail="The run was not started: " + " ".join([*unknown, *mode_problems(payload.model, payload.scenario, payload.options, unknown)]))
    if experimental := experimental_problem(payload.model, payload.options):
        raise HTTPException(status_code=400, detail="The run was not started: " + experimental)
    # With a number that cannot be read, the model alone is looked at; the checks below name the number with every other fault.
    unread = unknown_choices(payload.options, payload.scenario)
    report = validate_model(payload.model_copy(update={"options": {}}) if unread else payload)
    errors = [] if report.get("valid", True) else [str(e) for e in report.get("errors") or []]
    # WA4: the browser-only pre-run guards (empty window, DSL syntax, unresolved
    # carrier constraint), so a run from MCP/a script is stopped for the same reasons.
    from .options import guards as run_guards
    problems = run_guards.run_input_problems(payload.model, payload.scenario, payload.options, after=errors)
    problems += mode_problems(payload.model, payload.scenario, payload.options, [*errors, *problems], checked=True)
    if errors:
        raise HTTPException(
            status_code=400,
            detail=" ".join([f"The model has validation errors, so the run was not started: {'; '.join(errors)}", *problems]),
        )
    if problems:
        raise HTTPException(
            status_code=400,
            detail="The run was not started: " + " ".join(problems),
        )


refuse_invalid_model = _refuse_invalid_model
