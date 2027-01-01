from __future__ import annotations

import math
import re
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

from .components import _is_extra_port_attr
from .references import missing_references
from .serialize import ANNOTATION_COLUMNS

parse_pathway_config = use("engine.parse_pathway_config")
component_schema = use("engine.component_schema")
component_sheets = use("engine.component_sheets")
input_static_attributes = use("engine.input_static_attributes")
input_temporal_attributes = use("engine.input_temporal_attributes")
output_attributes = use("engine.output_attributes")
required_input_static_attributes = use("engine.required_input_static_attributes")
parse_rolling_config = use("engine.parse_rolling_config")
number = use("utils.number")
text = use("utils.text")
workbook_rows = use("utils.workbook_rows")
read_time = use("utils.read_time")
UnclearDateError = use("utils.UnclearDateError")

TS_INDEX_KEYS = {"snapshot", "datetime", "name", "index", "timestep", "period", "timestamp", "time"}
NON_NEGATIVE_ATTRS = {
    "p_nom", "p_nom_min", "p_nom_max",
    "s_nom", "s_nom_min", "s_nom_max",
    "e_nom", "e_nom_min", "e_nom_max",
}
#: Below 0 these are unusual and used as entered (a unit that removes CO2, a subsidy, a load that feeds in): a note, not a fault.
UNUSUAL_BELOW_ZERO = {
    "p_set", "inflow",
    "capital_cost", "marginal_cost", "marginal_cost_quadratic",
    "start_up_cost", "shut_down_cost", "stand_by_cost",
    "co2_emissions",
}


#: What PyPSA reads from a snapshots row beside its label: the hours the row stands for.
WEIGHTINGS = ("objective", "stores", "generators")
_BOOLEAN_WORDS = frozenset({"true", "1", "1.0", "yes", "y", "t", "on", "false", "0", "0.0", "no", "n", "f", "off"})


def _is_text(value: Any, boolean: bool = False) -> bool:
    """Whether a cell of a number (or true/false) column holds a text that cannot be read as one. A blank and ``nan`` are no value."""
    if not isinstance(value, str) or value.strip().lower() in ("", "nan"):
        return False
    if boolean:
        return value.strip().lower() not in _BOOLEAN_WORDS
    if "_" in value or not value.isascii():  # Python reads 1_000, other digits and a non-breaking space; pandas, which builds the network, does not
        return True
    try:
        float(value)
    except ValueError:
        return True
    return False


def _check_readable(sheet: str, rows: list[dict[str, Any]], errors: list[str]) -> None:
    """A text where a number or true/false belongs is an error: the build would put PyPSA's default in its place."""
    kinds = dict.fromkeys(WEIGHTINGS, "float") if sheet == "snapshots" else {
        a["attribute"]: str(a.get("type")) for a in (component_schema(sheet) or {}).get("attributes", [])
        if a.get("status") == "input" and a.get("storage") != "series" and a.get("type") != "string"}
    for column in dict.fromkeys(c for row in rows for c in row):
        kind = kinds.get(column) or kinds.get(re.sub(r"\d+$", "", column) if sheet == "links" else column)
        if kind is None:
            continue
        bad = [(_row_name(row) or str(row.get("snapshot", "")), row[column]) for row in rows if _is_text(row.get(column), kind == "boolean")]
        if bad:
            errors.append(f"{sheet}.{column}: " + ", ".join(f"{name} is {value!r}" for name, value in bad[:3]) + (f" and {len(bad) - 3} more" if len(bad) > 3 else "")
                          + f", which is not {'true or false' if kind == 'boolean' else 'a number'}. Correct it in the {sheet} sheet.")


def _known_input_temporal_sheets() -> set[str]:
    sheets: set[str] = set()
    for sheet in component_sheets():
        for attr in input_temporal_attributes(sheet):
            sheets.add(f"{sheet}-{attr}")
    return sheets


def _known_output_temporal_sheets() -> set[str]:
    sheets: set[str] = set()
    for sheet in component_sheets():
        component = component_schema(sheet)
        temporal = set(component.get("temporal_attributes", [])) if component else set()
        for attr in output_attributes(sheet):
            if attr in temporal:
                sheets.add(f"{sheet}-{attr}")
    return sheets


def _row_name(row: dict[str, Any]) -> str:
    return text(row.get("name"))


def _snapshot_label(row: dict[str, Any]) -> str:
    return str(
        row.get("snapshot")
        or row.get("name")
        or row.get("datetime")
        or row.get("timestep")
        or row.get("index")
        or ""
    ).strip()


def _norm_snapshot(label: str) -> str:
    """A snapshot label in a comparable form.

    The `snapshots` sheet and a hand-made CSV routinely spell the same instant
    differently ("2030-01-01T00:00:00" vs "2030-01-01 00:00:00"), and comparing
    the raw strings would report every well-aligned sheet as broken. Parse to a
    timestamp where possible; fall back to the trimmed string for non-datetime
    axes ("now", integer steps).
    """
    if not label:
        return ""
    try:
        return read_time(label).isoformat()
    except (ValueError, TypeError, UnclearDateError):  # one label cannot say; the build reads the whole column and stops there
        return label.strip()


def _sample_labels(labels: set[str], limit: int = 3) -> str:
    """A few labels, sorted, for an actionable message. Never the whole set: a
    year-long mismatch would otherwise print 8,760 timestamps."""
    ordered = sorted(labels)
    shown = ", ".join(ordered[:limit])
    return shown if len(ordered) <= limit else f"{shown}, … (+{len(ordered) - limit} more)"


def scenario_inflow(model: dict[str, Any], sheet: str, off_axis: set[str], axis: set[str]) -> set[str]:
    """The labels of ``off_axis`` that an inflow scenario with source ``year`` reads (``RAGNAROK_InflowScenarios``).

    Such a scenario takes the inflow of another calendar year from the same sheet, so rows outside the time axis have a use there. A window that
    ends in a later year than it starts reads as many years on from the year of the scenario."""
    if sheet != "storage_units-inflow":
        return set()
    on_axis = [t.year for t in map(_instant, axis) if t is not None]
    span = max(on_axis) - min(on_axis) if on_axis else 0
    years: set[int] = set()
    for row in model.get("RAGNAROK_InflowScenarios") or []:
        year = number(row.get("year"), None)
        if str(row.get("source") or "").strip().lower() == "year" and year is not None and math.isfinite(year):
            years.update(range(int(year), int(year) + span + 1))
    return {label for label in off_axis if (t := _instant(label)) is not None and t.year in years}


def _instant(label: str) -> pd.Timestamp | None:
    try:
        return read_time(label)
    except (ValueError, TypeError, UnclearDateError):
        return None


def _snapshot_axis(snapshot_rows: list[dict[str, Any]]) -> set[str]:
    """The model's shared time axis, normalised. Empty when there is none."""
    axis = {_norm_snapshot(_snapshot_label(row)) for row in snapshot_rows}
    axis.discard("")
    return axis


def _effective_snapshot_count(snapshot_rows: list[dict[str, Any]], pathway_enabled: bool) -> tuple[int, int]:
    if pathway_enabled:
        return len(snapshot_rows), 0
    seen: set[str] = set()
    duplicates = 0
    count = 0
    for row in snapshot_rows:
      label = _snapshot_label(row)
      if not label:
        continue
      if label in seen:
        duplicates += 1
        continue
      seen.add(label)
      count += 1
    return count or (1 if snapshot_rows else 0), duplicates


def _check_required_fields(sheet: str, rows: list[dict[str, Any]], errors: list[str]) -> None:
    required = required_input_static_attributes(sheet)
    if not required:
        return
    for row in rows:
        name = _row_name(row) or "<unnamed>"
        for attr in required:
            if row.get(attr) in (None, ""):
                errors.append(f"{sheet}: row '{name}' is missing required field '{attr}'.")


def _check_duplicate_names(sheet: str, rows: list[dict[str, Any]], errors: list[str]) -> None:
    if "name" not in required_input_static_attributes(sheet):
        return
    seen: set[str] = set()
    for row in rows:
        name = _row_name(row)
        if not name:
            errors.append(f"{sheet}: found a row with empty name.")
            continue
        if name in seen:
            errors.append(f"{sheet}: duplicate component name '{name}'.")
            continue
        seen.add(name)


def _runs_both_ways(sheet: str, field: str) -> bool:
    """``p_min_pu`` below 0 is the reverse flow of a link or the charging power of a storage unit."""
    return field == "p_min_pu" and sheet in {"links", "storage_units"}


def _check_numeric_sanity(sheet: str, rows: list[dict[str, Any]], warnings: list[str], errors: list[str], notes: list[str]) -> None:
    for row in rows:
        name = _row_name(row) or "<unnamed>"
        for field, raw in row.items():
            if raw in (None, ""):
                continue
            value = number(raw, None)
            if value is None:
                continue
            if (field in NON_NEGATIVE_ATTRS or field.endswith("_nom")) and value < 0:
                errors.append(f"{sheet}: row '{name}' has negative '{field}' ({value}).")
            if field in UNUSUAL_BELOW_ZERO and value < 0:
                notes.append(f"{sheet}: row '{name}' has negative '{field}' ({value}); it is used as entered.")
            if field.endswith("_pu") and (value > 1 or (value < 0 and not _runs_both_ways(sheet, field))):
                warnings.append(f"{sheet}: row '{name}' has '{field}'={value} outside [0, 1].")
            if field == "v_ang_min" and math.isfinite(value):
                warnings.append(
                    f"{sheet}: row '{name}' sets v_ang_min={value} — deprecated in PyPSA 1.4 and ignored "
                    "(PyPSA warns; the value goes to it as written); use v_ang_max (degrees, symmetric |angle difference| cap)."
                )
            if field == "v_ang_max" and math.isfinite(value) and value <= 0:
                warnings.append(f"{sheet}: row '{name}' has v_ang_max={value} deg — a non-positive cap forbids all flow.")
            if field == "efficiency" and value <= 0 and sheet == "generators":
                warnings.append(f"{sheet}: row '{name}' has efficiency={value:g}; it is used as entered and not replaced with 1.")
            if field in {"efficiency_store", "efficiency_dispatch"} and value <= 0 and sheet == "storage_units":
                warnings.append(f"{sheet}: row '{name}' has '{field}'={value:g}; it is used as entered and not replaced with 1.")
            if field == "efficiency" and value > 5:
                warnings.append(f"{sheet}: row '{name}' has efficiency={value} — check units (ratio/COP, not %).")
            if field == "co2_emissions" and value > 5:
                warnings.append(
                    f"{sheet}: row '{name}' has co2_emissions={value} — expected tCO₂/MWh (likely needs ÷1000 if entered as kg/MWh)."
                )


#: What a cell of a true-or-false column may say.
def _check_unknown_columns(sheet: str, rows: list[dict[str, Any]], notes: list[str]) -> None:
    known = {"name", *ANNOTATION_COLUMNS} | input_static_attributes(sheet) | output_attributes(sheet)
    other = [c for c in dict.fromkeys(str(c) for row in rows for c in row) if c not in known and not _is_extra_port_attr(sheet, c)]
    if other:
        notes.append(f"{sheet}: columns that are not PyPSA inputs, so the solve does not use them (a Ragnarok function that reads one by its name still does): {', '.join(other)}.")


def _check_output_columns(sheet: str, rows: list[dict[str, Any]], notes: list[str]) -> None:
    output_cols = output_attributes(sheet)
    if not output_cols:
        return
    present = sorted({col for row in rows for col in row if col in output_cols})
    if present:
        notes.append(
            f"{sheet}: output-only columns will be ignored on run ({', '.join(present[:6])}{' …' if len(present) > 6 else ''})."
        )


def _check_ts_sheets(
    model: dict[str, list[dict[str, Any]]],
    snapshot_count: int,
    snapshot_axis: set[str],
    pathway_enabled: bool,
    notes: list[str],
    warnings: list[str],
    errors: list[str],
) -> None:
    known_input_ts = _known_input_temporal_sheets()
    known_output_ts = _known_output_temporal_sheets()
    static_names = {
        sheet: {_row_name(row) for row in workbook_rows(model, sheet) if _row_name(row)}
        for sheet in component_sheets()
    }
    for sheet, rows in model.items():
        if not rows or "-" not in sheet:
            continue
        if sheet in known_output_ts:
            notes.append(f"{sheet}: output-only time-series sheet will be ignored on run.")
            continue
        if sheet not in known_input_ts:
            continue
        list_name, _, attr = sheet.partition("-")
        label_candidates = [key for key in rows[0] if key.lower() in TS_INDEX_KEYS]
        if not label_candidates:
            errors.append(f"{sheet}: time-series sheet is missing a snapshot label column.")
            continue
        # ALIGNMENT TO THE SHARED TIME AXIS.
        #
        # `snapshots` is the one time axis every temporal sheet is read against:
        # `_apply_ts_sheet` reindexes each series onto it, which DROPS rows whose
        # label is not on the axis and leaves NaN for snapshots the sheet does not
        # cover. Neither is reported by the solve — a half-covered `loads-p_set`
        # solves "Optimal" with the uncovered hours dispatched as ZERO demand, so
        # the run returns a plausible, wrong answer. A row-count comparison alone
        # cannot see it: a sheet can have exactly the right number of rows and
        # still be for the wrong year.
        if snapshot_axis:
            sheet_axis = {
                _norm_snapshot(_snapshot_label(row)) for row in rows
            }
            sheet_axis.discard("")
            off_axis = sheet_axis - snapshot_axis
            uncovered = snapshot_axis - sheet_axis
            if used := scenario_inflow(model, sheet, off_axis, snapshot_axis):
                off_axis -= used
                notes.append(f"{sheet}: {len(used)} snapshot label(s) of other years are read by inflow scenarios only.")
            if off_axis:
                errors.append(
                    f"{sheet}: {len(off_axis)} snapshot label(s) are not in the `snapshots` "
                    f"sheet and WILL BE DROPPED on run (e.g. {_sample_labels(off_axis)}). "
                    "Every temporal sheet is read against the model's one shared time axis."
                )
            if uncovered:
                errors.append(
                    f"{sheet}: {len(uncovered)} of {len(snapshot_axis)} snapshots have no row "
                    f"here (e.g. {_sample_labels(uncovered)}). Those hours are left undefined, "
                    "and the run still reports Optimal — a partial demand profile silently "
                    "solves as ZERO demand for the missing hours. Cover every snapshot, or "
                    "shorten the `snapshots` sheet."
                )
        elif snapshot_count > 0 and len(rows) != snapshot_count:
            # No comparable axis (non-datetime labels) — fall back to the count.
            warnings.append(f"{sheet}: row count {len(rows)} differs from snapshot count {snapshot_count}.")
        seen_labels: set[str] = set()
        duplicates = 0
        for row in rows:
            label = _snapshot_label(row)
            if not label:
                continue
            if not pathway_enabled and label in seen_labels:
                duplicates += 1
                continue
            seen_labels.add(label)
        if duplicates:
            notes.append(f"{sheet}: found {duplicates} duplicated snapshot label(s); single-period runs dedupe them by first occurrence.")
        component_names = static_names.get(list_name, set())
        cols = [key for key in rows[0] if key.lower() not in TS_INDEX_KEYS]
        if not cols:
            warnings.append(f"{sheet}: time-series sheet has no component columns.")
            continue
        for col in cols:
            if col not in component_names:
                errors.append(f"{sheet}: time-series column '{col}' does not exist in sheet '{list_name}'.")
        if sheet == "loads-p_set":
            stated = {_row_name(row) for row in workbook_rows(model, "loads") if number(row.get("p_set"), 0.0)}
            for col in cols:
                holes = [_snapshot_label(row) for row in rows if _snapshot_label(row) and (row.get(col) in (None, "") or row[col] != row[col])]
                if holes and col in component_names and col not in stated:
                    errors.append(f"loads-p_set: {col} has no demand in {len(holes)} of {len(rows)} snapshots (the first is {holes[0]}). "
                                  "Enter the demand in the sheet loads-p_set (0 = none), or one value for all in p_set of the sheet loads.")
        reported_pu: set[str] = set()
        reported_neg_note: set[str] = set()
        reported_nonpos_eff: set[str] = set()
        reported_text: set[str] = set()
        for row in rows:
            for col in cols:
                raw = row.get(col)
                if raw in (None, ""):
                    continue
                if _is_text(raw):
                    if col not in reported_text:
                        errors.append(f"{sheet}: column '{col}' is {raw!r} at {_snapshot_label(row)}, which is not a number. Correct it in the {sheet} sheet.")
                        reported_text.add(col)
                    continue
                value = number(raw, None)
                if value is None:
                    continue
                if attr.endswith("_pu") and col not in reported_pu and (value > 1 or (value < 0 and not _runs_both_ways(list_name, attr))):
                    warnings.append(f"{sheet}: column '{col}' has values outside [0, 1].")
                    reported_pu.add(col)
                if attr in {"p_set", "inflow"} and col not in reported_neg_note and value < 0:
                    notes.append(f"{sheet}: column '{col}' has negative values; they are used as entered.")
                    reported_neg_note.add(col)
                if (
                    ((list_name == "generators" and attr == "efficiency") or (
                        list_name == "storage_units" and attr in {"efficiency_store", "efficiency_dispatch"}
                    ))
                    and value <= 0
                    and col not in reported_nonpos_eff
                ):
                    warnings.append(f"{sheet}: column '{col}' has {attr}={value:g}; it is used as entered and not replaced with 1.")
                    reported_nonpos_eff.add(col)


def _row_findings(model: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """The errors, warnings and notes about the rows themselves, which no option changes."""
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []
    for sheet in component_sheets():
        rows = workbook_rows(model, sheet)
        if not rows or sheet in {"snapshots", "network"}:
            continue
        _check_duplicate_names(sheet, rows, errors)
        _check_required_fields(sheet, rows, errors)
        _check_readable(sheet, rows, errors)
        _check_numeric_sanity(sheet, rows, warnings, errors, notes)
        _check_unknown_columns(sheet, rows, notes)
        _check_output_columns(sheet, rows, notes)

    _check_readable("snapshots", workbook_rows(model, "snapshots"), errors)

    missing_buses, missing_carriers = missing_references(model)
    if workbook_rows(model, "buses"):
        errors.extend(missing_buses)
    warnings.extend(f"{m} The run adds it with PyPSA's defaults." for m in missing_carriers)
    return errors, warnings, notes


def validate_model(payload: RunPayload) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []
    model = payload.model
    options = payload.options or {}
    pathway = parse_pathway_config(options.get("pathwayConfig"))
    rolling = parse_rolling_config(options.get("rollingConfig"))

    known_static = set(component_sheets())
    known_input_ts = _known_input_temporal_sheets()
    known_output_ts = _known_output_temporal_sheets()

    populated_static = [sheet for sheet in known_static if workbook_rows(model, sheet)]
    if populated_static:
        notes.append("PyPSA defaults will be used for omitted optional input attributes.")

    for sheet, rows in model.items():
        if not rows:
            continue
        if sheet.startswith("RAGNAROK_"):
            continue
        if sheet in known_output_ts:
            notes.append(f"{sheet}: output-only sheet present in workbook and ignored for validation/run.")
            continue
        if sheet not in known_static and sheet not in known_input_ts:
            warnings.append(f"{sheet}: unrecognized sheet will be ignored.")

    snapshot_rows = workbook_rows(model, "snapshots")
    raw_snapshot_count = len(snapshot_rows)
    effective_snapshot_count, deduped_snapshots = _effective_snapshot_count(snapshot_rows, pathway.enabled)
    if raw_snapshot_count == 1:
        label = _snapshot_label(snapshot_rows[0]).lower() if snapshot_rows else ""
        if label in ("now", ""):
            warnings.append(
                "Snapshot series contains a single 'now' entry — static single-period model. The simulation will run as one dispatch period."
            )
    if deduped_snapshots:
        notes.append(f"Snapshots: deduped {deduped_snapshots} repeated label(s) for single-period interpretation.")

    if pathway.enabled:
        if not pathway.periods:
            errors.append("Pathway mode requires at least one investment period.")
        configured_periods = [row.period for row in pathway.periods]
        if configured_periods != sorted(set(configured_periods)):
            errors.append("Investment periods must be unique increasing integers.")
        snapshot_periods: list[int] = []
        missing_period_rows = 0
        for row in snapshot_rows:
            period_value = row.get("period")
            if period_value in (None, ""):
                missing_period_rows += 1
                continue
            try:
                snapshot_periods.append(int(number(period_value)))
            except Exception:
                errors.append(f"Invalid snapshot period value: {period_value}")
                break
        if pathway.snapshot_mapping_mode == "explicit_period_column":
            if missing_period_rows > 0:
                errors.append("Pathway mode with explicit period mapping requires every snapshots row to have a period value.")
            if snapshot_periods:
                observed = sorted(set(snapshot_periods))
                if unread := [i for i, row in enumerate((options.get("pathwayConfig") or {}).get("periods") or [], start=1) if number(row.get("period"), None) is None]:
                    errors.append(f"Investment periods, row {unread[0]}: the year (pathwayConfig.periods.period) is not given. Enter it in Structure > Horizon > Multi-year planning.")
                elif observed != configured_periods:
                    errors.append("Snapshot periods must match the configured investment periods exactly.")
        elif raw_snapshot_count == 0:
            errors.append("Pathway mode requires at least one snapshot row.")
        notes.append(
            "Pathway effective horizon: "
            + ", ".join(str(row.period) for row in pathway.periods)
            + f" across {raw_snapshot_count} snapshot row(s)."
        )

    if rolling.enabled:
        if effective_snapshot_count <= 0:
            errors.append("Rolling horizon requires at least one snapshot.")
        if rolling.window_mode == "month":  # the fixed-window sizes are not used: one window per calendar month
            notes.append(
                f"Rolling effective horizon: {effective_snapshot_count} snapshots, one window per calendar month, "
                f"look-ahead {rolling.lookahead_hours:g} h."
            )
        elif any((options.get("rollingConfig") or {}).get(k) not in (None, "") for k in ("horizonHours", "horizonSnapshots")):  # a window not stated is named by the required inputs
            if rolling.horizon_snapshots <= 0:
                errors.append("Rolling horizon size must be a positive integer.")
            if rolling.overlap_snapshots < 0:
                errors.append("Rolling overlap must be zero or greater.")
            if rolling.overlap_snapshots >= rolling.horizon_snapshots:
                errors.append("Rolling overlap must be smaller than the horizon size.")
            notes.append(
                f"Rolling effective horizon: {effective_snapshot_count} snapshots, horizon {rolling.horizon_snapshots}, overlap {rolling.overlap_snapshots}, step {rolling.step_snapshots}."
            )

    buses = workbook_rows(model, "buses")
    if not buses:
        errors.append("No buses defined. At least one bus is required.")

    loads = workbook_rows(model, "loads")
    generators = workbook_rows(model, "generators")
    if not any(workbook_rows(model, sheet) for sheet in known_static if sheet not in {"snapshots", "network", "buses", "carriers"}):
        errors.append("Nothing to solve: the model holds no component on any bus.")
    if not loads:
        warnings.append("No loads defined: the run has no demand of its own.")
    if not generators:
        warnings.append("No generators defined: any supply has to come from stored energy or another component.")

    loads_ts_rows = model.get("loads-p_set") or []
    ts_load_names: set[str] = set()
    if loads_ts_rows and loads_ts_rows[0]:
        ts_load_names = {k for k in loads_ts_rows[0] if k.lower() not in TS_INDEX_KEYS}
    for row in loads:
        name = _row_name(row)
        if not name:
            warnings.append("loads: found a row with empty name — it will be skipped.")
            continue
        if name not in ts_load_names:
            p_set = number(row.get("p_set"), None)
            if p_set is None or p_set == 0:
                warnings.append(f"Load '{name}' has zero or missing p_set with no time-series data — it contributes no demand.")

    once = use("required_inputs.once")
    of_rows = once("rows", model, lambda: _row_findings(model))
    for into, found in zip((errors, warnings, notes), of_rows, strict=True):
        into.extend(found)

    _check_ts_sheets(
        model, raw_snapshot_count, once("snapshot_axis", model, lambda: _snapshot_axis(snapshot_rows)),
        pathway.enabled, notes, warnings, errors,
    )

    # The parts' own checks: PyPSA's rules for global constraints and growth limits, and its consistency check when asked for.
    engine_hooks = use("hook_registry.engine_hooks")
    module_hooks = use("hook_registry.module_hooks")

    engine_hooks.check_model(
        module_hooks.RunContext(model=model, scenario=payload.scenario or {}, options=options, pathway=pathway), errors, warnings,
    )

    network_summary = {
        sheet: len(workbook_rows(model, sheet))
        for sheet in known_static
        if len(workbook_rows(model, sheet)) > 0
    }
    network_summary["snapshots"] = raw_snapshot_count

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "notes": notes,
        "snapshotCount": raw_snapshot_count,
        "networkSummary": network_summary,
    }
