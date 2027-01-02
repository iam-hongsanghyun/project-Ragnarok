"""Outages and maintenance of generation: every generator but wind and solar, and links and processes that give electricity."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from backend.app.hook_registry.table import use
from backend.app.outages import parts

from . import on_log as _on_log  # noqa: F401 - registers its operation

Study = use("hook_registry.Study")
mh = use("hook_registry.module_hooks")
is_variable_renewable = use("utils.is_variable_renewable")
maintenance = use("outages_app.maintenance")
view = use("outages_app.view")
need_refusal = use("network_engine.maintenance_under_force_lp")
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


def _guard(ctx: mh.RunContext) -> None:
    """Before the run: the maintenance that the solve is to place must be readable and possible, and Force-LP cannot place any."""
    waiting = {*maintenance.needs(ctx.model or {})}
    try:
        for sheet in ("generators", "links", "processes"):
            for row in (ctx.model or {}).get(sheet) or []:
                at = (sheet, str(row.get("name")))
                if " ".join(at) not in waiting:
                    continue
                stated = {c: view.planned(at, c, row.get(c)) for c in ("maintenance_duration", "maintenance_events", "maintenance_pu")}
                if not stated["maintenance_duration"]:
                    raise ValueError(
                        f"{' '.join(at)}: maintainable is on and maintenance_duration (hours of one outage, above 0) is not given. "
                        "Enter it in Model > Outages, or turn maintainable off."
                    )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if waiting and ctx.options.get("forceLp"):
        raise HTTPException(status_code=400, detail=need_refusal(sorted(waiting)))


mh.register("guard", "maintenance-guard", _guard, module="generation/outages", order=34)


def _routes() -> list[APIRouter]:
    from . import routes

    return [routes.router]


mh.register("routes", "generation-outages", _routes, module="generation/outages")
mh.register("study_index", "maintenance", lambda: [
    Study("maintenance", "Scheduled maintenance outcome", ("maintenance",), hook=None,
          enable="Maintenance set on units (set_maintenance)."),
], module="generation/outages")
