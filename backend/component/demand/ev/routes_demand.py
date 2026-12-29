"""EV movement in the demand series, written into the session (``/api/session/snapshots/ev-demand``)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

from . import on_log

store = use("log_app.store")
electric_columns = use("forecast.electric_columns")
row_hours = use("forecast.row_hours")

router = APIRouter(prefix="/api/session", tags=["session"])


class EvDemand(BaseModel):
    """Body for ``POST /api/session/snapshots/ev-demand`` (M4, minimal cut).

    Reshape per-region demand from an EV fleet's movement: home-charging energy
    lands on each region's home share by the home profile; workplace charging
    lands on the work shares by the work profile — the energy follows the fleet's location
    by time of day (the region-to-region shift, without new components).
    """

    fleetSize: float
    kwhPerVehicleDay: float | None = None  # required with vehicles
    homeChargingShare: float | None = None  # required with vehicles
    homeShares: dict[str, float] | None = None
    workShares: dict[str, float] | None = None
    homeProfile: list[float] | None = None  # 24 weights by hour of day; required while energy is charged at home
    workProfile: list[float] | None = None  # 24 weights by hour of day; required while energy is charged at work
    snapshotWeight: float = 1.0
    sheet: str = "loads-p_set"
    mode: Literal["replace", "add"] = "replace"  # of the charging load that is applied already; add: on top of it
    sessionId: str = "default"


@router.post("/snapshots/ev-demand")
def ev_demand_snapshots(payload: EvDemand) -> dict:
    """Apply the EV-fleet demand reshaping to the demand series (M4), computed from the original demand."""
    def run(book: Book) -> dict[str, Any]:
        if not book.rows(payload.sheet):
            raise ValueError(f"No {payload.sheet!r} series in the model.")
        return on_log.add_load(
            book, payload.sheet, fleet_size=payload.fleetSize, kwh_per_vehicle_day=payload.kwhPerVehicleDay, home_charging_share=payload.homeChargingShare,
            home_shares=payload.homeShares, work_shares=payload.workShares, mode=payload.mode, home_profile=payload.homeProfile, work_profile=payload.workProfile,
            step_hours=row_hours({"snapshots": book.rows("snapshots") or []}, payload.snapshotWeight), electric=lambda rows: electric_columns(book.model(), rows),
        )

    return store.changed(payload.sessionId, "Charging load of EVs in the demand", run)
