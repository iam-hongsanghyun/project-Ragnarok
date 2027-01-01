"""``POST /api/session/snapshots/retarget``: the snapshots of the session regenerated over a window."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

is_given = use("required_inputs.message_is_given")
missing = use("required_inputs.message_missing")

model_store = use("session.model_store")

router = APIRouter(prefix="/api/session", tags=["session"])


class SnapshotRetarget(BaseModel):
    """Body for ``POST /api/session/snapshots/retarget`` (T1).

    Regenerate the snapshot index over ``[start, end]`` at ``stepHours`` and
    reindex every temporal sheet onto it; all three are needed (``fill``: ``tile`` = cycle the source to
    fill a longer window, ``pad`` = repeat the last value; needed only when a series
    is shorter than the new window).
    """

    start: str | None = None
    end: str | None = None
    stepHours: float | None = None
    fill: Literal["tile", "pad"] | None = None
    sessionId: str = "default"


@router.post("/snapshots/retarget")
def retarget_snapshots(payload: SnapshotRetarget) -> dict:
    """Retarget the session's snapshot window and reindex all temporal sheets."""
    for value, name in ((payload.start, "The first hour of the new window (start)"), (payload.end, "The last hour of the new window (end)"),
                        (payload.stepHours, "The time step of the new window in hours (stepHours)")):
        if not is_given(value):
            raise HTTPException(status_code=400, detail=str(missing(name, "Model > Time > Retarget snapshot window")))
    timeseries = use("session.timeseries")  # local import: keeps the module's import graph light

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
        if not model_store.is_series_sheet(sheet, rows) or sheet in timeseries.LOG_TREE_SHEETS:
            continue
        index_col = timeseries.series_index_col(list(rows[0].keys()) if rows else ["snapshot"])
        try:
            model[sheet] = timeseries.retarget_rows(rows, index_col, new_snaps, payload.fill)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{sheet}: {exc}") from exc
        retargeted.append(sheet)
    gone = list(dict.fromkeys(c for row in model.get("snapshots") or [] for c in row if c not in ("snapshot", "name", "datetime", "timestep", "index")))
    model["snapshots"] = [{"snapshot": s} for s in new_snaps]
    notes = [f"The snapshots had {', '.join(gone)}, which belonged to the old window and were taken out."] if gone else []
    if gone or payload.stepHours != 1:
        notes.append("Each snapshot counts as 1 h until its weight is set: Model > Check, Set weightings from timestamp spacing (over MCP: set_weightings_from_spacing).")

    model_store.resave_model(payload.sessionId, model)
    return {"snapshots": len(new_snaps), "retargeted": retargeted, "notes": notes}
