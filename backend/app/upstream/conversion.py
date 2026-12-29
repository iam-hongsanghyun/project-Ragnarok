"""Weather → renewable capacity-factor conversion (I4).

Pure, offline-testable transforms from Open-Meteo hourly weather to per-hour
capacity factors usable directly as ``generators-p_max_pu`` values (∈ [0, 1]).

The models are deliberately first-order — enough to give a realistic *shape* and
plausible annual yield for a ``p_max_pu`` series, not a plant-engineering tool:

  • Solar — a plane-of-array proxy: CF ≈ global horizontal irradiance ÷ the
    1000 W/m² standard-test-condition irradiance, times the flat performance
    ratio the user states (1 = no loss). Ignores tilt, temperature derate, and spectral effects.
  • Wind — a generic turbine power curve on hub-height wind speed: zero below
    cut-in, a cubic ramp to rated, flat at rated→cut-out, zero above cut-out.

Both clip to [0, 1] so the output is always a valid availability factor.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

GHI_STC = 1000.0  # W/m² — irradiance at standard test conditions

# The height the sources give their wind for (m), and the exponent of the power law they bring it there with (-).
HUB_HEIGHT = 100.0
WIND_SHEAR = 1.0 / 7.0


def solar_cf(ghi_wm2: Sequence[float], performance_ratio: float = 1.0) -> list[float]:
    """Per-hour solar capacity factor from global horizontal irradiance (W/m²).

    Algorithm:
        $$ \\mathrm{CF} = \\mathrm{clip}\\!\\left(\\frac{\\mathrm{GHI}}{1000},\\,0,\\,1\\right)\\cdot \\eta $$
        ASCII: cf = clip(ghi / 1000, 0, 1) * performance_ratio

    Args:
        ghi_wm2: hourly global horizontal irradiance in W/m².
        performance_ratio: flat derate for inverter / soiling / temperature (η); 1 = no loss.
    """
    ghi = np.asarray(ghi_wm2, dtype=float)
    ghi = np.nan_to_num(ghi, nan=0.0)
    cf = np.clip(ghi / GHI_STC, 0.0, 1.0) * float(performance_ratio)
    return np.clip(cf, 0.0, 1.0).tolist()


def wind_cf(
    speed_ms: Sequence[float],
    cut_in: float | None = None,
    rated: float | None = None,
    cut_out: float | None = None,
) -> list[float]:
    """Per-hour wind capacity factor from hub-height wind speed (m/s).

    Algorithm (simplified cubic power curve):
        cut_in ≤ v < rated : (v³ − cut_in³) / (rated³ − cut_in³)
        rated ≤ v ≤ cut_out: 1
        else               : 0

    Raises:
        ValueError: a speed of the curve is not stated. A turbine has no value of Ragnarok's own.
    """
    missing = [name for name, speed in (("cut-in", cut_in), ("rated", rated), ("cut-out", cut_out)) if speed is None]
    if cut_in is None or rated is None or cut_out is None:
        raise ValueError(f"The wind turbine needs its {', '.join(missing)} wind speed (m/s): enter it with the settings of the turbine.")
    v = np.asarray(speed_ms, dtype=float)
    v = np.nan_to_num(v, nan=0.0)
    cf = np.zeros_like(v)
    denom = rated**3 - cut_in**3
    if denom > 0:
        ramp = (v >= cut_in) & (v < rated)
        cf[ramp] = (v[ramp] ** 3 - cut_in**3) / denom
    flat = (v >= rated) & (v <= cut_out)
    cf[flat] = 1.0
    return np.clip(cf, 0.0, 1.0).tolist()


def at_hub(
    speed_ms: Sequence[float | None],
    measured_m: float,
    hub_height_m: float | None = None,
    shear: float = 0.0,
) -> list[float]:
    """Wind speed at the hub (m/s) from a series that a source of :mod:`.sources` gives for 100 m.

    Algorithm:
        $$ v_h = v_{100} \\left(\\frac{z_0}{100}\\right)^{1/7} \\left(\\frac{h}{z_0}\\right)^{\\alpha} $$
        ASCII: v_h = v_100 * (z0 / 100)^(1/7) * (h / z0)^a

        v_100: speed the source gives (m/s), brought to 100 m with the exponent 1/7; z0: height at which the source has the wind (m);
        h: hub height (m), blank = the height of the source; a: shear exponent (-), 0 = the same wind at every height.
        At h = 100 m and a = 1/7 the series stays as it is.

    Raises:
        ValueError: the hub height is not above 0 m, where the power law has no value.
    """
    hub_height_m = measured_m if hub_height_m is None else hub_height_m
    if not hub_height_m > 0:
        raise ValueError(f"The hub height is above 0 m, not {hub_height_m:g}.")
    speeds = np.nan_to_num(np.asarray(speed_ms, dtype=float), nan=0.0)
    if hub_height_m == HUB_HEIGHT and shear == WIND_SHEAR:
        return speeds.tolist()
    return (speeds * (measured_m / HUB_HEIGHT) ** WIND_SHEAR * (hub_height_m / measured_m) ** shear).tolist()


def combined_ghi(
    shortwave: Sequence[float] | None,
    direct: Sequence[float] | None,
    diffuse: Sequence[float] | None,
) -> list[float]:
    """Per-hour global horizontal irradiance (W/m²) with a fallback chain.

    Open-Meteo's ERA5 archive sometimes leaves ``shortwave_radiation`` (total
    horizontal) null for recent periods while the components are present. Prefer
    it; else ``direct + diffuse``; else ``direct`` alone; else 0 — so a profile
    still lands rather than coming back empty.
    """
    sw, dr, df = shortwave or [], direct or [], diffuse or []
    n = max(len(sw), len(dr), len(df))

    def at(a: Sequence[float], i: int) -> float | None:
        return a[i] if i < len(a) else None

    out: list[float] = []
    for i in range(n):
        s, d, f = at(sw, i), at(dr, i), at(df, i)
        if s is not None:
            out.append(float(s))
        elif d is not None and f is not None:
            out.append(float(d) + float(f))
        elif d is not None:
            out.append(float(d))
        else:
            out.append(0.0)
    return out


def mean_cf(cf: Sequence[float]) -> float:
    """Mean capacity factor (the annual yield fraction), for previews."""
    arr = np.asarray(cf, dtype=float)
    return float(arr.mean()) if arr.size else 0.0
