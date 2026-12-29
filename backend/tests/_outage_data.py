"""Outage data for a small model whose units state none: a chain has no rate of its own to give them."""

from __future__ import annotations

from typing import Any

from backend.app.outages import parts


def with_outages(model: dict[str, Any], rate: float, hours: float) -> dict[str, Any]:
    """``model`` (changed in place) with ``rate`` for every dispatchable generator that states none, and ``hours`` where a rate has no repair time."""
    assets = parts.Assets(model)
    for sheet in ("generators", "links"):
        for row in model.get(sheet) or []:
            if sheet == "generators" and parts.fails(assets, sheet, row) == parts.DEFAULT and row.get("forced_outage_rate") is None:
                row["forced_outage_rate"] = rate
            if row.get("forced_outage_rate") is not None and row.get("mean_time_to_repair") is None:
                row["mean_time_to_repair"] = hours
    return model
