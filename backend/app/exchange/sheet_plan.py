"""A choice as edits of one sheet (``ops``, as ``PATCH /api/session/sheet/{name}`` takes them). Only the cells that change are touched."""

from __future__ import annotations

from typing import Any

from . import ExchangeError, Row, is_blank


class SheetPlan:
    """The edits of one sheet, each with what it does to its row."""

    def __init__(self, sheet: str, rows: list[Row]) -> None:
        self.sheet, self.rows = sheet, rows
        self.cells: list[dict[str, Any]] = []
        self.gone: list[int] = []
        self.new: list[Row] = []
        self.changes: list[dict[str, Any]] = []
        self.notes: list[str] = []

    def change(self, index: int, **cells: Any) -> None:
        """Set cells of row ``index`` (from 1); one that has the value already is left alone."""
        before = self.rows[index - 1]
        cells = {k: v for k, v in cells.items() if not (is_blank(before.get(k)) and is_blank(v)) and before.get(k) != v}
        if cells:
            self.cells += [{"op": "set", "row": index - 1, "column": k, "value": v} for k, v in cells.items()]
            self.changes.append({"row": index, "before": before, "after": before | cells})

    def add(self, **cells: Any) -> None:
        self.new.append({k: v for k, v in cells.items() if not is_blank(v)})
        self.changes.append({"row": None, "before": None, "after": self.new[-1]})

    def remove(self, index: int) -> None:
        self.gone.append(index - 1)
        self.changes.append({"row": index, "before": self.rows[index - 1], "after": None})

    def said(self) -> dict[str, Any]:
        ops = [*self.cells, *([{"op": "deleteRows", "rows": self.gone}] if self.gone else []), *({"op": "addRow", "values": r} for r in self.new)]
        return {"sheet": self.sheet, "ops": ops, "changes": self.changes,
                "notes": self.notes if ops else [*self.notes, f"{self.sheet} says this already, so nothing changes"]}


def only(given: dict[str, Any], *known: str) -> None:
    """Refuse a field that a choice does not have."""
    if odd := sorted(set(given) - set(known)):
        raise ExchangeError(f"unknown field {', '.join(odd)}; there are {', '.join(known)}")
