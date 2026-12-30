"""Seasonal line rating of the session model, ``/api/transform/seasonal-rating``. It writes the series into the session, through the log of the network."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.hook_registry.table import use

from . import on_log

store = use("log_app.store")
loaded_model = use("session.loaded_model")

router = APIRouter(tags=["pypsa-io"])


class SeasonalRatingRequest(BaseModel):
    sessionId: str
    # {line: {"summer": MVA, "winter": MVA}} or a rating for each month, {line: {"1": MVA, ... "12": MVA}}
    ratings: dict[str, dict[str, float | None]]
    summerMonths: list[int] | None = None  # needed with summer and winter ratings; not with twelve monthly ones
    compose: bool = True
    mode: Literal["replace", "add"] = "replace"  # of a rating that is applied already; add: on top of it


@router.post("/api/transform/seasonal-rating")
def seasonal_rating(req: SeasonalRatingRequest) -> dict[str, Any]:
    """Write ``lines-s_max_pu`` from summer and winter ratings by line, computed from the original limits.

    ``model`` of the answer is the model as it is saved now, with the sheets of the log: nothing has to be saved again.
    """
    try:
        found = store.change(
            req.sessionId, f"Seasonal rating of {len(req.ratings)} line(s)", lambda book: on_log.rate(book, req.ratings, req.summerMonths, req.compose, req.mode),
            lambda book, done: {**{k: v for k, v in done.items() if k != "ids"}, "log": book.view(ids=done["ids"])},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": loaded_model(req.sessionId), **found}
