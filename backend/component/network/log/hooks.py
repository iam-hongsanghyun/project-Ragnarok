"""The rows whose entries stand in the log of this part, and the operations of its functions."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")
parts = use("log_app.parts")
with mh.part_may_be_absent():
    _line_rating = use("line_rating.on_log")  # registers its operations

parts.register(parts.Part(id="network", label="Network", owns=lambda sheet, _row: sheet in ("buses", "shunt_impedances", "line_types", "transformer_types"), order=20))
