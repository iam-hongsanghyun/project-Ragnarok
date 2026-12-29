"""Runtime capability gate for the optional private Mago extension.

Kept inside ``backend/app/project_settings/`` so ``backend/app/`` never imports
``backend/market/`` (Structure Map Rule 5). Detection uses
``importlib.util.find_spec`` and a filesystem check without eagerly importing
``mago`` or ``mago_ragnarok``.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

ENV_ENABLE_MAGO = "RAGNAROK_ENABLE_MAGO"
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_OPTIONAL_EXT = "backend/requirements-mago.txt.example"
DISABLED_TOOLTIP = "Mago backend is disabled or not installed."


def mago_enabled() -> bool:
    """Return True only when ``RAGNAROK_ENABLE_MAGO`` is explicitly truthy.

    Defaults to OFF (``False``) when unset, empty, ``"0"``, ``"false"``, etc.
    """
    return os.environ.get(ENV_ENABLE_MAGO, "").strip().lower() in _TRUTHY


def _safe_find_spec(module_name: str) -> Any:
    """Call ``importlib.util.find_spec`` safely without importing the module."""
    try:
        return importlib.util.find_spec(module_name)
    except (ImportError, ValueError):
        return None


def mago_installed() -> tuple[bool, str | None]:
    """Check whether ``mago`` and a compatible ``mago_ragnarok`` are installed.

    Inspects module specs and checks for ``step.py`` inside ``mago_ragnarok``
    without eagerly importing either package.

    Returns:
        ``(True, None)`` when both packages are present and compatible, or
        ``(False, reason)`` describing what is missing or outdated.
    """
    for package, label in (
        ("mago", "Mago (MAGOHalmi)"),
        ("mago_ragnarok", "the power pack mago-ragnarok"),
    ):
        spec = _safe_find_spec(package)
        if spec is None:
            return False, (
                f"{label} is not installed; see optional private extension {_OPTIONAL_EXT}"
            )
    locations = spec.submodule_search_locations or []
    if not any((Path(place) / "step.py").is_file() for place in locations):
        return False, (
            f"the installed power pack mago-ragnarok is older than the market simulation needs; "
            f"see optional private extension {_OPTIONAL_EXT}"
        )
    return True, None


def mago_capability() -> dict[str, Any]:
    """Return the structured Mago capability status dictionary.

    ``active`` is ``True`` only when ``enabled`` is ``True`` AND ``installed``
    is ``True``.
    """
    enabled = mago_enabled()
    installed, install_reason = mago_installed()
    active = enabled and installed
    if active:
        reason = ""
    elif not enabled:
        reason = (
            f"Mago backend is disabled ({ENV_ENABLE_MAGO}=0). "
            f"Set {ENV_ENABLE_MAGO}=1 and install the optional private extension "
            f"from {_OPTIONAL_EXT} to enable it."
        )
    else:
        reason = install_reason or (
            f"Mago backend is not installed; see optional private extension {_OPTIONAL_EXT}"
        )
    return {
        "enabled": enabled,
        "installed": installed,
        "active": active,
        "reason": reason,
    }


def unavailable_reason() -> str | None:
    """Return why Mago cannot be used, or ``None`` when it is active."""
    cap = mago_capability()
    return None if cap["active"] else str(cap["reason"])
