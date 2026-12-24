"""``/api/retirement/units``: the units of each part and whether they may retire. Nothing is changed."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import Field

from backend.app.hook_registry.table import use
from backend.app.session.loaded import SessionBody

from . import listing

run_settings = use("project_settings.run_settings")
OPTION_KEY = use("retirement_app.OPTION_KEY")
parse = use("retirement_app.parse")
model_store = use("session.model_store")
loaded_model = use("session.loaded_model")

router = APIRouter(prefix="/api/retirement", tags=["retirement"])


class UnitsRequest(SessionBody):
    part: str | None = Field(None, description="generation, renewables or storage; blank = every part.")
    year: int | None = Field(None, description="Also say which units are there in this year by build_year and lifetime.")
    retirementConfig: dict[str, Any] | None = Field(None, description="Settings to try; blank = those of the project.")


@router.post("/units")
def units(body: UnitsRequest) -> dict[str, Any]:
    """Per part its settings, MW and MW that may retire; per unit its fixed cost per year, its age and why it may not retire."""
    raw = body.retirementConfig
    if raw is None:
        raw = run_settings.reader().payload_defaults(model_store.get_app_state(body.sessionId))[1].get(OPTION_KEY)
    try:
        return listing.units(loaded_model(body.sessionId, static_only=True), parse(raw), body.part, body.year)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Retirement: {exc}") from exc
