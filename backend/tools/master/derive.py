"""Derive a filtered working model from a stored master model (pure, no I/O).

A *master* model is an ordinary ``{sheet: rows}`` workbook model — typically
imported from a multi-year Excel project — stored under its own session slot
(``<session>__master``, see :mod:`backend.tools.master.routes`). This module
carves a working model out of it:

* **Year selection** filters the ``snapshots`` sheet and every time-series
  sheet to the chosen years, which start in January or in the month given (the time axis genuinely changes).
* **Attribute filters** (``{sheet, column, values}``) select the rows of a
  static sheet whose column value is among the chosen values — the generic
  "select component → select attribute → pick values" filter.
* **Vintage filtering** (always on when years are selected) excludes
  components that do not exist in any selected year by the one age rule of
  the program (:mod:`backend.app.retirement.age`, which is PyPSA's). The
  report names those that are gone only because ``build_year`` is blank.

Excluded components are NOT deleted. PyPSA has a native ``active`` boolean on
every real component (default ``True``; inactive components are skipped by the
optimization), so the default ``mode="deactivate"`` merely writes
``active = False`` on them — the data stays in the tables and a re-derive can
bring it back. Buses and carriers carry no ``active`` flag in PyPSA, so a
filtered-out bus/carrier stays in its sheet and the *components attached to
it* (bus references / carrier users) are deactivated instead. ``mode="remove"``
keeps the old hard-delete semantics for API callers that want a trimmed model.

Everything here is pure data-in/data-out so it unit-tests without a store.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from backend.app.hook_registry.table import use

forgotten = use("retirement_app.forgotten")
row_exists_in = use("retirement_app.row_exists_in")
timeseries = use("session.timeseries")
is_series_sheet = use("session.is_series_sheet")

# Columns that reference a bus on any component sheet (bus, bus0, bus1, …).
_BUS_COL = re.compile(r"^bus\d*$")

# Sheets never touched by filtering: app metadata + the network-wide params.
_METADATA_PREFIX = "RAGNAROK_"
_SKIP_SHEETS = ("network",)

# Component sheets whose PyPSA schema has the ``active`` attribute. Used as the
# fallback when the live schema is unavailable (pure unit tests); the router
# path always resolves against the installed PyPSA via :func:`active_sheets`.
_ACTIVE_SHEETS_FALLBACK = frozenset({
    "generators", "loads", "lines", "links", "storage_units", "stores",
    "transformers", "shunt_impedances",
})

DeriveMode = Literal["deactivate", "remove"]


def active_sheets() -> frozenset[str]:
    """Sheets whose PyPSA schema carries the ``active`` input attribute."""
    try:
        schema_sheets = use("engine.component_sheets")
        input_static_attributes = use("engine.input_static_attributes")
    except Exception:  # pragma: no cover — schema unavailable outside the app
        return _ACTIVE_SHEETS_FALLBACK
    try:
        return frozenset(
            sheet for sheet in schema_sheets() if "active" in input_static_attributes(sheet)
        )
    except Exception:  # pragma: no cover
        return _ACTIVE_SHEETS_FALLBACK


def _norm(value: Any) -> str:
    """Normalise a cell for value matching — same rule as ``distinct_values``."""
    if value is None:
        return ""
    return str(value).strip()


def _as_bool(value: Any) -> bool | None:
    """Read a workbook cell as a boolean (Excel may carry 'FALSE'/'0'/blank): a blank is ``True``, as in PyPSA; ``None``: it says neither."""
    s = _norm(value).lower()
    if s in ("", "true", "yes", "on", "y", "t"):
        return True
    if s in ("false", "no", "off", "n", "f"):
        return False
    try:
        return float(s) != 0
    except ValueError:
        return None


def year_in(value: Any, first_month: int = 1) -> int | None:
    """The year a snapshot belongs to where years start in ``first_month`` (1-12); it is named after the calendar year in which it starts."""
    year = timeseries.year_of(value)
    if year is None or first_month == 1:
        return year
    return year if timeseries.read_time(str(value)).month >= first_month else year - 1


def component_sheets(model: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Static sheets that hold named components (have a ``name`` column)."""
    out: list[str] = []
    for sheet, rows in model.items():
        if sheet == "snapshots" or sheet.startswith(_METADATA_PREFIX) or sheet in _SKIP_SHEETS:
            continue
        if is_series_sheet(sheet, rows):
            continue
        if rows and any("name" in r for r in rows[:5]):
            out.append(sheet)
    return out


def snapshot_years(model: dict[str, list[dict[str, Any]]], first_month: int = 1) -> list[int]:
    """Sorted distinct years (:func:`year_in`) present in the model's snapshots."""
    rows = model.get("snapshots") or []
    if not rows:
        return []
    index_col = timeseries.series_index_col(list(rows[0].keys()))
    years = {y for r in rows if (y := year_in(r.get(index_col), first_month)) is not None}
    return sorted(years)


def derive_model(
    master: dict[str, list[dict[str, Any]]],
    *,
    years: list[int] | None = None,
    filters: list[dict[str, Any]] | None = None,
    vintage: bool = True,
    mode: DeriveMode,
    active_capable: frozenset[str] | None = None,
    first_month: int = 1,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Derive a working model from ``master`` and report what was excluded.

    Args:
        master: The master ``{sheet: rows}`` model (not mutated).
        years: Years to keep; ``None``/empty keeps every year.
        filters: ``[{sheet, column, values}]`` attribute filters — a row of
            ``sheet`` is selected when ``str(row[column]).strip()`` is in
            ``values``. ANDed when a sheet appears in several filters.
        vintage: Exclude components whose ``build_year``/``lifetime`` window
            misses every selected year (only applies when years are selected).
        mode: ``"deactivate"`` writes ``active = False`` on excluded
            components — PyPSA skips them in the solve, the rows stay. Sheets
            without an ``active`` attribute (buses, carriers) always keep their
            rows; exclusion cascades to the components that reference them.
            ``"remove"`` hard-deletes excluded rows (and, for buses/carriers,
            their dependants + their series columns).
        active_capable: Sheets that support ``active`` — defaults to
            :func:`active_sheets` (the installed PyPSA schema).
        first_month: Month (1-12) in which a year starts; 1: calendar years (:func:`year_in`).

    Returns:
        ``(model, report)`` where ``report`` is ``{years, snapshots, mode,
        excluded: {sheet: n}, components: {sheet: n_rows}, noBuildYear: {sheet:
        [name]}}`` — ``excluded`` counts deactivated (or removed) rows per sheet;
        ``noBuildYear`` names those that state a ``lifetime`` and no ``build_year``;
        ``unreadActive`` those whose ``active`` cell says neither yes nor no (they count as active).

    Raises:
        ValueError: when the master is empty or the selection leaves no
            snapshots (the caller turns this into a 400).
    """
    if not master:
        raise ValueError("No master model to derive from.")
    if not 1 <= first_month <= 12:
        raise ValueError(f"The first month of a year is 1 to 12, not {first_month}.")
    year_set = {int(y) for y in years} if years else None
    can_deactivate = active_sheets() if active_capable is None else active_capable

    model: dict[str, list[dict[str, Any]]] = {
        sheet: [dict(r) for r in rows] for sheet, rows in master.items()
    }

    # 1 — year selection on the time axis and every series sheet (real removal:
    # there is no "inactive snapshot" in PyPSA — the time axis itself changes).
    if year_set:
        if absent := sorted(year_set - set(there := snapshot_years(model, first_month))):
            raise ValueError(f"The master has no snapshots of {', '.join(map(str, absent))}; it has {', '.join(map(str, there)) or 'none with a date'}.")
        for sheet, rows in model.items():
            if not rows or sheet.startswith(_METADATA_PREFIX):
                continue
            if sheet != "snapshots" and not is_series_sheet(sheet, rows):
                continue
            index_col = timeseries.series_index_col(list(rows[0].keys()))
            model[sheet] = [r for r in rows if year_in(r.get(index_col), first_month) in year_set]
        if not model.get("snapshots"):
            raise ValueError(
                f"Selected years {sorted(year_set)} leave no snapshots in the master."
            )

    # 2 — decide which component rows are EXCLUDED (selected = survives).
    comp_sheets = component_sheets(model)
    excluded: dict[str, set[int]] = {sheet: set() for sheet in comp_sheets}

    carriers_filtered = False
    for flt in filters or []:
        sheet = str(flt.get("sheet") or "")
        column = str(flt.get("column") or "")
        values = {_norm(v) for v in (flt.get("values") or []) if _norm(v)}
        rows = model.get(sheet)
        if rows is None or sheet not in excluded:
            raise ValueError(f"Filter: the master has no components on a sheet {sheet!r}.")
        if not any(column in r for r in rows):
            raise ValueError(f"Filter: {sheet} of the master has no column {column!r}.")
        if not values:
            raise ValueError(f"Filter: choose the values of {sheet}.{column} to keep, or remove the filter.")
        if unknown := sorted(values - {_norm(r.get(column)) for r in rows}):
            raise ValueError(f"Filter: no row of {sheet} has {', '.join(map(repr, unknown))} in {column}.")
        for i, r in enumerate(rows):
            if _norm(r.get(column)) not in values:
                excluded[sheet].add(i)
        if sheet == "carriers":
            carriers_filtered = True

    no_build_year: dict[str, list[str]] = {}
    if vintage and year_set:
        for sheet in comp_sheets:
            for i, r in enumerate(model[sheet]):
                if any(row_exists_in(r, y) for y in year_set):
                    continue
                excluded[sheet].add(i)
                if forgotten(r, min(year_set)):
                    no_build_year.setdefault(sheet, []).append(_norm(r.get("name")))

    # 3 — cascade: components referencing an excluded bus (or an excluded
    # carrier, when the carriers sheet was filtered) are excluded too. Buses
    # and carriers have no ``active`` flag in PyPSA, so in deactivate mode this
    # cascade IS how a bus/carrier filter takes effect.
    if "buses" in excluded:
        dead_buses = {
            _norm(r.get("name"))
            for i, r in enumerate(model["buses"]) if i in excluded["buses"]
        }
        if dead_buses:
            for sheet in comp_sheets:
                if sheet == "buses":
                    continue
                rows = model[sheet]
                bus_cols = [c for c in (rows[0].keys() if rows else []) if _BUS_COL.match(c)]
                for i, r in enumerate(rows):
                    if any(_norm(r.get(c)) in dead_buses for c in bus_cols if _norm(r.get(c))):
                        excluded[sheet].add(i)
    if carriers_filtered and "carriers" in excluded:
        dead_carriers = {
            _norm(r.get("name"))
            for i, r in enumerate(model["carriers"]) if i in excluded["carriers"]
        }
        if dead_carriers:
            for sheet in comp_sheets:
                if sheet == "carriers":
                    continue
                for i, r in enumerate(model[sheet]):
                    if _norm(r.get("carrier")) in dead_carriers:
                        excluded[sheet].add(i)

    # 4 — apply the exclusions.
    report_excluded: dict[str, int] = {}
    unread: dict[str, list[str]] = {}
    if mode == "deactivate":
        for sheet in comp_sheets:
            if sheet not in can_deactivate:
                # No ``active`` in the PyPSA schema (buses, carriers, …): rows
                # stay verbatim; their exclusion already cascaded above.
                continue
            n = 0
            for i, r in enumerate(model[sheet]):
                if i in excluded[sheet]:
                    r["active"] = False
                    n += 1
                elif "active" in r:
                    said = _as_bool(r.get("active"))
                    if said is None:
                        unread.setdefault(sheet, []).append(_norm(r.get("name")))
                    r["active"] = said is not False
            if n:
                # Make the flag visible on every row of the sheet, not only the
                # deactivated ones — an explicit column reads better in the grid.
                for r in model[sheet]:
                    r.setdefault("active", True)
                report_excluded[sheet] = n
    else:  # remove
        alive_names: dict[str, set[str]] = {}
        for sheet in comp_sheets:
            rows = model[sheet]
            kept = [r for i, r in enumerate(rows) if i not in excluded[sheet]]
            if len(kept) < len(rows):
                report_excluded[sheet] = len(rows) - len(kept)
            model[sheet] = kept
            alive_names[sheet] = {_norm(r.get("name")) for r in kept}
        # Prune series columns of removed assets.
        for sheet, rows in model.items():
            if not rows or not is_series_sheet(sheet, rows):
                continue
            comp = sheet.split("-", 1)[0]
            if comp not in alive_names:
                continue
            index_col = timeseries.series_index_col(list(rows[0].keys()))
            keep_cols = {index_col} | alive_names[comp]
            model[sheet] = [{k: v for k, v in r.items() if k in keep_cols} for r in rows]

    report = {
        "years": sorted(year_set) if year_set else snapshot_years(model, first_month),
        "snapshots": len(model.get("snapshots") or []),
        "mode": mode,
        "excluded": report_excluded,
        "components": {s: len(model[s]) for s in comp_sheets},
        "noBuildYear": no_build_year,
        "unreadActive": unread,
    }
    return model, report
