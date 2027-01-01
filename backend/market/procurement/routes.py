"""Procurement: the tables of a buyer.

* ``GET  /api/procurement/tables`` - sites, offers, targets, programs, tariffs (with the price by hour) and series, and what is wrong; ``check=true`` also reads them on the snapshots of a run
* ``POST /api/procurement/site`` - make a site: its bus, its load and its row
* ``POST /api/procurement/heat`` - give a site its heat demand and its present boiler
* ``POST /api/procurement/rows`` - set or delete rows of a table
* ``POST /api/procurement/series`` - set or delete a series of prices or output
* ``GET  /api/procurement/compare`` - stored runs of a site side by side
* ``POST /api/procurement/loop`` - write the price loop (grid and site in turns) into the Flow of the project; ``POST /api/flow/run`` runs it
* ``GET  /api/procurement/loop`` - its passes, and how it ended

A run with ``options.procurementConfig.enabled`` solves the site; its result is the block ``procurement``.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import edit, figures, loop, resolve, site
from .hooks import is_on
from .tables import COLUMNS, SERIES

model_store = use("session.model_store")
load_system_defaults = use("project_settings.load_system_defaults")
run_settings = use("scenarios.run_settings")
run_store = use("history.run_store")
register_options = use("options.register_options")
RunOption = use("options.RunOption")
run_currency = use("utils.currency")

router = APIRouter(tags=["procurement"])

_GRID = "options.procurementGridConfig"
_READER = "backend/market/procurement/grid.py"
register_options([
    RunOption(_GRID, "object", "The grid side of the price loop of Procurement: the whole model with each site of RAGNAROK_BuySites as one load at its meter. Result key procurementGrid. "
              "The Flow of POST /api/procurement/loop sets it.", None, reader=_READER, source="api", group="procurementGridConfig"),
    *(RunOption(f"{_GRID}.{name}", kind, said, None, unit, reader=_READER, source="api", group="procurementGridConfig") for name, kind, unit, said in (
        ("enabled", "boolean", None, "Solve the grid with the sites as loads. Not with procurementConfig.enabled."),
        ("siteRun", "string", None, "A stored run of the site at the price of a grid run: the load is what it drew. Blank = the present load of the site."),
        ("beforeRun", "string", None, "The grid run before this one, for the change of the price and for damping."),
        ("damping", "number", "-", "Share of the way from the load of beforeRun to the new draw: load = before + damping x (draw - before). Above 0, at most 1. Blank = 1."),
        ("applied", "object", None, "Filled in by the backend at submit time (how the sites were put in as loads); do not send."),
    )),
])


def _model(session_id: str, whole: bool = False) -> dict[str, Any]:
    model = model_store.load_full_model(session_id, static_only=not whole)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    if not whole:  # the series of the module are few and short; those of the model are not read for a table
        page = model_store.get_sheet_page(session_id, SERIES, 0, 10_000_000)
        model[SERIES] = [dict(r) for r in (page or {}).get("rows") or [] if isinstance(r, dict)]
    return model


def _bad(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/api/procurement/tables")
def procurement_tables(session_id: str = "default", check: bool = False) -> dict[str, Any]:
    """The tables and their problems. ``check``: as a run would read them, with the site taken out of the model and the window of the project's run."""
    model = _model(session_id, whole=check)
    _, options = run_settings.complete(model_store.get_app_state(session_id), None, None)
    out = {**edit.summary(model), "enabled": is_on(options), "columns": {table: COLUMNS[sheet] for table, sheet in edit.TABLES.items()}}
    if check:
        out["check"] = {"ready": True, "problems": [], "notes": []}
        try:
            cut, notes = site.take_out(model)
            resolve.for_run(cut, options)
            out["check"]["notes"] = notes
        except ValueError as exc:
            out["check"] |= {"ready": False, "problems": [str(exc)]}
    return out


class NewSite(BaseModel):
    """A site. Give its load once: ``load_mw``, ``load_series`` or ``yearly_mwh``; with ``buses`` of the model the load may stay blank."""

    sessionId: str = "default"
    site: str
    buses: str = ""
    load_mw: float | None = None
    load_series: list[float] | None = None
    yearly_mwh: float | None = None
    load_shape: str = ""
    market_price: float | str | None = None
    price_run: str | None = None
    price_bus: str | None = None
    export_price: float | str | None = None
    gas_bus: str | None = None
    gas_market_price: float | str | None = None


@router.post("/api/procurement/site")
def procurement_site(body: NewSite) -> dict[str, Any]:
    return _made(body, site.make)


class NewHeat(BaseModel):
    """Heat of a site. Give it once: ``mw``, ``series`` or ``yearly_mwh``, as ``use`` says."""

    sessionId: str = "default"
    site: str
    use: str = site.HEAT  # heat | gas
    mw: float | None = None
    series: list[float] | None = None
    yearly_mwh: float | None = None
    shape: str = ""
    boiler_efficiency: float | None = None
    boiler_mw: float | None = None


@router.post("/api/procurement/heat")
def procurement_heat(body: NewHeat) -> dict[str, Any]:
    return _made(body, site.add_heat)


def _made(body: NewSite | NewHeat, make: Callable[..., Any]) -> dict[str, Any]:
    """Write the rows that ``make`` gives for a body."""
    model = _model(body.sessionId, whole=True)
    hours = float(load_system_defaults().get("simulation", {}).get("hours_in_year", 8760.0))
    try:
        static, moving = make(model, hours_in_year=hours, **body.model_dump(exclude={"sessionId"}))
        problems = [p.text for p in resolve.read({**model, **static}).problems]
    except ValueError as exc:
        raise _bad(exc) from exc
    if moving:
        model_store.merge_series_sheets(body.sessionId, moving)
    model_store.merge_static_model(body.sessionId, static)
    return {"site": body.site.strip(), "written": {sheet: len(rows) for sheet, rows in {**static, **moving}.items()}, "problems": problems}


class Rows(BaseModel):
    sessionId: str = "default"
    table: str  # sites | offers | tariffs | targets | programs | risk | scenarios
    rows: list[dict[str, Any]]
    #: The given rows are the whole table.
    replace: bool = False


@router.post("/api/procurement/rows")
def procurement_rows(body: Rows) -> dict[str, Any]:
    model = _model(body.sessionId)
    try:
        sheet, rows, problems = edit.set_rows(model, body.table, body.rows, body.replace)
    except ValueError as exc:
        raise _bad(exc) from exc
    model_store.merge_static_model(body.sessionId, {sheet: rows})
    return {"table": body.table, "sheet": sheet, "rows": rows, "problems": [p.text for p in problems]}


class OneSeries(BaseModel):
    sessionId: str = "default"
    name: str
    values: list[Any] | None = None  # one for each snapshot, in their order
    points: list[dict[str, Any]] | None = None  # or [{snapshot, value}]
    remove: bool = False


@router.post("/api/procurement/series")
def procurement_series(body: OneSeries) -> dict[str, Any]:
    model = _model(body.sessionId)
    try:
        rows = edit.remove_series(model, body.name) if body.remove else edit.set_series(model, body.name, body.values, body.points)
    except ValueError as exc:
        raise _bad(exc) from exc
    model_store.merge_series_sheets(body.sessionId, {SERIES: rows})
    return {"sheet": SERIES, "series": edit.series_summary({SERIES: rows})}


@router.get("/api/procurement/compare")
def procurement_compare(runs: str) -> dict[str, Any]:
    """Cases side by side. ``runs``: names of stored runs, separated by a comma; the first is what the others are compared with."""
    names = list(dict.fromkeys(n.strip() for n in runs.split(",") if n.strip()))
    if len(names) < 2:
        raise HTTPException(status_code=400, detail="Give at least 2 runs.")
    try:
        return figures.compare([case_of(n) for n in names])
    except ValueError as exc:
        raise _bad(exc) from exc


class PriceLoop(BaseModel):
    """The stop rule of the loop. ``tolerance``: largest change of price and draw, a share of their size [-]; ``damping``: share of the way to the new draw that a pass goes [-], blank = all of it."""

    sessionId: str = "default"
    tolerance: float | None = None
    maxIterations: int | None = None
    damping: float | None = None


@router.post("/api/procurement/loop")
def procurement_set_loop(body: PriceLoop) -> dict[str, Any]:
    """Write the loop into the Flow of the project, beside its other boxes. Nothing is solved."""
    _model(body.sessionId)
    try:
        loop.set_up(body.sessionId, tolerance=body.tolerance, most=body.maxIterations, damping=body.damping)
        return loop.read(body.sessionId)
    except ValueError as exc:
        raise _bad(exc) from exc


@router.get("/api/procurement/loop")
def procurement_loop(session_id: str = "default") -> dict[str, Any]:
    """The passes of the loop: price, draw, cost and change of each, and how it ended."""
    try:
        return loop.read(session_id)
    except ValueError as exc:
        raise _bad(exc) from exc


def case_of(name: str) -> dict[str, Any]:
    """A stored run as a case of :func:`.figures.compare`. Raises ``ValueError`` when it is not there."""
    found = run_store.get_run_analytics(name) if run_store.run_exists(name) else None
    if found is None:
        raise ValueError(f"There is no stored run {name!r}.")
    return {"run": name, "label": found.get("label") or name, "currency": run_currency.of_run(found.get("options")), "procurement": (found.get("result") or {}).get("procurement")}
