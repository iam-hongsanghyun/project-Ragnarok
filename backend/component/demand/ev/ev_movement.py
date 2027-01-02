"""EV movement → per-region demand reshaping (M4, minimal first cut).

The user-scoped simplification of "EV energy physically moves between regions":
rather than modelling a migrating state of charge (a new component class), we
reshape each region's demand series BEFORE the solve. Vehicles charge where
they are: the home-charging share lands on each region's **home** share with the
home profile, the rest lands on the **work** share with the work profile — so
home-heavy regions gain load in the hours at home and work-heavy regions in the
hours at work. The energy follows the fleet's location by time of day, which is exactly
the region-to-region shift, without new PyPSA components.

Algorithm (per snapshot t, load column c):
    $$ d'_{c,t} = d_{c,t} + E \\left[ \\alpha\\,h_c\\,n_t + (1-\\alpha)\\,w_c\\,m_t \\right] $$
    ASCII: new = base + E*(alpha*home_share*night_shape + (1-alpha)*work_share*day_shape)

Symbols: E = fleet charging energy over the window [MWh] = vehicles ×
kWh/vehicle/day × window_days / 1000; α = home-charging share [-]; h_c, w_c =
region c's share of homes / workplaces (default: ∝ base energy); n_t, m_t =
unit-sum charging shapes at home and at work, from the 24 stated weights by hour of day.

Pure over the ``loads-p_set`` row shape; unit-tested analytically.
"""
from __future__ import annotations

import functools
import math
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

series_index_col = use("session.series_index_col")

energy_shares = use("forecast.energy_shares")
weights = use("forecast.weights")
check_stamps = use("forecast.check_stamps")

HOURS_PER_DAY = 24.0


def _hour(stamp: str) -> int:
    for sep in ("T", " "):
        if sep in stamp:
            try:
                return max(0, min(23, int(stamp.split(sep, 1)[1][:2])))
            except (ValueError, IndexError):
                return 0
    return 0


def check_inputs(fleet_size: float, kwh_per_vehicle_day: float | None, home_charging_share: float | None, home_profile: Any, work_profile: Any) -> None:
    """Refuse a fleet whose charging cannot be placed. Raises ``ValueError`` with the input that is missing; a fleet of 0 needs none."""
    def need(missing: bool, what: str) -> None:
        if missing:
            raise ValueError(f"EV charging load: {what}. Enter it with the fleet in the EV demand tool.")

    def within(value: Any, high: float, what: str) -> None:
        if value is not None and not 0 <= value <= high:
            raise ValueError(f"EV charging load: {what} must be {'from 0 to 1' if high == 1 else '0 or more'}, got {value:g}.")

    within(fleet_size, math.inf, "fleetSize")
    within(kwh_per_vehicle_day, math.inf, "kwhPerVehicleDay")
    within(home_charging_share, 1, "homeChargingShare (share of the energy charged at home)")
    if not fleet_size > 0:
        return
    need(kwh_per_vehicle_day is None, "kwhPerVehicleDay (charging energy of a vehicle in a day, kWh) is required")
    if not kwh_per_vehicle_day:
        return
    need(home_charging_share is None, "homeChargingShare (share of the energy charged at home, 0 to 1) is required")
    need(home_charging_share > 0 and home_profile in (None, "", [], ()), "homeProfile (24 weights by hour of day) is required while energy is charged at home")
    need(home_charging_share < 1 and work_profile in (None, "", [], ()), "workProfile (24 weights by hour of day) is required while energy is charged at work")


def ev_demand_adjustment(
    rows: list[dict[str, Any]],
    *,
    fleet_size: float,
    kwh_per_vehicle_day: float | None = None,
    home_charging_share: float | None = None,
    home_shares: dict[str, float] | None = None,
    work_shares: dict[str, float] | None = None,
    snapshot_weight: float = 1.0,
    electric: list[str] | None = None,
    home_profile: list[float] | None = None,
    work_profile: list[float] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Add the EV fleet's charging load onto the demand series, region-aware.

    Args:
        rows: ``loads-p_set`` rows.
        fleet_size: Number of vehicles.
        kwh_per_vehicle_day: Average charging energy per vehicle per day (kWh).
        home_charging_share: α — share of energy charged at home (0–1).
        home_shares / work_shares: Region (column) shares of homes / workplaces;
            each normalised over the demand columns. Default: ∝ base energy of the ``electric`` ones.
        snapshot_weight: Hours represented per row.
        electric: Columns that take the energy when no shares are given; ``None`` = all.
        home_profile / work_profile: 24 weights by hour of day of the charging at home and at work; needed where that part has energy.

    Returns:
        ``(new_rows, meta)`` with the added energy split reported.
    """
    if not rows:
        return [], {"addedMwh": 0.0}
    index_col = series_index_col(list(rows[0].keys()))
    cols = [c for c in rows[0] if c != index_col]

    check_inputs(fleet_size, kwh_per_vehicle_day, home_charging_share, home_profile, work_profile)
    if fleet_size > 0:
        check_stamps(r.get(index_col, "") for r in rows)
    h_share, w_share = charging_shares(rows, cols, home_shares, work_shares, electric)
    alpha = home_charging_share or 0.0
    window_days = len(rows) * max(snapshot_weight, 1e-9) / HOURS_PER_DAY
    night, day, energy_mwh = charging_mw(tuple(str(r.get(index_col, "")) for r in rows), fleet_size, kwh_per_vehicle_day or 0.0, alpha, snapshot_weight,
                                         weights(home_profile, 24, "home_profile"), weights(work_profile, 24, "work_profile"))

    new_rows: list[dict[str, Any]] = []
    for i, r in enumerate(rows):
        nr: dict[str, Any] = {index_col: r.get(index_col)}
        for c in cols:
            try:
                base = float(r.get(c) or 0.0)
            except (TypeError, ValueError):
                base = 0.0
            nr[c] = round(base + h_share[c] * float(night[i]) + w_share[c] * float(day[i]), 6)
        new_rows.append(nr)

    return new_rows, {
        "addedMwh": round(energy_mwh, 3),
        "homeMwh": round(energy_mwh * alpha, 3),
        "workMwh": round(energy_mwh * (1.0 - alpha), 3),
        "windowDays": round(window_days, 4),
        "columns": len(cols),
    }


def charging_shares(
    rows: list[dict[str, Any]], cols: list[str], home: dict[str, float] | None, work: dict[str, float] | None, electric: list[str] | None = None,
) -> tuple[dict[str, float], dict[str, float]]:
    """The share of each column in the home and in the workplace charging: as given, else by the energy of the ``electric`` columns."""
    taking = [c for c in cols if electric is None or c in electric]

    def shares(given: dict[str, float] | None) -> dict[str, float]:
        if not given:
            return energy_shares(rows, cols, electric)
        if below := [c for c, v in given.items() if float(v) < 0]:
            raise ValueError(f"EV charging load: the share of {', '.join(below)} is below 0.")
        if stray := [c for c in given if c not in cols]:
            raise ValueError(f"EV charging load: no demand series is called {', '.join(stray)}.")
        picked = {c: float(given.get(c, 0.0)) for c in cols}
        total = sum(picked.values())
        return {c: v / total if total > 0 else float(c in taking) / max(1, len(taking)) for c, v in picked.items()}

    return shares(home), shares(work)


@functools.lru_cache(maxsize=8)
def charging_mw(
    stamps: tuple[str, ...], fleet_size: float, kwh_per_vehicle_day: float, alpha: float, snapshot_weight: float,
    home_profile: tuple[float, ...] | None = None, work_profile: tuple[float, ...] | None = None,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Home and workplace charging of the whole fleet at each snapshot (MW), and the energy of both together (MWh)."""
    window_days = len(stamps) * max(snapshot_weight, 1e-9) / HOURS_PER_DAY
    energy_mwh = fleet_size * kwh_per_vehicle_day * window_days / 1000.0
    hours = [_hour(s) for s in stamps]
    night = np.array([home_profile[h] if home_profile else 0.0 for h in hours])
    day = np.array([work_profile[h] if work_profile else 0.0 for h in hours])
    for what, share, shape in (("home", alpha, night), ("workplace", 1.0 - alpha, day)):
        if energy_mwh * share > 0 and not shape.sum() > 0:
            raise ValueError(f"The {what} charging profile is 0 in every snapshot of the model, so its energy has no hour to go to.")
    # The norms carry snapshot_weight (MWh per unit shape weight), so dividing by them alone yields MW that integrate to the energy.
    night = energy_mwh * alpha * night / (float(night.sum()) * snapshot_weight or 1.0)
    day = energy_mwh * (1.0 - alpha) * day / (float(day.sum()) * snapshot_weight or 1.0)
    night.setflags(write=False)
    day.setflags(write=False)
    return night, day, energy_mwh
