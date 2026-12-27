"""Which plant gets certificates, how many per MWh, and who has them for energy under a contract (``RAGNAROK_SimCertificates``)."""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .policy_reach import Subject

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")

SHEET = "RAGNAROK_SimCertificates"
#: Who has the certificates of energy sold under a contract.
UNDER = ("none", "seller", "buyer")
_KIND = {"ppa": "under_ppa", "cfd": "under_long_contract"}


@dataclass(frozen=True)
class Grant:
    """The row that holds for a plant in a year."""

    number: int
    row: Row
    weight: float  # certificates per MWh
    ask_price: float | None  # currency/certificate; None = sells at any price
    valid_years: int  # after the year of issue

    def under(self, kind: str, plant: str) -> str:
        """Who has the certificates of energy under a ``ppa`` or a ``cfd``: ``none``, ``seller`` or ``buyer``."""
        column = _KIND[kind]
        value = "" if is_blank(self.row.get(column)) else str(self.row[column]).strip()
        if value not in UNDER:
            raise ExchangeError(f"{SHEET}, row {self.number}: {column} is {'blank' if not value else repr(value)}, and {plant} sells under a {kind}: {', '.join(UNDER)}")
        return value


class Grants:
    """The rows of the sheet. The narrowest that holds in the year is for a plant: its name, project, owner, type, carrier, ``all``."""

    def __init__(self, tables: Tables) -> None:
        self._rows = list(enumerate(tables.get(SHEET) or [], start=1))

    def __bool__(self) -> bool:
        return bool(self._rows)

    def of(self, subject: Subject, year: int) -> Grant | None:
        """The row for a plant; ``None``: it gets no certificates."""
        found: list[tuple[int, int, Row]] = []
        for i, r in self._rows:
            place = subject.place(str(r["applies_to"]).strip())
            if place is not None and number(SHEET, i, r, "from_year", blank=year) <= year <= number(SHEET, i, r, "to_year", blank=year):
                found.append((place, i, r))
        if not found:
            return None
        found.sort(key=lambda f: f[:2])
        if len(found) > 1 and found[0][0] == found[1][0]:
            raise ExchangeError(f"{SHEET}, row {found[1][1]}: is for {subject} in {year} as row {found[0][1]} is. Give one another target or other years")
        _, i, r = found[0]
        weight = number(SHEET, i, r, "weight")
        valid = number(SHEET, i, r, "valid_years", blank=0)
        if weight < 0 or valid < 0 or valid != int(valid):
            raise ExchangeError(f"{SHEET}, row {i}: {'weight is below 0' if weight < 0 else 'valid_years must be a whole number, 0 or more'}")
        return Grant(i, r, weight, None if is_blank(r.get("ask_price")) else number(SHEET, i, r, "ask_price"), int(valid))
