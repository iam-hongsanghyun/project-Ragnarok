"""One day of supply for a decided demand: PyPSA dispatch with and without the grid, and the price by the market rule.

:func:`run` is the part of the simulation (:class:`backend.app.market.exchange.Part`); :func:`solve_day` gives the same day with what lies behind it.
Equations: :mod:`.demand`, :mod:`.supply`, :mod:`.rules`, :mod:`.problem`, :mod:`.price`.
"""

from __future__ import annotations

from backend.app.market.exchange import Row, Tables

from .day import Day, solve_day

__all__ = ["Day", "run", "solve_day"]


def run(tables: Tables, step: Row) -> Tables:
    """Dispatch and price the day of ``step``.

    Args:
        tables: the project's sheets, the decisions of the day, ``state_assets`` and what ``state_operation`` was after the day before.
        step: the row of the table ``step``: ``start`` and ``end`` are the first and the last snapshot of the day.

    Returns:
        ``dispatch``, ``prices``, ``shortage`` and ``state_operation``.

    Raises:
        ExchangeError: a value is missing or wrong (table, row and column are named), or the day has no solution.
    """
    return solve_day(tables, step).tables
