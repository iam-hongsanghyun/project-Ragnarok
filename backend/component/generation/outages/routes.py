"""The Force-LP companion step for planned outages, a visible workbook step.

* ``POST /api/model/relax-maintenance`` - ``maintainable`` False on every component (``apply: false`` previews),
  as entries of the log (:mod:`.on_log`).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.hook_registry.table import use
from backend.app.session.loaded import SessionBody

from . import on_log

store = use("log_app.store")
loaded_model = use("session.loaded_model")
relax_maintenance = use("network_engine.relax_maintenance")

router = APIRouter(tags=["operations-modules"])


class RelaxMaintenanceBody(SessionBody):
    apply: bool = True  # false = preview: report what would change, write nothing


@router.post("/api/model/relax-maintenance")
def relax_maintenance_step(body: RelaxMaintenanceBody) -> dict[str, Any]:
    """Entries in the logs of the parts that own the units; applied again they replace those of before."""
    if body.apply:
        return {**store.change(body.sessionId, "Relax maintenance", on_log.write), "applied": True}
    return {"changed": relax_maintenance(loaded_model(body.sessionId, name_session=True))[1], "sheetsWritten": [], "applied": False}
