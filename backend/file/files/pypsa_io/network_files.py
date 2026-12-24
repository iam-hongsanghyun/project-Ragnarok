"""PyPSA-native binary formats (netCDF / HDF5): the model as a network, a network file as a model or as a stored run.

Browsers cannot read/write netCDF or HDF5 reliably (the only mature readers are Python-side: xarray for netCDF, pytables
for HDF5), so the conversion runs here. No solve happens; these are pure format converters.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use
from backend.app.session.payloads import RunPayload

fixed_cost = use("retirement_app.fixed_cost")
submit = use("queue.submit")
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

    model = submit._session_series_only(payload.model, payload.sessionId)  # a PyPSA file carries no app settings
    network, _notes = build_components(model, payload.options or {})
    fixed_cost.to_run(network)
    return network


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
