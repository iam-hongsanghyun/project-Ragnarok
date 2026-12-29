"""Temperature-driven synthetic hourly demand (I3-lite / hourly-demand database).

Measured hourly demand only exists for a few regions (ENTSO-E, EIA, KPG193). For
*any* location this builds a plausible hourly demand SHAPE from Open-Meteo
temperature — a flat base plus cooling (above a comfort temperature) and heating
(below it) response — then scales it to a target annual demand. It is a heuristic
(no weekday/holiday calendar, no sector detail), meant to give a runnable, weather-
consistent load profile where no measured series is available.

Algorithm:
    $$ s_t = b + k_c\\max(0, T_t - T_c) + k_h\\max(0, T_c - T_t) $$
    ASCII: shape[t] = base + cool*max(0, T-Tc) + heat*max(0, Tc-T)
    then p_set[t] = shape_normalised[t] · (annual_MWh / 8760)

Symbols: T_t temperature (°C), T_c comfort temperature (°C), b base fraction,
k_c/k_h cooling/heating sensitivity (per °C), p_set[t] load (MW).
"""
from __future__ import annotations

from collections.abc import Sequence

_HOURS_PER_YEAR = 8760.0


def demand_shape(
    temps: Sequence[float],
    base_fraction: float = 0.5,
    cool_coef: float = 0.03,
    heat_coef: float = 0.02,
    t_comfort: float = 18.0,
) -> list[float]:
    """Normalised hourly demand shape (mean ≈ 1) from temperature (°C)."""
    return _to_mean_one(_response(temps, base_fraction, cool_coef, heat_coef, t_comfort))


def _response(temps: Sequence[float], base_fraction: float, cool_coef: float, heat_coef: float, t_comfort: float) -> list[float]:
    """The response to the temperature before it is scaled; a missing temperature counts as the comfort one."""
    raw: list[float] = []
    for t in temps:
        try:
            temp = float(t)
        except (TypeError, ValueError):
            temp = t_comfort
        cdd = max(0.0, temp - t_comfort)
        hdd = max(0.0, t_comfort - temp)
        raw.append(max(0.0, base_fraction) + cool_coef * cdd + heat_coef * hdd)
    return raw


def _to_mean_one(raw: list[float]) -> list[float]:
    n = len(raw)
    total = sum(raw)
    if n == 0 or total <= 0:
        return [1.0] * n
    return [r * n / total for r in raw]  # rescale so the mean is 1


def mean_shape(
    temps: Sequence[Sequence[float]],
    base_fraction: float = 0.5,
    cool_coef: float = 0.03,
    heat_coef: float = 0.02,
    t_comfort: float = 18.0,
) -> list[float]:
    """Demand shape (mean ≈ 1) of the mean response over several weather points.

    Algorithm:
        $$ s_t = b + \\frac{1}{P}\\sum_{j=1}^{P}\\left(k_c\\max(0, T_{j,t} - T_c) + k_h\\max(0, T_c - T_{j,t})\\right) $$
        ASCII: shape[t] = base + mean over points j of (cool*max(0, T[j,t]-Tc) + heat*max(0, Tc-T[j,t]))
    """
    rows = [_response(t, base_fraction, cool_coef, heat_coef, t_comfort) for t in temps]
    return _to_mean_one([sum(v) / len(v) for v in zip(*rows, strict=True)])


def scale_to_annual(shape: Sequence[float], annual_mwh: float) -> list[float]:
    """Scale a mean-1 shape to MW per hour so a full year totals ``annual_mwh``.

    Uses the mean-power basis (``annual_mwh / 8760``) so a partial window yields a
    consistent MW level rather than cramming a year into the window.
    """
    mean_power = float(annual_mwh) / _HOURS_PER_YEAR
    return [max(0.0, s * mean_power) for s in shape]
