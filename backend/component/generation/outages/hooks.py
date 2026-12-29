"""Outages and maintenance of generation: every generator but wind and solar, and links and processes that give electricity."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use
from backend.app.outages import parts

from . import on_log as _on_log  # noqa: F401 - registers its operation

is_variable_renewable = use("utils.is_variable_renewable")
WATER_BUS_UNIT = use("plants_generation.WATER_BUS_UNIT")


def _owns(assets: parts.Assets, sheet: str, row: dict[str, Any]) -> bool:
    return not is_variable_renewable(str(row.get("carrier") or "")) if sheet == "generators" else assets.gives_power(sheet, row)


def _fails(assets: parts.Assets, sheet: str, row: dict[str, Any]) -> str:
    """A generator always. The inflow and the outlet of a hydro cascade are water, not units: only a rate they state themselves counts."""
    if sheet != "generators":
        return parts.STATED
    return parts.STATED if assets.buses.get(str(row.get("bus")), {}).get("unit") == WATER_BUS_UNIT else parts.DEFAULT


parts.register(parts.Part(
    key="generation",
    sheets=("generators", "links", "processes"),
    owns=_owns,
    fails=_fails,
    settings=(*parts.SAMPLING, *parts.PLACING),
    note="In a chain a generator or a link only fails when it states forced_outage_rate and mean_time_to_repair (or a partial outage); without them it has no outage. A "
         "process never fails. The reliability studies after a solve need a rate and a repair time for every generator: its own, or the one of the study (outageMcConfig, elccConfig, convergenceConfig).",
))
