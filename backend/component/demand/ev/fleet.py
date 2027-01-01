"""EV fleets as energy storage at a fixed bus: one PyPSA ``StorageUnit`` row per fleet, like a BESS.

PyPSA has no electric-vehicle component. A fleet that stays at one grid bus is a battery whose charger can only use
the plugged-in share of the fleet and whose energy is drained by driving, so it is written as a ``StorageUnit``:

* ``p_nom``      the chargers at the grid side, ``max_hours`` = fleet battery / ``p_nom``
* ``p_min_pu``   minus the plugged-in share (how much may charge), ``p_max_pu`` = V2G share x plugged-in share
  (how much may discharge; 0 = one-way smart charging)
* ``inflow``     minus the driving energy (PyPSA only makes a spill variable where the inflow is positive)
* ``marginal_cost`` the V2G degradation cost per MWh delivered to the grid

Algorithm (fleet f, snapshot t):
    $$ P = N P_c / 1000, \\quad E = N E_b / 1000, \\quad L_t = (N d / 1000)\\, \\bar s_t $$
    $$ 0 \\le p^{store}_t \\le \\bar a_t P, \\quad 0 \\le p^{dispatch}_t \\le v\\, \\bar a_t P, \\quad 0 \\le e_t \\le E $$
    $$ e_t = e_{t-1} + w_t (\\eta_c p^{store}_t - p^{dispatch}_t / \\eta_d - L_t) $$
    ASCII: p_nom = N*P_c/1000; max_hours = E/p_nom; p_min_pu = -a_t; p_max_pu = v*a_t; inflow = -L_t.

Symbols: N vehicles [-]; E_b battery per vehicle [kWh]; P_c charger rating per vehicle at the grid side [kW]; d driving
energy per vehicle per day, taken from the battery [kWh/day]; eta_c, eta_d charge / discharge efficiency [-]; v share of
chargers that can discharge [-]; a_h share of the fleet plugged in by hour of day [-]; s_h share of a day's driving by
hour of day [1/h, sums to 1]; a-bar_t, s-bar_t their means over the hours snapshot t covers (its gap to the next
timestamp, 1 to 24 h); w_t snapshot weight [h]; P in MW, E in MWh, L_t in MW.

Both profiles may have 168 values instead, by hour of the week from Monday 00:00: weekends and working days then differ. The driving of a
week is 7 d: s_h = 7 x value / sum of the values.

The fleet does not move between buses, and it is one aggregate battery: the plugged-in share limits power, but the
whole battery's energy is always there.

The rows are computed from the workbook's own snapshots and written by an explicit apply step; a run then builds what
the workbook holds. Applying again replaces the module's previous rows; an empty fleet list only removes them.
"""
from __future__ import annotations

import logging
import math
import re
from datetime import datetime
from typing import Any

from backend.app.hook_registry.table import use

yes_no = use("utils.yes_no")

_log = logging.getLogger(__name__)

Model = dict[str, Any]

PREFIX = "ev_"
CARRIER = "EV"
SHEET = "storage_units"
#: series sheets the apply step writes, one column per fleet
SERIES_SHEETS = ("storage_units-p_max_pu", "storage_units-p_min_pu", "storage_units-inflow")
_INDEX_KEYS = ("snapshot", "name", "datetime", "timestep", "index")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\- ]*$")
_FIELDS = {"name", "bus", "vehicles", "batteryKWh", "chargerKW", "dailyKWh", "cyclic", "driving", "initialSoc", "availability", "chargeEfficiency",
           "dischargeEfficiency", "v2gShare", "degradationCost"}
HOURS_PER_DAY = 24
HOURS_PER_WEEK = 168
KW_PER_MW = 1000.0


# ── a fleet's spec, validated ────────────────────────────────────────────────────

def _missing(fleet: str, key: str, why: str = "") -> ValueError:
    return ValueError(f"EV fleet {fleet!r}: {key} is required{why}. Enter it for this fleet under EV fleets.")


def _number(spec: dict[str, Any], key: str, fleet: str, *, blank: float | None = None, high: float | None = None,
            positive: bool = False) -> float:
    """The number of a field; ``blank`` is what an empty one means, ``None`` = it is required."""
    raw = spec.get(key)
    if raw in (None, ""):
        if blank is None:
            raise _missing(fleet, key)
        raw = blank
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"EV fleet {fleet!r}: {key} must be a number, got {raw!r}.") from exc
    if not math.isfinite(value) or value < 0 or (positive and value <= 0) or (high is not None and value > high):
        bound = "> 0" if positive else ">= 0"
        raise ValueError(f"EV fleet {fleet!r}: {key} must be {bound}{f' and <= {high:g}' if high is not None else ''}, got {value:g}.")
    return value


def _profile(spec: dict[str, Any], key: str, fleet: str, *, normalise: bool) -> list[float]:
    values = spec.get(key)
    if not isinstance(values, list) or len(values) not in (HOURS_PER_DAY, HOURS_PER_WEEK):
        raise ValueError(f"EV fleet {fleet!r}: {key} must list {HOURS_PER_DAY} values, one per hour of day, or {HOURS_PER_WEEK}, one per hour of the week from Monday 00:00.")
    try:
        out = [float(v) for v in values]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"EV fleet {fleet!r}: {key} must hold numbers only.") from exc
    if any(not math.isfinite(v) or v < 0 for v in out):
        raise ValueError(f"EV fleet {fleet!r}: {key} must be >= 0 in every hour.")
    if normalise:
        total = sum(out)
        if total <= 0:
            raise ValueError(f"EV fleet {fleet!r}: {key} must be positive in at least one hour.")
        return [v / total * (len(out) / HOURS_PER_DAY) for v in out]
    if any(v > 1 for v in out):
        raise ValueError(f"EV fleet {fleet!r}: {key} is a share of the fleet and must be <= 1 in every hour.")
    return out


def normalise_fleet(spec: dict[str, Any], buses: set[str]) -> dict[str, Any]:
    """One fleet's spec with every value checked.

    Args:
        spec: ``{name, bus, vehicles, batteryKWh, chargerKW, dailyKWh, cyclic}`` are required, ``driving`` (24 values, or 168 by hour of the
            week) where ``dailyKWh`` is above 0 and ``initialSoc`` where the battery is not cyclic. Blank means nothing changes for the others:
            ``chargeEfficiency`` and ``dischargeEfficiency`` 1, ``v2gShare`` and ``degradationCost`` 0, ``availability`` (24 or 168) always plugged in.
        buses: bus names of the workbook (the fleet's ``bus`` must be one).

    Raises:
        ValueError: a missing or out-of-range value.
    """
    name = str(spec.get("name") or "").strip()
    if not _NAME_RE.match(name):
        raise ValueError(f"EV fleet name {name!r}: use letters, digits, space, '_', '-' or '.', starting with a letter or digit.")
    if unknown := sorted(set(spec) - _FIELDS):
        raise ValueError(f"EV fleet {name!r}: {', '.join(unknown)} is not an input of a fleet. A fleet takes {', '.join(sorted(_FIELDS))}.")
    bus = str(spec.get("bus") or "").strip()
    if bus not in buses:
        raise ValueError(f"EV fleet {name!r}: bus {bus!r} is not in the buses sheet.")
    out: dict[str, Any] = {"name": name, "bus": bus}
    for key in ("vehicles", "batteryKWh", "chargerKW"):
        out[key] = _number(spec, key, name, positive=True)
    out["dailyKWh"] = _number(spec, "dailyKWh", name)
    for key in ("chargeEfficiency", "dischargeEfficiency"):
        out[key] = _number(spec, key, name, blank=1.0, high=1.0, positive=True)
    out["v2gShare"] = _number(spec, "v2gShare", name, blank=0.0, high=1.0)
    out["degradationCost"] = _number(spec, "degradationCost", name, blank=0.0)

    def stated(key: str) -> bool:
        return spec.get(key) not in (None, "", [])

    if not stated("cyclic"):
        raise _missing(name, "cyclic", " (true: the battery ends where it started; false: it starts at initialSoc)")
    out["cyclic"] = yes_no(spec["cyclic"], f"EV fleet {name!r}: cyclic")
    if not out["cyclic"] and not stated("initialSoc"):
        raise _missing(name, "initialSoc", " when the battery is not cyclic")
    out["initialSoc"] = _number(spec, "initialSoc", name, high=1.0) if stated("initialSoc") else None
    out["availability"] = _profile(spec, "availability", name, normalise=False) if stated("availability") else [1.0] * HOURS_PER_DAY
    if out["dailyKWh"] > 0 and not stated("driving"):
        raise _missing(name, "driving", " when dailyKWh is above 0 (24 shares of a day's driving by hour of day, or 168 by hour of the week)")
    out["driving"] = _profile(spec, "driving", name, normalise=True) if stated("driving") else [0.0] * HOURS_PER_DAY

    return out


def recharge_warning(fleet: dict[str, Any]) -> str | None:
    """What to say of a normalised fleet that drives more in a mean day than its chargers can put back."""
    days = len(fleet["availability"]) / HOURS_PER_DAY
    chargeable = fleet["chargerKW"] * fleet["chargeEfficiency"] * sum(fleet["availability"]) / days  # kWh per vehicle per day
    if chargeable >= fleet["dailyKWh"]:
        return None
    return (f"Warning: EV fleet {fleet['name']!r} drives {fleet['dailyKWh']:g} kWh per vehicle and day, more than the chargers can put back "
            f"({chargeable:.3g} kWh = chargerKW x chargeEfficiency x plugged-in hours of a day). A run has a solution only while the starting charge lasts, and none with a cyclic charge.")


# ── snapshots -> hours covered ───────────────────────────────────────────────────

def _stamp(row: dict[str, Any]) -> str:
    for key in _INDEX_KEYS:
        if row.get(key) not in (None, ""):
            return str(row[key])
    return ""


def _parse(stamp: str) -> datetime:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError as exc:
        raise ValueError(f"EV fleets need timestamps in the snapshots sheet to place the hour of day; {stamp!r} is not one.") from exc


def covered_hours(snapshot_rows: list[dict[str, Any]]) -> list[list[int]]:
    """Hours of the week (0 = Monday 00:00) each snapshot covers: from its own hour over the gap to the next timestamp (1 to 168 h).

    The last snapshot of the sheet (and of each investment period) takes the gap before it; a single snapshot
    covers one hour.
    """
    stamps = [_parse(_stamp(r)) for r in snapshot_rows]
    periods = [r.get("period") for r in snapshot_rows]
    gaps: list[float] = []
    for i, stamp in enumerate(stamps):
        if i + 1 < len(stamps) and periods[i + 1] == periods[i]:
            gap = (stamps[i + 1] - stamp).total_seconds() / 3600.0
        else:
            gap = gaps[-1] if gaps and periods[i - 1] == periods[i] else 1.0
        gaps.append(gap)
    return [
        [(stamp.weekday() * HOURS_PER_DAY + stamp.hour + k) % HOURS_PER_WEEK for k in range(max(1, min(HOURS_PER_WEEK, round(gap) if gap > 0 else 1)))]
        for stamp, gap in zip(stamps, gaps)
    ]


def _mean(values: list[float], hours: list[int]) -> float:
    """Mean over the covered hours of the week of a profile by hour of day (24 values) or of the week (168)."""
    covered = hours[:len(values)]
    return sum(values[h % len(values)] for h in covered) / len(covered)


# ── what the workbook already carries ────────────────────────────────────────────

def _rows(model: Model, sheet: str) -> list[dict[str, Any]]:
    return [r for r in model.get(sheet) or [] if isinstance(r, dict)]


def _names(model: Model, sheet: str) -> list[str]:
    return [str(r.get("name")) for r in _rows(model, sheet) if r.get("name") not in (None, "")]


def fleet_names(model: Model) -> list[str]:
    """Fleets the workbook holds: storage units named ``ev_<f>`` with carrier ``EV``."""
    return [str(r["name"])[len(PREFIX):] for r in _rows(model, SHEET)
            if str(r.get("name", "")).startswith(PREFIX) and str(r.get("carrier")) == CARRIER]


def workbook_rows(model: Model) -> dict[str, list[str]]:
    """Names of the module's rows and series columns in ``model``, by sheet (only sheets that have some)."""
    units = [PREFIX + f for f in fleet_names(model)]
    found: dict[str, list[str]] = {SHEET: units}
    for sheet in SERIES_SHEETS:
        present = {str(k) for row in _rows(model, sheet) for k in row}
        found[sheet] = [u for u in units if u in present]
    return {sheet: names for sheet, names in found.items() if names}


def remove_rows(model: Model) -> tuple[Model, dict[str, list[str]]]:
    """A copy of ``model`` without the module's rows and series columns.

    Returns:
        ``(model, removed)`` where ``removed`` lists the names taken out, by sheet. A series sheet left with no
        value column is dropped.
    """
    out: Model = {s: [dict(r) for r in rows] if isinstance(rows, list) else rows for s, rows in model.items()}
    removed = workbook_rows(model)
    for sheet, names in removed.items():
        drop = set(names)
        if sheet in SERIES_SHEETS:
            rows = [{k: v for k, v in r.items() if k not in drop} for r in out.get(sheet) or []]
            if any(len(r) > 1 for r in rows):
                out[sheet] = rows
            else:
                out.pop(sheet, None)
        else:
            out[sheet] = [r for r in out.get(sheet) or [] if str(r.get("name")) not in drop]
    return out, removed


# ── compute the rows ─────────────────────────────────────────────────────────────

def fleet_rows(fleet: dict[str, Any], hours: list[list[int]]) -> dict[str, Any]:
    """The ``StorageUnit`` row and per-snapshot series of one normalised fleet (equations in the module docstring).

    Returns:
        ``{"row": {...}, "series": {sheet: [value per snapshot]}, "summary": {...}}``.
    """
    name = PREFIX + fleet["name"]
    vehicles = fleet["vehicles"]
    p_nom = vehicles * fleet["chargerKW"] / KW_PER_MW  # MW at the grid side
    e_nom = vehicles * fleet["batteryKWh"] / KW_PER_MW  # MWh
    daily_mwh = vehicles * fleet["dailyKWh"] / KW_PER_MW  # MWh per day out of the battery
    availability = [_mean(fleet["availability"], h) for h in hours]
    row = {
        "name": name, "bus": fleet["bus"], "carrier": CARRIER, "p_nom": p_nom, "max_hours": e_nom / p_nom,
        "efficiency_store": fleet["chargeEfficiency"], "efficiency_dispatch": fleet["dischargeEfficiency"],
        "marginal_cost": fleet["degradationCost"], "cyclic_state_of_charge": fleet["cyclic"],
        **({} if fleet["initialSoc"] is None else {"state_of_charge_initial": fleet["initialSoc"] * e_nom}),
    }
    series = {
        "storage_units-p_max_pu": [fleet["v2gShare"] * a for a in availability],
        "storage_units-p_min_pu": [-a for a in availability],
        "storage_units-inflow": [-daily_mwh * _mean(fleet["driving"], h) for h in hours],
    }
    summary = {"name": fleet["name"], "bus": fleet["bus"], "batteryMWh": e_nom, "chargeMW": p_nom,
               "v2gMW": fleet["v2gShare"] * p_nom, "dailyDrivingMWh": daily_mwh}
    return {"row": row, "series": series, "summary": summary}


def _write_series(model: Model, sheet: str, columns: dict[str, list[float]], snapshot_rows: list[dict[str, Any]]) -> None:
    rows = _rows(model, sheet)
    if len(rows) != len(snapshot_rows):
        if rows:
            raise ValueError(f"{sheet} has {len(rows)} row(s) but the snapshots sheet has {len(snapshot_rows)}; they must match to add EV columns.")
        rows = []
        for snap in snapshot_rows:
            row: dict[str, Any] = {"snapshot": _stamp(snap)}
            if snap.get("period") not in (None, ""):
                row["period"] = snap["period"]
            rows.append(row)
    model[sheet] = [{**row, **{col: values[i] for col, values in columns.items()}} for i, row in enumerate(rows)]


def compute_rows(model: Model, config: dict[str, Any] | None) -> dict[str, Any]:
    """The workbook with the module's rows for ``config`` (previous rows replaced), and a report.

    Args:
        model: the full workbook (static and series sheets; the snapshots sheet gives the hours of day).
        config: ``{"fleets": [fleet spec, ...]}`` (see :func:`normalise_fleet`); empty or missing removes the rows.

    Returns:
        ``{"model", "rows": {sheet: [row]}, "series": {series sheet: [column]}, "removed": {sheet: [name]},
        "sheets": [sheets changed], "fleets": [summary per fleet], "notes": [...]}``.

    Raises:
        ValueError: an invalid fleet, a duplicate fleet name, a name the workbook already uses, or no snapshots.
    """
    specs = [s for s in (config or {}).get("fleets") or [] if isinstance(s, dict)]
    base, removed = remove_rows(model)
    notes: list[str] = []
    rows: dict[str, list[dict[str, Any]]] = {}
    series_written: dict[str, list[str]] = {}
    summaries: list[dict[str, Any]] = []
    out = base
    if specs:
        snapshot_rows = _rows(base, "snapshots")
        if not snapshot_rows:
            raise ValueError("EV fleets need the snapshots sheet (their profiles follow the hour of day).")
        hours = covered_hours(snapshot_rows)
        buses = set(_names(base, "buses"))
        taken = set(_names(base, SHEET))
        series: dict[str, dict[str, list[float]]] = {sheet: {} for sheet in SERIES_SHEETS}
        units: list[dict[str, Any]] = []
        for spec in specs:
            fleet = normalise_fleet(spec, buses)
            if warning := recharge_warning(fleet):
                notes.append(warning)
            built = fleet_rows(fleet, hours)
            if built["row"]["name"] in taken:
                raise ValueError(f"EV fleet {fleet['name']!r}: storage_units already has a row named {built['row']['name']!r}.")
            taken.add(built["row"]["name"])
            units.append(built["row"])
            for sheet, values in built["series"].items():
                series[sheet][built["row"]["name"]] = values
            summaries.append(built["summary"])
            if fleet["batteryKWh"] < fleet["dailyKWh"]:
                notes.append(f"EV fleet {fleet['name']}: the battery ({fleet['batteryKWh']:g} kWh per vehicle) is smaller than a day's "
                             f"driving ({fleet['dailyKWh']:g} kWh), so it must charge during the day.")
        out[SHEET] = [*(out.get(SHEET) or []), *units]
        rows[SHEET] = units
        if CARRIER not in set(_names(out, "carriers")):
            out["carriers"] = [*(out.get("carriers") or []), {"name": CARRIER}]
            rows["carriers"] = [{"name": CARRIER}]
        for sheet, columns in series.items():
            _write_series(out, sheet, columns, snapshot_rows)
            series_written[sheet] = list(columns)
        notes.append(f"EV fleets: {len(summaries)} fleet(s) as storage units, battery {sum(s['batteryMWh'] for s in summaries):,.1f} MWh, "
                     f"chargers {sum(s['chargeMW'] for s in summaries):,.1f} MW, V2G {sum(s['v2gMW'] for s in summaries):,.1f} MW.")
        if any(len(h) > 1 for h in hours):
            notes.append("Snapshots longer than one hour: availability and driving are averaged over the hours each snapshot covers.")
    else:
        notes.append("No EV fleet in this config: only the module's previous rows are removed." if removed
                     else "No EV fleet in this config: nothing to write.")
    sheets = sorted(s for s in (SHEET, "carriers", *SERIES_SHEETS) if (out.get(s) or []) != (model.get(s) or []))
    _log.debug("ev fleets: %d fleet(s), sheets changed %s", len(summaries), sheets)
    return {"model": out, "rows": rows, "series": series_written, "removed": removed, "sheets": sheets,
            "fleets": summaries, "notes": notes}
