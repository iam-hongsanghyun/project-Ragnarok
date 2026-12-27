"""Load and cache backend-owned JSON config files."""
from __future__ import annotations

import json
from functools import cache

from backend.app.hook_registry.table import use

BACKEND_DIR = use("paths.BACKEND_DIR")

# backend/config sits one level above backend/app/
_CONFIG_DIR = BACKEND_DIR / "config"


@cache
def load_system_defaults() -> dict:
    path = _CONFIG_DIR / "system_defaults.json"
    with path.open() as f:
        return json.load(f)
