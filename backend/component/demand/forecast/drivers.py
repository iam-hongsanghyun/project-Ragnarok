"""Driver-based demand forecast (I3) — a future demand series with an EVOLVED shape.

T1's forecast scales an existing series (same shape, bigger numbers). I3 derives
a *new* shape from exogenous drivers: macro growth (population + GDP) scales the
base profile, while electrification adds load components that follow their own
hourly patterns, heat and EV charging. A decade out, the peak can move to
a winter evening even though the base shape was summer-peaking: exactly the
effect pathway studies need and uniform scaling cannot produce.

Algorithm (per snapshot t, per load column c):
    $$ d'_{c,t} = g \\cdot d_{c,t} + s_c\\,(H\\,h_t + E\\,e_t), \\quad
       g = (1+p)^{\\Delta}\\,(1+\\varepsilon\\,y)^{\\Delta} $$
    ASCII: new = macro_factor*base + share_c*(heat_MWh*heat_shape + ev_MWh*ev_shape)

Symbols: p = population growth [1/yr], y = GDP growth [1/yr], ε = demand-GDP
elasticity [-], Δ = toYear − fromYear [yr]; H, E = added heat / EV energy over
the modeled window [MWh], scaled from annual GWh by (window hours / 8760);
h_t, e_t = unit-sum hourly shapes; s_c = column c's share of base energy.

Shapes, stated by the user where the energy is above 0:
    heat  h_t ∝ season_m · diurnal_h, diurnal = ``heat_profile`` (24 weights by hour of day); season = ``heat_months`` (12 weights by month), or
          with the peak month k (``heat_peak_month``) season_m = (1+cos(2π(m−k)/12))/2.
    ev    e_t ∝ ``ev_profile`` (24 weights by hour of day); the same in every season.

Pure over list-of-row dicts (the session sheet shape); unit-tested analytically.
"""
from __future__ import annotations

import contextlib
import functools
import math
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

series_index_col = use("session.series_index_col")
shift_snapshot_year = use("session.shift_snapshot_year")

load_system_defaults = use("project_settings.load_system_defaults")

HOURS_PER_YEAR = float(load_system_defaults().get("simulation", {}).get("hours_in_year", 8760.0))


def weights(values: Any, length: int, what: str) -> tuple[float, ...] | None:
    """``length`` stated weights of 0 or more, one of them above 0; ``None`` when nothing is stated. Raises ``ValueError`` for anything else."""
    if values in (None, "", [], ()):
        return None
    try:
        out = tuple(float(v) for v in values)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} must hold numbers only.") from exc
    if len(out) != length:
        raise ValueError(f"{what} must list {length} values, not {len(out)}.")
    if any(not math.isfinite(v) or v < 0 for v in out) or sum(out) <= 0:
        raise ValueError(f"{what} must be 0 or more everywhere and above 0 somewhere: it says how energy is spread.")
    return out


def check_stamps(stamps: Any) -> None:
    """Refuse snapshots without a date: a shape by hour and month cannot be placed on them."""
    for s in stamps:
        text = str(s)
        date, _, clock = text.replace("T", " ", 1).partition(" ")
        if not (date[:4].isdigit() and date[5:7].isdigit() and 1 <= int(date[5:7]) <= 12 and (not clock or clock[:2].isdigit())):
            raise ValueError(f"The snapshot {text!r} is no date and time, so load that follows the hour of the day cannot be placed on it. Give dated snapshots.")


def _month_hour(stamp: str) -> tuple[int, int]:
    """(month 1-12, hour 0-23) from an ISO-ish snapshot label; safe fallbacks."""
    try:
        month = int(stamp[5:7])
    except (ValueError, IndexError):
        month = 1
    hour = 0
    for sep in ("T", " "):
        if sep in stamp:
            try:
                hour = int(stamp.split(sep, 1)[1][:2])
            except (ValueError, IndexError):
                hour = 0
            break
    return max(1, min(12, month)), max(0, min(23, hour))


def season_weight(month: int, peak_month: int) -> float:
    """Unnormalised weight of a month in the heat season: 1 in the peak month, 0 half a year away."""
    return (1.0 + math.cos(2.0 * math.pi * (month - peak_month) / 12.0)) / 2.0


def check_inputs(gdp_growth_pct: float, gdp_elasticity: float | None, heat_gwh: float, ev_gwh: float, shape: dict[str, Any]) -> None:
    """Refuse a driver without the input it needs. Raises ``ValueError`` with its name; a driver of 0 needs none. ``shape``: :func:`shapes`."""
    def need(missing: bool, what: str) -> None:
        if missing:
            raise ValueError(f"Demand drivers: {what}. Enter it in the driver-based demand forecast.")

    need(bool(gdp_growth_pct) and gdp_elasticity is None, "gdpElasticity (growth of the demand per growth of the GDP) is required while gdpGrowthPct is not 0")
    need(bool(heat_gwh) and "heat_profile" not in shape, "heatProfile (24 weights by hour of day) is required while heatAddedGWh is not 0")
    need(bool(heat_gwh) and not {"heat_months", "heat_peak_month"} & set(shape),
         "heatPeakMonth (1 to 12) or heatMonths (12 weights) is required while heatAddedGWh is not 0")
    need(bool(ev_gwh) and "ev_profile" not in shape, "evProfile (24 weights by hour of day) is required while evAddedGWh is not 0")


def shapes(plan: dict[str, Any]) -> dict[str, Any]:
    """The stated shapes of ``plan``, checked, as :func:`added_mw` takes them; only what is stated."""
    peak = plan.get("heat_peak_month")
    if peak is not None and (peak != int(peak) or not 1 <= peak <= 12):
        raise ValueError(f"heat_peak_month {peak!r} is not a month from 1 to 12.")
    found = {
        "heat_profile": weights(plan.get("heat_profile"), 24, "heat_profile"), "heat_months": weights(plan.get("heat_months"), 12, "heat_months"),
        "ev_profile": weights(plan.get("ev_profile"), 24, "ev_profile"), "heat_peak_month": None if peak is None else int(peak),
    }
    return {k: v for k, v in found.items() if v is not None}


def driver_demand_forecast(
    rows: list[dict[str, Any]],
    *,
    from_year: int,
    to_year: int,
    pop_growth_pct: float = 0.0,
    gdp_growth_pct: float = 0.0,
    gdp_elasticity: float | None = None,
    heat_added_gwh: float = 0.0,
    ev_added_gwh: float = 0.0,
    snapshot_weight: float = 1.0,
    electric: list[str] | None = None,
    **stated: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Forecast a demand sheet to ``to_year`` from drivers.

    Args:
        rows: The demand series rows (``loads-p_set`` shape).
        from_year / to_year: Base and target years (Δ may be 0 for shape-only).
        pop_growth_pct / gdp_growth_pct: Annual driver growth (%/yr).
        gdp_elasticity: Demand elasticity to GDP; needed where the GDP grows.
        heat_added_gwh / ev_added_gwh: ANNUAL electrified heat / EV charging
            energy added by the target year (GWh/yr), window-scaled.
        snapshot_weight: Hours represented per row (aligns annual → window).
        electric: Columns that take the heat and EV energy; ``None`` = all.
        **stated: Shapes of the added load (:func:`shapes`); needed where there is some.

    Returns:
        ``(new_rows, meta)`` — snapshots re-dated to the target year, values
        reshaped; meta reports the factors and added energies actually applied.
    """
    if not rows:
        return [], {"macroFactor": 1.0, "heatAddedMwh": 0.0, "evAddedMwh": 0.0}
    index_col = series_index_col(list(rows[0].keys()))
    check_inputs(gdp_growth_pct, gdp_elasticity, heat_added_gwh, ev_added_gwh, shapes(stated))
    delta = int(to_year) - int(from_year)
    g = macro_factor(delta, pop_growth_pct, gdp_growth_pct, gdp_elasticity)
    cols = [c for c in rows[0] if c != index_col]
    shares = energy_shares(rows, cols, electric)

    # Window-scaled added energy + unit-sum shapes over the actual snapshots.
    window_share = len(rows) * max(snapshot_weight, 1e-9) / HOURS_PER_YEAR
    heat_mwh = heat_added_gwh * 1000.0 * window_share
    ev_mwh = ev_added_gwh * 1000.0 * window_share
    stamps = [str(r.get(index_col, "")) for r in rows]
    if heat_mwh > 0 or ev_mwh > 0:
        check_stamps(stamps)
    added = added_mw(tuple(stamps), heat_mwh, ev_mwh, snapshot_weight, **shapes(stated))

    new_rows: list[dict[str, Any]] = []
    for i, r in enumerate(rows):
        nr: dict[str, Any] = {index_col: shift_snapshot_year(stamps[i], delta)}
        for c in cols:
            try:
                base = float(r.get(c) or 0.0)
            except (TypeError, ValueError):
                base = 0.0
            nr[c] = round(base * g + shares[c] * float(added[i]), 6)
        new_rows.append(nr)

    return new_rows, {
        "macroFactor": round(g, 6),
        "heatAddedMwh": round(heat_mwh, 3),
        "evAddedMwh": round(ev_mwh, 3),
        "windowShareOfYear": round(window_share, 6),
        "columns": len(cols),
    }


def macro_factor(years: int, pop_growth_pct: float, gdp_growth_pct: float, gdp_elasticity: float | None) -> float:
    """Growth of the base profile over ``years`` from population and GDP (no elasticity: the GDP has no part in it)."""
    return ((1.0 + pop_growth_pct / 100.0) ** years) * ((1.0 + (gdp_elasticity or 0.0) * gdp_growth_pct / 100.0) ** years)


def energy_shares(rows: list[dict[str, Any]], cols: list[str], electric: list[str] | None = None) -> dict[str, float]:
    """Each column's share of the energy of the ``electric`` ones: bigger loads take more of what is added. Without energy they take equal parts."""
    taking = [c for c in cols if electric is None or c in electric]
    sums = {c: 0.0 for c in cols}
    for r in rows:
        for c in taking:
            with contextlib.suppress(TypeError, ValueError):
                sums[c] += float(r.get(c) or 0.0)
    total = sum(sums.values())
    return {c: (sums[c] / total if total > 0 else float(c in taking) / max(1, len(taking))) for c in cols}


@functools.lru_cache(maxsize=8)
def added_mw(
    stamps: tuple[str, ...], heat_mwh: float, ev_mwh: float, snapshot_weight: float, heat_profile: tuple[float, ...] | None = None,
    heat_months: tuple[float, ...] | None = None, ev_profile: tuple[float, ...] | None = None, heat_peak_month: int | None = None,
) -> np.ndarray:
    """The heat and EV load of all columns together at each snapshot (MW); over the snapshots it is ``heat_mwh + ev_mwh``."""
    mh = [_month_hour(s) for s in stamps]
    season = [heat_months[m - 1] if heat_months else season_weight(m, heat_peak_month) if heat_peak_month else 0.0 for m, _ in mh]
    diurnal = [heat_profile[h] if heat_profile else 0.0 for _, h in mh]
    heat = np.array(season) * np.array(diurnal)
    ev = np.array([ev_profile[h] if ev_profile else 0.0 for _, h in mh])
    for what, mwh, shape in (("heat", heat_mwh, heat), ("EV", ev_mwh, ev)):
        if mwh > 0 and not shape.sum() > 0:
            raise ValueError(f"The {what} shape is 0 in every snapshot of the model, so {mwh:,.6g} MWh have no hour to go to.")
    # The norms carry snapshot_weight (MWh per unit shape weight), so dividing by them alone yields MW that integrate to the MWh.
    out = np.zeros(len(stamps))
    if heat_mwh > 0:
        out += heat_mwh * heat / (float(heat.sum()) * snapshot_weight or 1.0)
    if ev_mwh > 0:
        out += ev_mwh * ev / (float(ev.sum()) * snapshot_weight or 1.0)
    out.setflags(write=False)
    return out
