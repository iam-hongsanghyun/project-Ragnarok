"""Retirement by part of the system. Thin wrapper over ``/api/retirement/units``; nothing here imports ``backend.app``.

* ``list_retirement_units`` - read-only: what generation, renewables and storage own and which of it may retire. The settings are written with
  ``set_run_settings`` (``retirementConfig``).
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _RO, get_client, mcp


@mcp.tool(annotations=_RO, description=(
    "Units that may retire, by part of the system, from the sheets and settings alone (nothing is solved). part: generation (every generator but wind and solar, links, "
    "processes), renewables (wind and solar generators) or storage (storage units); blank = all three. year: also say which units are there in that year by build_year "
    "and lifetime (a blank build_year is the year 0, as in PyPSA). Per part its settings, MW and MW that may retire; per unit fixedCostPerMwYear (fom_cost; the older "
    "retirement_fixed_cost where that is blank or 0; unusedCost = a retirement_fixed_cost that differs and is not used) and the reason when it may not. Switch retirement on with set_run_settings({retirementConfig: {enabled: true, units: selected "
    "| all, ..., parts: {storage: {enabled: false}}}}): the values hold for every part, and parts states what one part has of its own (null = the common value again). "
    "What a run retires: get_study_result('retirement'), whose rows name their part and whose closings give unit, year, rule and the fixed cost that ends."))
async def list_retirement_units(part: Literal["generation", "renewables", "storage"] | None = None, year: int | None = None) -> Any:
    client = get_client()
    return await client._post("/api/retirement/units", {"sessionId": client.session_id, "part": part, "year": year})


declare_areas({"list_retirement_units": "studies"})
