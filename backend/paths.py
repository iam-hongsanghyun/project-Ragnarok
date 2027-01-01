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

#: The folders of the parts, below ``backend/``. The scan for hooks looks below each of them, at any depth.
#: A part that shares a menu with others stands in the folder of that menu: ``market/policy``. Its name is the last word, ``policy``.
PART_FOLDERS: tuple[str, ...] = (
    "app", "model", "file",
    "component/network", "component/generation", "component/renewables", "component/storage", "component/demand",
    "market/market", "market/policy", "market/procurement", "structure",
    "run", "results/results", "results/analysis", "tools", "settings", "plugins",
)


def without_menu_folder(names: tuple[str, ...]) -> tuple[str, ...]:
    """Names below ``backend/`` from the part on: ``('market', 'policy', 'limits')`` -> ``('policy', 'limits')``. What has no menu folder stays."""
    return names[1:] if len(names) > 1 and "/".join(names[:2]) in PART_FOLDERS else names
