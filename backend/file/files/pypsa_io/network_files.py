"""PyPSA-native binary formats (netCDF / HDF5): the model as a network, a network file as a model or as a stored run.

Browsers cannot read/write netCDF or HDF5 reliably (the only mature readers are Python-side: xarray for netCDF, pytables
for HDF5), so the conversion runs here. No solve happens; these are pure format converters.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

fixed_cost = use("retirement_app.fixed_cost")
submit = use("queue.submit")
SCHEMA_SHEET = use("network_engine.cost_basis").SCHEMA_SHEET  # the stamp of the workbook, nothing that a user entered
_content_hash = use("history._content_hash")
_store_bundle_as_run = use("history._store_bundle_as_run")


def _model_payload_to_network(payload: RunPayload):
    """Build the AUTHORED `pypsa.Network` from a RunPayload, without solving.

    Uses :func:`build_components` - the 1:1 hand-over to PyPSA with none of the run-time
    steps (snapshot window, carbon adder, load shedding, e_sum scaling, Force-LP, ...). So
    ``capital_cost`` / ``overnight_cost`` / ``fom_cost`` / ``discount_rate`` / ``lifetime``
    land in the file exactly as the workbook holds them, except ``fom_cost``: per year in the workbook and for
    the whole time axis in PyPSA, so it is multiplied by the years. A downstream PyPSA tool reads the same costs Ragnarok solves.

    The model's time-series sheets are re-attached from the session first - the
    editor posts static sheets only, so without this the exported .nc / .h5
    carries the topology and no profiles at all.
    """
    build_components = use("network_engine.build_components")

    model = submit.model_to_export(submit._session_series_only(payload.model, payload.sessionId))  # a PyPSA file carries no app settings
    network, _notes = build_components(model, payload.options or {})
    fixed_cost.to_run(network)
    return network


def left_out(payload: RunPayload, network: Any) -> list[str]:
    """What the project holds that the PyPSA file of ``network`` does not: settings, Ragnarok sheets, other sheets and other columns."""
    ps = use("engine.pypsa_schema")
    model_store = use("session.model_store")
    model = submit._session_series_only(payload.model, payload.sessionId)
    meta = (model_store.get_meta(payload.sessionId) or {}) if payload.sessionId else {}
    held = list(dict.fromkeys([*(str(s["name"]) for s in meta.get("sheets", []) if s.get("rowCount")), *(name for name, rows in model.items() if rows)]))
    built = {c.list_name: c for c in network.components}
    out = []
    if payload.sessionId and model_store.get_app_state(payload.sessionId):
        out.append("the settings of the project")
    other = []
    for name in held:
        component, _, series = name.partition("-")
        if name == SCHEMA_SHEET or name in ps.non_component_sheets() or (not series and ps.component_schema(name) is not None):
            continue
        if not series or component not in built or series not in built[component].dynamic:
            other.append(name)
    if other:
        out.append(f"the sheets {', '.join(sorted(other))}")
    for name, rows in model.items():
        if ps.component_schema(name) is None or name not in built:
            continue
        kept = {"name", *built[name].static.columns}
        if columns := [c for c in dict.fromkeys(c for row in rows for c, v in row.items() if v not in (None, "")) if c not in kept]:
            out.append(f"the columns {', '.join(map(str, columns))} of {name}")
    return out


def file_headers(filename: str, missing: list[str]) -> dict[str, str]:
    """Headers of an exported file. ``X-Ragnarok-Left-Out`` (percent-encoded) says what of the project is not in it."""
    said = {"X-Ragnarok-Left-Out": quote("; ".join(missing))} if missing else {}
    return {"Content-Disposition": f'attachment; filename="{filename}"', **said}


def _read_network_file(raw: bytes, filename: str) -> Any:
    """Read an uploaded PyPSA netCDF / HDF5 file into a ``pypsa.Network``."""
    import pypsa

    suffix = ".h5" if filename.lower().endswith((".h5", ".hdf5")) else ".nc"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(raw)
        path = Path(tmp.name)
    try:
        network = pypsa.Network()
        if suffix == ".h5":
            network.import_from_hdf5(str(path))
        else:
            network.import_from_netcdf(str(path))
        return network
    finally:
        path.unlink(missing_ok=True)


def _store_network_file(raw: bytes, filename: str) -> dict[str, Any] | None:
    """Store a SOLVED PyPSA network file as a run (see :func:`_store_bundle_as_run`)."""
    return _store_network(_read_network_file(raw, filename), filename, _content_hash(raw))


def _store_network(network: Any, filename: str, content_hash: str | None = None) -> dict[str, Any] | None:
    """Store a solved ``pypsa.Network`` as a run; ``ValueError`` when it has no solution."""
    solved_network_to_bundle = use("results_engine.solved_network_to_bundle")

    bundle = solved_network_to_bundle(network, filename)
    return _store_bundle_as_run(
        {k: bundle[k] for k in ("model", "scenario", "options")} | {"result": {"outputs": bundle["outputs"]}},
        filename,
        origin="netcdf_import",
        content_hash=content_hash,
    )
