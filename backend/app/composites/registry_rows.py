"""The ``RAGNAROK_PLANTS`` rows as a run reads them: parsed, and refused where one cannot be read."""

from __future__ import annotations

import json
from typing import Any

from .registry import REGISTRY_SHEET


def refuse_unreadable_rows(model: dict[str, list[dict[str, Any]]]) -> None:
    """A run must not lose a co-firing limit because its registry row cannot be read: ``ValueError`` with the row numbers."""
    bad = [i for i, r in enumerate(model.get(REGISTRY_SHEET) or [], start=1)
           if any(v is not None and v == v and str(v).strip() for v in r.values()) and not registry_plants({REGISTRY_SHEET: [r]})]
    if not bad:
        return
    raise ValueError(f"{REGISTRY_SHEET}: row(s) {', '.join(map(str, bad))} cannot be read (json with a plantId), so a co-firing limit could be lost. "
                     "Repair or delete the row(s).")


def registry_plants(model: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Parsed ``RAGNAROK_PLANTS`` rows (bad rows skipped)."""
    out = []
    for row in model.get(REGISTRY_SHEET) or []:
        try:
            reg = json.loads(str(row.get("json") or ""))
        except (TypeError, ValueError):
            continue
        if isinstance(reg, dict) and reg.get("plantId"):
            out.append(reg)
    return out
