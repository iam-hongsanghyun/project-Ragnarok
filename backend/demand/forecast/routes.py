"""Demand of the next years, written into the session: growth and drivers (``/api/session/snapshots/...``)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.session import model_store
from backend.demand.flexible.rows import follow_peaks, load_peaks

router = APIRouter(prefix="/api/session", tags=["session"])


def row_hours(model: dict, requested: float) -> float:
    """Hours one snapshot row represents: the workbook's own weighting (the snapshots sheet), else 1 h.

    The request's ``snapshotWeight`` was the run-time stride; there is none any more, so it is only used when the sheet
    carries no weighting and the request asks for more than the default (an old client).
    """
    from backend.app.utils.weightings import median_weighting_hours

    authored = median_weighting_hours(model.get("snapshots"))
    if authored:
        return authored
    return requested if requested and requested > 0 else 1.0


def electric_columns(model: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    """The columns of a demand series that are electricity: not a load on a bus of another carrier (hydrogen, heat)."""
    from backend.app.utils.electric import electric_names

    electric = electric_names({str(b.get("name")): str(b.get("carrier") or "") for b in model.get("buses") or []})
    other = {str(r.get("name")) for r in model.get("loads") or [] if r.get("bus") not in (None, "") and str(r.get("bus")) not in electric}
    return [c for c in (rows[0] if rows else {}) if c not in other]


def move_flexible_demand(model: dict[str, Any], delta: int) -> None:
    """``start`` and ``end`` of the flexible demand resources move ``delta`` years, with the snapshots they name."""
    from backend.app.session import timeseries
    from backend.demand.flexible import flex

    if model.get(flex.SHEET):
        model[flex.SHEET] = [
            {k: timeseries.shift_snapshot_year(str(v), delta) if k in ("start", "end") and not flex.blank(v) else v for k, v in row.items()}
            for row in model[flex.SHEET]
        ]


class DriverForecast(BaseModel):
    """Body for ``POST /api/session/snapshots/driver-forecast`` (I3).

    Unlike T1's forecast (uniform scale, same shape), this derives a NEW hourly
    shape from drivers: macro growth (population + GDP × elasticity) scales the
    base profile, and electrified heat / EV charging add load following their
    own seasonal/diurnal templates. Applied to the demand sheet(s); every other
    series is re-dated to the target year unchanged.
    """

    fromYear: int
    toYear: int
    popGrowthPct: float = 0.0
    gdpGrowthPct: float = 0.0
    gdpElasticity: float = 0.5
    heatAddedGWh: float = 0.0
    evAddedGWh: float = 0.0
    snapshotWeight: float = 1.0
    growSheets: list[str] | None = None  # default: loads-p_set
    sessionId: str = "default"


@router.post("/snapshots/driver-forecast")
def driver_forecast_snapshots(payload: DriverForecast) -> dict:
    """Driver-based demand forecast (I3) — evolve the demand SHAPE, not just level."""
    from backend.app.session import timeseries
    from . import drivers as demand_drivers

    model = model_store.load_full_model(payload.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    delta = int(payload.toYear) - int(payload.fromYear)
    peaks = load_peaks(model)
    grow = set(payload.growSheets or ["loads-p_set"])
    if not any(model.get(s) for s in grow):
        raise HTTPException(
            status_code=400,
            detail=f"No demand series to forecast ({', '.join(sorted(grow))} not in the model).",
        )

    meta: dict = {}
    new_snaps: list[str] = []
    for sheet, rows in list(model.items()):
        if not model_store.is_series_sheet(sheet, rows) or not rows:
            continue
        if sheet in grow:
            new_rows, meta = demand_drivers.driver_demand_forecast(
                rows,
                from_year=int(payload.fromYear),
                to_year=int(payload.toYear),
                pop_growth_pct=payload.popGrowthPct,
                gdp_growth_pct=payload.gdpGrowthPct,
                gdp_elasticity=payload.gdpElasticity,
                heat_added_gwh=payload.heatAddedGWh,
                ev_added_gwh=payload.evAddedGWh,
                snapshot_weight=row_hours(model, payload.snapshotWeight),
                electric=electric_columns(model, rows),
            )
        else:
            # Non-demand series (availability, prices) are re-dated, never grown.
            index_col = timeseries.series_index_col(list(rows[0].keys()))
            new_rows = [
                {k: (timeseries.shift_snapshot_year(str(v), delta) if k == index_col else v)
                 for k, v in r.items()}
                for r in rows
            ]
        model[sheet] = new_rows
        if sheet in grow and new_rows:
            idx = timeseries.series_index_col(list(new_rows[0].keys()))
            new_snaps = [str(r.get(idx)) for r in new_rows]

    if new_snaps:
        kept = model.get("snapshots") or [{"snapshot": s} for s in new_snaps]
        moved = delta if model.get("snapshots") else 0
        model["snapshots"] = [{**s, "snapshot": timeseries.shift_snapshot_year(str(s.get("snapshot")), moved)} for s in kept]
    move_flexible_demand(model, delta)
    follow_peaks(model, peaks)
    model_store.resave_model(payload.sessionId, model)
    return {"snapshots": len(new_snaps), **meta}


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
    growthPct: float = 0.0
    method: str = "cagr"  # cagr | linear | regression | arima | prophet
    growSheets: list[str] | None = None  # default: demand (loads-p_set)
    sessionId: str = "default"


@router.post("/snapshots/forecast")
def forecast_snapshots(payload: SnapshotForecast) -> dict:
    """Project the session's series to ``toYear`` with demand growth (T1(b))."""
    from backend.app.session import timeseries
    from . import growth

    model = model_store.load_full_model(payload.sessionId)
    if not model:
        raise HTTPException(status_code=400, detail="No working model in this session.")
    from_year, to_year = int(payload.fromYear), int(payload.toYear)
    delta = to_year - from_year
    peaks = load_peaks(model)
    grow = set(payload.growSheets or ["loads-p_set"])
    method = payload.method if payload.method in ("cagr", "linear", *growth.STAT_METHODS) else "cagr"

    note = ""
    fit_window = method in growth.STAT_METHODS
    if fit_window:
        grow_present = {s: model[s] for s in grow if model.get(s)}
        if not grow_present:
            raise HTTPException(status_code=400,
                                detail=f"No demand series to fit ({', '.join(sorted(grow))} not in the model).")
        try:
            factor, note = growth.estimate_growth_factor(grow_present, from_year, to_year, method)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        factor = growth.growth_factor(payload.growthPct, delta, method)

    grown: list[str] = []
    for sheet, rows in list(model.items()):
        if not model_store.is_series_sheet(sheet, rows) or not rows:
            continue
        index_col = timeseries.series_index_col(list(rows[0].keys()))
        scale = factor if sheet in grow else 1.0
        # Statistical methods project only the from_year window; cagr/linear shift
        # the whole current series forward.
        src = rows
        if fit_window:
            base = [r for r in rows if timeseries.year_of(r.get(index_col)) == from_year]
            src = base or rows
        new_rows: list[dict[str, Any]] = []
        for r in src:
            nr: dict[str, Any] = {}
            for k, v in r.items():
                if k == index_col:
                    nr[k] = timeseries.shift_snapshot_year(str(v), delta)
                elif scale != 1.0 and isinstance(v, (int, float)) and not isinstance(v, bool):
                    nr[k] = v * scale
                else:
                    nr[k] = v
            new_rows.append(nr)
        model[sheet] = new_rows
        if scale != 1.0:
            grown.append(sheet)

    snaps = model.get("snapshots") or []
    kept = [s for s in snaps if not fit_window or timeseries.year_of(s.get("snapshot")) == from_year] or snaps
    model["snapshots"] = [
        {**s, "snapshot": timeseries.shift_snapshot_year(str(s.get("snapshot")), delta)} for s in kept
    ]

    move_flexible_demand(model, delta)
    follow_peaks(model, peaks)
    model_store.resave_model(payload.sessionId, model)
    reached = timeseries.year_of(model["snapshots"][0]["snapshot"]) if model["snapshots"] else None
    return {"toYear": reached or to_year, "growthFactor": round(factor, 4), "grown": grown, "method": method, "note": note}
