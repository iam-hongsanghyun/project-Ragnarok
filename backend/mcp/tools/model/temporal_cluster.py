"""Temporal clustering: ``temporal_cluster`` (WRITE/GATE), fewer snapshots.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _apply_model, _needs_confirm, _outcome, get_client, mcp


@mcp.tool(
    annotations=_MUT,
    description="Reduce the number of snapshots (representative days, resampling, downsampling) to speed up a run, with PyPSA's native temporal clustering and replace the working model. method: resample (offset like '3h' or '1D', optional drop_leap_day, aggregation_rules), downsample (stride >= 2) or segment (num_segments contiguous TSAM segments via tsam 4.1.1, installed in the backend; solver names the MIP solver tsam uses, default highs). Snapshot weightings keep annual energy and cost correct. This is the VISIBLE way to change the resolution (the run option snapshotWeight > 1 is refused): resample writes the reduced snapshots, the weightings and block-mean series into the workbook; downsample is PyPSA's point sampling (every stride-th snapshot, weight x stride). Without confirm=true it returns the snapshots, buses and weighted hours before and after; nothing is written.",
)
async def temporal_cluster(
    method: str = "resample",
    offset: str | None = None,
    stride: int | None = None,
    num_segments: int | None = None,
    drop_leap_day: bool = False,
    aggregation_rules: dict[str, str] | None = None,
    solver: str | None = None,
    confirm: bool = False,
) -> Any:
    args = {"method": method, "offset": offset, "stride": stride, "numSegments": num_segments,
            "dropLeapDay": drop_leap_day, "aggregationRules": aggregation_rules, "solver": solver}
    resp = await get_client().temporal_cluster(**{k: v for k, v in args.items() if v is not None})
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome(f"Temporal clustering ({method}) of the working model.", args, resp)
    return await _apply_model(get_client(), resp)


# Tool areas (see catalogue.py).
declare_areas({
    "temporal_cluster": "transforms",
})
