r"""Maintenance with fixed dates: the sheet ``RAGNAROK_MaintenanceSchedule``, obeyed by every run.

================ =====================================================================================================
``component``    ``generators``, ``links`` or ``processes``
``name``         the unit
``start``        first day (or instant) of the outage
``end``          last day of the outage, that day included; or, with a time of day, the instant it ends
``share_out``    share of the capacity that is out, above 0 to 1. Blank = 1
``source``       ``placed``, ``series`` or ``none``: written by the placement, which may replace it. Anything else, or
                 blank: the user's own row, which the placement keeps
``period``       optional: the investment period the outage belongs to, where periods use the same dates. Blank = every one
================ =====================================================================================================

A unit with rows here is never placed into maintenance by PyPSA as well: ``maintainable`` is off for it in the run. A row without
dates says just that: the unit gets no outage beyond what its own ``p_max_pu`` series holds.

Algorithm:
    $$ \bar p_{g,t} \leftarrow \bar p_{g,t}\,\max\Bigl(0,\ 1 - \sum_o \mu_o\,\frac{|T_t \cap O_o|}{|T_t|}\Bigr) $$
    ASCII: p_max_pu[g,t] *= max(0, 1 - sum_o share[o] * hours of t inside outage o / hours of t); p_min_pu the same.

    :math:`T_t`: the time snapshot ``t`` stands for, :math:`O_o`: outage ``o``, :math:`\mu_o`: its ``share_out`` (per unit). A coarse
    snapshot that an outage covers in part is reduced in part, so an MT run loses the same energy as an hourly one.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from .network.snapshots import parse_snapshot_labels

SHEET = "RAGNAROK_MaintenanceSchedule"
COMPONENTS = ("generators", "links", "processes")
#: ``source`` of a row the placement wrote.
PLACED, SERIES, NONE = "placed", "series", "none"
_DAY = pd.Timedelta(days=1)


@dataclass(frozen=True)
class Outage:
    """One row. ``start`` / ``end`` (exclusive) are ``None`` for a row without dates."""

    component: str
    name: str
    start: pd.Timestamp | None
    end: pd.Timestamp | None
    share: float
    source: str
    period: int | None = None

    @property
    def by_user(self) -> bool:
        return self.source not in (PLACED, SERIES, NONE)

    def row(self) -> dict[str, Any]:
        out: dict[str, Any] = {"component": self.component, "name": self.name, "start": None, "end": None, "share_out": self.share, "source": self.source}
        if self.period is not None:
            out["period"] = self.period
        if self.start is not None and self.end is not None:
            whole = self.start == self.start.normalize() and self.end == self.end.normalize()
            out["start"] = self.start.date().isoformat() if whole else self.start.isoformat()
            out["end"] = (self.end - _DAY).date().isoformat() if whole else self.end.isoformat()
        return out


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and np.isnan(value)) or str(value).strip() == ""


def instant(value: Any, where: str) -> pd.Timestamp:
    try:
        return pd.Timestamp(parse_snapshot_labels([str(value).strip()])[0])
    except (ValueError, TypeError, IndexError):
        raise ValueError(f"{where}: {value!r} is not a date (YYYY-MM-DD).") from None


def read(model: dict[str, Any]) -> list[Outage]:
    """The rows of the sheet, checked. A row that cannot be obeyed is a ``ValueError`` that names it."""
    out = []
    for i, r in enumerate(model.get(SHEET) or [], start=1):
        if not isinstance(r, dict) or all(blank(v) for v in r.values()):
            continue
        component, name = str(r.get("component") or "").strip().lower(), str(r.get("name") or "").strip()
        where = f"{SHEET} row {i} ({name or 'no name'})"
        if component not in COMPONENTS or not name:
            raise ValueError(f"{where}: needs a name, and a component that is one of {', '.join(COMPONENTS)}.")
        try:
            share = 1.0 if blank(r.get("share_out")) else float(r["share_out"])
        except (TypeError, ValueError):
            share = -1.0
        if not 0.0 < share <= 1.0:
            raise ValueError(f"{where}: share_out must be above 0 and at most 1, got {r.get('share_out')!r}.")
        start = end = None
        if blank(r.get("start")) != blank(r.get("end")):
            raise ValueError(f"{where}: needs both a start and an end, or neither.")
        if not blank(r.get("start")):
            start, end = instant(r["start"], where), instant(r["end"], where)
            if end == end.normalize():  # a day, not an instant
                end += _DAY
            if end <= start:
                raise ValueError(f"{where}: the end is before the start.")
        source = "" if blank(r.get("source")) else str(r["source"]).strip().lower()
        try:
            period = None if blank(r.get("period")) else int(float(r["period"]))
        except (TypeError, ValueError):
            raise ValueError(f"{where}: period {r['period']!r} is not a year.") from None
        out.append(Outage(component, name, start, end, share, source, period))
    return out


def covers(model: dict[str, Any], component: str, name: str) -> bool:
    """Whether the sheet decides the maintenance of this unit."""
    return any(
        isinstance(r, dict) and str(r.get("component") or "").strip().lower() == component and str(r.get("name") or "").strip() == name
        for r in model.get(SHEET) or []
    )


def spans(times: pd.DatetimeIndex) -> tuple[pd.DatetimeIndex, pd.DatetimeIndex]:
    """Start and end of the time each snapshot stands for: until the next one, at most the usual step (so a gap is not covered)."""
    if len(times) < 2:
        return times, times + pd.Timedelta(hours=1)
    steps = times[1:] - times[:-1]
    usual = steps[steps > pd.Timedelta(0)].to_series().median()
    until = pd.DatetimeIndex(np.where((steps > pd.Timedelta(0)) & (steps < usual), times[1:], times[:-1] + usual))
    return times, until.append(pd.DatetimeIndex([times[-1] + usual]))


def out_share(outages: list[Outage], times: pd.DatetimeIndex, years: np.ndarray | None = None) -> np.ndarray:
    """Share of one unit that is out in each snapshot (0 to 1). ``years``: the investment period of each snapshot, if there are any."""
    start, end = spans(times)
    share = np.zeros(len(times))
    for o in outages:
        if o.start is None or o.end is None:
            continue
        inside = np.minimum(end.to_numpy(), o.end.to_datetime64()) - np.maximum(start.to_numpy(), o.start.to_datetime64())
        here = 1.0 if o.period is None or years is None else years == o.period
        share += o.share * here * np.clip(inside / (end - start).to_numpy(), 0.0, 1.0)
    return np.clip(share, 0.0, 1.0)


def derate(network: pypsa.Network, component: str, name: str, share: np.ndarray) -> None:
    """Multiply ``p_max_pu`` and ``p_min_pu`` of one unit by ``1 - share``, snapshot by snapshot."""
    static, dynamic = network.components[component].static, network.components[component].dynamic
    for attr in ("p_max_pu", "p_min_pu"):
        series = dynamic[attr]
        base = series[name].to_numpy(dtype=float) if name in series.columns else np.full(len(share), float(static.at[name, attr]))
        if base.any():
            series[name] = pd.Series(base * (1.0 - share), index=network.snapshots)


def apply_to_network(network: pypsa.Network, model: dict[str, Any], notes: list[str]) -> None:
    """Reduce ``p_max_pu`` / ``p_min_pu`` during the outages and switch ``maintainable`` off for the units of the sheet."""
    rows = read(model)
    if not rows:
        return
    index = network.snapshots
    times = index.get_level_values(-1) if isinstance(index, pd.MultiIndex) else index
    years = index.get_level_values(0).to_numpy() if isinstance(index, pd.MultiIndex) else None
    dated = any(o.start is not None for o in rows)
    if dated and not isinstance(times, pd.DatetimeIndex):
        raise ValueError(f"{SHEET}: the snapshots must be dates and times.")
    units: dict[tuple[str, str], list[Outage]] = {}
    for o in rows:
        units.setdefault((o.component, o.name), []).append(o)
    missing, out = [], 0
    for (component, name), outages in units.items():
        static = network.components[component].static
        if name not in static.index:
            missing.append(f"{component} {name}")
            continue
        if "maintainable" in static.columns:
            static.loc[name, "maintainable"] = False
        share = out_share(outages, pd.DatetimeIndex(times), years) if dated else np.zeros(len(times))
        if not share.any():
            continue
        out += 1
        derate(network, component, name, share)
    notes.append(f"Maintenance schedule: {out} unit(s) are out on fixed dates in this run ({SHEET}).")
    if missing:
        notes.append(f"Warning: {SHEET} names units that are not in this run, and they are ignored: {', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}.")
