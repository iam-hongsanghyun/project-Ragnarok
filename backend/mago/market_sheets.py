"""The market of a project: the two sheets mago's power pack reads it from, written with assumed values when absent.

The pack has no default for a market, so a project that states none would not run. The assumed rows
(``market_defaults.json``) are written into the project itself, each with ``source`` saying so: they are seen, saved and
edited like any other sheet.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from backend.app.core.session import model_store

Sheets = dict[str, list[dict[str, Any]]]

_DEFAULTS: Sheets = json.loads(Path(__file__).with_name("market_defaults.json").read_text(encoding="utf-8"))["sheets"]
SHEETS = tuple(_DEFAULTS)


def missing(model: dict[str, Any]) -> Sheets:
    """The assumed rows of each market sheet ``model`` lacks or has empty."""
    return {name: copy.deepcopy(rows) for name, rows in _DEFAULTS.items() if not model.get(name)}


def ensure(session_id: str) -> Sheets | None:
    """Write the missing market sheets into the session's project.

    Returns:
        The project's market sheets as they now are, or ``None`` when no project is loaded.
    """
    model = model_store.load_full_model(session_id, static_only=True)
    if not model:
        return None
    new = missing(model)
    if new:
        model_store.merge_static_model(session_id, new)
    return {name: new.get(name) or model[name] for name in SHEETS}
