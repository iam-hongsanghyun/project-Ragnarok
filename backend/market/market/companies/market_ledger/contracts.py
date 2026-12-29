"""The contracts of ``RAGNAROK_SimContracts``: which hold in a year, in which units, and how much is left of a yearly quantity."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Plants
from backend.app.hook_registry.table import use
from backend.market.market.contracts.contract_terms import Terms
from backend.market.policy.support.policy_reach import Subject

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
name_of = use("exchange.name_of")
NONE = use("contracts_market.NONE")
price_in = use("contracts_market.price_in")
rank = use("contracts_market.rank")
terms_of = use("contracts_market.read")
hours_in_year = use("exchange.hours_in_year")
is_named = use("exchange.is_named")
number = use("exchange.number")
step_year = use("exchange.step_year")
types = use("exchange.types")
acting = use("support.acting")
closed_contracts = use("support.closed_contracts")
Reach = use("support.Reach")
year_for = use("support.year_for")

TABLE = "RAGNAROK_SimContracts"
KINDS = ("tariff", "ppa", "cfd", "capacity", "reduction")
#: The escape is the Korean word for year, which earlier sheets have.
_YEAR = ("\ub144", "year", "yr", "a")


def unit_of(text: object) -> str | None:
    """``MWh``, ``MW``, ``MWh/year`` or ``MW/year`` of a unit such as ``currency/MWh`` or ``currency/MW/yr``; ``None`` when it is another."""
    parts = [p.strip() for p in str(text).split("/")]
    if parts and parts[0] not in ("MW", "MWh"):
        parts = parts[1:]
    if len(parts) == 2 and parts[1] in _YEAR:
        parts[1] = "year"
    found = "/".join(parts)
    return found if found in ("MWh", "MW", "MWh/year", "MW/year") else None


@dataclass
class Contract:
    """One contract in force. ``cap_mw``: most power; ``left_mwh``: what is left of a yearly quantity; ``None`` = no such limit."""

    index: int
    name: str
    kind: str
    seller: str
    buyer: str
    subject: str | None
    price: float
    per_mw_year: bool
    cap_mw: float | None
    left_mwh: float | None
    years: int | None = None
    #: Only a policy opens it, so it is for the plants that the row of the policy holds for.
    by_policy: bool = False
    terms: Terms = NONE
    #: The stated quantity as a power: MW, or MWh/year over the hours of the year.
    stated_mw: float = 0.0
    #: Its turn in a day, and the year it is read for with its row (for the price of another year).
    turn: float = 0.0
    year: int = 0
    row: Row | None = None

    def price_of(self, year: int, price: float | None = None) -> float:
        """The price of another year than the one it is read for, from ``price`` (blank = its own) of that one."""
        price = self.price if price is None else price
        if self.row is None or is_blank(self.row.get("escalation")) or year == self.year:
            return price
        return price * price_in(self.row, self.index, 1.0, year) / price_in(self.row, self.index, 1.0, self.year)

    def buys(self, actor: str, kinds: dict[str, str]) -> bool:
        return is_named(self.buyer, actor, kinds)

    def capped(self, mw: np.ndarray, before: np.ndarray | None = None) -> np.ndarray:
        """``mw`` up to the most power of the contract. ``before``: MW it covers already."""
        if self.cap_mw is None:
            return mw.copy()
        return np.minimum(mw, self.cap_mw if before is None else np.maximum(self.cap_mw - before, 0.0))

    def offered(self, mw: np.ndarray, taken: np.ndarray, hours: np.ndarray, weight: float, left: float | None) -> np.ndarray:
        """The part of ``mw`` offered while a yearly quantity lasts: energy taken uses it up. ``left``: MWh at the start of the day."""
        if left is None:
            return mw
        used = taken * hours * weight
        rest = np.maximum(left - np.concatenate(([0.0], np.cumsum(used)[:-1])), 0.0)
        return np.minimum(mw, np.divide(rest, hours * weight, out=np.zeros_like(rest), where=hours > 0))

    def take(self, mw: np.ndarray, hours: np.ndarray, weight: float, before: np.ndarray | None = None) -> np.ndarray:
        """The part of ``mw`` the contract covers, hour by hour, and the yearly quantity it uses up. ``weight``: days it stands for."""
        out = self.capped(mw, before)
        if self.left_mwh is not None:
            mwh = out * hours * weight
            before = np.concatenate(([0.0], np.cumsum(mwh)[:-1]))
            got = np.clip(self.left_mwh - before, 0.0, mwh)
            out = np.divide(got, hours * weight, out=np.zeros_like(got), where=hours > 0)
            self.left_mwh -= float(got.sum())
        return out


def in_force(tables: Tables, year: int, policy: object = None) -> list[Contract]:
    """The contracts that hold in a year, in the order of the table, with what the balances say is left of a yearly quantity.

    A contract that a policy opens has ``by_policy``: which plants it is for is asked plant by plant. A seller that is a type (or ``all``) stands for each actor of it. ``years`` counts from the first year of the plant and is applied plant by plant.
    """
    kinds, closed, offered = types(tables), closed_contracts(tables, policy), closed_contracts(tables)
    sites = {str(s["site"]): s for s in tables.get("RAGNAROK_SimSites", [])}
    left = {r["contract"]: r for r in tables.get("state_balances", [])}
    out = []
    for i, r in enumerate(tables.get(TABLE, []), start=1):
        if r.get("status") == "offered" or r["contract"] in closed:
            continue
        if not number(TABLE, i, r, "from_year", blank=year) <= year <= number(TABLE, i, r, "to_year", blank=year):
            continue
        if r["kind"] not in KINDS:
            raise ExchangeError(f"{TABLE}, row {i}: kind {r['kind']!r} is not one of {', '.join(KINDS)}")
        price_unit = unit_of(r["price_unit"])
        if price_unit not in ("MWh", "MW/year"):
            raise ExchangeError(f"{TABLE}, row {i}: price_unit {r['price_unit']!r} is neither currency/MWh nor currency/MW/year")
        cap = yearly = None
        stated = 0.0
        if not is_blank(r.get("quantity")):
            unit = unit_of(r.get("quantity_unit"))
            if unit == "MW":
                cap = stated = number(TABLE, i, r, "quantity")
            elif unit == "MWh/year":
                yearly = number(TABLE, i, r, "quantity")
                stated = yearly / hours_in_year(year)
                balance = left.get(r["contract"])
                if balance is not None and str(balance["until"])[:4] == f"{year:04d}":
                    yearly = float(balance["left"])
            else:
                raise ExchangeError(f"{TABLE}, row {i}: quantity_unit {r.get('quantity_unit')!r} is neither MW nor MWh/year")
        if price_unit == "MW/year" and yearly is not None:
            raise ExchangeError(f"{TABLE}, row {i}: a price per MW and year needs a quantity in MW")
        years = None if is_blank(r.get("years")) else int(number(TABLE, i, r, "years"))
        one = Contract(i, r["contract"], r["kind"], r["seller"], r["buyer"], None if is_blank(r.get("subject")) else r["subject"],
                       price_in(r, i, number(TABLE, i, r, "price"), year), price_unit == "MW/year", cap, yearly, years, str(r["contract"]) in offered, _terms(r, i, kinds, sites), stated,
                       rank(r, i), year, dict(r))
        sellers = [r["seller"]] if r["seller"] in kinds or r["seller"] == OUTSIDE else [a for a, t in kinds.items() if r["seller"] in (t, "all")]
        if not sellers:
            raise ExchangeError(f"{TABLE}, row {i}: seller {r['seller']!r} is neither an actor nor a type")
        if yearly is not None and len(sellers) > 1:
            raise ExchangeError(f"{TABLE}, row {i}: a yearly quantity needs one actor as seller")
        out += [replace(one, seller=s) for s in sellers]
    return out


def _terms(r: Row, i: int, kinds: dict[str, str], sites: dict[str, Row]) -> Terms:
    """The optional terms of a contract, with what they need of its other columns."""
    terms = terms_of(r, i, kinds)
    if terms.periodic or terms.on_site:
        what = "an on-site ppa" if terms.on_site else "take_or_pay or min_supply"
        for side in ("seller", "buyer"):
            if r[side] not in kinds:
                raise ExchangeError(f"{TABLE}, row {i}: {side} {r[side]!r} must be one actor, because of {what}")
    if terms.on_site:
        if terms.on_site not in sites:
            raise ExchangeError(f"{TABLE}, row {i}: on_site {terms.on_site!r} is not in RAGNAROK_SimSites")
        if sites[terms.on_site]["actor"] != r["buyer"]:
            raise ExchangeError(f"{TABLE}, row {i}: the site {terms.on_site} belongs to {sites[terms.on_site]['actor']}, not to the buyer {r['buyer']}")
    return terms


class Covered:
    """Which plants a contract is about, by the same rule for the settlement and the dispatch."""

    def __init__(self, tables: Tables, step: Row, plants: Plants | None = None) -> None:
        self.year, self._plants, self._policy = step_year(step), plants or Plants(tables), step.get("policy")
        self._kinds, self._states = types(tables), {r["asset"]: r for r in tables.get("state_assets", [])}
        self._reach, self._long, self._opened = Reach(tables), acting(tables, step.get("policy"), "long_contract"), dict[str, str | None]()

    def project(self, plant: str) -> str | None:
        found = self._plants.project(plant)
        return found[1]["project"] if found else None

    def online(self, plant: str) -> int | None:
        year = self._states[plant].get("online_year")
        return None if is_blank(year) else int(year)

    def target(self, plant: str, instrument: str) -> tuple[Subject, int]:
        """A plant as a row of a policy can name it, and the year that counts for it."""
        state, found = self._states[plant], self._plants.get(plant, "dispatch")
        decided = state.get("decided_year")
        return (Subject(plant, self.project(plant) or "", found.actor, str(self._kinds.get(found.actor, "")), name_of(found.values.get("carrier")), found.bus),
                year_for(instrument, None if is_blank(decided) else int(decided), self.year))

    def opened(self, plant: str) -> str | None:
        """The contract that the policy of the run opens for a plant (:mod:`backend.app.exchange.policy_reach`)."""
        if plant not in self._opened:
            held = self._reach.winner(self._long, *self.target(plant, "long_contract"))
            self._opened[plant] = None if held is None else str(held.row["value"])
        return self._opened[plant]

    def paid(self, c: Contract, plant: str) -> float | None:
        """The price a plant was selected at by its bid, for a contract that a policy opens; ``None`` = the price of the contract."""
        bid = self._reach.paid(self._policy, plant, "long_contract") if c.by_policy else None
        return bid if bid is None or c.row is None else price_in(c.row, c.index, bid, self.year)  # a bid is a price of the same year as that of the contract

    def runs(self, c: Contract, plant: str) -> bool:
        """Whether a contract is still, or already, in its ``years`` for a plant."""
        if c.years is None:
            return True
        online = self.online(plant)
        if online is None:
            raise ExchangeError(f"state_assets: online_year of {plant} is blank (contract {c.name} runs for {c.years} years from it)")
        return online <= self.year < online + c.years

    def plants_of(self, c: Contract, plants: list[tuple[str, str]]) -> list[str]:
        """Of ``(plant, actor)`` those a contract is about."""
        found = [p for p, actor in plants if actor == c.seller and c.subject in (None, p, self.project(p) or p)]
        if c.by_policy:
            found = [p for p in found if self.opened(p) == c.name]
        return [p for p in found if self.runs(c, p)]


def selected_prices(tables: Tables, contracts: list[Contract], covered: Covered) -> None:
    """A ppa that is settled by period, or on site, has one price: the one its plants were selected at where a policy opens it."""
    running = [(str(a["asset"]), str(a["actor"])) for a in tables.get("state_assets", []) if a["status"] == "running" and a["component"] == "generators"]
    for c in contracts:
        if c.kind != "ppa" or not c.by_policy or not (c.terms.periodic or c.terms.on_site):
            continue
        names = covered.plants_of(c, running)
        prices = {c.price if (paid := covered.paid(c, n)) is None else paid for n in names}
        if len(prices) > 1:
            raise ExchangeError(f"{TABLE}, row {c.index}: {', '.join(sorted(names))} were selected at different prices, and {c.name} is settled as a whole by its terms. "
                                "State one contract for each plant, or pays = last_bid or stated for the policy")
        c.price = next(iter(prices), c.price)


def balances_after(tables: Tables, contracts: list[Contract], year: int) -> list[Row]:
    """``state_balances`` after the call: one row per contract with a yearly quantity; other rows stay as they are."""
    mine = {c.name: {"contract": c.name, "actor": c.seller, "left": c.left_mwh, "unit": "MWh", "until": f"{year:04d}-12-31"}
            for c in contracts if c.left_mwh is not None}
    kept = [dict(r) for r in tables.get("state_balances", []) if r["contract"] not in mine]
    return kept + list(mine.values())
