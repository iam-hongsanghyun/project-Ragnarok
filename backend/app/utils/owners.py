"""The owner of an asset, read from the owner column of the sheets."""
from __future__ import annotations

from typing import Any


def owner_generators(model: dict[str, list[dict[str, Any]]], owner: str, column: str) -> list[str]:
    """Names of the generators with ``owner`` in ``column``."""
    want = owner.strip()
    return [
        str(r.get("name", "")).strip()
        for r in model.get("generators", []) or []
        if str(r.get("name", "")).strip() and str(r.get(column) or "").strip() == want
    ]


def refuse_unknown_owner(model: dict[str, list[dict[str, Any]]], owner: Any, column: str, sheets: tuple[str, ...], where: str) -> None:
    """Raise ``ValueError`` when no row of ``sheets`` has ``owner`` in ``column``; a blank owner is left to the check of the required inputs."""
    column, want = (column or "owner").strip() or "owner", str(owner or "").strip()
    known = {str(r.get(column) or "").strip() for sheet in sheets for r in model.get(sheet) or []} - {""}
    if want and want not in known:
        has = f"It has: {', '.join(sorted(known))}" if known else "It is empty or not there"
        raise ValueError(f"The owner {want!r} is in no row of the column {column} ({', '.join(sheets)}). {has}. Correct the owner in {where}, or the column in ownerColumn.")
