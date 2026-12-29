"""Who has to hold certificates, how many, and at which price they change hands (``RAGNAROK_SimObligations``, ``certificate_price_rule``)."""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .certificate_rows import SHEET as CERTIFICATES

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
market_value = use("exchange.market_value")
names_in = use("exchange.names_in")
number = use("exchange.number")
types = use("exchange.types")
choices = use("exchange.choices")

SHEET = "RAGNAROK_SimObligations"
BASES = ("generation", "use", "sales")


@dataclass(frozen=True)
class Obligation:
    """One row of the sheet in a year."""

    number: int
    name: str
    applies_to: str  # actor or type
    share: float  # certificates per MWh of the base
    base: str
    left_out: tuple[str, ...]  # carriers that do not count in the generation
    penalty_price: float  # currency/certificate
    penalty_to: str

    def holds_for(self, actor: str, kinds: dict[str, str]) -> bool:
        return self.applies_to in (actor, kinds.get(actor))


def used(tables: Tables) -> bool:
    """Whether the project has certificates at all."""
    return bool(tables.get(SHEET) or tables.get(CERTIFICATES))


def obligations(tables: Tables, year: int) -> list[Obligation]:
    """The obligations of a year, in the order of the sheet."""
    kinds = types(tables)
    found = (obligation_of(i, r, kinds) for i, r in enumerate(tables.get(SHEET) or [], start=1)
             if number(SHEET, i, r, "from_year", blank=year) <= year <= number(SHEET, i, r, "to_year", blank=year))
    return list(found)


def obligation_of(i: int, r: Row, kinds: dict[str, str]) -> Obligation:
    """One row, checked. ``kinds``: actor -> type."""
    where = f"{SHEET}, row {i}"
    whom, base, receiver = str(r["applies_to"]).strip(), str(r["base"]).strip(), str(r["penalty_to"]).strip()
    share, penalty = number(SHEET, i, r, "share"), number(SHEET, i, r, "penalty_price")
    if whom not in kinds and whom not in kinds.values():
        raise ExchangeError(f"{where}: applies_to {whom!r} is no name and no type in RAGNAROK_SimActors")
    if base not in BASES:
        raise ExchangeError(f"{where}: base is {base!r}, not one of {', '.join(BASES)}")
    if share < 0:
        raise ExchangeError(f"{where}: share is {share:g}; certificates per MWh cannot be below 0")
    if penalty < 0:
        raise ExchangeError(f"{where}: penalty_price is below 0")
    if receiver not in kinds and receiver != OUTSIDE:
        raise ExchangeError(f"{where}: penalty_to {receiver!r} is not in RAGNAROK_SimActors, and is not outside")
    left_out = names_in(r.get("left_out"))
    if left_out and base != "generation":
        raise ExchangeError(f"{where}: left_out is for base = generation, not {base}")
    return Obligation(i, str(r["obligation"]), whom, share, base, left_out, penalty, receiver)


def price_rule(tables: Tables, year: int) -> str:
    """``stated`` or ``found``, by the row that holds on 1 January."""
    return str(market_value(tables, "certificate_price_rule", {"start": f"{year}-01-01"}, choices("certificate_price_rule")))


def stated_price(tables: Tables, year: int, *, needed: bool = True) -> float | None:
    """``certificate_price`` (currency/certificate)."""
    value = market_value(tables, "certificate_price", {"start": f"{year}-01-01"}, needed=needed)
    if value is None:
        return None
    try:
        price = float(value)
    except ValueError:
        price = -1.0
    if not price >= 0:
        raise ExchangeError(f"RAGNAROK_SimMarket: certificate_price is {value!r}, not a number of 0 or more")
    return price


def check_year(tables: Tables, year: int) -> None:
    """Everything that would stop the certificates of a year, before it is run."""
    if not used(tables):
        return
    obligations(tables, year)
    if price_rule(tables, year) == "stated":
        stated_price(tables, year)
        return
    for i, r in enumerate(tables.get(CERTIFICATES) or [], start=1):
        ask_of(i, r)


def ask_of(i: int, row: Row) -> float:
    """The lowest price an owner sells at; needed where the price is found."""
    return number(CERTIFICATES, i, row, "ask_price", why="certificate_price_rule is found")


def expected_price(tables: Tables, decided: int) -> float:
    """What a certificate is expected to be worth by who decides in the year ``decided`` (currency/certificate).

    The stated price; or the price found in the last year before, and in a year without one ``certificate_price``.
    """
    if price_rule(tables, decided) == "stated":
        price = stated_price(tables, decided)
        assert price is not None
        return price
    past = [r for r in tables.get("state_certificate_years") or [] if int(r["year"]) < decided and not is_blank(r.get("price"))]
    if past:
        return float(max(past, key=lambda r: int(r["year"]))["price"])
    price = stated_price(tables, decided, needed=False)
    if price is None:
        raise ExchangeError(f"RAGNAROK_SimMarket: no row named certificate_price. No certificate price was found before {decided}, so state what projects expect until then")
    return price
