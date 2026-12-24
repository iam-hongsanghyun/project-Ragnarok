"""The Force-LP companion step for planned outages, a visible workbook step.

* ``POST /api/model/relax-maintenance`` - ``maintainable`` False on every component (``apply: false`` previews).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.run.engine.network.force_lp import relax_maintenance
from backend.app.session import model_store
from backend.app.session.loaded import SessionBody, loaded_model

router = APIRouter(tags=["operations-modules"])


class RelaxMaintenanceBody(SessionBody):
    apply: bool = True  # false = preview: report what would change, write nothing


@router.post("/api/model/relax-maintenance")
def relax_maintenance_step(body: RelaxMaintenanceBody) -> dict[str, Any]:
    model = loaded_model(body.sessionId, name_session=True)
    out, changed = relax_maintenance(model)
    sheets = {sheet: out[sheet] for sheet in {c["sheet"] for c in changed}}
    if sheets and body.apply:
        model_store.merge_static_model(body.sessionId, sheets)
    return {"changed": changed, "sheetsWritten": sorted(sheets) if body.apply else [], "applied": body.apply}
