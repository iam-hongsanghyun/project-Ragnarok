"""Where the built web client is: ``main.py`` serves it, ``/api/identity`` names it.

RAGNAROK_FRONTEND_DIST if set; else ./build at the repo root (a deployment wrapper's committed copy); else the frontend
package's own CRA output.
"""
from __future__ import annotations

import os
from pathlib import Path

from backend.app.hook_registry.table import use

REPO_ROOT = use("paths.REPO_ROOT")

_DIST_CANDIDATES = (
    REPO_ROOT / "build",
    REPO_ROOT / "frontend" / "Ragnarok_default" / "build",
)
_env_dist = os.environ.get("RAGNAROK_FRONTEND_DIST")
_FRONTEND_DIST = (
    Path(_env_dist)
    if _env_dist
    else next((p for p in _DIST_CANDIDATES if p.is_dir()), _DIST_CANDIDATES[0])
)
