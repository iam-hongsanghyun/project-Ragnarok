"""Fewer snapshots with PyPSA's own temporal clustering (P35): ``n.cluster.temporal.resample / downsample / segment``."""
from __future__ import annotations

import importlib.util
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

build_plain = use("network_engine.build_plain")
counts = use("network_engine.counts")
to_workbook = use("network_engine.to_workbook")

TEMPORAL_METHODS = ("resample", "downsample", "segment")


def has_tsam() -> bool:
    """``segment`` (TSAM-like) needs the optional ``tsam`` package."""
    return importlib.util.find_spec("tsam") is not None


def temporal_cluster(
    model: dict[str, list[dict[str, Any]]],
    *,
    method: str,
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    offset: str | None = None,
    drop_leap_day: bool = False,
    stride: int | None = None,
    num_segments: int | None = None,
    solver: str = "highs",
    aggregation_rules: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Reduce the time axis with PyPSA's native temporal clustering.

    Snapshot weightings are carried through (a 3-hour resample weights each kept
    snapshot 3.0), which is what makes the reduced model's annual energy and cost
    equal the original's - something hand-rolled striding gets wrong.

    Args:
        method: ``resample`` (``offset`` like ``"3h"``, ``"1D"``), ``downsample``
            (keep every ``stride``-th snapshot, weight x stride) or ``segment``
            (``num_segments`` TSAM-style segments; needs the ``tsam`` package).
        aggregation_rules: per-attribute resample rules (``{"p_max_pu": "mean"}``).

    Returns:
        ``{model, method, before, after}``.

    Raises:
        HTTPException: 400 on bad parameters / missing ``tsam``.
    """
    method = method.lower()
    if method not in TEMPORAL_METHODS:
        raise HTTPException(status_code=400, detail=f"method must be one of {TEMPORAL_METHODS}.")
    network = build_plain(model, scenario, options)
    before = counts(network)
    try:
        if method == "resample":
            if not offset:
                raise HTTPException(status_code=400, detail="The length of a step (offset, such as 3h or 1D) is not given. Enter it in Model > Time > Temporal clustering.")
            kwargs: dict[str, Any] = {"drop_leap_day": drop_leap_day}
            if aggregation_rules:
                kwargs["aggregation_rules"] = aggregation_rules
            reduced = network.cluster.temporal.resample(offset, **kwargs)
        elif method == "downsample":
            if not stride or int(stride) < 2:
                raise HTTPException(status_code=400, detail=f"The stride (stride, 2 or more: every n-th snapshot is kept) is {'not given' if stride is None else f'{stride}, which keeps them all or none'}. Enter it in Model > Time > Temporal clustering.")
            reduced = network.cluster.temporal.downsample(int(stride))
        else:
            if not num_segments or int(num_segments) < 1:
                raise HTTPException(status_code=400, detail=f"The number of segments (numSegments, 1 or more) is {'not given' if num_segments is None else num_segments}. Enter it in Model > Time > Temporal clustering.")
            if not has_tsam():
                raise HTTPException(
                    status_code=400,
                    detail="segment needs the optional 'tsam' package (pip install tsam); use resample/downsample instead.",
                )
            kwargs = {"solver": solver}
            if aggregation_rules:
                kwargs["aggregation_rules"] = aggregation_rules
            reduced = network.cluster.temporal.segment(int(num_segments), **kwargs)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - surface as 400
        raise HTTPException(status_code=400, detail=f"Temporal clustering failed: {exc}") from exc
    reduced = getattr(reduced, "n", reduced)
    return {
        "model": to_workbook(reduced, model, time_axis="blocks"),
        "method": method,
        "before": before,
        "after": counts(reduced),
    }
