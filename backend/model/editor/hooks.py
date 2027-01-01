"""What the editor of the model takes in: every sheet of PyPSA (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
piecewise_catalog = use("network_engine.piecewise_catalog")
schema = use("engine.pypsa_schema")

MODULE = "editor"

mh.register("inputs", "editor", lambda: [
    Inputs("Model", sheets={**{sheet: ("name",) for sheet in schema.component_sheets()}, "network": ("name",), "snapshots": ("snapshot",)},
           shared_series=tuple(f"{sheet}-{column}" for sheet in schema.component_sheets() for column in sorted(schema.input_temporal_attributes(sheet)))),
    Inputs("forge:costcurve", sheets={c["sheet"]: ("name", c["x"]) for c in piecewise_catalog()}),
], module=MODULE)
