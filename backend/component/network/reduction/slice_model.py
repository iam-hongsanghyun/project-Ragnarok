"""Cut a time window or a set of buses out of the model with ``n.slice_network(buses=, snapshots=)`` of PyPSA (P38)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

build_plain = use("network_engine.build_plain")
counts = use("network_engine.counts")
to_workbook = use("network_engine.to_workbook")
read_time = use("utils.read_time")


def slice_model(
    model: dict[str, list[dict[str, Any]]],
    *,
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    start: int | str | None = None,
    end: int | str | None = None,
    buses: list[str] | None = None,
) -> dict[str, Any]:
    """Cut a time window and/or a set of buses out of the model (``n.slice_network``).

    ``start`` / ``end`` are snapshot positions (int, end exclusive) or labels
    (inclusive, as pandas label slicing); ``buses`` keeps those buses and every
    component fully attached to them.
    """
    network = build_plain(model, scenario, options)
    before = counts(network)
    snaps = network.snapshots
    if absent := [str(b) for b in buses or () if str(b) not in network.buses.index]:
        raise HTTPException(status_code=400, detail=f"The model has no bus {', '.join(absent)}.")
    if start is None and end is None and not buses:
        raise HTTPException(status_code=400, detail="Nothing to cut: give the snapshots to keep (start, end), the buses to keep, or both.")
    given = [v for v in (start, end) if v is not None]
    if len({isinstance(v, int) for v in given}) > 1:
        raise HTTPException(status_code=400, detail="Give start and end both as positions or both as times of snapshots.")
    sns: slice | None = None
    if start is not None or end is not None:
        if isinstance(given[0], int):
            low, high = 0 if start is None else start, len(snaps) if end is None else end
            if not 0 <= low < high <= len(snaps):
                raise HTTPException(status_code=400, detail=f"The window {low} to {high} is not in the model: its snapshots have the positions 0 to {len(snaps)} (the end is not kept).")
            sns = slice(low, high)
        else:
            try:
                lo = snaps.get_loc(read_time(start, "start")) if start is not None else 0
                hi = snaps.get_loc(read_time(end, "end")) + 1 if end is not None else len(snaps)
            except (KeyError, ValueError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Window end is not one of the model's snapshots ({snaps[0]} to {snaps[-1]}): {exc}",
                ) from exc
            sns = slice(lo, hi)
    try:
        sliced = network.slice_network(buses=buses or None, snapshots=sns)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"slice failed: {exc}") from exc
    if not len(sliced.snapshots):
        raise HTTPException(status_code=400, detail="The requested window contains no snapshots.")
    return {"model": to_workbook(sliced, model, time_axis="filter"), "before": before, "after": counts(sliced)}
