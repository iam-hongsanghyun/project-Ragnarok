"""Cut a time window or a set of buses out of the model with ``n.slice_network(buses=, snapshots=)`` of PyPSA (P38)."""
from __future__ import annotations

from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use

build_plain = use("network_engine.build_plain")
counts = use("network_engine.counts")
to_workbook = use("network_engine.to_workbook")
read_time = use("utils.read_time")


def _position(snaps: pd.Index, bound: int | str, which: str) -> int:
    """The position of ``start`` or ``end`` in the snapshots, ``end`` as the first one left out. Refuses a bound outside the model."""
    if isinstance(bound, int):
        if not 0 <= bound <= len(snaps):
            raise HTTPException(status_code=400, detail=f"{which} {bound} is not a position in the model: it has {len(snaps)} snapshots, so 0 to {len(snaps)}.")
        return bound
    try:
        return int(snaps.get_loc(read_time(bound, which))) + (which == "end")
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{which} {bound!r} is not one of the model's snapshots ({snaps[0]} to {snaps[-1]}).") from exc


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
    if unknown := [b for b in buses or [] if str(b) not in network.buses.index]:
        raise HTTPException(status_code=400, detail=f"The model has no bus {', '.join(map(repr, unknown))}.")
    if start is None and end is None and not buses:
        raise HTTPException(status_code=400, detail="Nothing to cut: give the snapshots to keep (start, end), the buses to keep, or both.")
    if len({isinstance(v, int) for v in (start, end) if v is not None}) > 1:
        raise HTTPException(status_code=400, detail="Give start and end both as positions or both as times of snapshots.")
    sns: slice | None = None
    if start is not None or end is not None:
        lo = 0 if start is None else _position(snaps, start, "start")
        hi = len(snaps) if end is None else _position(snaps, end, "end")
        if lo >= hi:
            raise HTTPException(status_code=400, detail=f"The window is empty: start {start!r} is not before end {end!r}.")
        sns = slice(lo, hi)
    try:
        sliced = network.slice_network(buses=buses or None, snapshots=sns)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"slice failed: {exc}") from exc
    if not len(sliced.snapshots):
        raise HTTPException(status_code=400, detail="The requested window contains no snapshots.")
    return {"model": to_workbook(sliced, model, time_axis="filter"), "before": before, "after": counts(sliced)}
