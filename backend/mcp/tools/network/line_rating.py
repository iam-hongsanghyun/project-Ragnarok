"""Line-rating tool: ``apply_seasonal_rating`` (WRITE/GATE), ``Lines.apply_seasonal_rating`` -> ``lines-s_max_pu``.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _needs_confirm, _preview, get_client, mcp


_SEASONAL_DOC = (
    "Write per-snapshot line limits (lines-s_max_pu) from summer/winter MVA ratings, via PyPSA's "
    "Lines.apply_seasonal_rating. ratings = {line: {summer: MVA, winter: MVA}}; s_nom is unchanged "
    "(the limit is rating / s_nom). summer_months defaults to the northern hemisphere 4-9; pass "
    "[10,11,12,1,2,3] for the southern. compose=true multiplies into an existing s_max_pu (keeps N-1 "
    "margins); false overwrites. Needs datetime snapshots. Replaces the working model on confirm."
)


@mcp.tool(annotations=_MUT, description=_SEASONAL_DOC)
async def apply_seasonal_rating(
    ratings: dict[str, dict[str, float]],
    summer_months: list[int] | None = None,
    compose: bool = True,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {"ratings": ratings, "summerMonths": summer_months, "compose": compose}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Apply seasonal ratings to {len(ratings)} line(s).", args)
    resp = await client.seasonal_rating(**args)
    await client.save_model(resp["model"])
    return {
        "status": "applied",
        "lines": resp.get("lines"),
        "summerMonths": resp.get("summerMonths"),
        "compose": resp.get("compose"),
        "snapshots": resp.get("snapshots"),
    }


# Tool areas (see catalogue.py).
declare_areas({
    "apply_seasonal_rating": "build",
})
