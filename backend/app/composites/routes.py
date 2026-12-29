"""Build plants: one plant-type picker, one endpoint per action (types, preview / apply, edit, delete, list, results).

* ``GET  /api/build/plant/types``          the plant types, the part each belongs to, their fields (key / label / unit / default / advanced) and defaults
* ``GET  /api/build/plant/technologies``   the technology data file (value, unit, source); with ``type`` also its values as a spec of that type, to load on request
* ``GET  /api/build/plants``               the plants of the session model (one card each; components expandable)
* ``POST /api/build/plant``                build a plant; ``apply=false`` previews, ``apply=true`` merges it into the session
* ``POST /api/build/plant/edit``           re-derive a plant's components from its stored spec + a patch (preview / apply)
* ``POST /api/build/plant/delete``         delete a plant and nothing else; shared buses / carriers are kept (preview / apply)
* ``POST /api/build/composite/sync``       re-expand composites whose RAGNAROK_Composites sheet row was edited (preview / apply)
* ``POST /api/build/plant/place``          one composite on several buses: N independent instances (preview / apply)
* ``POST /api/build/plant/detach``         turn a composite into plain rows (preview / apply)
* ``GET  /api/build/plant/templates``      the saved composite templates (RAGNAROK_CompositeTemplates)
* ``POST /api/build/plant/template/save``  keep a composite's spec as a template (preview / apply)
* ``POST /api/build/plant/template/delete`` delete a template (preview / apply)
* ``GET  /api/build/plant/results/{run}``  results of a stored run grouped by plant id (generation, fuel, H2 share, avoided CO2, starts)

Every write returns a *change set* (``remove`` / ``release`` / ``fragment``, see ``backend/app/composites/registry.py``). With an
inline ``model`` the call is stateless (the browser applies the change set to the model it holds); without one it works on
the session model and ``apply`` writes it.

The lists (types, plants, templates, results) and the two calls that add plants take an optional ``part``: ``generation``, ``storage`` or ``demand``. They then
know only the types which that part registered (:mod:`.types`); an unknown part is a 400 that lists the parts.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from . import catalog, registry, technologies, types
from . import results as plant_results
from .fields import entry_matters
from .stored_run import open_run

model_store = use("session.model_store")
project_currency = use("project_settings.currency")
run_settings = use("project_settings.run_settings")

router = APIRouter(tags=["plants"])

def _session_model(session_id: str, *, full: bool = False) -> dict[str, list[dict[str, Any]]]:
    model = model_store.load_full_model(session_id, static_only=not full)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    return model


def project_rate(session_id: str) -> float | None:
    """The discount rate of the project's Settings, the one place it is stated: a field left empty there means the default of Settings, as in a run."""
    settings = run_settings.reader()
    stated = {"discountRate": settings.read(model_store.get_app_state(session_id)).get("discountRate")}
    rate = settings.fill_unset(stated, None)[0].get("discountRate")
    return None if rate is None else float(rate)


def _refuse(exc: ValueError, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=str(exc))


_PART = Query(None, description="Only what this part registered (generation, storage, demand); default everything.")


@router.get("/api/build/plant/types")
def plant_types(part: str | None = _PART) -> dict[str, Any]:
    """The plant types with their part, fields and defaults (what the picker renders)."""
    try:
        found = catalog.list_types(part)
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    turbines = next((f["options"] for t in found for f in t["fields"] if f["key"] == "turbine"), [])
    return {"types": found, "parts": types.parts(), "turbines": turbines, "technologiesFile": str(technologies.technologies_path())}


@router.get("/api/build/plant/technologies")
def plant_technologies(
    type: str | None = Query(None, description="A plant type: the answer then has `spec`, the values as inputs of that type."),
    choices: str | None = Query(None, description="JSON object with the choices of the plant that decide which values it takes, e.g. {\"turbine\": \"ccgt\"}."),
    currency_per_eur: float | None = Query(None, description="Project currency for 1 EUR; the costs of the file are in EUR."),
    session_id: str = "default",
) -> dict[str, Any]:
    """The plant technology data: every value with its unit, source and cost year. It is applied to nothing; ``spec`` is for the user to load into a plant."""
    out = technologies.catalogue()
    if type is None:
        return out
    try:
        kind = types.get(type)
        if kind.load is None:
            raise registry.PlantError(f"There is no technology data for the type {type!r}.")
        rate = technologies.eur_rate(project_currency.of_project(session_id).code, currency_per_eur)
        chosen = json.loads(choices) if choices else {}
        if not isinstance(chosen, dict):
            raise registry.PlantError("choices must be a JSON object.")
        chosen = {**kind.spec(), **chosen}
        spec = {k: v for k, v in kind.load(chosen, rate).items() if k in chosen}
        taken = {e["key"] for f in kind.fields for e in f.get("entries") or [] if entry_matters(e, chosen)}
        spec["params"] = {k: v for k, v in spec.get("params", {}).items() if k in taken}
    except ValueError as exc:
        raise _refuse(exc) from exc
    return {**out, "type": type, "spec": spec}


@router.get("/api/build/plants")
def get_plants(session_id: str = "default", part: str | None = _PART) -> dict[str, Any]:
    """The plants of the session model: one card each with its components. A plant from a file has no type, so no part lists it."""
    model = model_store.load_full_model(session_id, static_only=True) or {}
    try:
        plants = registry.list_plants(model, part)
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    return {"plants": plants, "total": len(plants)}


class PlantRequest(BaseModel):
    sessionId: str = "default"
    type: str
    spec: dict[str, Any] = Field(default_factory=dict, description="Flat plant spec (see GET /api/build/plant/types); only the keys to change.")
    model: dict[str, list[dict[str, Any]]] | None = Field(None, description="Inline model (UI mirror); default = the session's model.")
    apply: bool = Field(False, description="Merge into the session model (preview when false).")
    part: str | None = Field(None, description="Only a type that this part registered (generation, storage, demand); default any.")


class EditRequest(BaseModel):
    sessionId: str = "default"
    plantId: str
    spec: dict[str, Any] = Field(default_factory=dict, description="Patch laid over the stored spec.")
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = False


class DeleteRequest(BaseModel):
    sessionId: str = "default"
    plantId: str
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = False


def _row_counts(fragment: dict[str, Any] | None) -> dict[str, int]:
    return {s: len(r) for s, r in ((fragment or {}).get("sheets") or {}).items()}


def _has_series(change: dict[str, Any]) -> bool:
    sheets = [*((change.get("fragment") or {}).get("sheets") or {}), *(change.get("remove") or {})]
    return any(model_store.is_series_sheet(s) for s in sheets)        # a piecewise `<list>-<attr>-pw` curve table is static


def _with_series(req: Any, type_id: str | None) -> dict[str, list[dict[str, Any]]]:
    """The inline model plus the series sheets its plants refer to that it does not carry (the inflow of a dam), read from the session.

    The browser holds no time series, so its inline model cannot show the column a spec names or has stored. ``type_id``: the type being added; ``None``: an
    edit or a sync, which may touch any plant of the model.
    """
    readers = {k.id: k.series_sheets for k in types.all_types().values() if k.series_sheets is not None and type_id in (None, k.id)}
    found = [(reader, getattr(req, "spec", None) or {}) for reader in readers.values()]
    if type_id is None:
        found += [(readers[reg["type"]], reg.get("spec") or {}) for reg in registry.registry_map(req.model).values() if reg.get("type") in readers]
    wanted = {sheet for reader, spec in found for sheet in reader(spec)}
    extra = {}
    for sheet in wanted:
        page = None if req.model.get(sheet) else model_store.get_sheet_page(req.sessionId, sheet, limit=10_000_000)      # the whole series, not a page
        if page:
            extra[sheet] = page["rows"]
    return {**req.model, **extra} if extra else req.model


def _model_of(req: Any, type_id: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """The inline model, else the session model: static sheets only, unless a plant that reads time series from the model is built."""
    if req.model is not None:
        return _with_series(req, type_id)
    model = _session_model(req.sessionId, full=False)
    touched = [type_id] if type_id else [reg.get("type") for reg in registry.registry_map(model).values()]
    reads_series = any((kind := types.find(t)) is not None and kind.series_sheets is not None for t in touched)
    return _session_model(req.sessionId, full=True) if reads_series else model


def _commit(req_session: str, base_static: dict[str, list[dict[str, Any]]], change: dict[str, Any]) -> dict[str, Any]:
    """Write a change set into the session: static sheets in place; the full model when the fragment carries series."""
    series = _has_series(change)
    base = _session_model(req_session, full=True) if series else base_static
    merged = registry.apply_change(base, change)
    if series:
        return model_store.resave_model(req_session, merged)
    touched = set(change.get("remove") or {}) | {r["sheet"] for key in ("release", "clear") for r in change.get(key) or []} | set(((change.get("fragment") or {}).get("sheets")) or {})
    if model_store.merge_static_model(req_session, merged) is None:
        raise HTTPException(status_code=400, detail="No session to write into.")
    return {"sheetsWritten": sorted(touched)}


def _inline_guard(req: Any) -> None:
    if req.apply and req.model is not None:
        raise HTTPException(status_code=400, detail="`apply` works on the session model, not an inline one.")


@router.post("/api/build/plant")
def build_plant(req: PlantRequest) -> dict[str, Any]:
    """Build a plant; preview by default, ``apply`` merges it into the session (one atomic write)."""
    _inline_guard(req)
    model = _model_of(req, req.type)
    try:
        built = catalog.build_plant(req.type, req.spec, model, part=req.part, project_rate=project_rate(req.sessionId))
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    change = {"remove": {}, "release": [], "fragment": built["fragment"], "kept": {"buses": [], "carriers": []}}
    out: dict[str, Any] = {k: built[k] for k in ("plantId", "type", "label", "fragment", "registry", "summary", "warnings", "spec")}
    out.update({"change": change, "rowCounts": _row_counts(built["fragment"]), "applied": False})
    if req.apply:
        out["write"] = _commit(req.sessionId, model, change)
        out["applied"] = True
    return out


@router.post("/api/build/plant/edit")
def edit_plant(req: EditRequest) -> dict[str, Any]:
    """Edit a plant: its components are re-derived from the stored spec with the patch laid over it (old rows removed, shared ones kept)."""
    _inline_guard(req)
    model = _model_of(req)
    try:
        change = catalog.edit_plant(model, req.plantId, req.spec, project_rate=project_rate(req.sessionId))
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    out = {k: change[k] for k in ("plantId", "type", "registry", "summary", "warnings", "spec", "fragment")}
    out["label"] = change["registry"]["label"]
    out.update({"change": {k: change[k] for k in ("remove", "release", "clear", "fragment", "kept") if k in change}, "applied": False,
                "removed": {s: len(n) for s, n in change["remove"].items()}, "rowCounts": _row_counts(change["fragment"])})
    if req.apply:
        out["write"] = _commit(req.sessionId, model, out["change"])
        out["applied"] = True
    return out


@router.post("/api/build/plant/delete")
def delete_plant(req: DeleteRequest) -> dict[str, Any]:
    """Delete a plant and nothing else; a bus or carrier another component still uses is kept (and released from the plant)."""
    _inline_guard(req)
    model = req.model if req.model is not None else _session_model(req.sessionId, full=False)
    try:
        change = registry.delete_change(model, req.plantId)
    except registry.PlantError as exc:
        raise _refuse(exc, 404) from exc
    out = {"plantId": req.plantId, "change": change, "removed": {s: len(n) for s, n in change["remove"].items()}, "kept": change["kept"],
           "warnings": change["warnings"], "applied": False}
    if req.apply:
        out["write"] = _commit(req.sessionId, model, change)
        out["applied"] = True
    return out


class SyncRequest(BaseModel):
    sessionId: str = "default"
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = False


class PlaceRequest(BaseModel):
    sessionId: str = "default"
    type: str | None = Field(None, description="Plant type with `spec`; or give `fromPlant` / `template` instead (exactly one source).")
    fromPlant: str | None = Field(None, description="Copy the stored spec of this existing composite.")
    template: str | None = Field(None, description="Place a saved template (RAGNAROK_CompositeTemplates name).")
    spec: dict[str, Any] = Field(default_factory=dict, description="The template spec; `bus` and `plantId` are set per instance.")
    buses: list[str] = Field(default_factory=list, description="Electricity buses to place on: one instance each, named <prefix>_<bus>.")
    prefix: str | None = None
    sharePorts: bool = Field(False, description="False = each instance creates its own fuel / H2 / product buses; True = they share the template's (or the first one's).")
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = False
    part: str | None = Field(None, description="Only a type that this part registered (generation, storage, demand); default any.")


@router.post("/api/build/composite/sync")
def sync_composites(req: SyncRequest) -> dict[str, Any]:
    """Re-expand every composite whose RAGNAROK_Composites row was edited in the sheet (preview; ``apply`` writes the session)."""
    _inline_guard(req)
    model = _model_of(req)
    try:
        out = catalog.sync_composites(model, project_rate=project_rate(req.sessionId))
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    out["applied"] = False
    if out["change"] is not None:
        out["rowCounts"] = _row_counts(out["change"]["fragment"])
        if req.apply:
            out["write"] = _commit(req.sessionId, model, out["change"])
            out["applied"] = True
    return out


@router.post("/api/build/plant/place")
def place_plants(req: PlaceRequest) -> dict[str, Any]:
    """Place one composite on several buses (copy-paste): N independent instances named <prefix>_<bus>; preview unless ``apply``."""
    _inline_guard(req)
    model = req.model if req.model is not None else _session_model(req.sessionId, full=False)
    try:
        type_id, spec, default_prefix = catalog.place_source(model, req.type, req.spec, req.fromPlant, req.template)
        placed = catalog.place_plants(type_id, spec, req.buses, model, prefix=req.prefix or default_prefix, share_ports=req.sharePorts, part=req.part,
                                      project_rate=project_rate(req.sessionId))
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    change = {"remove": {}, "release": [], "fragment": placed["fragment"], "kept": {"buses": [], "carriers": []}}
    out = {**placed, "change": change, "rowCounts": _row_counts(placed["fragment"]), "applied": False}
    if req.apply:
        out["write"] = _commit(req.sessionId, model, change)
        out["applied"] = True
    return out


@router.post("/api/build/plant/detach")
def detach_plant(req: DeleteRequest) -> dict[str, Any]:
    """Turn a composite into plain rows: children keep their values, lose the owner tag; the registry and sheet rows are removed."""
    _inline_guard(req)
    model = req.model if req.model is not None else _session_model(req.sessionId, full=False)
    try:
        change = catalog.detach_change(model, req.plantId)
    except registry.PlantError as exc:
        raise _refuse(exc, 404) from exc
    out = {"plantId": req.plantId, "change": change, "applied": False}
    if req.apply:
        out["write"] = _commit(req.sessionId, model, change)
        out["applied"] = True
    return out


class TemplateSaveRequest(BaseModel):
    sessionId: str = "default"
    plantId: str
    name: str | None = Field(None, description="Template name (default <plantId>_template; an existing one is replaced).")
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = False


class TemplateDeleteRequest(BaseModel):
    sessionId: str = "default"
    name: str
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = False


@router.get("/api/build/plant/templates")
def get_templates(session_id: str = "default", part: str | None = _PART) -> dict[str, Any]:
    """The saved composite templates of the session model."""
    try:
        templates = catalog.list_templates(model_store.load_full_model(session_id, static_only=True) or {}, part)
    except registry.PlantError as exc:
        raise _refuse(exc) from exc
    return {"templates": templates, "total": len(templates)}


@router.post("/api/build/plant/template/save")
def save_template(req: TemplateSaveRequest) -> dict[str, Any]:
    """Keep a composite's spec (without its id and bus) as a reusable template; preview unless ``apply``."""
    _inline_guard(req)
    model = req.model if req.model is not None else _session_model(req.sessionId, full=False)
    try:
        change = catalog.save_template_change(model, req.plantId, req.name)
    except registry.PlantError as exc:
        raise _refuse(exc, 404) from exc
    out = {"plantId": req.plantId, "template": change["template"], "replaced": change["replaced"], "change": change,
           "rowCounts": _row_counts(change["fragment"]), "applied": False}
    if req.apply:
        out["write"] = _commit(req.sessionId, model, change)
        out["applied"] = True
    return out


@router.post("/api/build/plant/template/delete")
def delete_template(req: TemplateDeleteRequest) -> dict[str, Any]:
    """Delete a saved template; composites already placed from it are untouched."""
    _inline_guard(req)
    model = req.model if req.model is not None else _session_model(req.sessionId, full=False)
    try:
        change = catalog.delete_template_change(model, req.name)
    except registry.PlantError as exc:
        raise _refuse(exc, 404) from exc
    out = {"template": req.name, "change": change, "applied": False}
    if req.apply:
        out["write"] = _commit(req.sessionId, model, change)
        out["applied"] = True
    return out


@router.get("/api/build/plant/results/{run}")
def get_plant_results(
    run: str,
    plant: str | None = Query(None, description="Only this plant id (default every plant)."),
    period: int | None = Query(None, description="Investment period of a pathway run."),
    include_series: bool = Query(True, description="Per-hour series (H2 share, flows) for co-firing plants."),
    part: str | None = _PART,
) -> dict[str, Any]:
    """Results of a stored run grouped by plant id (a server-side groupby): generation, capacity factor, fuel, H2 share, emissions avoided, starts, cost."""
    bundle = open_run(run)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Stored run not found.")
    try:
        return plant_results.plant_results(bundle, plant_id=plant, period=period, include_series=include_series, part=part)
    except (registry.PlantError, plant_results.PlantResultsError) as exc:
        raise _refuse(exc) from exc
