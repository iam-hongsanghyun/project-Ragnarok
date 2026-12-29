"""Forced outages of a chain: which units fail and how often, read from the workbook.

* A unit fails only when it says so, in the columns ``forced_outage_rate`` and ``mean_time_to_repair``. Without outage data it has no outage; one of the
  two without the other is an error. Which assets may fail at all is what the parts registered (:mod:`.parts`): wind and solar never.
* A unit that states only a ``partial_outage_rate`` is never out in full.
* ``partial_outage_rate``, ``partial_outage_capacity_pu``, ``partial_outage_repair_hours``: a third state, partly out (:mod:`.outage_rates`). Blank = none.
* ``outage_unit_mw`` (optional): size of one unit (MW) of a row that stands for several. They fail independently.

The events are drawn in :mod:`backend.app.outages.samples`; :mod:`backend.market.structure.stages.chain.runner` solves ST once for each sample.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.app.outages import parts, samples
from backend.app.outages.outage_rates import (
    RATE_COLUMN,
    REPAIR_COLUMN,
    PartialOutages,
    partial_outages,
    stated,
    unit_counts,
    unit_outage_rates,
)

is_on = use("utils.is_on")
build_components = use("network_engine.build_components")
run_times = use("network_engine.run_times")


def _own_rates(model: dict[str, Any], names: list[str], sheet: str) -> tuple[np.ndarray, np.ndarray]:
    """``(forced outage rate, mean time to repair in hours)`` of ``names`` from their own cells alone. Neither stated: rate 0, the unit is never out in full.

    The repair time is NaN where it is blank, which only a rate of 0 allows. One column without the other is a ``ValueError`` with the unit and the column.
    """
    rate, repair = unit_outage_rates(None, model, names, default_rate=np.nan, default_repair_hours=np.nan, sheet=sheet)
    for name, f, hours in zip(names, rate, repair):
        if f > 0 and np.isnan(hours):
            raise ValueError(f"{sheet} {name}: {RATE_COLUMN} = {f:g} is stated, but {REPAIR_COLUMN} is blank. Enter the mean length of an outage (h) in that column of the sheet {sheet}.")
        if np.isnan(f) and not np.isnan(hours):
            raise ValueError(f"{sheet} {name}: {REPAIR_COLUMN} = {hours:g} is stated, but {RATE_COLUMN} is blank. Enter the share of time it is out in that column of the sheet {sheet}; 0 = never.")
    return np.nan_to_num(rate, nan=0.0), repair


def units(model: dict[str, Any]) -> list[samples.Unit]:
    """Every unit that may fail; one without outage data has the rate 0. A value that cannot be used, or that lacks its partner, is a 400 that names the unit."""
    out: list[samples.Unit] = []
    assets = parts.Assets(model)
    try:
        for sheet in samples.COMPONENTS:
            rules = {str(r["name"]): parts.fails(assets, sheet, r) for r in assets.rows(sheet) if r.get("name") and (r.get("active") in (None, "") or is_on(r["active"]))}
            names = [n for n, rule in rules.items() if rule != parts.NEVER]
            if not names:
                continue
            rates, repairs = _own_rates(model, names, sheet)
            partial = partial_outages(None, model, names, rates, repairs, sheet=sheet)
            repairs = np.where(rates > 0, repairs, 1.0)  # of a unit that is never out in full: not used
            counts = unit_counts(None, model, names, stated(model, sheet, "p_nom", names).to_numpy(), sheet=sheet)
            for k, (name, f, hours) in enumerate(zip(names, rates, repairs)):
                third = () if partial is None or not partial.rate[k] > 0 else (float(partial.rate[k]), float(partial.capacity[k]), float(partial.repair_hours[k]))
                out.append(samples.Unit(sheet, name, float(f), float(hours), int(counts[k]), *third))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Forced outages: {exc}") from None
    return out


def partial_of(unit: samples.Unit) -> PartialOutages | None:
    """The partial state of one unit, as :func:`.sampler.sample_outage_masks` takes it."""
    if not unit.partial_rate > 0:
        return None
    return PartialOutages(*(np.array([v]) for v in (unit.partial_rate, unit.partial_capacity, unit.partial_repair_hours)))


def table(found: list[samples.Unit]) -> list[dict[str, Any]]:
    """The units that can fail, as the screen and MCP show them."""
    return [
        {"component": u.component, "name": u.name, "rate": u.rate, "repairHours": u.repair_hours if u.rate > 0 else None, "units": u.count}
        | ({"partialRate": u.partial_rate, "partialCapacity": u.partial_capacity, "partialRepairHours": u.partial_repair_hours} if u.partial_rate > 0 else {})
        for u in found if u.fails
    ]


def too_large(model: dict[str, Any], options: dict[str, Any], found: list[samples.Unit], settings: parts.OutageSettings) -> list[dict[str, Any]]:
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
