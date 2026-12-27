"""The price outlook as the clock calls it."""

from __future__ import annotations

from collections.abc import Collection

from backend.app.exchange import Row, Tables

from .ahead import look_ahead
from .days import SHEET
from .remarks import remarks


def expected(tables: Tables, step: Row, years: Collection[int]) -> tuple[Tables, list[str]]:
    """``prices``, ``dispatch`` and ``step`` of these start-up years, and what a user must know of them. Nothing when no days are stated."""
    if not tables.get(SHEET):
        return {}, []
    found = look_ahead(tables, step, years)
    return found.tables, remarks(tables, found)
