"""Demand module: growth of a demand series to another year.

PyPSA takes the loads as authored. This module is what turns "this year's profile" into "the profile for the
study year" *before* the model is sent to PyPSA, and writes the result into the workbook as visible rows:

* :func:`growth_factor` - compound or linear growth over a number of years;
* :func:`estimate_growth_factor` - a trend fitted on the series' own annual totals (log-linear OLS, ARIMA, Prophet).

The session endpoints (``/api/session/...``) call these. Moving rows onto new snapshots: :mod:`backend.app.session.timeseries`.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

read_time = use("utils.read_time")
UnclearDateError = use("utils.UnclearDateError")


def growth_factor(growth_pct: float, delta_years: int, method: str = "cagr") -> float:
    """Multiplicative growth over ``delta_years`` (T1 forecast).

    ``cagr``: ``(1 + g)^Δ`` (compound); ``linear``: ``1 + g·Δ``.
    """
    g = float(growth_pct) / 100.0
    if method == "linear":
        return 1.0 + g * delta_years
    return (1.0 + g) ** delta_years


# ── Statistical multi-year forecast (T1 "finalise": ARIMA / Prophet / trend) ──
STAT_METHODS = ("regression", "arima", "prophet")


def annual_totals(rows_by_sheet: dict[str, list[dict[str, Any]]]) -> dict[int, float]:
    """Sum the numeric values of the given series sheets per calendar year.

    ``rows_by_sheet`` maps a series-sheet name to its wide rows; the year is read
    from each row's index (snapshot) column. Used to fit a demand-growth trend.
    """
    totals: dict[int, float] = {}
    for rows in rows_by_sheet.values():
        if not rows:
            continue
        series_index_col = use("session.series_index_col")  # lazy: timeseries re-exports this module
        index_col = series_index_col(list(rows[0].keys()))
        for r in rows:
            try:
                year = read_time(str(r.get(index_col)), str(index_col)).year
            except UnclearDateError:
                raise
            except Exception:  # noqa: BLE001
                continue
            s = sum(
                float(v) for k, v in r.items()
                if k != index_col and isinstance(v, (int, float)) and not isinstance(v, bool)
            )
            totals[year] = totals.get(year, 0.0) + s
    return totals


def estimate_growth_factor(
    rows_by_sheet: dict[str, list[dict[str, Any]]],
    from_year: int,
    to_year: int,
    method: str,
    arima_order: list[int] | None = None,
) -> tuple[float, str]:
    """Fit a demand-growth trend on the series' annual totals and project the
    multiplicative factor from ``from_year`` to ``to_year`` (T1 forecast).

    ``regression`` = log-linear OLS (keyless), ``arima`` = statsmodels
    ARIMA of ``arima_order`` (p, d, q; needed for it), ``prophet`` = Prophet — all on the annual totals. Needs ≥3
    distinct years of history; raises :class:`ValueError` otherwise (the caller
    turns that into a 400 pointing the user at CAGR/linear).

    Algorithm:
        $$ f = \\hat{y}(t_\\text{to}) \\,/\\, \\hat{y}(t_\\text{from}) $$
        ASCII: factor = projected_total(to_year) / baseline_total(from_year).
    """
    if method == "arima" and not arima_order:
        raise ValueError("Demand forecast: arimaOrder (p, d, q) is required for the method arima. Enter it in the demand forecast.")
    totals = annual_totals(rows_by_sheet)
    years = sorted(totals)
    if len(years) < 3:
        raise ValueError(
            f"'{method}' needs at least 3 years of history in the demand series "
            f"(found {len(years)}). Import more years, or use CAGR/linear with a growth %."
        )
    x = np.asarray(years, dtype=float)
    y = np.asarray([totals[yr] for yr in years], dtype=float)
    if method != "regression":  # a trend has a value for every year; these two start from the total of the year itself
        for key, year, lacks in (("fromYear", from_year, not totals.get(from_year)), ("toYear", to_year, method == "arima" and to_year <= years[-1] and to_year not in totals)):
            if lacks:
                raise ValueError(f"Demand forecast: the demand series has no demand in {year} ({key}); it has {years[0]} to {years[-1]}. "
                                 "Enter a year that it has, or use the method regression.")
    base = totals.get(from_year, 0.0)  # only the two read it

    if method == "regression":
        mask = y > 0
        slope, intercept = np.polyfit(x[mask], np.log(y[mask]), 1)
        proj = float(np.exp(intercept + slope * to_year))
        proj_from = float(np.exp(intercept + slope * from_year))
        factor = proj / max(proj_from, 1e-9)
        note = f"log-linear trend ≈ {(np.exp(slope) - 1) * 100:.1f} %/yr"
    elif method == "arima":
        import warnings

        p, d, q = arima_order
        from statsmodels.tsa.arima.model import ARIMA

        ser = pd.Series(y, index=pd.PeriodIndex([pd.Period(int(yr), freq="Y") for yr in years], freq="Y"))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # non-stationary starts / small-sample notes
            fit = ARIMA(ser, order=(p, d, q)).fit()
            if to_year > years[-1]:
                proj = float(fit.forecast(steps=to_year - years[-1]).iloc[-1])
            else:
                proj = float(totals[to_year])
        factor = proj / base
        note = f"ARIMA({p},{d},{q}) on annual totals"
    elif method == "prophet":
        import logging

        logging.getLogger("cmdstanpy").setLevel(logging.ERROR)
        from prophet import Prophet

        df = pd.DataFrame({"ds": pd.to_datetime([f"{yr}-01-01" for yr in years]), "y": y})
        m = Prophet(yearly_seasonality=False, weekly_seasonality=False, daily_seasonality=False)
        m.fit(df)
        pred = m.predict(pd.DataFrame({"ds": pd.to_datetime([f"{to_year}-01-01"])}))
        factor = float(pred["yhat"].iloc[0]) / base
        note = "Prophet on annual totals"
    else:
        raise ValueError(f"unknown forecast method: {method!r}")
    if factor < 0:
        return 0.0, f"{note}; the trend falls below 0 by {to_year}, so the demand is 0"
    return factor, note
