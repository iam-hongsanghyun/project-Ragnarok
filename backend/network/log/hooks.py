"""The rows whose entries stand in the log of this part."""
from __future__ import annotations

from backend.app.log import parts

parts.register(parts.Part(id="network", label="Network", owns=lambda sheet, _row: sheet in ("buses", "shunt_impedances", "line_types", "transformer_types"), order=20))
