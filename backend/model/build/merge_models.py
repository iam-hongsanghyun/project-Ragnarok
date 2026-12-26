"""Merge another network into the model with ``n.merge(other)`` of PyPSA (P39)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
carry_own_columns = use("network_engine.carry_own_columns")
build_plain = use("network_engine.build_plain")
counts = use("network_engine.counts")
to_workbook = use("network_engine.to_workbook")


def merge_models(
    model: dict[str, list[dict[str, Any]]],
    other: dict[str, list[dict[str, Any]]],
    *,
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    components_to_skip: list[str] | None = None,
    with_time: bool = True,
) -> dict[str, Any]:
    """Merge ``other`` into ``model`` (``n.merge``): union of components, names must be unique.

    Raises:
        HTTPException: 400 when component names collide or the merge fails.
    """
    base = build_plain(model, scenario, options)
    extra = build_plain(other, scenario, options)
    before = counts(base)
    try:
        merged = base.merge(extra, components_to_skip=components_to_skip, inplace=False, with_time=with_time)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"merge failed: {exc}") from exc
    joined = to_workbook(merged, model, time_axis="filter")
    carry_own_columns(joined, other)
    return {
        "model": joined,
        "before": before,
        "after": counts(merged),
        "merged": counts(extra),
    }
