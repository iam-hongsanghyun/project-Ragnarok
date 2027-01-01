"""``GET /api/module-register``: every function of the program with its place, its pages, what it solves and what it takes in.

The data is the file of :mod:`backend.module_register`; how it is made and read: ``docs/module-register.md``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend import experimental, module_register

from .table import use

router = APIRouter(prefix="/api", tags=["modules"])


@router.get("/module-register")
def get_module_register(
    session_id: str = Query("default"),
    function: str | None = Query(None, description="The id of one function, as market/fuel; absent = all."),
) -> dict[str, Any]:
    """The register without what is experimental while the switch of the project is off. With ``function`` that one and its sheets."""
    state = use("session.model_store").get_app_state(session_id)
    register = module_register.shown(experimental.switch_is_on(state))
    if function is None:
        return register
    try:
        return module_register.function_of(register, function)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"{exc.args[0]}. An experimental function is listed only while Experimental functions are on in Settings.") from None
