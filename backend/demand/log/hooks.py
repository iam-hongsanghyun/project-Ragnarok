"""The rows whose entries stand in the log of this part."""
from __future__ import annotations

from backend.app.log import parts

parts.register(parts.Part(id="demand", label="Demand", owns=lambda sheet, _row: sheet == "loads", order=60))
