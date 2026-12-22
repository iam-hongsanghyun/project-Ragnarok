"""Forced outages of a chain: which units fail and how often, read from the workbook and the chain settings.

* Dispatchable generators (everything but wind and solar), with the columns ``forced_outage_rate`` and ``mean_time_to_repair``; a blank
  cell takes ``defaultOutageRate`` / ``defaultRepairHours``. The inflow and the outlet of a hydro cascade are water, not units: only a rate
  they state themselves counts.
* Links only when they state a ``forced_outage_rate`` or a ``partial_outage_rate``. One that states only the second is never out in full.
* ``partial_outage_rate``, ``partial_outage_capacity_pu``, ``partial_outage_repair_hours``: a third state, partly out (:mod:`.outage_rates` of the
  adequacy studies). Blank = none.
* ``outage_unit_mw`` (optional): size of one unit (MW) of a row that stands for several. They fail independently.

The events are drawn in :mod:`backend.pypsa.chain.outages`; :mod:`.runner` solves ST once for each sample.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.model.plants.hydro import WATER_BUS_UNIT
from backend.app.studies.adequacy.outage_mc import _is_variable_renewable
from backend.app.studies.adequacy.outage_rates import PARTIAL_COLUMNS, RATE_COLUMN, PartialOutages, partial_outages, stated, unit_outage_rates
from backend.pypsa.chain import outages as samples
from backend.pypsa.chain.paths import Settings
from backend.pypsa.network import build_components
from backend.pypsa.network.snapshots import parse_snapshot_labels
from backend.pypsa.utils.shedding import is_shedding

from .capacities import is_on

SIZE_COLUMN = "outage_unit_mw"


def _water(model: dict[str, Any], names: list[str]) -> set[str]:
    """The generators among ``names`` that give or take water of a hydro cascade."""
    buses = {str(b.get("name")) for b in model.get("buses") or [] if isinstance(b, dict) and b.get("unit") == WATER_BUS_UNIT}
    return {str(r.get("name")) for r in model.get("generators") or [] if isinstance(r, dict) and str(r.get("bus")) in buses} & set(names) if buses else set()


def _names(model: dict[str, Any], sheet: str) -> list[str]:
    return [
        str(r["name"]) for r in model.get(sheet) or []
        if isinstance(r, dict) and r.get("name") and (r.get("active") in (None, "") or is_on(r["active"]))
        and not (sheet == "generators" and (is_shedding(r["name"], r.get("carrier")) or _is_variable_renewable(str(r.get("carrier") or ""))))
    ]


def units(model: dict[str, Any], settings: Settings) -> list[samples.Unit]:
    """Every unit that can fail. A value that cannot be used is a 400 that names the unit."""
    out: list[samples.Unit] = []
    try:
        for sheet in samples.COMPONENTS:
            names = _names(model, sheet)
            own = set(names) if sheet == "links" else _water(model, names)  # these fail only when they say so
            if own:
                named = [stated(model, sheet, column, names) for column in (RATE_COLUMN, *PARTIAL_COLUMNS)]
                names = [n for n in names if n not in own or not all(pd.isna(s[n]) for s in named)]
            if not names:
                continue
            rates, repairs = unit_outage_rates(
                None, model, names, default_rate=0.0 if sheet == "links" else settings.default_outage_rate, default_repair_hours=settings.default_repair_hours, sheet=sheet,
            )
            partial = partial_outages(None, model, names, rates, repairs, sheet=sheet)
            sizes, capacity = stated(model, sheet, SIZE_COLUMN, names), stated(model, sheet, "p_nom", names)
            for k, (name, f, hours) in enumerate(zip(names, rates, repairs)):
                if sizes[name] <= 0:
                    raise ValueError(f"{sheet} {name}: {SIZE_COLUMN} = {sizes[name]:g} must be above 0 MW.")
                parts = capacity[name] / sizes[name]
                third = () if partial is None or not partial.rate[k] > 0 else (float(partial.rate[k]), float(partial.capacity[k]), float(partial.repair_hours[k]))
                out.append(samples.Unit(sheet, name, float(f), float(hours), 1 if pd.isna(parts) else max(1, round(parts)), *third))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Forced outages: {exc}") from None
    return out


def partial_of(unit: samples.Unit) -> PartialOutages | None:
    """The partial state of one unit, as the sampler of PASA takes it."""
    if not unit.partial_rate > 0:
        return None
    return PartialOutages(*(np.array([v]) for v in (unit.partial_rate, unit.partial_capacity, unit.partial_repair_hours)))


def table(found: list[samples.Unit]) -> list[dict[str, Any]]:
    """The units that can fail, as the screen and MCP show them."""
    return [
        {"component": u.component, "name": u.name, "rate": u.rate, "repairHours": u.repair_hours, "units": u.count}
        | ({"partialRate": u.partial_rate, "partialCapacity": u.partial_capacity, "partialRepairHours": u.partial_repair_hours} if u.partial_rate > 0 else {})
        for u in found if u.fails
    ]


def run_times(model: dict[str, Any], options: dict[str, Any]) -> pd.DatetimeIndex:
    """The snapshots of the run window, as dates."""
    labels = [str(r.get("snapshot")) for r in model.get("snapshots") or []]
    first = int(options.get("snapshotStart") or 0)
    last = int(options.get("snapshotEnd") or (first + int(options["snapshotCount"]) if options.get("snapshotCount") else len(labels)))
    return pd.DatetimeIndex(parse_snapshot_labels(labels))[first:last]


def too_large(model: dict[str, Any], options: dict[str, Any], found: list[samples.Unit], settings: Settings) -> list[dict[str, Any]]:
    """Rows whose single unit is above ``largeUnitWarnPct`` of the peak load: ``[{name, mw, percent}]``."""
    n, _ = build_components(model)
    load = n.get_switchable_as_dense("Load", "p_set").sum(axis=1)
    first = int(options.get("snapshotStart") or 0)
    peak = float(load.iloc[first:first + len(run_times(model, options))].max()) if len(load) else 0.0
    out = []
    for u in found:
        mw = float(n.components[u.component].static.at[u.name, "p_nom"]) / u.count
        if u.rate <= 0:
            mw *= 1.0 - u.partial_capacity  # all it can lose at once
        if u.fails and peak > 0 and 100.0 * mw / peak > settings.large_unit_warn_pct:
            out.append({"name": u.name, "mw": mw, "percent": 100.0 * mw / peak})
    return sorted(out, key=lambda r: -r["mw"])
