"""The operations of Forge on the log (see :mod:`backend.app.log`): loaded with the hooks of the parts, as a run that reads the log in a worker has no routes."""
from __future__ import annotations

from . import on_log  # noqa: F401 - registers its operations
