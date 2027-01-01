"""Changes to a sheet of rules (pollutants, fuel contracts), row by row."""
from __future__ import annotations

import math
from typing import Any


def row_key(row: dict[str, Any], columns: tuple[str, ...]) -> tuple[str, ...]:
    def text(value: Any) -> str:
        blank = value is None or (isinstance(value, float) and math.isnan(value))
        return "" if blank else f"{value:g}" if isinstance(value, float) else str(value).strip()

    return tuple(text(row.get(c)) for c in columns)


def refuse_unknown(changes: list[dict[str, Any]], known: tuple[str, ...], sheet: str) -> None:
    """Refuse a change that states a column the sheet does not have (``ValueError``): it would be stored and read by nothing."""
    for i, change in enumerate(changes, start=1):
        if unknown := sorted(set(map(str, change)) - {*known, "remove"}):
            raise ValueError(f"{sheet}, row {i} of the change: unknown column {', '.join(unknown)}. The columns are {', '.join(known)}")


def merge_rows(rows: list[dict[str, Any]], changes: list[dict[str, Any]], columns: tuple[str, ...], sheet: str) -> list[dict[str, Any]]:
    """``rows`` with ``changes``: a change with the same ``columns`` updates that row and keeps the columns it does not name; ``remove: true``
    deletes it. Raises ``ValueError`` when two rows have the same key, or there is no row to remove."""
    out = {row_key(r, columns): r for r in rows}
    if len(out) < len(rows):
        raise ValueError(f"{sheet} has two rows with the same {', '.join(columns)}. Send the whole sheet with replace")
    for change in changes:
        key, row = row_key(change, columns), {k: v for k, v in change.items() if k != "remove"}
        if change.get("remove"):
            if out.pop(key, None) is None:
                raise ValueError(f"{sheet}: no row {dict(zip(columns, key, strict=True))} to remove")
        else:
            out[key] = {**out.get(key, {}), **row}
    return list(out.values())
