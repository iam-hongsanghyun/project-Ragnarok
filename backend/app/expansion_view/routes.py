"""``/api/expansion/room``: what each part can still expand. Nothing is changed."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from backend.app.hook_registry.table import use
from backend.app.session.loaded import SessionBody

from . import listing

market = use("expansion_app.market")
model_store = use("session.model_store")

router = APIRouter(prefix="/api/expansion", tags=["expansion"])


class RoomRequest(SessionBody):
    part: str | None = Field(None, description="generation, renewables, storage or network; blank = every part.")
    year: int | None = Field(None, description="Year whose room is shown; blank = the first year of the market run settings.")


@router.post("/room")
def get_room(body: RoomRequest) -> dict[str, Any]:
    """Per part: the assets whose size a run chooses, the projects and lines with the MW left, and the limits and growth limits that concern it."""
    try:
        year = body.year if body.year is not None else market().first_year(model_store.get_app_state(body.sessionId))
        return listing.room_by_part(model_store.load_full_model(body.sessionId, static_only=True) or {}, body.part, year)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
