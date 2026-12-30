"""Line-rating tool: ``apply_seasonal_rating`` (WRITE/GATE), ``Lines.apply_seasonal_rating`` -> ``lines-s_max_pu``.

The values stand in the log of the network.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _needs_confirm, _preview, get_client, mcp

_SEASONAL_DOC = (
    "Write per-snapshot line limits (lines-s_max_pu) from summer/winter MVA ratings, by the rule of PyPSA's "
    "Lines.apply_seasonal_rating. ratings = {line: {summer: MVA, winter: MVA}}, or one for each month, {line: {'1': MVA, ... '12': MVA}}; every rating is needed, a blank one is refused with the line and the season or month; s_nom is unchanged "
    "(the limit is rating / s_nom). summer_months = the months that take the summer rating, needed with summer / winter ratings, "
    "no default (4 to 9 is usual north of the equator, 10 to 3 south of it: ask the user). compose=true multiplies into an existing s_max_pu (keeps N-1 "
    "margins); false overwrites. Needs datetime snapshots. Computed from the original "
    "values, which the log of the network keeps (get_function_log): applied again on a line it REPLACES its earlier rating, also with "
    "compose=true, so a repeat does not multiply twice. mode 'add' leaves the earlier rating, so both act. Take it out with "
    "remove_log_entry or go_back_in_log, function network."
)


@mcp.tool(annotations=_MUT, description=_SEASONAL_DOC)
async def apply_seasonal_rating(
    ratings: dict[str, dict[str, float | None]],
    summer_months: list[int] | None = None,
    compose: bool = True,
    mode: Literal["replace", "add"] = "replace",
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {"ratings": ratings, "summerMonths": summer_months, "compose": compose, "mode": mode}
    # an incomplete call goes to the route, which refuses it and writes nothing, so that the preview says what is missing
    complete = all(v is not None for r in ratings.values() for v in r.values()) and (summer_months or not any("summer" in r for r in ratings.values()))
    if complete and _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Apply seasonal ratings to {len(ratings)} line(s).", args)
    resp = await client.seasonal_rating(**args)
    return {
        "status": "applied",
        "lines": resp.get("lines"),
        "summerMonths": resp.get("summerMonths"),
        "compose": resp.get("compose"),
        "snapshots": resp.get("snapshots"),
        "log": resp.get("log"),
    }


# Tool areas (see catalogue.py).
declare_areas({
    "apply_seasonal_rating": "build",
})
