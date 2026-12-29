"""Serialise a built ``pypsa.Network`` back into the app's workbook-model JSON.

The inverse of :func:`pypsa.network.build_network`. The frontend consumes
``{sheet: rows[]}`` payloads everywhere (workbook open, project import), so any
network we produce server-side — a netCDF/HDF5 import, or a clustered/reduced
network from a transform — is handed back in that same shape.
"""

from __future__ import annotations

import math
from typing import Any

import pypsa

from backend.app.hook_registry.table import use

from .components import _is_extra_port_attr
from .piecewise import network_piecewise_rows

component_schema = use("engine.component_schema")
component_sheets = use("engine.component_sheets")
input_static_attributes = use("engine.input_static_attributes")
input_temporal_attributes = use("engine.input_temporal_attributes")

# Derived components PyPSA recomputes from topology — never round-tripped as data
# (``sub_networks`` rows carry a live ``SubNetwork`` object in ``obj``).
_SKIP_SHEETS = {"network", "snapshots", "sub_networks"}

# Cell values safe to emit into the workbook model (JSON-friendly scalars).
_JSON_SCALARS = (str, bool, int, float)


def _scalar(val: Any) -> tuple[bool, Any]:
    """``(keep, value)`` — coerce a cell to a JSON-safe scalar or drop it.

    Drops ``None``, any non-scalar object (e.g. a ``SubNetwork`` or other
    component reference), and every NON-FINITE float so the payload always
    serialises. ``NaN``/``±inf`` are dropped rather than emitted: PyPSA defaults
    ``p_nom_max``/``lifetime`` to ``inf`` and ``_sanitize_placeholder_bounds``
    deliberately restores ``±inf``, but ``Infinity`` is not valid JSON — Starlette
    renders responses with ``allow_nan=False``, so the endpoint 500s. Omitting the
    cell is lossless: ``build_network`` re-applies the same PyPSA default on the
    way back in.
    """
    if val is None:
        return False, None
    if hasattr(val, "item"):  # numpy / pandas scalar → python scalar
        try:
            val = val.item()
        except Exception:  # noqa: BLE001
            return False, None
    if isinstance(val, float) and not math.isfinite(val):  # NaN / ±inf
        return False, None
    if isinstance(val, _JSON_SCALARS):
        return True, val
    return False, None


def _snapshot_cells(ts: Any) -> dict[str, Any]:
    """Workbook cells addressing one snapshot: ``{snapshot}`` or ``{period, snapshot}``.

    A multi-investment-period network indexes snapshots by a ``(period,
    timestep)`` MultiIndex, so ``pandas`` hands each entry over as a tuple.
    ``str(tuple)`` would write the Python repr — ``"(2030, Timestamp('2030-01-01
    00:00:00'))"`` — into the sheet, which no longer parses as a date and takes
    the run back to single-period. Split the tuple into the ``period`` /
    ``snapshot`` column pair the ``snapshots`` sheet and
    ``_snapshots_index`` both expect instead.
    """
    iso_text = use("utils.iso_text")

    if isinstance(ts, tuple):
        if len(ts) == 2:
            period, timestep = ts
            return {"period": _period_cell(period), "snapshot": iso_text(timestep)}
        # Deeper index than PyPSA's (period, timestep) — keep the last level as
        # the timestamp and the first as the period rather than guess.
        return {"period": _period_cell(ts[0]), "snapshot": iso_text(ts[-1])}
    return {"snapshot": iso_text(ts)}


def _period_cell(period: Any) -> Any:
    """A period label as an int when it is one (PyPSA periods are years)."""
    keep, val = _scalar(period)
    if not keep:
        return str(period)
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return val


#: Workbook annotation columns that are not PyPSA attributes but must survive a PyPSA-native export / import
#: (``Network.export_to_netcdf`` / ``csv`` / ``excel`` keep any extra static column). ``plant`` is the id of the
#: Build plant template a component belongs to (``backend/component/generation/plants``). ``electricity`` (carriers) says whether a
#: bus of this carrier belongs to the electric system. Not LP inputs.
ANNOTATION_COLUMNS: tuple[str, ...] = ("plant", "electricity")


def network_to_model(network: pypsa.Network) -> dict[str, list[dict[str, Any]]]:
    """Round-trip a built network into the in-memory model shape.

    For each schema-known component class, emit a row per component (static
    columns) and turn any non-empty ``*_t`` dynamic frame into a
    ``<list_name>-<attr>`` sheet with one row per snapshot. Columns are filtered
    to the schema's input attributes so only user-facing fields are emitted.

    Multi-period networks keep their ``(period, timestep)`` index as the
    ``period`` + ``snapshot`` column pair on every temporal sheet, so a
    pathway model survives the round-trip (see :func:`_snapshot_cells`).
    """
    model: dict[str, list[dict[str, Any]]] = {}
    model["snapshots"] = [_snapshot_cells(ts) for ts in list(network.snapshots)]
    # Non-hourly networks carry their weightings on the snapshots sheet (PyPSA's
    # snapshots.csv layout) so build_network keeps them instead of re-deriving 1 h.
    weights = network.snapshot_weightings
    if len(weights) == len(model["snapshots"]) and not bool((weights == 1.0).all().all()):
        for row, (_, w) in zip(model["snapshots"], weights.iterrows()):
            row.update({str(col): float(w[col]) for col in weights.columns})
    if network.name:
        model["network"] = [{"name": str(network.name)}]
    for sheet in component_sheets():
        if sheet in _SKIP_SHEETS:
            continue
        if sheet not in network.components.keys():
            continue
        comp = network.components[sheet]
        static = comp.static
        allowed_static = input_static_attributes(sheet)
        if static is not None and len(static) > 0:
            rows: list[dict[str, Any]] = []
            for name, row in static.iterrows():
                d: dict[str, Any] = {"name": str(name)}
                for col, val in row.items():
                    if (
                        allowed_static
                        and col not in allowed_static
                        and col not in ANNOTATION_COLUMNS
                        and not _is_extra_port_attr(sheet, str(col))
                    ):
                        continue
                    keep, sval = _scalar(val)
                    if keep:
                        d[str(col)] = sval
                rows.append(d)
            if rows:
                model[sheet] = rows
        allowed_temporal = input_temporal_attributes(sheet)
        dynamic = getattr(comp, "dynamic", None)
        if dynamic is None:
            continue
        for attr in list(dynamic.keys()):
            if (
                allowed_temporal
                and attr not in allowed_temporal
                and not _is_extra_port_attr(sheet, str(attr))
            ):
                continue
            df = dynamic[attr]
            if df is None or df.empty:
                continue
            ts_rows: list[dict[str, Any]] = []
            for ts, ser in df.iterrows():
                row_d: dict[str, Any] = _snapshot_cells(ts)
                for col, val in ser.items():
                    keep, sval = _scalar(val)
                    if keep:
                        row_d[str(col)] = sval
                ts_rows.append(row_d)
            if ts_rows:
                model[f"{sheet}-{attr}"] = ts_rows
    # PyPSA >= 1.3 piecewise curves -> `<list>-<attr>-pw` sheets (P40); without
    # this a netCDF/HDF5 import silently turns every curve into a scalar cost.
    model.update(network_piecewise_rows(network))
    return model


def carry_own_columns(
    reduced: dict[str, list[dict[str, Any]]],
    source: dict[str, list[dict[str, Any]]],
    members: dict[str, dict[str, list[str]]] | None = None,
) -> None:
    """Puts back, in place, the columns of a component that PyPSA has no attribute for (``owner``, ``forced_outage_rate``, ``fuel_cost_thermal``, ...).

    The network does not hold them, so :func:`network_to_model` cannot give them. A component keeps what it had under its name.

    Args:
        reduced: The workbook model made from the changed network.
        source: The workbook model before the change.
        members: ``{sheet: {name now: [names before]}}`` for sheets whose components were merged. A merged component keeps a value that all its
            members state alike; a component that is not named here keeps nothing.
    """
    for sheet in component_sheets():
        rows, before = reduced.get(sheet), source.get(sheet)
        if sheet in _SKIP_SHEETS or not rows or not before:
            continue
        known = {str(a.get("attribute")) for a in (component_schema(sheet) or {}).get("attributes", [])}
        own = {str(c) for row in before for c in row} - known - {"name"}
        own = {c for c in own if not _is_extra_port_attr(sheet, c)}
        if not own:
            continue
        by_name = {str(row.get("name")): row for row in before}
        for row in rows:
            name = str(row["name"])
            parts = [by_name.get(n, {}) for n in (members[sheet].get(name, []) if members and sheet in members else [name])]
            for column in sorted(own - set(row)):
                values = [part.get(column) for part in parts]
                if values and values[0] not in (None, "") and all(v == values[0] for v in values):
                    row[column] = values[0]


def preserved_config_sheets(
    model: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Non-PyPSA sheets a reduction must carry over untouched.

    ``network_to_model`` emits only ``snapshots``, ``network`` and schema-known
    component sheets, so every Ragnarok config sheet (``RAGNAROK_Pathway``,
    ``RAGNAROK_PathwayPeriods``, ``RAGNAROK_Sampling``, ``RAGNAROK_Rolling``,
    ``RAGNAROK_Scenarios``, ``RAGNAROK_CustomDSL``,
    ``RAGNAROK_CarbonSchedules``, …) would vanish from the reduced model — and
    the frontend applies that model over the session, so the loss is permanent.
    Dropping them takes a multi-period plan back to single period, discards
    representative-snapshot weighting and custom-DSL expansion constraints, and
    replaces the scenario catalogue with a synthetic base case.

    ``network`` and ``snapshots`` are handled by
    the clustering transform (``_restore_workbook_only_columns``) instead — the serialiser always emits
    both, so a ``setdefault`` here could never take the source version.

    Other component sheets and their ``<component>-<attr>`` time-series are NOT
    preserved — the reduction owns those. A carried-over config sheet may still
    reference a component the reduction merged away (e.g. a scenario override on
    a bus that no longer exists); those references are resolved by name at run
    time and simply no longer match, which is strictly better than losing the
    whole configuration.
    """
    known = set(component_sheets())
    out: dict[str, list[dict[str, Any]]] = {}
    for sheet, rows in model.items():
        if not isinstance(rows, list) or not rows:
            continue
        if sheet in known:
            continue
        component, _, attribute = sheet.partition("-")
        if attribute and component in known:
            continue
        out[sheet] = rows
    return out
