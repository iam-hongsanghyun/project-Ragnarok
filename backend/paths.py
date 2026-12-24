"""The repository folder and the backend folder, found once.

Code under ``backend/app`` used to find these by counting parent folders from
its own file (``Path(__file__).resolve().parents[N]``). That count is wrong as
soon as a file moves one folder deeper, and the result is a wrong folder with
no error. Every such place imports these constants instead.

This file sits directly in ``backend/`` and never moves (like ``env_file.py``).
It uses only the standard library, so the light MCP install can import it too.
"""
from __future__ import annotations

from pathlib import Path

#: ``backend/``: the folder that holds ``app``, ``pypsa``, ``mcp``, ``data`` and ``config``.
BACKEND_DIR: Path = Path(__file__).resolve().parent

#: The repository root: the folder that holds ``backend/``, ``docs/`` and ``frontend/``.
REPO_ROOT: Path = BACKEND_DIR.parent

#: The folders directly in ``backend/`` that hold features. The scan for hooks looks below each of them, at any depth.
#: When a part becomes a folder of its own (docs/structure-map.md), its name is added here.
PART_FOLDERS: tuple[str, ...] = (
    "app", "model", "network", "generation", "renewables", "storage", "demand", "market", "policy", "structure", "run", "results", "analysis", "tools", "settings", "plugins",
)
