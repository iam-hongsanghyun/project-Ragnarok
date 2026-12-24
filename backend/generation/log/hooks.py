"""The rows whose entries stand in the log of this part."""
from __future__ import annotations

from backend.app.hook_registry.table import use

parts = use("log_app.parts")
is_variable_renewable = use("utils.is_variable_renewable")

parts.register(parts.Part(id="generation", label="Generation", owns=lambda sheet, row: sheet == "carriers" and not is_variable_renewable(row.get("name")), order=30))
