"""Shared year-anchoring constants + helpers for the CLIMADA worker runners.

Single source of truth so the ingest layer (``ingest.py``) and the physical
runners (``physical.py``) compute the SAME catalog key ``(peril, scenario, region,
year)``. If these drifted between the two files, an ingested hazard would be
written under one key and looked up under another — a silent lookup miss.

Pure constants/helpers, no CLIMADA import, so this stays importable everywhere.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

# CLIMADA Data API tropical-cyclone future reference years.
TC_REF_YEARS = (2040, 2060, 2080)
# River-flood future window midpoints available from the Data API.
RF_YEAR_RANGES = ("2010_2030", "2030_2050", "2050_2070", "2070_2090")
# RF publishes rcp26/60/85 only; map the platform's climate scenario to the nearest.
RF_SCENARIO_MAP = {"rcp26": "rcp26", "rcp45": "rcp60", "rcp60": "rcp60", "rcp85": "rcp85"}


def nearest(options: tuple[int, ...], target: int) -> int:
    """Return the option closest to ``target`` (ties resolve to the smaller value)."""
    return min(options, key=lambda y: (abs(y - target), y))


# The SSP scenario that stands for each RCP in CMIP6 sets, and back.
SSP_OF_RCP = {"rcp26": "ssp126", "rcp45": "ssp245", "rcp60": "ssp370", "rcp85": "ssp585"}
RCP_OF_SSP = {ssp: rcp for rcp, ssp in SSP_OF_RCP.items()}
RETURN_PERIODS = (10.0, 25.0, 50.0, 100.0, 250.0)


def _known(value: str, allowed: Sequence[str], what: str) -> str:
    if value not in allowed:
        raise ValueError(f"{what} '{value}' is not in the published data; use one of {', '.join(allowed)}")
    return value


def rcp_of(scenario: str, notes: list[str]) -> str:
    """The RCP set used for ``scenario`` (RCP or SSP id); an unknown one is refused, never replaced."""
    rcp = RCP_OF_SSP.get(scenario, scenario)
    _known(rcp, tuple(SSP_OF_RCP), "climate scenario")
    if rcp != scenario:
        notes.append(f"the data has RCP scenarios only: {rcp} used for {scenario}")
    return rcp


def ssp_of(scenario: str, notes: list[str]) -> str:
    """The SSP set used for ``scenario`` (RCP or SSP id); an unknown one is refused, never replaced."""
    ssp = SSP_OF_RCP.get(scenario, scenario)
    _known(ssp, tuple(RCP_OF_SSP), "climate scenario")
    if ssp != scenario:
        notes.append(f"the data has SSP scenarios only: {ssp} used for {scenario}")
    return ssp


def tc_year(target: int, options: dict[str, Any] | None, notes: list[str]) -> int:
    """Reference year of the tropical-cyclone set: the stated ``tc_ref_year``, else the published one nearest to ``target``."""
    stated = (options or {}).get("tc_ref_year")
    if stated is not None:
        _known(str(int(stated)), [str(y) for y in TC_REF_YEARS], "tropical-cyclone reference year")
        year = int(stated)
    else:
        year = nearest(TC_REF_YEARS, target)
    if year != target:
        notes.append(f"hazard of {year} used for {target} (published for {', '.join(map(str, TC_REF_YEARS))})")
    return year


def flood_set(scenario: str, target: int, options: dict[str, Any] | None, notes: list[str]) -> tuple[str, str]:
    """``(scenario, year range)`` of the river-flood set: the stated ones, else the published ones nearest to those asked for."""
    opts = options or {}
    allowed = tuple(dict.fromkeys(RF_SCENARIO_MAP.values()))
    if opts.get("rf_scenario"):
        used = _known(str(opts["rf_scenario"]), allowed, "river-flood scenario")
    else:
        used = RF_SCENARIO_MAP[rcp_of(scenario, [])]
    if used != scenario:
        notes.append(f"flood set of {used} used for {scenario} (published for {', '.join(allowed)})")
    if opts.get("rf_year_range"):
        years = _known(str(opts["rf_year_range"]), RF_YEAR_RANGES, "river-flood years")
    else:
        inside = [r for r in RF_YEAR_RANGES if int(r[:4]) <= target <= int(r[5:])]
        years = inside[0] if inside else min(RF_YEAR_RANGES, key=lambda r: min(abs(int(r[:4]) - target), abs(int(r[5:]) - target)))
    if not int(years[:4]) <= target <= int(years[5:]):
        notes.append(f"flood years {years.replace('_', '-')} used for {target}")
    return used, years


def return_periods(options: dict[str, Any] | None) -> list[float]:
    """Return periods [yr] of the loss curve: the stated ones, else 10, 25, 50, 100, 250."""
    stated = (options or {}).get("return_periods")
    periods = sorted({float(p) for p in stated}) if stated else list(RETURN_PERIODS)
    if periods[0] <= 0:
        raise ValueError("a return period must be above 0 years: it is one over a yearly frequency")
    return periods


def loss_curve(at_event: Sequence[float], frequency: Sequence[float], periods: Sequence[float]) -> list[float]:
    r"""Loss at each return period from the events of several independent hazard sets together.

    Algorithm:
        $$ \nu(x) = \sum_{e:\,\ell_e \ge x} f_e, \qquad L(T) = \ell \text{ at } 1/\nu = T $$
        ASCII: sort losses from high to low, cumulate their frequencies, read the loss at 1/frequency = T

        Symbols: l_e loss of event e [currency]; f_e its yearly frequency [1/yr]; nu exceedance frequency [1/yr]; T return
        period [yr]. Between events it is linear; beyond the first and last event the end value is held, as CLIMADA does.
    """
    import numpy as np

    loss, freq = np.asarray(at_event, dtype=float), np.asarray(frequency, dtype=float)
    order = np.argsort(loss)[::-1]
    exceeded = np.cumsum(freq[order])
    keep = exceeded > 0
    if not keep.any():
        return [0.0] * len(periods)
    years = 1.0 / exceeded[keep]
    return [float(x) for x in np.interp(periods, years[::-1], loss[order][keep][::-1])]
