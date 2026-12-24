"""The rows whose entries stand in the log of this part."""
from __future__ import annotations

from backend.app.hook_registry.table import use

parts = use("log_app.parts")

parts.register(parts.Part(id="storage", label="Storage", owns=lambda _sheet, _row: False, order=50))
