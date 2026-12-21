"""Forced outages of a chain: which units fail and how often, read from the workbook and the chain settings.

* Dispatchable generators (everything but wind and solar), with the columns ``forced_outage_rate`` and ``mean_time_to_repair``; a blank
  cell takes ``defaultOutageRate`` / ``defaultRepairHours``.
* Links only when they state a ``forced_outage_rate``.
* ``outage_unit_mw`` (optional): size of one unit (MW) of a row that stands for several. They fail independently.

The events are drawn in :mod:`backend.pypsa.chain.outages`; :mod:`.runner` solves ST once for each sample.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.studies.adequacy.outage_mc import _is_variable_renewable
from backend.app.studies.adequacy.outage_rates import RATE_COLUMN, stated, unit_outage_rates
from backend.pypsa.chain import outages as samples
from backend.pypsa.chain.paths import Settings
from backend.pypsa.network import build_components
from backend.pypsa.network.snapshots import parse_snapshot_labels
from backend.pypsa.utils.shedding import is_shedding

from .capacities import is_on

SIZE_COLUMN = "outage_unit_mw"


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
            if sheet == "links":
                rate = stated(model, sheet, RATE_COLUMN, names)
                names = [n for n in names if not pd.isna(rate[n])]
            if not names:
                continue
            rates, repairs = unit_outage_rates(
                None, model, names, default_rate=settings.default_outage_rate, default_repair_hours=settings.default_repair_hours, sheet=sheet,
            )
            sizes, capacity = stated(model, sheet, SIZE_COLUMN, names), stated(model, sheet, "p_nom", names)
            for name, f, hours in zip(names, rates, repairs):
                if sizes[name] <= 0:
                    raise ValueError(f"{sheet} {name}: {SIZE_COLUMN} = {sizes[name]:g} must be above 0 MW.")
                parts = capacity[name] / sizes[name]
                out.append(samples.Unit(sheet, name, float(f), float(hours), 1 if pd.isna(parts) else max(1, round(parts))))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Forced outages: {exc}") from None
    return out


def table(found: list[samples.Unit]) -> list[dict[str, Any]]:
    """The units that can fail, as the screen and MCP show them."""
    return [{"component": u.component, "name": u.name, "rate": u.rate, "repairHours": u.repair_hours, "units": u.count} for u in found if u.rate > 0]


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
        if u.rate > 0 and peak > 0 and 100.0 * mw / peak > settings.large_unit_warn_pct:
            out.append({"name": u.name, "mw": mw, "percent": 100.0 * mw / peak})
    return sorted(out, key=lambda r: -r["mw"])
