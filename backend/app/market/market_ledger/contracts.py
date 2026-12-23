"""The contracts of ``RAGNAROK_SimContracts``: which hold in a year, in which units, and how much is left of a yearly quantity."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, is_blank
from ..exchange.lookups import is_named, number, types

TABLE = "RAGNAROK_SimContracts"
KINDS = ("tariff", "ppa", "cfd", "capacity", "reduction")
_YEAR = ("년", "year", "yr", "a")


def unit_of(text: object) -> str | None:
    """``MWh``, ``MW``, ``MWh/year`` or ``MW/year`` of a unit such as ``currency/MWh`` or ``통화/MW/년``; ``None`` when it is another."""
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

    def buys(self, actor: str, kinds: dict[str, str]) -> bool:
        return is_named(self.buyer, actor, kinds)

    def take(self, mw: np.ndarray, hours: np.ndarray, weight: float) -> np.ndarray:
        """The part of ``mw`` the contract covers, hour by hour, and the yearly quantity it uses up. ``weight``: days it stands for."""
        out = np.minimum(mw, self.cap_mw) if self.cap_mw is not None else mw.copy()
        if self.left_mwh is not None:
            mwh = out * hours * weight
            before = np.concatenate(([0.0], np.cumsum(mwh)[:-1]))
            got = np.clip(self.left_mwh - before, 0.0, mwh)
            out = np.divide(got, hours * weight, out=np.zeros_like(got), where=hours > 0)
            self.left_mwh -= float(got.sum())
        return out


def _closed_by_policy(tables: Tables, policy: object) -> set[str]:
    """Contracts that only a policy opens (instrument ``long_contract``) and the policy of the run does not."""
    rows = [r for r in tables.get("RAGNAROK_SimPolicies", []) if r["instrument"] == "long_contract"]
    return {str(r["value"]) for r in rows} - {str(r["value"]) for r in rows if r["policy"] == policy}


def in_force(tables: Tables, year: int, policy: object = None) -> list[Contract]:
    """The contracts that hold in a year, in the order of the table, with what the balances say is left of a yearly quantity.

    A seller that is a type (or ``all``) stands for each actor of it. ``years`` counts from the first year of the plant and is applied plant by plant.
    """
    kinds, closed = types(tables), _closed_by_policy(tables, policy)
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
        if not is_blank(r.get("quantity")):
            unit = unit_of(r.get("quantity_unit"))
            if unit == "MW":
                cap = number(TABLE, i, r, "quantity")
            elif unit == "MWh/year":
                yearly = number(TABLE, i, r, "quantity")
                balance = left.get(r["contract"])
                if balance is not None and str(balance["until"])[:4] == f"{year:04d}":
                    yearly = float(balance["left"])
            else:
                raise ExchangeError(f"{TABLE}, row {i}: quantity_unit {r.get('quantity_unit')!r} is neither MW nor MWh/year")
        if price_unit == "MW/year" and yearly is not None:
            raise ExchangeError(f"{TABLE}, row {i}: a price per MW and year needs a quantity in MW")
        years = None if is_blank(r.get("years")) else int(number(TABLE, i, r, "years"))
        one = Contract(i, r["contract"], r["kind"], r["seller"], r["buyer"], None if is_blank(r.get("subject")) else r["subject"],
                       number(TABLE, i, r, "price"), price_unit == "MW/year", cap, yearly, years)
        sellers = [r["seller"]] if r["seller"] in kinds or r["seller"] == OUTSIDE else [a for a, t in kinds.items() if r["seller"] in (t, "all")]
        if not sellers:
            raise ExchangeError(f"{TABLE}, row {i}: seller {r['seller']!r} is neither an actor nor a type")
        if yearly is not None and len(sellers) > 1:
            raise ExchangeError(f"{TABLE}, row {i}: a yearly quantity needs one actor as seller")
        out += [replace(one, seller=s) for s in sellers]
    return out


def balances_after(tables: Tables, contracts: list[Contract], year: int) -> list[Row]:
    """``state_balances`` after the call: one row per contract with a yearly quantity; other rows stay as they are."""
    mine = {c.name: {"contract": c.name, "actor": c.seller, "left": c.left_mwh, "unit": "MWh", "until": f"{year:04d}-12-31"}
            for c in contracts if c.left_mwh is not None}
    kept = [dict(r) for r in tables.get("state_balances", []) if r["contract"] not in mine]
    return kept + list(mine.values())
