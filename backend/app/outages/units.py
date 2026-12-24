"""Forced outages of a chain: which units fail and how often, read from the workbook and the chain settings.

* Which assets can fail is what the parts registered (:mod:`.parts`): dispatchable generators always, with the columns ``forced_outage_rate`` and
  ``mean_time_to_repair``, where a blank cell takes ``defaultOutageRate`` / ``defaultRepairHours``; wind and solar never.
* Links, and the water of a hydro cascade, only when they state a ``forced_outage_rate`` or a ``partial_outage_rate``. A link that states only the
  second is never out in full.
* ``partial_outage_rate``, ``partial_outage_capacity_pu``, ``partial_outage_repair_hours``: a third state, partly out (:mod:`.outage_rates`). Blank = none.
* ``outage_unit_mw`` (optional): size of one unit (MW) of a row that stands for several. They fail independently.

The events are drawn in :mod:`backend.app.outages.samples`; :mod:`backend.structure.stages.chain.runner` solves ST once for each sample.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.outages import parts, samples
from backend.app.outages.outage_rates import (
    PARTIAL_COLUMNS,
    RATE_COLUMN,
    PartialOutages,
    partial_outages,
    stated,
    unit_outage_rates,
)
from backend.app.utils.coerce import is_on
from backend.run.engine.network import build_components
from backend.run.engine.network.snapshots import run_times

SIZE_COLUMN = "outage_unit_mw"


def units(model: dict[str, Any], settings: parts.OutageSettings) -> list[samples.Unit]:
    """Every unit that can fail. A value that cannot be used is a 400 that names the unit."""
    out: list[samples.Unit] = []
    assets = parts.Assets(model)
    try:
        for sheet in samples.COMPONENTS:
            rules = {str(r["name"]): parts.fails(assets, sheet, r) for r in assets.rows(sheet) if r.get("name") and (r.get("active") in (None, "") or is_on(r["active"]))}
            names = [n for n, rule in rules.items() if rule != parts.NEVER]
            own = {n for n in names if rules[n] == parts.STATED}  # these fail only when they say so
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
                count = capacity[name] / sizes[name]
                third = () if partial is None or not partial.rate[k] > 0 else (float(partial.rate[k]), float(partial.capacity[k]), float(partial.repair_hours[k]))
                out.append(samples.Unit(sheet, name, float(f), float(hours), 1 if pd.isna(count) else max(1, round(count)), *third))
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
