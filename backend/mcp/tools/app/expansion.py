"""Expansion by part of the system. Thin wrapper over ``/api/expansion/room``; nothing here imports ``backend.app``.

* ``list_expansion_room`` - read-only: what generation, renewables, storage and the network can still expand, and the limits that concern each.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(annotations=_RO, description=(
    "What can still be expanded, by part of the system, from the sheets alone (nothing is solved). part: generation (every generator but wind and solar, processes, links that "
    "do not join two electric buses), renewables (wind and solar generators), storage (storage units; stores in MWh) or network (lines, transformers, links between "
    "electric buses); blank = all four. candidates: assets with *_nom_extendable, their size now, least, most (null = no limit) and room. projects and lines: the "
    "RAGNAROK_SimProjects and RAGNAROK_SimLines of the market simulation with MW used and left; room also counts the total limits from the year a project comes online. limits: rows of "
    "RAGNAROK_SimBuildLimits; growth: max_growth and max_relative_growth of the carriers; each names the parts it concerns. year: blank = the first year of the market run "
    "settings. Change them with edit_sheet, set_capacity_limit and set_carrier_growth_limit."))
async def list_expansion_room(part: Literal["generation", "renewables", "storage", "network"] | None = None, year: int | None = None) -> Any:
    client = get_client()
    return await client._post("/api/expansion/room", {"sessionId": client.session_id, "part": part, "year": year})


declare_areas({"list_expansion_room": "studies"})
