"""The rows whose entries stand in the log of this part, and the operations of its functions."""
from __future__ import annotations

from backend.app.log import parts
from backend.demand.ev import on_log as _ev  # noqa: F401 - registers its operations
from backend.demand.flexible import on_log as _flexible  # noqa: F401
from backend.demand.forecast import on_log as _forecast  # noqa: F401

parts.register(parts.Part(id="demand", label="Demand", owns=lambda sheet, _row: sheet == "loads", order=60))
