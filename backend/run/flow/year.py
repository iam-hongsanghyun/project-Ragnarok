r"""The model of one year of a yearly loop.

In the pass of the year :math:`y` a solve takes the model as it is in that year:

* a unit that is not there by its ``build_year`` and ``lifetime`` is switched off (``active = False``), on the age rule of the program
  (:mod:`backend.app.retirement.age`);
* where the model has snapshots of several years and :math:`y` is one of them, the run covers those of :math:`y` in its window. Otherwise its snapshots stand
  for :math:`y`, and they pay the carbon price that the schedule has for :math:`y`.

Algorithm:
    $$ a_g(y) = [b_g \le y < b_g + L_g], \qquad \pi_t(y) = \Pi(Y_t + y - Y_0) $$
    ASCII: active_g = (b_g <= y < b_g + L_g) ; price_t = schedule(Y_t + y - Y_0)

    Symbols: b_g build year; L_g lifetime [yr]; Y_t calendar year of snapshot t; Y_0 that of the first snapshot of the run; Pi the price by year
    [currency/t].

A unit with a lifetime and no build year has no year it is gone in, so it stays, and the note names it.
"""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

exists_in = use("retirement_app.row_exists_in")
forgotten = use("retirement_app.forgotten")
snapshot_labels = use("session.snapshot_labels")
timeseries = use("session.timeseries")
number = use("utils.number")

Model = dict[str, list[dict[str, Any]]]


def _unit_sheets() -> list[str]:
    """The sheets whose units have an age and can be switched off."""
    columns = use("engine.input_static_attributes")
    return [s for s in use("engine.component_sheets")() if {"active", "build_year", "lifetime"} <= set(columns(s))]


def _window(options: dict[str, Any], count: int) -> tuple[int, int]:
    """First and one past the last snapshot of a run, read as the build reads them: a stated count comes before an end."""
    start = int(options.get("snapshotStart") or 0)
    if options.get("snapshotCount") not in (None, ""):
        return start, min(count, start + int(options["snapshotCount"]))
    return start, min(count, int(options["snapshotEnd"])) if options.get("snapshotEnd") not in (None, "") else count


def in_year(model: Model, options: dict[str, Any], year: int) -> tuple[Model, dict[str, Any], list[str]]:
    """``(model, options, notes)`` of the pass of ``year``: new objects where something changes.

    Raises:
        ValueError: the model has snapshots of ``year``, and the window of the run has none of them.
    """
    if (options.get("pathwayConfig") or {}).get("enabled"):
        return model, options, [f"{year}: a run with investment periods has its own years, so the year of the loop changes nothing in it."]
    notes: list[str] = []
    model, options = dict(model), dict(options)
    gone: list[str] = []
    ageless: list[str] = []
    for sheet in _unit_sheets():
        rows = model.get(sheet) or []
        absent = [not exists_in(r, year) for r in rows]
        blank = [forgotten(r, year) for r in rows]
        ageless += [str(r.get("name")) for r, b in zip(rows, blank, strict=True) if b]
        off = [a and not b for a, b in zip(absent, blank, strict=True)]
        gone += [str(r.get("name")) for r, o in zip(rows, off, strict=True) if o]
        if any(off):
            model[sheet] = [{**r, "active": False} if o else r for r, o in zip(rows, off, strict=True)]
    if gone:
        notes.append(f"{year}: not there by build_year and lifetime: {', '.join(gone)}.")
    if ageless:
        notes.append(f"{year}: a lifetime and no build_year, so counted as there in every year: {', '.join(ageless)}.")

    dated = [timeseries.year_of(v) for v in dict.fromkeys(snapshot_labels(model))]
    if not dated or None in dated:
        return model, options, notes  # snapshots without dates are of no year
    years = sorted(y for y in dated if y is not None)  # the build solves them in the order of time
    first, end = _window(options, len(years))
    at = [i for i, y in enumerate(years) if y == year]
    if at:
        if len(at) < len(years):
            inside = [i for i in at if first <= i < end]
            if not inside:
                raise ValueError(f"the window of the run (snapshots {first} to {end}) has no snapshot of {year}")
            options.pop("snapshotCount", None)
            options.update(snapshotStart=inside[0], snapshotEnd=inside[-1] + 1)
            notes.append(f"{year}: the {len(inside)} snapshots of that year.")
        return model, options, notes
    shift = year - years[min(first, len(years) - 1)]
    if schedule := options.get("carbonPriceSchedule"):
        # a year that is no number stays as it is: the submission refuses it
        options["carbonPriceSchedule"] = [row if (y := number(row.get("year"), None)) is None else {**row, "year": int(y) - shift} for row in schedule]
    notes.append(f"{year}: the model has no snapshot of that year, so its snapshots stand for it" + (", at the carbon price of the schedule for it." if schedule else "."))
    return model, options, notes
