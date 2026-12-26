"""The rows whose entries stand in the log of this part, and the operations of its functions."""
from __future__ import annotations

from backend.app.hook_registry.table import use

parts = use("log_app.parts")
_series = use("series_transform.on_log")  # registers its operations
_time = use("time.on_log")  # registers its operations

parts.register(parts.Part(id="model", label="Model", owns=lambda _sheet, _row: False, order=10))
