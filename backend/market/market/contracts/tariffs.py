r"""The price of a supply tariff by year, month, weekday and hour (``RAGNAROK_SimTariffs``).

Algorithm:
    $$ p_{c,t} = p_r,\quad r \text{ the one row of contract } c \text{ whose years, months, weekdays and hours hold } t; \qquad p_{c,t} = p_c \text{ where } c \text{ has no rows} $$
    ASCII: p[c,t] = price of the one row of c that holds at t; the contract's own price when c has no rows
    p: currency/MWh, t: a snapshot. An hour that no row or two rows hold stops the calculation.
"""

from __future__ import annotations

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
listed_numbers = use("exchange.listed_numbers")
number = use("exchange.number")
when = use("exchange.when")

SHEET = "RAGNAROK_SimTariffs"


class Tariffs:
    """The rows of the sheet by contract."""

    def __init__(self, tables: Tables) -> None:
        self._rows: dict[str, list[tuple[int, Row]]] = {}
        for i, r in enumerate(tables.get(SHEET) or [], start=1):
            self._rows.setdefault(str(r["contract"]), []).append((i, r))

    def _name(self, contract: str) -> str:
        """The contract the rows are under: a signed offer is named after it, with who signed (``offer:actor``)."""
        return contract if contract in self._rows else contract.rpartition(":")[0]

    def has(self, contract: str) -> bool:
        return self._name(contract) in self._rows

    def prices(self, contract: str, labels: list[str], year: int | None = None) -> np.ndarray:
        """Currency/MWh in every snapshot. ``year``: the year to take the price of, when the snapshots are those of another one."""
        out = np.full(len(labels), np.nan)
        times = [when(t) for t in labels]
        for i, r in self._rows[self._name(contract)]:
            where = f"{SHEET}, row {i}"
            price = number(SHEET, i, r, "price")
            first, last = number(SHEET, i, r, "from_year", blank=-np.inf), number(SHEET, i, r, "to_year", blank=np.inf)
            months, days, hours = (listed_numbers(r.get(c), f"{where}: {c}", low, high) for c, low, high in (("months", 1, 12), ("weekdays", 1, 7), ("hours", 0, 23)))
            for k, t in enumerate(times):
                if first <= (year or t.year) <= last and t.month in months and t.isoweekday() in days and t.hour in hours:
                    if not np.isnan(out[k]):
                        raise ExchangeError(f"{where}: {contract} has a price for {labels[k]}{f' of {year}' if year else ''} from another row too")
                    out[k] = price
        gap = np.isnan(out)
        if gap.any():
            raise ExchangeError(f"{SHEET}: no price of {contract} for {labels[int(gap.argmax())]}{f' in {year}' if year else ''}. State a row whose years, months, weekdays and hours hold it")
        return out
