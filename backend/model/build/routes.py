"""Build helpers, as endpoints (WA8): snap to buses, conversion templates.

The pure code is :mod:`.snap` and :mod:`.conversions`, so the GUI and the MCP server run the same code. Each endpoint takes its data from the
body when given (``rows`` / ``model``) and otherwise from the session, and mutates the session only when ``apply`` is true.
Two routers, one per place in the list of routes in ``main.py``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use

from . import conversions
from . import snap as snapping

missing = use("required_inputs.message_missing")
model_store = use("session.model_store")
loaded_model = use("session.loaded_model")
write_sheets = use("session.write_sheets")
fragment_merge = use("session.fragment_merge")
run_settings = use("project_settings.run_settings")

snap_router = APIRouter(tags=["forge-build"])
router = APIRouter(tags=["forge-build"])


class SnapRequest(BaseModel):
    sessionId: str = "default"
    sheet: str | None = Field(None, description="Session sheet to snap (when `rows` is omitted).")
    rows: list[dict[str, Any]] | None = None
    targets: list[dict[str, Any]] | None = Field(
        None, description="[{name, lat, lon}]; default = `targetRows`, else the session's buses carrying x/y."
    )
    targetRows: list[dict[str, Any]] | None = Field(
        None, description="Inline bus rows (name, x = lon, y = lat) to derive the snap targets from (UI)."
    )
    bufferKm: float | None = Field(None, ge=0, description="Farthest bus a component may be connected to (km). Needed.")
    apply: bool = Field(False, description="Write the changed bus fields into the session sheet.")


@snap_router.post("/api/forge/snap")
def snap(req: SnapRequest) -> dict[str, Any]:
    """Connect components carrying x/y to their nearest bus within ``bufferKm``."""
    if req.bufferKm is None:
        raise HTTPException(status_code=400, detail=str(missing("The farthest distance to a bus in km (bufferKm)", "Model > Build > Snap to nearest bus")))
    model: dict[str, list[dict[str, Any]]] | None = None
    rows = req.rows
    if rows is None:
        if not req.sheet:
            raise HTTPException(status_code=400, detail="Give `rows` or a session `sheet`.")
        model = loaded_model(req.sessionId, static_only=True)
        rows = model.get(req.sheet)
        if rows is None:
            raise HTTPException(status_code=404, detail=f"Sheet {req.sheet!r} not found in session.")
    targets = req.targets
    if targets is None and req.targetRows is not None:
        targets = snapping.build_targets(req.targetRows)
    if targets is None:
        model = model or loaded_model(req.sessionId, static_only=True)
        targets = snapping.build_targets(model.get("buses") or [])
    result = snapping.snap_sheet(rows, targets, req.bufferKm)
    result["targets"] = len(targets)
    result["applied"] = False
    if req.apply:
        if not req.sheet or req.rows is not None:
            raise HTTPException(status_code=400, detail="`apply` needs a session `sheet` and no inline `rows`.")
        ops = [
            {"op": "set", "row": i, "column": col, "value": new[col]}
            for i, (old, new) in enumerate(zip(rows, result["rows"]))
            if new is not old
            for _x, _y, col in snapping.SNAP_ANCHORS
            if new.get(col) != old.get(col)
        ]
        if ops and model_store.patch_sheet(req.sessionId, req.sheet, ops) is None:
            raise HTTPException(status_code=404, detail=f"Sheet {req.sheet!r} not found in session.")
        result["applied"] = True
        result["changedCells"] = len(ops)
    return result


@router.get("/api/build/conversions")
def list_conversions(session_id: str = "default") -> dict[str, Any]:
    """The conversion-technology templates plus the default anchor bus."""
    model = model_store.load_full_model(session_id, static_only=True) or {}
    return {
        "items": conversions.CONVERSION_TEMPLATES,
        "total": len(conversions.CONVERSION_TEMPLATES),
        "defaultAnchorBus": conversions.default_anchor_bus(model),
    }


class ConversionRequest(BaseModel):
    sessionId: str = "default"
    templateId: str
    anchorBus: str | None = None
    name: str | None = None
    pNom: float | None = Field(None, description="MW, needed unless extendable; counted as the template's capacityBasis says: electricity for the gas plants that make power, else the input.")
    extendable: bool = False
    discountRate: float | None = Field(None, description="Written to the new row as discount_rate (PyPSA annuitises overnight_cost with it). Needed when extendable. Blank = the discount rate of the project (Settings -> Discount rate).")
    values: dict[str, float | None] = Field({}, description="Numbers of the technology: efficiency (blank = 1), efficiency2, capitalCost, lifetime (blank = without end), fuelCost, co2, marginalCost, fomPct (blank = 0). One that is needed and left out is refused by name.")
    carrierBuses: dict[str, str] = Field({}, description="Bus to use for a carrier of the template (gas, hydrogen, heat). Blank = the first bus of that carrier, or a new one.")
    fuelSupply: bool = Field(True, description="False: the fuel comes from somewhere else, such as gas that a site buys under a tariff, so no supply of it is added and no fuel price is needed.")
    model: dict[str, list[dict[str, Any]]] | None = None
    apply: bool = Field(False, description="Merge the fragment into the session model.")


def _project_rate(session_id: str) -> float | None:
    """The discount rate of the project's settings, for a call that states none."""
    settings = run_settings.reader()
    stated = {"discountRate": settings.read(model_store.get_app_state(session_id)).get("discountRate")}
    rate = settings.fill_unset(stated, None)[0].get("discountRate")
    return None if rate is None else float(rate)


@router.post("/api/build/conversion")
def build_conversion(req: ConversionRequest) -> dict[str, Any]:
    """Build (and optionally apply) the fragment that adds one conversion technology."""
    template = conversions.get_template(req.templateId)
    if template is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown template {req.templateId!r}. Options: {[t['id'] for t in conversions.CONVERSION_TEMPLATES]}.",
        )
    model = req.model if req.model is not None else loaded_model(req.sessionId, static_only=True)
    anchor = req.anchorBus or conversions.default_anchor_bus(model)
    if not anchor:
        raise HTTPException(status_code=400, detail="The model has no bus to anchor the conversion on.")
    warnings: list[str] = []
    try:
        fragment = conversions.build_conversion_fragment(
            conversions.with_values(template, req.values), anchor_bus=anchor, carrier_buses=req.carrierBuses, fuel_supply=req.fuelSupply, p_nom=req.pNom, extendable=req.extendable, name=req.name, model=model,
            discount_rate=_project_rate(req.sessionId) if req.discountRate is None else req.discountRate, warnings=warnings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out: dict[str, Any] = {"fragment": fragment, "anchorBus": anchor, "warnings": warnings, "applied": False}
    if req.apply:
        if req.model is not None:
            raise HTTPException(status_code=400, detail="`apply` works on the session model, not an inline one.")
        merged = fragment_merge.merge_fragment(model, fragment)
        write_sheets(req.sessionId, model, {s: merged[s] for s in fragment["sheets"]})
        out["applied"] = True
    return out
