"""``/api/session`` — the server-side working model (backend = source of truth).

The frontend imports a model once (``POST /api/session/model``) and thereafter
fetches only what it shows: a page of static rows (``GET .../sheet/{name}``) or a
windowed, downsampled time-series slice (``GET .../series/{name}``). This keeps
the browser a thin terminal — see :mod:`backend.app.core.session.session_store` for the store
itself.

Endpoints::

    POST   /api/session/model            -> meta (ingest a full model)
    GET    /api/session/meta             -> meta | {} (cheap "is anything loaded?")
    GET    /api/session/sheet/{name}     -> one page of rows
    GET    /api/session/series/{name}    -> windowed + downsampled series slice
    POST   /api/session/clear            -> {cleared: bool}
    GET    /api/session/app-state        -> {state: {key: value} | null}
    PUT    /api/session/app-state        -> {state: {key: value}} (every app setting of the project)
    GET    /api/session/run-settings     -> {settings: [{setting, value, unit, default, choices, description}]}
    PUT    /api/session/run-settings     -> the same, after writing {values: {setting: value}}

``session_id`` defaults to ``"default"`` (single-user, one machine). It is a
first-class parameter everywhere so a remote, multi-session deployment is a
config change, not a rewrite.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

from ..core.session import model_store
from ..core.session.payloads import SessionModelPayload
from ..model.project_file import dates

router = APIRouter(prefix="/api/session", tags=["session"])
#: ``GET /api/sessions`` - the sessions on this server (the browser's session picker, MCP ``list_sessions``).
sessions_router = APIRouter(tags=["session"])


@sessions_router.get("/api/backends")
def list_backends() -> dict[str, Any]:
    """Every Ragnarok backend running on this machine with its sessions, this one first.

    A host may run a second backend for an agent (another port, its own data folder); the browser lists them
    here and connects to any with ``?api=<apiBase>&session=<id>``. See ``backend/app/core/server/running_backends.py``.
    """
    from ..core.server import running_backends as backends_registry

    return {"backends": backends_registry.discover()}


class FolderBody(BaseModel):
    path: str = ""


class PortBody(BaseModel):
    port: int


def _folder_call(fn, *args):  # thin wrapper mapping FolderError to 400
    from ..core.server import running_backends as backends_registry

    try:
        return fn(*args)
    except backends_registry.FolderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@sessions_router.post("/api/backends/open-folder")
def open_folder(body: FolderBody) -> dict[str, Any]:
    """The backend working in a folder: the one already there, else a new one started on it (``apiBase``)."""
    from ..core.server import running_backends as backends_registry

    return _folder_call(backends_registry.open_folder, body.path)


@sessions_router.post("/api/backends/stop")
def stop_backend(body: PortBody) -> dict[str, Any]:
    """Shut down a backend opened from Ragnarok (never this one, nor one another host started)."""
    from ..core.server import running_backends as backends_registry

    return _folder_call(backends_registry.stop_backend, body.port)


class SessionFolderBody(BaseModel):
    sessionId: str
    path: str = ""


@sessions_router.get("/api/session-folders")
def get_session_folders() -> dict[str, Any]:
    """The working folder remembered for each session id on this machine."""
    from ..core.server import running_backends as backends_registry

    return {"folders": backends_registry.session_folders()}


@sessions_router.put("/api/session-folders")
def put_session_folder(body: SessionFolderBody) -> dict[str, Any]:
    """Remember a session's working folder (empty path forgets it); the backend for it is opened with it."""
    from ..core.server import running_backends as backends_registry

    folders = _folder_call(backends_registry.remember_session_folder, body.sessionId, body.path)
    opened = _folder_call(backends_registry.open_folder, body.path) if body.path.strip() else None
    return {"folders": folders, "opened": opened}


@sessions_router.post("/api/data-folder/pick")
def pick_data_folder(body: FolderBody) -> dict[str, Any]:
    """Open the system folder picker on this machine; ``{"path": null}`` when cancelled."""
    from ..core.server import running_backends as backends_registry

    return {"path": _folder_call(backends_registry.pick_folder, body.path)}


@sessions_router.get("/api/data-folder")
def get_data_folder() -> dict[str, Any]:
    """This backend's working folder and the one a plain start uses (``backend/.env``)."""
    from ..core.server import running_backends as backends_registry

    return backends_registry.default_folder()


@sessions_router.put("/api/data-folder")
def put_data_folder(body: FolderBody) -> dict[str, Any]:
    """Make a folder the working folder of the next plain start; an empty path restores ``backend/data``."""
    from ..core.server import running_backends as backends_registry

    return _folder_call(backends_registry.set_default_folder, body.path)


@sessions_router.get("/api/sessions")
def list_sessions() -> dict[str, Any]:
    """Every session on this server that holds a project, newest first (reading creates none)."""
    return {"sessions": model_store.list_sessions()}



class SheetPatch(BaseModel):
    """Body for ``PATCH /api/session/sheet/{name}`` — a batch of edit ops.

    Ops (applied in order): ``{op:"set",row,column,value}``,
    ``{op:"addRow",values,index?}``, ``{op:"deleteRows",rows:[...]}``.
    """

    ops: list[dict[str, Any]] = []
    sessionId: str = "default"


@router.post("/model")
def put_model(payload: SessionModelPayload) -> dict:
    """Ingest a full model into the session, replacing any current one.

    Returns the lightweight meta only — the frontend never re-receives the whole
    model it just sent.
    """
    try:
        return model_store.save_model(
            payload.sessionId,
            dates.read_model(payload.model, model_store.get_app_state(payload.sessionId)),
            filename=payload.filename,
            scenario_name=payload.scenarioName,
            legacy_origin=payload.origin == "legacy",
            discount_rate=payload.discountRate,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/model/static")
def merge_static(payload: SessionModelPayload) -> dict:
    """Merge the static sheets of ``model`` into the session, keeping series.

    The thin client calls this to sync its in-memory static edits before a run
    without clobbering the heavy time-series it doesn't hold.
    """
    meta = model_store.merge_static_model(payload.sessionId, payload.model)
    if meta is not None:
        return meta
    # No session yet (first load, or a run opened with no editor session). Seed it from this
    # model rather than failing the client's sync. A model with no network components (a fresh
    # editor holds only config sheets such as scenarios) is nothing to seed: answer the
    # empty-session shape ``{}`` and create nothing, so "is anything loaded?" stays false.
    from ..core.session.session_store import _COMPONENT_SHEETS

    if not any(isinstance(payload.model.get(sheet), list) and payload.model[sheet] for sheet in _COMPONENT_SHEETS):
        return {}
    try:
        return model_store.save_model(
            payload.sessionId,
            dates.read_model(payload.model, model_store.get_app_state(payload.sessionId)),
            filename=payload.filename,
            scenario_name=payload.scenarioName,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/meta")
def get_meta(session_id: str = Query("default", alias="session_id")) -> dict:
    """Return the session meta, or ``{}`` when no model is loaded.

    A loaded session's meta carries the journal's monotonic ``version`` so a
    client can cheaply detect out-of-band mutations — an agent editing the model
    is exactly that. The SSE stream is the push path; this is the poll/reconnect
    fallback. The empty-session shape stays ``{}``: "is anything loaded?" checks
    depend on it.
    """
    from ..core.journal import journal

    meta = model_store.get_meta(session_id)
    if meta is None:
        return {}
    out = {**meta, "version": journal.current_version(session_id)}
    migration = model_store.get_cost_basis_migration(session_id)
    if migration is not None:
        out["costBasisMigration"] = migration
    return out


class AppStatePayload(BaseModel):
    """Body for ``PUT /api/session/app-state``.

    ``state`` maps a setting key to its value, verbatim (the browser's ``localStorage`` strings).
    ``replace`` (default) stores exactly this set; ``replace=false`` merges these keys in, and a
    ``null`` value removes that key. ``source`` names the writer: anything but ``"browser"`` (an
    agent, a script) also tells open browsers to re-apply the project's settings.
    """

    state: dict[str, str | None]
    replace: bool = True
    sessionId: str = "default"
    source: str = "browser"


@router.get("/app-state")
def get_app_state(session_id: str = Query("default", alias="session_id")) -> dict:
    """Every app setting the project holds (``docs/project-file.md`` §5); ``state`` is ``null`` with no project."""
    return {"state": model_store.get_app_state(session_id)}


@router.put("/app-state")
def put_app_state(payload: AppStatePayload) -> dict:
    """Store the project's app settings (see :class:`AppStatePayload`). 409 when no project is loaded."""
    state = model_store.set_app_state(payload.sessionId, payload.state, replace=payload.replace)  # type: ignore[arg-type]
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    if payload.source != "browser":
        from ..core.events import events_bus

        events_bus.publish(payload.sessionId, "session.appState", {"keys": sorted(payload.state)})
    return {"state": state}


class RunSettingsPayload(BaseModel):
    """Body for ``PUT /api/session/run-settings``: ``values`` maps a setting (see ``GET``) to its value; ``null``
    leaves a setting as it is. ``reset`` lists settings to put back to blank or their default (the window to every
    snapshot). Open browsers re-apply the project's settings."""

    values: dict[str, Any] = {}
    reset: list[str] = []
    sessionId: str = "default"


def _run_settings_context(session_id: str) -> tuple[dict[str, str], dict[str, Any], float, str]:
    from ..core.settings import run_modes, run_settings

    state = model_store.get_app_state(session_id)
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    static = run_modes.session_model(session_id)
    meta = model_store.get_meta(session_id) or {}
    return state, static, run_settings.step_hours_of(static), str(meta.get("filename") or "")


@router.get("/run-settings")
def get_run_settings(session_id: str = Query("default", alias="session_id")) -> dict:
    """The project's run settings as one table (``docs/project-file.md`` §8): what the run uses when it is started,
    and the ``problems`` a run would refuse them for."""
    from ..core.settings import run_modes, run_settings

    state, static, _step, _name = _run_settings_context(session_id)
    return {"settings": run_settings.table(state, run_settings.snapshot_labels(static)), "sheet": run_settings.SHEET,
            "problems": run_modes.problems(*run_settings.payload_defaults(state), static)}


@router.get("/run-settings/problems")
def get_run_settings_problems(session_id: str = Query("default", alias="session_id")) -> dict:
    """The run modes of the project that a run would refuse, ``{problems: [{setting, reason}]}``. A project that is
    opened and a setting the screen saves are stored as they are; this says what is wrong with them."""
    from ..core.settings import run_modes

    return {"problems": run_modes.session_problems(session_id)}


@router.put("/run-settings")
def put_run_settings(payload: RunSettingsPayload) -> dict:
    """Write run settings into the project (validated; 400 names the valid input) and tell open browsers."""
    from ..core.events import events_bus
    from ..core.settings import run_settings

    state, static, step, name = _run_settings_context(payload.sessionId)
    labels = run_settings.snapshot_labels(static)
    new_state = run_settings.apply(state, payload.values, labels=labels, step_hours=step, filename=name or None, model=static,
                                   reset=payload.reset)
    model_store.set_app_state(payload.sessionId, new_state)
    if payload.values.get("backend") == "mago":
        from backend.mago import market_sheets

        market_sheets.ensure(payload.sessionId)
    events_bus.publish(payload.sessionId, "session.appState", {"keys": sorted({*payload.values, *payload.reset})})
    return {"settings": run_settings.table(new_state, labels), "sheet": run_settings.SHEET}


class MarketPayload(BaseModel):
    """Body for ``POST /api/session/market``."""

    sessionId: str = "default"


@router.post("/market")
def ensure_market(payload: MarketPayload) -> dict:
    """The project's market for the mago engine; a market sheet it lacks is written with assumed values first."""
    from backend.mago import market_sheets

    sheets = market_sheets.ensure(payload.sessionId)
    if sheets is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    return {"sheets": sheets}


@router.post("/migration/ack")
def acknowledge_migration(session_id: str = Query("default", alias="session_id")) -> dict:
    """The user has seen the cost-basis migration notice; stop returning it in the meta."""
    return {"acknowledged": model_store.acknowledge_cost_basis_migration(session_id)}


@router.get("/model/full")
def get_full_model(
    session_id: str = Query("default", alias="session_id"),
    static_only: bool = Query(False, alias="staticOnly"),
) -> dict:
    """Return the working model ``{sheet: rows}`` from the session.

    With ``staticOnly=true`` the heavy time-series sheets are omitted — that's
    what the thin client uses to rehydrate the editor on boot (it pages series
    on demand). Returns ``{model: null}`` when nothing is loaded.
    """
    return {"model": model_store.load_full_model(session_id, static_only=static_only)}


@router.get("/sheet/{name}")
def get_sheet(
    name: str,
    session_id: str = Query("default", alias="session_id"),
    offset: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=0),
) -> dict:
    """Return one page of a sheet's rows (static or series)."""
    page = model_store.get_sheet_page(session_id, name, offset=offset, limit=limit)
    if page is None:
        raise HTTPException(status_code=404, detail=f"Sheet {name!r} not found in session.")
    return page


@router.get("/sheet/{name}/distinct")
def get_sheet_distinct(
    name: str,
    column: str = Query(..., description="Column whose distinct non-empty values to return."),
    session_id: str = Query("default", alias="session_id"),
) -> dict:
    """Return the sorted distinct non-empty values of one column in a sheet.

    Backs Ragnarok's own unique-value features (Forge target pickers, grid column
    filters). Served by the store's native ``SELECT DISTINCT`` on the SQLite
    backend and a row-scan fallback on the legacy store, so the capability works
    regardless of ``RAGNAROK_STORE``. The model never travels to the browser.
    """
    values = model_store.distinct_values(session_id, name, column)
    if values is None:
        raise HTTPException(status_code=404, detail=f"Sheet {name!r} not found in session.")
    return {"sheet": name, "column": column, "values": values}


@router.get("/sheet/{name}/stats")
def get_sheet_stats(
    name: str,
    session_id: str = Query("default", alias="session_id"),
    columns: str | None = Query(None, description="Comma-separated columns; omit for all."),
) -> dict:
    """Per-column statistics for a sheet, computed server-side (X2).

    Numeric columns → count/nulls/min/max/mean/median/std/sum/quartiles + a
    histogram; categorical → distinct + top values. The full sheet is read from
    the store and crunched here, so the browser fetches only the summary — never
    thousands of rows. Backs the input-analysis KPIs.
    """
    from ..core.settings import limits
    from ..core.session.sheet_stats import column_statistics

    page = model_store.get_sheet_page(session_id, name, offset=0, limit=10_000_000)
    if page is None:
        raise HTTPException(status_code=404, detail=f"Sheet {name!r} not found in session.")
    cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
    stats = column_statistics(page.get("rows", []), cols, limits.of_session(session_id, "limitResultRows"))
    return {"sheet": name, "kind": page.get("kind"), **stats}


@router.get("/sheet/{name}/derive")
def derive_sheet_series(
    name: str,
    mode: str = Query(..., description="duration | daily_profile | grouped"),
    column: str | None = Query(None),
    columns: str | None = Query(None, description="Comma-separated columns (daily_profile)."),
    group_by: str | None = Query(None, alias="groupBy"),
    agg: str = Query("sum"),
    max_points: int = Query(800, alias="maxPoints", ge=1),
    session_id: str = Query("default", alias="session_id"),
) -> dict:
    """Analyser chart-series derived server-side (X2) — duration curve, daily
    profile, or grouped aggregate — so the browser renders instead of crunching
    the whole (possibly 8760-row) sheet."""
    from ..core.session import sheet_stats as analysis

    page = model_store.get_sheet_page(session_id, name, offset=0, limit=10_000_000)
    if page is None:
        raise HTTPException(status_code=404, detail=f"Sheet {name!r} not found in session.")
    rows = page.get("rows", [])
    index_col = "snapshot" if rows and "snapshot" in rows[0] else (list(rows[0].keys())[0] if rows else "")

    if mode == "duration":
        if not column:
            raise HTTPException(status_code=422, detail="duration mode needs 'column'.")
        return analysis.duration_curve(rows, column, max_points=max_points)
    if mode == "daily_profile":
        cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else (
            [column] if column else [c for c in page.get("columns", []) if c != index_col]
        )
        return analysis.daily_profile(rows, index_col, cols)
    if mode == "grouped":
        if not group_by or not column:
            raise HTTPException(status_code=422, detail="grouped mode needs 'groupBy' and 'column'.")
        return analysis.grouped_aggregate(rows, group_by, column, agg)
    raise HTTPException(status_code=422, detail=f"Unknown mode {mode!r}. Options: duration, daily_profile, grouped.")


@router.get("/series/{name}")
def get_series(
    name: str,
    session_id: str = Query("default", alias="session_id"),
    start: int = Query(0, ge=0),
    end: int | None = Query(None, ge=0),
    columns: str | None = Query(None, description="Comma-separated asset columns; omit for all."),
    max_points: int | None = Query(None, alias="maxPoints", ge=1),
    agg: str = Query("mean"),
) -> dict:
    """Return a windowed, downsampled slice of a time-series sheet."""
    cols = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
    window = model_store.get_series_window(
        session_id,
        name,
        start=start,
        end=end,
        columns=cols,
        max_points=max_points,
        agg=agg,  # type: ignore[arg-type]  (validated inside the store)
    )
    if window is None:
        raise HTTPException(
            status_code=404, detail=f"Time-series sheet {name!r} not found in session."
        )
    return window


@router.patch("/sheet/{name}")
def patch_sheet(name: str, payload: SheetPatch) -> dict:
    """Apply a batch of edits to a sheet (backend is the source of truth)."""
    result = model_store.patch_sheet(payload.sessionId, name, payload.ops)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Sheet {name!r} not found in session.")
    return result


class SeriesTransform(BaseModel):
    """Body for ``POST /api/session/series/{name}/transform`` (T1 bulk edit).

    ``op`` ∈ set | scale | offset | shift | interpolate | clip | grow. Params:
    ``value`` (set), ``factor`` (scale), ``delta`` (offset), ``shift`` +
    ``wrap`` (shift), ``minValue`` / ``maxValue`` (clip), ``growthPct`` (grow),
    and optional ``columns`` to restrict to a subset of assets. Operates
    server-side on the stored series.
    """

    op: str
    columns: list[str] | None = None
    value: float = 0.0
    factor: float = 1.0
    delta: float = 0.0
    shift: int = 0
    wrap: bool = True
    minValue: float | None = None
    maxValue: float | None = None
    growthPct: float = 0.0
    sessionId: str = "default"


@router.post("/series/{name}/transform")
def transform_series(name: str, payload: SeriesTransform) -> dict:
    """Apply a bulk transform (scale/shift/interpolate/…) to a series sheet."""
    params = {
        "columns": payload.columns, "value": payload.value,
        "factor": payload.factor, "delta": payload.delta,
        "shift": payload.shift, "wrap": payload.wrap,
        "minValue": payload.minValue, "maxValue": payload.maxValue,
        "growthPct": payload.growthPct,
    }
    try:
        result = model_store.transform_series(payload.sessionId, name, payload.op, params)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail=f"Time-series sheet {name!r} not found in session.")
    return result


class SnapshotRetarget(BaseModel):
    """Body for ``POST /api/session/snapshots/retarget`` (T1).

    Regenerate the snapshot index over ``[start, end]`` at ``stepHours`` and
    reindex every temporal sheet onto it (``fill``: ``tile`` = cycle the source to
    fill a longer window, ``pad`` = repeat the last value).
    """

    start: str
    end: str
    stepHours: float = 1.0
    fill: str = "tile"
    sessionId: str = "default"


@router.post("/snapshots/retarget")
def retarget_snapshots(payload: SnapshotRetarget) -> dict:
    """Retarget the session's snapshot window and reindex all temporal sheets."""
    from ..core.session import timeseries  # local import: keeps the module's import graph light

    model = model_store.load_full_model(payload.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    try:
        new_snaps = timeseries.generate_snapshots(payload.start, payload.end, payload.stepHours)
    except Exception as exc:  # noqa: BLE001 — bad dates → 400, not 500
        raise HTTPException(status_code=400, detail=f"Invalid window: {exc}") from exc
    if not new_snaps:
        raise HTTPException(status_code=400, detail="The window produced no snapshots (check start/end/step).")

    retargeted: list[str] = []
    for sheet, rows in list(model.items()):
        if not model_store.is_series_sheet(sheet, rows):
            continue
        index_col = timeseries.series_index_col(list(rows[0].keys()) if rows else ["snapshot"])
        model[sheet] = timeseries.retarget_rows(rows, index_col, new_snaps, payload.fill)
        retargeted.append(sheet)
    model["snapshots"] = [{"snapshot": s} for s in new_snaps]

    model_store.resave_model(payload.sessionId, model)
    return {"snapshots": len(new_snaps), "retargeted": retargeted}


class SnapshotForecast(BaseModel):
    """Body for ``POST /api/session/snapshots/forecast`` (T1 multi-year).

    Project the demand series to a future year. ``cagr`` / ``linear`` apply a
    user growth ``%`` to the current series (whole window shifted forward).
    ``regression`` / ``arima`` / ``prophet`` instead FIT the demand trend on the
    series' annual totals (needs ≥3 years of history), project the ``from_year``
    window forward to ``to_year``, and scale it by the fitted factor.
    Availability sheets (p_max_pu) are re-dated but never grown.
    """

    fromYear: int
    toYear: int
    growthPct: float = 0.0
    method: str = "cagr"  # cagr | linear | regression | arima | prophet
    growSheets: list[str] | None = None  # default: demand (loads-p_set)
    sessionId: str = "default"


class DriverForecast(BaseModel):
    """Body for ``POST /api/session/snapshots/driver-forecast`` (I3).

    Unlike T1's forecast (uniform scale, same shape), this derives a NEW hourly
    shape from drivers: macro growth (population + GDP × elasticity) scales the
    base profile, and electrified heat / EV charging add load following their
    own seasonal/diurnal templates. Applied to the demand sheet(s); every other
    series is re-dated to the target year unchanged.
    """

    fromYear: int
    toYear: int
    popGrowthPct: float = 0.0
    gdpGrowthPct: float = 0.0
    gdpElasticity: float = 0.5
    heatAddedGWh: float = 0.0
    evAddedGWh: float = 0.0
    snapshotWeight: float = 1.0
    growSheets: list[str] | None = None  # default: loads-p_set
    sessionId: str = "default"


def _row_hours(model: dict, requested: float) -> float:
    """Hours one snapshot row represents: the workbook's own weighting (the snapshots sheet), else 1 h.

    The request's ``snapshotWeight`` was the run-time stride; there is none any more, so it is only used when the sheet
    carries no weighting and the request asks for more than the default (an old client).
    """
    from ...pypsa.utils.weightings import median_weighting_hours

    authored = median_weighting_hours(model.get("snapshots"))
    if authored:
        return authored
    return requested if requested and requested > 0 else 1.0


class EvDemand(BaseModel):
    """Body for ``POST /api/session/snapshots/ev-demand`` (M4, minimal cut).

    Reshape per-region demand from an EV fleet's movement: home-charging energy
    lands overnight on each region's home share; workplace charging lands on
    office hours at the work shares — the energy follows the fleet's location
    by time of day (the region-to-region shift, without new components).
    """

    fleetSize: float
    kwhPerVehicleDay: float = 7.0
    homeChargingShare: float = 0.7
    homeShares: dict[str, float] | None = None
    workShares: dict[str, float] | None = None
    snapshotWeight: float = 1.0
    sheet: str = "loads-p_set"
    sessionId: str = "default"


@router.post("/snapshots/ev-demand")
def ev_demand_snapshots(payload: EvDemand) -> dict:
    """Apply the EV-fleet demand reshaping to the demand series (M4)."""
    from ..model.demand_forecast import ev_movement as ev_demand

    model = model_store.load_full_model(payload.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    rows = model.get(payload.sheet)
    if not rows:
        raise HTTPException(status_code=400, detail=f"No {payload.sheet!r} series in the model.")
    new_rows, meta = ev_demand.ev_demand_adjustment(
        rows,
        fleet_size=payload.fleetSize,
        kwh_per_vehicle_day=payload.kwhPerVehicleDay,
        home_charging_share=payload.homeChargingShare,
        home_shares=payload.homeShares,
        work_shares=payload.workShares,
        snapshot_weight=_row_hours(model, payload.snapshotWeight),
    )
    model[payload.sheet] = new_rows
    model_store.resave_model(payload.sessionId, model)
    return {"rows": len(new_rows), **meta}


@router.post("/snapshots/driver-forecast")
def driver_forecast_snapshots(payload: DriverForecast) -> dict:
    """Driver-based demand forecast (I3) — evolve the demand SHAPE, not just level."""
    from ..model.demand_forecast import drivers as demand_drivers
    from ..core.session import timeseries

    model = model_store.load_full_model(payload.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    delta = int(payload.toYear) - int(payload.fromYear)
    grow = set(payload.growSheets or ["loads-p_set"])
    if not any(model.get(s) for s in grow):
        raise HTTPException(
            status_code=400,
            detail=f"No demand series to forecast ({', '.join(sorted(grow))} not in the model).",
        )

    meta: dict = {}
    new_snaps: list[str] = []
    for sheet, rows in list(model.items()):
        if not model_store.is_series_sheet(sheet, rows) or not rows:
            continue
        if sheet in grow:
            new_rows, meta = demand_drivers.driver_demand_forecast(
                rows,
                from_year=int(payload.fromYear),
                to_year=int(payload.toYear),
                pop_growth_pct=payload.popGrowthPct,
                gdp_growth_pct=payload.gdpGrowthPct,
                gdp_elasticity=payload.gdpElasticity,
                heat_added_gwh=payload.heatAddedGWh,
                ev_added_gwh=payload.evAddedGWh,
                snapshot_weight=_row_hours(model, payload.snapshotWeight),
            )
        else:
            # Non-demand series (availability, prices) are re-dated, never grown.
            index_col = timeseries.series_index_col(list(rows[0].keys()))
            new_rows = [
                {k: (timeseries.shift_snapshot_year(str(v), delta) if k == index_col else v)
                 for k, v in r.items()}
                for r in rows
            ]
        model[sheet] = new_rows
        if sheet in grow and new_rows:
            idx = timeseries.series_index_col(list(new_rows[0].keys()))
            new_snaps = [str(r.get(idx)) for r in new_rows]

    if new_snaps:
        model["snapshots"] = [{"snapshot": s} for s in new_snaps]
    model_store.resave_model(payload.sessionId, model)
    return {"snapshots": len(new_snaps), **meta}


@router.post("/snapshots/forecast")
def forecast_snapshots(payload: SnapshotForecast) -> dict:
    """Project the session's series to ``toYear`` with demand growth (T1(b))."""
    from ..core.session import timeseries

    model = model_store.load_full_model(payload.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    from_year, to_year = int(payload.fromYear), int(payload.toYear)
    delta = to_year - from_year
    grow = set(payload.growSheets or ["loads-p_set"])
    method = payload.method if payload.method in ("cagr", "linear", *timeseries.STAT_METHODS) else "cagr"

    note = ""
    fit_window = method in timeseries.STAT_METHODS
    if fit_window:
        grow_present = {s: model[s] for s in grow if model.get(s)}
        if not grow_present:
            raise HTTPException(status_code=400,
                                detail=f"No demand series to fit ({', '.join(sorted(grow))} not in the model).")
        try:
            factor, note = timeseries.estimate_growth_factor(grow_present, from_year, to_year, method)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        factor = timeseries.growth_factor(payload.growthPct, delta, method)

    grown: list[str] = []
    for sheet, rows in list(model.items()):
        if not model_store.is_series_sheet(sheet, rows) or not rows:
            continue
        index_col = timeseries.series_index_col(list(rows[0].keys()))
        scale = factor if sheet in grow else 1.0
        # Statistical methods project only the from_year window; cagr/linear shift
        # the whole current series forward.
        src = rows
        if fit_window:
            base = [r for r in rows if timeseries.year_of(r.get(index_col)) == from_year]
            src = base or rows
        new_rows: list[dict[str, Any]] = []
        for r in src:
            nr: dict[str, Any] = {}
            for k, v in r.items():
                if k == index_col:
                    nr[k] = timeseries.shift_snapshot_year(str(v), delta)
                elif scale != 1.0 and isinstance(v, (int, float)) and not isinstance(v, bool):
                    nr[k] = v * scale
                else:
                    nr[k] = v
            new_rows.append(nr)
        model[sheet] = new_rows
        if scale != 1.0:
            grown.append(sheet)

    snaps = model.get("snapshots") or []
    kept = [s for s in snaps if not fit_window or timeseries.year_of(s.get("snapshot")) == from_year] or snaps
    model["snapshots"] = [
        {**s, "snapshot": timeseries.shift_snapshot_year(str(s.get("snapshot")), delta)} for s in kept
    ]

    model_store.resave_model(payload.sessionId, model)
    return {"toYear": to_year, "growthFactor": round(factor, 4), "grown": grown, "method": method, "note": note}


@router.post("/clear")
def clear_session(session_id: str = Query("default", alias="session_id")) -> dict:
    """Clear the session's working model (settings are a separate frontend concern)."""
    return {"cleared": model_store.clear(session_id)}


# -- Frontend plug-ins of the project (core/extensions/frontend_plugins.py) --------


def _project_state(session_id: str) -> dict[str, str]:
    state = model_store.get_app_state(session_id)
    if state is None:
        raise HTTPException(status_code=409, detail="No project is loaded in this session; load or build a model first.")
    return state


def _store_frontend_plugins(session_id: str, value: str) -> None:
    from ..core.events import events_bus
    from ..core.extensions import frontend_plugins

    model_store.set_app_state(session_id, {frontend_plugins.KEY: value}, replace=False)
    events_bus.publish(session_id, "session.appState", {"keys": [frontend_plugins.KEY]})


@router.get("/frontend-plugins")
def list_frontend_plugins(session_id: str = Query("default", alias="session_id"), plugin_id: str | None = None) -> dict:
    """The project's browser plug-ins without their code; with ``plugin_id`` that one package whole."""
    from ..core.extensions import frontend_plugins

    packages = frontend_plugins.installed(_project_state(session_id))
    if plugin_id is None:
        return {"plugins": [frontend_plugins.summary(p) for p in packages]}
    package = next((p for p in packages if p["id"] == plugin_id), None)
    if package is None:
        raise HTTPException(status_code=404, detail=f"This project has no frontend plug-in {plugin_id!r}.")
    return {"plugin": package}


@router.post("/frontend-plugins")
async def install_frontend_plugin(
    file: UploadFile = File(...), session_id: str = Query("default", alias="session_id"), dry_run: bool = False
) -> dict:
    """Add a browser plug-in ``.zip`` to the project, or replace the one with its id; ``dry_run`` only reports it.
    No plug-in code runs here, and a browser asks the person before it runs one that was added this way."""
    from ..core.extensions import frontend_plugins
    from .plugins import read_upload

    package = frontend_plugins.parse_package(await read_upload(file, "Plugin .zip"))
    state = _project_state(session_id)
    before = next((p for p in frontend_plugins.installed(state) if p["id"] == package["id"]), None)
    if not dry_run:
        _store_frontend_plugins(session_id, frontend_plugins.with_package(state, package))
    return {"plugin": frontend_plugins.summary(package), "replaces": frontend_plugins.summary(before) if before else None,
            "installed": not dry_run}


@router.delete("/frontend-plugins/{plugin_id}")
def uninstall_frontend_plugin(plugin_id: str, session_id: str = Query("default", alias="session_id")) -> dict:
    """Remove a browser plug-in from the project. Its settings stay, as when it is removed on the screen."""
    from ..core.extensions import frontend_plugins

    _store_frontend_plugins(session_id, frontend_plugins.without_package(_project_state(session_id), plugin_id))
    return {"id": plugin_id, "removed": True}
