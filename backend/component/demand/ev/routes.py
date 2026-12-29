"""EV fleet module endpoints: EVs at a fixed bus as storage units (smart charging, vehicle-to-grid).

* ``GET  /api/ev-fleet/defaults`` - the buses and the fleets the session workbook holds. With ``load=true`` also ``example``: the shipped
  example values as fields of a fleet, for the user to take over and change. Nothing reads them by itself.
* ``POST /api/ev-fleet/preview`` - the rows and series columns the module would write for ``config``. Read-only.
* ``POST /api/ev-fleet/apply`` - write them (a ``storage_units`` row per fleet, the ``EV`` carrier and the
  ``storage_units-p_max_pu`` / ``-p_min_pu`` / ``-inflow`` columns); a config without fleets removes the module's rows.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from .. import ev as ev_fleet
from . import on_log

store = use("log_app.store")
model_store = use("session.model_store")

router = APIRouter(tags=["ev-fleet"])


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


class EvFleetBody(BaseModel):
    sessionId: str = "default"
    config: dict[str, Any] | None = None


def _compute(body: EvFleetBody) -> tuple[dict[str, Any], dict[str, Any]]:
    model = _model(body.sessionId)
    try:
        return model, ev_fleet.compute_rows(model, body.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/ev-fleet/defaults")
def ev_fleet_defaults(session_id: str = "default", load: bool = False) -> dict[str, Any]:
    """The session's buses (for the fleet's ``bus``) and the fleets it holds; with ``load`` the example values as fields of a fleet."""
    model = model_store.load_full_model(session_id, static_only=True) or {}
    buses = [str(r.get("name")) for r in model.get("buses") or [] if isinstance(r, dict) and r.get("name") not in (None, "")]
    return {"buses": buses, "fleets": sorted(ev_fleet.fleet_names(model)), **({"example": ev_fleet.example_fleet()} if load else {})}


@router.post("/api/ev-fleet/preview")
def ev_fleet_preview(body: EvFleetBody) -> dict[str, Any]:
    """The rows the module would write for ``config``, the rows it already wrote, and the sheets that would change."""
    model, out = _compute(body)
    return {"existing": ev_fleet.workbook_rows(model), "rows": out["rows"], "series": out["series"], "removed": out["removed"],
            "sheets": out["sheets"], "fleets": out["fleets"], "notes": out["notes"]}


@router.post("/api/ev-fleet/apply")
def ev_fleet_apply(body: EvFleetBody) -> dict[str, Any]:
    """Write the module's rows and series columns into the session workbook (its previous rows replaced)."""
    out = store.changed(body.sessionId, "EV fleets", lambda book: on_log.write_fleets(book, body.config))
    return {"log": out["log"], "rows": out["rows"], "series": out["series"], "removed": out["removed"], "sheetsWritten": out["sheets"],
            "fleets": out["fleets"], "notes": out["notes"]}
