"""The rows whose entries stand in the log of this part, and the operations of its functions."""
from __future__ import annotations

from backend.app.log import parts
from backend.network.line_rating import on_log as _line_rating  # noqa: F401 - registers its operations

parts.register(parts.Part(id="network", label="Network", owns=lambda sheet, _row: sheet in ("buses", "shunt_impedances", "line_types", "transformer_types"), order=20))
