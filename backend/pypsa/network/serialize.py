"""Forwards to :mod:`backend.run.engine.network.serialize`: plugins import this address (docs/plugin.md). Code of the program imports the new one."""
from __future__ import annotations

from typing import Any

import backend.run.engine.network.serialize as _new

__all__ = [name for name in dir(_new) if not name.startswith("_")]


def __getattr__(name: str) -> Any:
    return getattr(_new, name)
