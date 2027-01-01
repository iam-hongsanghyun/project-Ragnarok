"""A project as a workbook or a package: ``/api/export/project``, ``/api/export/workbook``, ``/api/import/project/load`` and
``/api/import/project``. The project file itself (``project.db``) is in :mod:`.routes`."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import Response

from backend.app.hook_registry.table import use
from backend.app.session.payloads import ExportProjectPayload

project_currency = use("project_settings.currency")
submit = use("queue.submit")
run_store = use("history.run_store")
_bundle_has_results = use("history._bundle_has_results")
_content_hash = use("history._content_hash")
_store_bundle_as_run = use("history._store_bundle_as_run")
_XLSX_MEDIA_TYPE = use("history._XLSX_MEDIA_TYPE")
_ZIP_MEDIA_TYPE = use("history._ZIP_MEDIA_TYPE")

router = APIRouter()


def _with_currency(payload: ExportProjectPayload) -> dict[str, Any]:
    """The options of the export with the currency of the session's project."""
    if not payload.sessionId:
        return payload.options or {}
    return project_currency.into_options(payload.options, project_currency.of_project(payload.sessionId))


@router.post("/api/export/project")
def export_project(payload: ExportProjectPayload) -> Response:
    """Build a Ragnarok Project package (.zip of canonical JSON + readable xlsx).

    For an *unsaved* live model with no stored run. The frontend POSTs
    ``{model, result, scenario, options, sessionId, conversation?}``; the server re-attaches the
    session's time-series sheets (the browser holds none), packs the lot into a
    lossless project zip (re-importable) and streams it back. (Stored runs use
    the richer ``GET /api/runs/{name}/package``, which has the full bundle.)
    """
    from . import workbook as project_workbook

    try:
        bundle = {
            "model": submit.model_to_export(submit._model_with_session_series(payload.model, payload.sessionId)),
            "scenario": payload.scenario or {},
            "options": _with_currency(payload),
            "result": payload.result or {},
        }
        meta = run_store.build_run_meta("ragnarok_project", bundle)
        data = project_workbook.bundle_to_package(
            bundle, "ragnarok_project", meta=meta, conversation=payload.conversation,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Project export failed: {exc}") from exc
    return Response(
        content=data,
        media_type=_ZIP_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="ragnarok_project.zip"'},
    )


@router.post("/api/export/workbook")
def export_workbook(payload: ExportProjectPayload) -> Response:
    """Build the INPUT workbook (.xlsx) for Save / Save As — server-side.

    Same reason the project zip is built here: the browser holds only the static
    sheets, so a client-side SheetJS build would write a workbook with every
    time-series sheet missing. The session supplies the series and
    ``bundle_to_workbook`` writes the input sheets plus the Ragnarok config
    sheets, with no result sheets.
    """
    from . import workbook as project_workbook

    try:
        bundle = {
            "model": submit.model_to_export(submit._model_with_session_series(payload.model, payload.sessionId)),
            "scenario": payload.scenario or {},
            "options": _with_currency(payload),
            "result": {},
        }
        data = project_workbook.bundle_to_workbook(bundle, include_result=False)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Workbook export failed: {exc}") from exc
    return Response(
        content=data,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="ragnarok_case.xlsx"'},
    )


@router.post("/api/import/project/load")
async def import_project_load(file: UploadFile) -> dict[str, Any]:
    """Parse an uploaded project file; store its results as a run; return the model side.

    Importing a project opens a file: the browser loads the returned model,
    scenario and options into the editor. When the file carries SOLVED RESULTS they
    are stored as a run (see :func:`_store_bundle_as_run`) and ``runName`` names it:
    the browser then reads every result from the run routes. Design choice for
    results with no run behind them: a stored run rather than a stateless
    "derive this upload" endpoint, because (a) one code path serves solved and
    imported results - KPIs, companies, assets, metrics, period views, statistics,
    comparison, exports and the Bifrost / MCP tools all take a run name, (b) the
    upload is parsed and derived once instead of on every request, (c) the result
    survives a refresh, appears in History and can be compared, and (d) the
    browser holds no raw output series, so it cannot (and does not) compute a
    metric. The cost is one History entry per imported results file.

    An inputs-only file stores nothing (``runName`` is ``null``, ``result`` is ``{}``).
    Accepts a Ragnarok Project ``.zip`` (canonical JSON + readable xlsx) or a bare
    ``.xlsx``; returns ``{model, scenario, options, result, runName, conversation,
    filename, notes}``. ``notes`` names the sheets that were not read into the model. ``result`` is ``{}`` whenever ``runName`` is set (read the run).
    """
    from . import workbook as project_workbook

    raw = await file.read()
    filename = file.filename or "imported_project.zip"

    def _parse_and_store() -> tuple[dict[str, Any], dict[str, Any] | None]:
        bundle = project_workbook.import_bundle_from_upload(raw, filename)
        if not any(rows for name, rows in (bundle.get("model") or {}).items() if name not in ("snapshots", "network")):
            raise ValueError(" ".join([f"{filename} holds no component rows.", *(bundle.get("notes") or [])]))
        meta = (
            _store_bundle_as_run(bundle, filename, content_hash=_content_hash(raw))
            if _bundle_has_results(bundle) else None
        )
        return bundle, meta

    # Parsing the workbook is heavy, synchronous CPU work - run it off the event
    # loop so a large import never blocks other requests (incl. the boot poll).
    try:
        bundle, meta = await asyncio.to_thread(_parse_and_store)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Project import failed: {exc}") from exc

    options = bundle.get("options") or {}
    options.setdefault("filename", filename)
    stored = meta is not None
    model = bundle.get("model") or {}
    migration: dict[str, Any] | None = None
    scenario_in = bundle.get("scenario") or {}
    _cb = use("network_engine.cost_basis")

    # An inputs-only project written before the cost basis was stamped: its capital_cost is an OVERNIGHT price.
    # Migrate it once, here, at the project's own discount rate (the browser then loads an already-converted,
    # stamped model and shows the report). A zip package, or an xlsx with the Ragnarok settings sheet, is a
    # Ragnarok project; a plain PyPSA workbook is not routed through here.
    if (
        not stored and model
        and (_cb.build_version_of(model, options) or 0) < _cb.CURRENT_SCHEMA_VERSION
        and (filename.lower().endswith(".zip") or scenario_in.get("discountRate") is not None
             or (_cb.build_version_of(model, options) or 0) >= _cb.COST_SCHEMA_VERSION)
    ):
        rate = scenario_in.get("discountRate")
        model, report = _cb.migrate_cost_basis(
            model, discount_rate=float(rate) if isinstance(rate, (int, float)) else None
        )
        if report.noteworthy:
            migration = report.as_dict()
    return {
        "costBasisMigration": migration,
        "model": model,
        "scenario": bundle.get("scenario") or {},
        "options": options,
        "result": {} if stored else (bundle.get("result") or {}),
        "runName": meta.get("name") if meta else None,
        # The package's Bifrost chat sidecar (``<stem>.conversation.json``), or None.
        "conversation": bundle.get("conversation"),
        "filename": filename,
        "notes": bundle.get("notes") or [],
    }


@router.post("/api/import/project")
async def import_project(file: UploadFile) -> dict[str, Any]:
    """Parse an uploaded project file into a run bundle and store it in History.

    The explicit-persist variant: it converts the upload to the canonical
    bundle (verbatim from the package JSON when present) and persists it with
    ``run_store.store_run``, so the imported project becomes a History entry
    openable with full analytics like any solved run. Returns the new run's meta
    (its ``name`` lets the frontend open it immediately).

    The default "Import Project" button uses :func:`import_project_load`
    instead — opening a file should NOT create a History entry. This endpoint
    remains for API clients that *want* the imported project persisted.
    """
    from . import workbook as project_workbook

    raw = await file.read()
    filename = file.filename or "imported_project.zip"

    def _parse_and_store() -> tuple[dict[str, Any] | None, list[str]]:
        bundle = project_workbook.import_bundle_from_upload(raw, filename)
        return run_store.store_run(
            bundle.get("model") or {},
            bundle.get("scenario") or {},
            bundle.get("options") or {},
            bundle.get("result") or {},
            origin="xlsx_import",
        ), bundle.get("notes") or []

    # Parsing the workbook and (re)building the stored xlsx are heavy, synchronous
    # CPU work. Run them in a worker thread so they never block the event loop —
    # otherwise a large import freezes EVERY request, including the boot screen's
    # /api/status poll (which is why a mid-import browser reload hung on startup).
    try:
        meta, notes = await asyncio.to_thread(_parse_and_store)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Project import failed: {exc}") from exc
    if meta is None:
        raise HTTPException(status_code=500, detail="Imported project could not be stored.")
    return {"meta": meta, "name": meta.get("name"), "notes": notes}
