"""The model of a session as a route needs it: loaded, or the request is refused with a 400."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from . import model_store


class SessionBody(BaseModel):
    sessionId: str = "default"


class TransformBody(SessionBody):
    """Body of a transform of the network: the session, and the run settings the network is built with."""

    scenario: dict[str, Any] | None = None
    options: dict[str, Any] | None = None


def loaded_model(session_id: str, *, static_only: bool = False, name_session: bool = False) -> dict[str, list[dict[str, Any]]]:
    """The working model of a session; ``name_session``: the refusal says which session holds none."""
    model = model_store.load_full_model(session_id, static_only=static_only)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}." if name_session else "No working model in this session.")
    return model


def write_sheets(session_id: str, model: dict[str, list[dict[str, Any]]], sheets: dict[str, list[dict[str, Any]]]) -> None:
    """Write the changed ``sheets`` of ``model`` into the session."""
    merged = {**model, **sheets}
    if model_store.merge_static_model(session_id, merged) is None:
        raise HTTPException(status_code=400, detail="No session to write into.")
