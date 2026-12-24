"""The rows whose entries stand in the log of this part, and the operations of its functions."""
from __future__ import annotations

from backend.app.log import parts
from backend.model.editor.series_transform import on_log as _series  # noqa: F401 - registers its operations
from backend.model.time import on_log as _time  # noqa: F401 - registers its operations

parts.register(parts.Part(id="model", label="Model", owns=lambda _sheet, _row: False, order=10))
