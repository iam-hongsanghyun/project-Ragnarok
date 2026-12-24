"""The rows whose entries stand in the log of this part."""
from __future__ import annotations

from backend.app.log import parts

parts.register(parts.Part(id="policy", label="Policy", owns=lambda sheet, _row: sheet == "global_constraints", order=70))
