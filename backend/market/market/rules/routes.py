"""The sheets of the auction (offers, blocks, limits between zones, reserve offers): read, checked and edited.

* ``GET  /api/market/auction-inputs`` - the rows of the session, what is wrong with them, and the zones of the buses.
* ``POST /api/market/auction-inputs/set`` - add, change or remove rows, or replace whole sheets. Nothing is written when a row is wrong.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import auction_inputs as sheets

model_store = use("session.model_store")
merge_rows = use("session.merge_rows")

router = APIRouter(tags=["market-studies"])

#: request field -> sheet
LISTS = {"offers": sheets.OFFERS, "blocks": sheets.BLOCKS, "limits": sheets.LIMITS, "reserves": sheets.RESERVES}


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id, static_only=True)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


def _rows(model: dict[str, Any], sheet: str) -> list[dict[str, Any]]:
    return [dict(r) for r in model.get(sheet) or [] if isinstance(r, dict)]


@router.get("/api/market/auction-inputs")
def auction_inputs_get(session_id: str = "default", zone_column: str = "zone") -> dict[str, Any]:
    model = _model(session_id)
    problem = None
    try:
        sheets.read(model)
    except ValueError as exc:
        problem = str(exc)
    zones: dict[str, int] = {}
    without = []
    for bus in _rows(model, "buses"):
        zone = str(bus.get(zone_column) or "").strip()
        if zone in ("", "nan"):
            without.append(str(bus.get("name", "")))
        else:
            zones[zone] = zones.get(zone, 0) + 1
    return {**{field: _rows(model, sheet) for field, sheet in LISTS.items()}, "sheets": LISTS, "problem": problem,
            "zones": [{"zone": z, "buses": n} for z, n in sorted(zones.items())], "busesWithoutZone": without, "zoneColumn": zone_column}


class AuctionInputsSet(BaseModel):
    """Rows per sheet; a list that is not given stays as it is. A row changes the one with the same key (offers: generator, from, to, price; blocks:
    name; limits: from_zone, to_zone; reserves: product, unit, from, to, price) and keeps the columns it does not name; ``remove: true`` deletes it."""

    sessionId: str = "default"
    offers: list[dict[str, Any]] | None = None
    blocks: list[dict[str, Any]] | None = None
    limits: list[dict[str, Any]] | None = None
    reserves: list[dict[str, Any]] | None = None
    #: Each given list is the whole sheet.
    replace: bool = False


@router.post("/api/market/auction-inputs/set")
def auction_inputs_set(body: AuctionInputsSet) -> dict[str, Any]:
    model = _model(body.sessionId)
    changed: dict[str, list[dict[str, Any]]] = {}
    try:
        for field, sheet in LISTS.items():
            given = getattr(body, field)
            if given is not None:
                changed[sheet] = given if body.replace else merge_rows(_rows(model, sheet), given, sheets.KEYS[sheet], sheet)
        sheets.read({**model, **changed})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if changed and model_store.merge_static_model(body.sessionId, changed) is None:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {body.sessionId!r}.")
    now = {**model, **changed}
    return {field: _rows(now, sheet) for field, sheet in LISTS.items()}
