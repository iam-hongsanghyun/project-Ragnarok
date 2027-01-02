"""What the composites take in (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

from . import catalog, registry

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")
component_sheets = use("engine.component_sheets")

MODULE = "composites"

mh.register("inputs", "composites", lambda: [
    Inputs("Composites", sheets={catalog.COMPOSITES_SHEET: ("name",), catalog.TEMPLATES_SHEET: ("name",), registry.REGISTRY_SHEET: ("name",)},
           columns={sheet: (registry.PLANT_COLUMN,) for sheet in component_sheets()}),
], module=MODULE)
