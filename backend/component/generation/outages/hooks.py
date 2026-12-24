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
    settings=("defaultOutageRate", *parts.SAMPLING, *parts.PLACING),
    note="A generator with a blank forced_outage_rate has the default rate; a link only fails when it states a rate, and a process never. The reliability studies "
         "after a solve sample generators only and have default rates of their own (outageMcConfig, elccConfig, convergenceConfig).",
))
