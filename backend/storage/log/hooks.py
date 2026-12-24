"""The rows whose entries stand in the log of this part."""
from __future__ import annotations

from backend.app.log import parts

parts.register(parts.Part(id="storage", label="Storage", owns=lambda _sheet, _row: False, order=50))
