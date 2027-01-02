"""Demand of the next years, written into the session: growth and drivers (``/api/session/snapshots/...``).

Both write through the log of demand (:mod:`.on_log`): a forecast made again is computed from the original demand and year.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

from . import on_log

store = use("log_app.store")

router = APIRouter(prefix="/api/session", tags=["session"])


def row_hours(model: dict, requested: float) -> float:
    """Hours one snapshot row represents: the workbook's own weighting (the snapshots sheet), else 1 h.

    The request's ``snapshotWeight`` was the run-time stride; there is none any more, so it is only used when the sheet
    carries no weighting and the request asks for more than the default (an old client).
    """
    median_weighting_hours = use("utils.median_weighting_hours")

    authored = median_weighting_hours(model.get("snapshots"))
    if authored:
        return authored
    return requested if requested and requested > 0 else 1.0


def electric_columns(model: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    """The columns of a demand series that are electricity: not a load on a bus of another carrier (hydrogen, heat)."""
    electric_names = use("utils.electric_names")

    electric = electric_names({str(b.get("name")): str(b.get("carrier") or "") for b in model.get("buses") or []})
    other = {str(r.get("name")) for r in model.get("loads") or [] if r.get("bus") not in (None, "") and str(r.get("bus")) not in electric}
    return [c for c in (rows[0] if rows else {}) if c not in other]


class DriverForecast(BaseModel):
    """Body for ``POST /api/session/snapshots/driver-forecast`` (I3).

    Unlike T1's forecast (uniform scale, same shape), this derives a NEW hourly
    shape from drivers: macro growth (population + GDP × elasticity) scales the
    base profile, and electrified heat / EV charging add load following their
    stated seasonal and hourly shapes. Applied to the demand sheet(s); every other
    series is re-dated to the target year unchanged.
    """

    fromYear: int
    toYear: int
    popGrowthPct: float = 0.0
    gdpGrowthPct: float = 0.0
    gdpElasticity: float | None = None  # required while the GDP grows
    heatAddedGWh: float = 0.0
    evAddedGWh: float = 0.0
    heatPeakMonth: int | None = None  # month the heat season peaks in; this or heatMonths is required with heat
    heatMonths: list[float] | None = None  # 12 weights by month
    heatProfile: list[float] | None = None  # 24 weights by hour of day; required with heat
    evProfile: list[float] | None = None  # 24 weights by hour of day; required with EVs
    snapshotWeight: float = 1.0
    growSheets: list[str] | None = None  # default: loads-p_set
    mode: Literal["replace", "add"] = "replace"  # of the forecast that is applied already; add: on top of it
    sessionId: str = "default"


@router.post("/snapshots/driver-forecast")
def driver_forecast_snapshots(payload: DriverForecast) -> dict:
    """Driver-based demand forecast (I3) — evolve the demand SHAPE, not just level."""
    def run(book: Book) -> dict[str, Any]:
        return on_log.drive(
            book, from_year=int(payload.fromYear), to_year=int(payload.toYear), sheets=payload.growSheets or ["loads-p_set"], mode=payload.mode,
            plan={"pop_growth_pct": payload.popGrowthPct, "gdp_growth_pct": payload.gdpGrowthPct, "gdp_elasticity": payload.gdpElasticity,
                  "heat_added_gwh": payload.heatAddedGWh, "ev_added_gwh": payload.evAddedGWh,
                  **{k: v for k, v in (("heat_peak_month", payload.heatPeakMonth), ("heat_months", payload.heatMonths), ("heat_profile", payload.heatProfile),
                                       ("ev_profile", payload.evProfile)) if v is not None}},
            step_hours=row_hours({"snapshots": book.rows("snapshots") or []}, payload.snapshotWeight), electric=lambda rows: electric_columns(book.model(), rows),
        )

    return store.changed(payload.sessionId, f"Forecast of the demand of {payload.toYear} by drivers", run)


class SnapshotForecast(BaseModel):
    """Body for ``POST /api/session/snapshots/forecast`` (T1 multi-year).

    Project the demand series to a future year. ``cagr`` / ``linear`` apply a
    user growth ``%`` to the current series (whole window shifted forward).
    ``regression`` / ``arima`` / ``prophet`` instead FIT the demand trend on the
    series' annual totals (needs ≥3 years of history), project the ``from_year``
    window forward to ``to_year``, and scale it by the fitted factor.
    Availability sheets (p_max_pu) are re-dated but never grown.
    """

    fromYear: int
    toYear: int
    growthPct: float | None = None  # needed for cagr and linear
    method: Literal["cagr", "linear", "regression", "arima", "prophet"] = "cagr"
    arimaOrder: list[int] | None = Field(None, min_length=3, max_length=3)  # p, d, q; required for arima
    growSheets: list[str] | None = None  # default: demand (loads-p_set)
    mode: Literal["replace", "add"] = "replace"  # of the forecast that is applied already; add: on top of it
    sessionId: str = "default"


@router.post("/snapshots/forecast")
def forecast_snapshots(payload: SnapshotForecast) -> dict:
    """Project the session's series to ``toYear`` with demand growth (T1(b)). The answer has the year it started from and the factor."""
    return store.changed(payload.sessionId, f"Forecast of the demand of {payload.toYear}", lambda book: on_log.grow(
        book, from_year=int(payload.fromYear), to_year=int(payload.toYear), growth_pct=payload.growthPct, method=payload.method, sheets=payload.growSheets or ["loads-p_set"], mode=payload.mode,
        arima_order=payload.arimaOrder))
