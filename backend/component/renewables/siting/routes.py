"""``/api/siting``: upload a renewable potential, state how it is shared, see the plants, add them to the model and take them out again."""
from __future__ import annotations

import io
import json
import math
from typing import Annotated, Any

import numpy as np
import pandas as pd
import shapely
from fastapi import APIRouter, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from . import entry, potential, store, weather
from .plan import EXPANSION, Plan, Result, compute, find_series, locate
from .potential import Places, PotentialError
from .screening import datasets as ds
from .sheets import Model

journal = use("journal.journal")
model_store = use("session.model_store")
limits = use("project_settings.limits")
run_settings = use("scenarios.run_settings")

router = APIRouter(prefix="/api/siting", tags=["siting"])

Session = Annotated[str, Query(description="Session whose project is meant.")]
#: Corners of the outlines on the map are rounded to this many digits (about 1 m).
_MAP_DIGITS = 5


def _clean(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    if isinstance(x, np.integer):
        return int(x)
    return x if x is None or isinstance(x, (str, int, bool)) else str(x)


def _answer(fn: Any, *args: Any, **kw: Any) -> Any:
    """The result of ``fn``; what a user can put right becomes a 422, what is not there a 404."""
    try:
        return fn(*args, **kw)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _bytes(file: UploadFile, session: str) -> bytes:
    data = file.file.read()
    cap = limits.of_session(session, "limitUploadMb")
    if cap is not None and len(data) > cap * 1e6:
        raise HTTPException(413, f"File is {len(data) / 1e6:.1f} MB; {limits.name_of('limitUploadMb')} is {cap} MB.")
    return data


def _chosen(files: list[UploadFile], session: str) -> list[tuple[str, Any]]:
    """The uploaded files as streams: a large raster never lies in memory."""
    cap, size = limits.of_session(session, "limitUploadMb"), sum(f.size or 0 for f in files)
    if cap is not None and size > cap * 1e6:
        raise HTTPException(413, f"The upload is {size / 1e6:.1f} MB; {limits.name_of('limitUploadMb')} is {cap} MB.")
    return [(f.filename or "", f.file) for f in files]


def _plan(session: str, potential_id: str, given: Plan | None) -> Plan:
    return given or store.stored_plan(session, potential_id) or store.first_plan(session, potential_id)


# ── the potentials ─────────────────────────────────────────────────────────────


def _described(session: str, potential_id: str, plan: Plan | None = None) -> dict[str, Any]:
    """What the screen needs to let the user map the columns."""
    meta, plan = store.get(session, potential_id), _plan(session, potential_id, plan)
    out = {**meta, "columns": [], "rows": 0, "sample": [], "crs": "", "error": "", "kind": "map", "raster": None, "plan": plan.model_dump(by_alias=True)}
    out["weather"] = {k: v for k, v in (meta.get("weather") or {}).items() if k != "places"} or None
    out["availability"] = meta.get("availability")
    try:
        found = store.source(session, potential_id, plan.mapping)
    except PotentialError as exc:
        return out | {"error": str(exc)}
    if found.raster is not None:
        r = found.raster
        return out | {"kind": "raster", "crs": found.crs, "layer": found.layer, "points": False, "proposal": {},
                      "raster": {"width": r.width, "height": r.height, "bands": list(r.bands), "others": [{"name": n, "bands": store.bands(a, r.stamp)} for n, a in r.others]}}
    return out | {"kind": "points" if found.shapes is None and not (found.layers and not found.layer) else "map", "columns": found.columns, "rows": len(found.table), "sample": found.table.head(5).to_dict("records"), "crs": found.crs, "layer": found.layer,
                  "points": found.shapes is None, "proposal": potential.propose(found.columns)}


@router.get("/potentials")
def list_potentials(session_id: Session = "default") -> dict[str, Any]:
    """The uploaded potentials of the session, and what was added to the model from them."""
    model = model_store.load_full_model(session_id, static_only=True) or {}
    keys = ("id", "name", "filename", "files", "createdAt", "layers", "madeFrom")
    return _clean({"potentials": [{k: m.get(k) for k in keys} for m in _answer(store.listed, session_id)], "applied": entry.applied(model)})


@router.post("/potentials")
def upload(file: list[UploadFile], sessionId: Annotated[str, Form()] = "default", name: Annotated[str, Form()] = "") -> dict[str, Any]:
    """Keep a potential: a table with points (CSV, XLSX), a map (GeoPackage, shapefile, GeoJSON, KML, KMZ, FlatGeobuf, GML, GeoParquet, TopoJSON, zipped file geodatabase), a raster (GeoTIFF, ASCII grid,
    NetCDF, Erdas Imagine), or a zip with them. Files that belong together, such as .shp, .shx, .dbf and .prj, are sent as several ``file`` parts. Nothing goes into the model."""
    meta = _answer(store.save, sessionId, _chosen(file, sessionId), name)
    store.keep_plan(sessionId, meta["id"], store.first_plan(sessionId, meta["id"]))
    return _clean(_described(sessionId, meta["id"]))


@router.post("/potentials/{potential_id}/files")
def add_files(potential_id: str, file: list[UploadFile], sessionId: Annotated[str, Form()] = "default") -> dict[str, Any]:
    """Put more files to a potential, such as a second raster with the class or the mean availability. A file of the same name is replaced."""
    before = _answer(store.add_files, sessionId, potential_id, _chosen(file, sessionId))[1]
    plan = _plan(sessionId, potential_id, None)
    if before and not plan.mapping.layer:
        plan = plan.model_copy(update={"mapping": plan.mapping.model_copy(update={"layer": before})})
        store.keep_plan(sessionId, potential_id, plan)
    return _clean(_described(sessionId, potential_id, plan))


class Handed(BaseModel):
    """Sites of a screening dataset, with the capacity the user gives each."""

    sessionId: str = "default"
    datasetId: str
    sites: list[str] = Field(..., min_length=1)
    mw: dict[str, float] = Field({}, description="Site -> greatest capacity (MW). A site without one takes the capacity of its table; without that either it is reported as a row that cannot be used.")
    name: str = ""


@router.post("/potentials/from-screening")
def from_screening(req: Handed) -> dict[str, Any]:
    """Make a potential of chosen sites of a screening dataset, with their hourly availability."""
    meta, series = _answer(ds.get_meta, req.sessionId, req.datasetId), _answer(ds.load_series, req.sessionId, req.datasetId)
    if meta is None or series is None or meta.get("kind") != "sites":
        raise HTTPException(404, f"There is no site dataset {req.datasetId!r}.")
    by_name = {s["name"]: s for s in meta["sites"]}
    if lost := [s for s in [*req.sites, *req.mw] if s not in by_name]:
        raise HTTPException(422, f"Not in the dataset: {', '.join(lost)}.")
    chosen = [by_name[s] for s in dict.fromkeys(req.sites)]
    table = pd.DataFrame([{"name": s["name"], "lat": s["lat"], "lon": s["lon"], "carrier": s["technology"], "mw": req.mw.get(s["name"], s.get("capacityMw")), "region": s.get("region") or ""} for s in chosen])
    title = req.name.strip() or f"{meta['name']} ({len(chosen)} sites)"
    made = _answer(store.save, req.sessionId, [("screening.csv", io.BytesIO(table.to_csv(index=False).encode()))], title, {"module": "screening", "datasetId": req.datasetId})
    store.keep_series(req.sessionId, made["id"], store.OWN, series[[s["name"] for s in chosen]].copy())
    store.note(req.sessionId, made["id"], **{store.OWN: {"filename": meta["name"], "series": len(chosen), "steps": len(series), "start": str(series.index[0]), "end": str(series.index[-1]), "timezone": "UTC", "notes": []}})
    store.keep_plan(req.sessionId, made["id"], store.first_plan(req.sessionId, made["id"]))
    return _clean(_described(req.sessionId, made["id"]))


@router.get("/potentials/{potential_id}")
def describe(potential_id: str, session_id: Session = "default", layer: str | None = None, crs: str | None = None) -> dict[str, Any]:
    """The columns, some rows and the plan of a potential; ``layer`` and ``crs`` read it in another way than the plan says."""
    plan = _answer(_plan, session_id, potential_id, None)
    if layer is not None or crs is not None:
        changed = {k: v for k, v in (("layer", layer), ("crs", crs)) if v is not None}
        plan = plan.model_copy(update={"mapping": plan.mapping.model_copy(update=changed)})
    return _clean(_answer(_described, session_id, potential_id, plan))


@router.delete("/potentials/{potential_id}")
def delete(potential_id: str, session_id: Session = "default") -> dict[str, Any]:
    """Remove the files of a potential. Plants that were added from it stay in the model."""
    _answer(store.delete, session_id, potential_id)
    state = model_store.get_app_state(session_id) or {}
    model_store.set_app_state(session_id, {store.plan_key(potential_id): None, **({store.ACTIVE_KEY: None} if state.get(store.ACTIVE_KEY) == json.dumps(potential_id) else {})}, replace=False)
    return {"deleted": potential_id}


@router.put("/potentials/{potential_id}/plan")
def set_plan(potential_id: str, plan: Plan, session_id: Session = "default") -> dict[str, Any]:
    """Keep the plan of a potential in the project."""
    _answer(store.get, session_id, potential_id)
    store.keep_plan(session_id, potential_id, plan)
    return {"plan": plan.model_dump(by_alias=True)}


# ── hourly availability ────────────────────────────────────────────────────────


@router.post("/potentials/{potential_id}/availability")
def upload_availability(potential_id: str, file: UploadFile, sessionId: Annotated[str, Form()] = "default", layout: Annotated[str, Form()] = "wide",
                        timezone: Annotated[str, Form(description="IANA zone; needed when the times carry no UTC offset.")] = "") -> dict[str, Any]:
    """Hourly availability (0-1) of the places: ``wide`` = a time column and one column for each place, ``long`` = site, timestamp, value. Replaces an earlier one."""
    _answer(store.save_own_series, sessionId, potential_id, _bytes(file, sessionId), file.filename or "", layout, timezone)
    return _clean(_described(sessionId, potential_id))


@router.delete("/potentials/{potential_id}/availability")
def forget_availability(potential_id: str, session_id: Session = "default", kind: Annotated[str, Query(pattern="^(availability|weather)$")] = "availability") -> dict[str, Any]:
    """Take the uploaded series, or those from the weather, away from a potential."""
    _answer(store.note, session_id, potential_id, **{kind: None})
    return _clean(_described(session_id, potential_id))


class PlanRequest(BaseModel):
    sessionId: str = "default"
    potentialId: str
    plan: Plan | None = Field(None, description="Blank = the plan the project holds.")


@router.post("/weather")
async def fill_weather(req: PlanRequest) -> dict[str, Any]:
    """Get the hourly availability that the user's file does not have from the weather, for the places without one."""
    plan = _answer(_plan, req.sessionId, req.potentialId, req.plan)
    found = _places(req.sessionId, req.potentialId, plan, model_store.load_full_model(req.sessionId) or {})
    series = store.series(req.sessionId, req.potentialId)
    own = find_series(found.places, series, plan, [])[0]
    idle = {x.place for x in found.shared[1]} if found.shared else set()
    need = [p for i, p in enumerate(found.places) if i not in own and i not in idle]
    if not need:
        raise HTTPException(422, "Every place has hourly availability of its own.")
    try:
        frame, made, notes = await weather.fill(need, plan.weather, req.sessionId)
    except PotentialError as exc:
        raise HTTPException(422, str(exc)) from exc
    store.keep_series(req.sessionId, req.potentialId, store.WEATHER, frame)
    store.note(req.sessionId, req.potentialId, **{store.WEATHER: {**plan.weather.model_dump(), "notes": notes, "filled": [p.name for p in need if str(p.row) in made], "places": made}})
    return _clean(_described(req.sessionId, req.potentialId, plan))


# ── preview, add, remove ───────────────────────────────────────────────────────


class ApplyRequest(PlanRequest):
    ifApplied: str = Field("", pattern="^(|replace|add)$", description="Where the same potential is in the model already: replace it, or add it once more. Blank = refuse.")


class RemoveRequest(BaseModel):
    sessionId: str = "default"
    applications: list[str] = Field(..., min_length=1)


def _places(session: str, potential_id: str, plan: Plan, model: Model) -> Places:
    return _answer(lambda: locate(store.source(session, potential_id, plan.mapping), model, plan))


def _calculated(req: ApplyRequest, model: Model) -> tuple[Plan, Result, Model, float | None, list[dict[str, Any]]]:
    """Plan, result, the model it was calculated on (without what is being replaced), discount rate, and earlier additions of the same potential."""
    plan = _answer(_plan, req.sessionId, req.potentialId, req.plan)
    found = _places(req.sessionId, req.potentialId, plan, model)
    settings = run_settings.read(model_store.get_app_state(req.sessionId))
    rate = plan.entry.discountRate if plan.entry.discountRate is not None else settings.get("discountRate")
    path = settings.get("pathwayConfig") or {}
    periods = [int(p["period"]) for p in path.get("periods") or [] if p.get("period") is not None] if path.get("enabled") else []
    earlier = entry.same(model, req.potentialId, found.fingerprint())
    if earlier and req.ifApplied == "replace":
        model = entry.remove(model, [a["application"] for a in earlier])[0]
    out = _answer(compute, found, store.series(req.sessionId, req.potentialId), model, plan, discount_rate=rate, periods=periods)
    if plan.entry.way == EXPANSION and plan.entry.discountRate is None and rate is not None:
        out.notes.append(f"The discount rate is that of the project: {rate:g}.")
    return plan, out, model, rate, earlier


def _sums(rows: list[dict[str, Any]], by: tuple[str, ...]) -> list[dict[str, Any]]:
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in rows:
        one = out.setdefault(tuple(r[k] for k in by), {**{k: r[k] for k in by}, "mw": 0.0, "places": 0})
        one["mw"] += r["mw"]
        one["places"] += 1
    return sorted(out.values(), key=lambda r: -r["mw"])


def _on_map(out: Result) -> dict[str, Any]:
    """Points, and the parts of areas, with the bus that gets them; what no bus gets has none. A raster is drawn as the area each bus takes of it. ``plantMw`` is what enters the plants."""
    taken: dict[int, float] = {}
    by_bus: dict[tuple[int, str], float] = {}
    for piece in out.pieces:
        for s, mw in piece.holds:
            taken[s.key] = taken.get(s.key, 0.0) + mw
            by_bus[s.key, s.bus] = by_bus.get((s.key, s.bus), 0.0) + mw
    if out.cells:
        got: dict[str, float] = {}
        for part, bus in out.parts:
            got[bus] = got.get(bus, 0.0) + out.places[part.place].mw
        entered = {bus: sum(mw for (_, b), mw in by_bus.items() if b == bus) for bus in got}
        lost, carrier = sum(x["mw"] for x in out.left), out.places[0].carrier
        areas = [{"name": "raster", "carrier": carrier, "mw": got.get(bus, 0.0) if bus else lost, "plantMw": entered.get(bus, 0.0), "bus": bus or None, "distanceKm": None, "geometry": shape} for bus, shape in out.outlines if bus or lost > 0]
        return {"points": [], "areas": _drawn(areas)}
    points: dict[int, dict[str, Any]] = {i: {"name": p.name, "carrier": p.carrier, "mw": p.mw, "plantMw": taken.get(i, 0.0), "lat": p.lat, "lon": p.lon, "buses": []} for i, p in enumerate(out.places) if p.shape is None}
    areas, drawn = [], set()
    for part, bus in out.parts:
        p = out.places[part.place]
        if part.place in points:
            points[part.place]["buses"].append(bus)
            continue
        areas.append({"name": p.name, "carrier": p.carrier, "mw": p.mw * part.share, "plantMw": by_bus.get((part.place, bus), 0.0), "bus": bus, "distanceKm": part.km, "geometry": part.outline})
        drawn.add(part.place)
    areas = [{"name": p.name, "carrier": p.carrier, "mw": p.mw, "plantMw": 0.0, "bus": None, "distanceKm": None, "geometry": p.shape} for i, p in enumerate(out.places)
             if p.shape is not None and (i not in drawn or any(x["row"] == p.row for x in out.left))] + areas
    return {"points": list(points.values()), "areas": _drawn(areas)}


def _drawn(areas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for a in areas:
        a["geometry"] = json.loads(shapely.to_geojson(shapely.transform(a["geometry"], lambda xy: np.round(xy, _MAP_DIGITS))))
    return areas


@router.post("/preview")
def preview(req: ApplyRequest, with_map: Annotated[bool, Query(description="Send the places with their outlines.")] = True) -> dict[str, Any]:
    """The plants the plan would add, what is left out with its MW and reason, the rows that cannot be used, and what is still missing. Changes nothing."""
    model = model_store.load_full_model(req.sessionId) or {}
    plan, out, model, rate, earlier = _calculated(req, model)
    made = entry.build(out, plan, model, discount_rate=rate) if plan.entry.way else {"generators": [], "projects": [], "limits": [], "series": {}, "carriers": []}
    names = [r["piece"] for r in made.get("record", []) if r["sheet"] != entry.LIMITS]
    facts = [{**p.facts(), "name": n} for p, n in zip(out.pieces, dict.fromkeys(names) or [""] * len(out.pieces))]
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for p in facts:
        g = groups.setdefault((p["bus"], p["carrier"]), {"bus": p["bus"], "carrier": p["carrier"], "mw": 0.0, "plants": 0, "availability": 0.0, "distanceKm": 0.0,
                                                        "stands": out.standing.get((p["bus"], p["carrier"]), 0.0)})
        g["plants"] += 1
        g["mw"] += p["mw"]
        g["availability"] += p["mw"] * p["availability"]
        g["distanceKm"] += p["mw"] * p["distanceKm"]
    for g in groups.values():
        g["availability"], g["distanceKm"] = g["availability"] / g["mw"], g["distanceKm"] / g["mw"]
    blocked = [f"This potential is in the model already ({a['name'] or a['potential']}, {a['way']}, {a['mw']:,.6g} MW, added {a['addedAt']}). Replace it, or add it once more." for a in earlier] if not req.ifApplied else []
    given = sum(p.mw for p in out.places)
    attached = sum(p["mw"] for p in facts)
    carriers = {c: {"carrier": c, "givenMw": 0.0, "attachedMw": 0.0, "leftOutMw": 0.0, "plants": 0} for c in sorted({p.carrier for p in out.places})}
    for key, rows in (("givenMw", [(p.carrier, p.mw) for p in out.places]), ("attachedMw", [(p["carrier"], p["mw"]) for p in facts]), ("leftOutMw", [(x["carrier"], x["mw"]) for x in out.left])):
        for c, mw in rows:
            carriers[c][key] += mw
    for p in facts:
        carriers[p["carrier"]]["plants"] += 1
    return _clean({
        "canApply": not out.missing and not blocked and bool(facts), "missing": out.missing, "blocked": blocked, "alreadyApplied": earlier, "notes": out.notes, "discountRate": rate,
        "totals": {"places": len(out.places), "cells": out.cells, "givenMw": given, "attachedMw": attached, "leftOutMw": sum(x["mw"] for x in out.left), "plants": len(facts), "buses": len({p["bus"] for p in facts}),
                   "busesTakingPart": out.buses, "rows": {k: len(made[k]) for k in ("generators", "projects", "limits")}, "hourlyColumns": len(made["series"])},
        "carriers": list(carriers.values()), "groups": sorted(groups.values(), key=lambda g: (g["bus"], g["carrier"])), "plants": facts, "limits": made["limits"],
        "leftOut": out.left, "leftOutByReason": _sums(out.left, ("reason", "carrier")), "problems": out.problems, "mix": out.mix.facts if out.mix else None, **({"map": _on_map(out)} if with_map else {}),
    })


@router.post("/apply")
def apply(req: ApplyRequest) -> dict[str, Any]:
    """Add the plants to the model, as one edit that can be undone. Refused (409) where the same potential is in the model and ``ifApplied`` does not say what to do."""
    base = model_store.load_full_model(req.sessionId) or {}
    plan, out, model, rate, earlier = _calculated(req, base)
    if earlier and not req.ifApplied:
        raise HTTPException(409, f"This potential is in the model already: {', '.join(a['name'] or a['potential'] for a in earlier)}. Say replace to put it in anew, or add to have it twice.")
    if out.missing:
        raise HTTPException(422, "Still missing: " + " ".join(out.missing) + " Enter it in Component > Renewables > Siting.")
    if not out.pieces:
        raise HTTPException(422, "Nothing is attached to a bus, so there is nothing to add.")
    meta = store.get(req.sessionId, req.potentialId)
    made = entry.build(out, plan, model, discount_rate=rate, potential=req.potentialId, name=meta["name"])
    merged, notes = entry.add(model, made)
    counts = {k: len(v) for k, v in ((entry.GENERATORS, made["generators"]), (entry.PROJECTS, made["projects"]), (entry.LIMITS, made["limits"])) if v}
    merged["RAGNAROK_Provenance"] = [*(merged.get("RAGNAROK_Provenance") or []), entry.provenance(req.potentialId, meta["name"], meta["filename"], plan, counts)]
    model_store.resave_model(req.sessionId, merged)
    store.keep_plan(req.sessionId, req.potentialId, plan)
    return _clean({"applied": made["record"][0]["application"], "replaced": [a["application"] for a in earlier] if req.ifApplied == "replace" else [], "added": counts,
                   "attachedMw": sum(p.mw for p in out.pieces), "leftOutMw": sum(x["mw"] for x in out.left), "notes": [*out.notes, *notes], **_last_edit(req.sessionId)})


@router.post("/remove")
def remove(req: RemoveRequest) -> dict[str, Any]:
    """Take out what was added under these applications: plants with their series, projects, and their part of the limits. One edit that can be undone."""
    out, count = _answer(entry.remove, model_store.load_full_model(req.sessionId) or {}, req.applications)
    model_store.resave_model(req.sessionId, out)
    return {"removed": count, **_last_edit(req.sessionId)}


def _last_edit(session: str) -> dict[str, Any]:
    """The journal entry of what was just saved, for undo."""
    last = journal.list_entries(session, limit=1)
    return {"journalEntry": last[0]["id"] if last else None}
