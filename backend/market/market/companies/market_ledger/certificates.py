r"""Certificates and the obligation to hold them (RPS): issued and counted day by day, cleared at the end of a year.

Algorithm:
    $$ I_k = \omega_k \sum_t w h_t q_{k,t}, \qquad O_{a,o} = \alpha_o \sum_t w h_t b_{a,t}, \qquad D(p) = \sum_{o:\,P_o \ge p} (O_{a,o} - H_a)^+, \qquad S(p) = \sum_{k:\,a_k \le p} I_k $$
    ASCII: issued = weight*sum(w*h*q);  owed = share*sum(w*h*base);  D(p) = what is still owed at penalties of at least p;  S(p) = certificates offered at p or less

    Own certificates serve first (:math:`H`). Then the price

    $$ p^* = \begin{cases} \max P_o \text{ among those not served} & D > S \\ \text{the last ask that is traded} & D \le S \\ 0 & D = 0 \end{cases} \qquad\text{or the stated price} $$
    ASCII: price = highest penalty left unserved when certificates are short, else the last ask traded, 0 when nobody buys; or the stated price

    and what is missing pays :math:`P_o`. At a stated price only who has a penalty of at least it buys, and who asks no more sells; the longer side is
    cut in proportion. :math:`\omega`: weight (certificates/MWh), :math:`q`: output (MW), :math:`\alpha`: share (-), :math:`b`: MW of the base (generation, use or sales
    under a tariff), :math:`P`: penalty and :math:`a`: ask (currency/certificate), :math:`w`: days a day stands for, :math:`h`: hours.

One MWh gives certificates once: to its owner; under a ppa or a cfd to whom ``under_ppa`` and ``under_long_contract`` say; and where a policy pays the plant for
them (``rec_price``) to the one who pays. Only simulated hours count, on both sides.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.policy.support.obligations import Obligation
from backend.market.policy.support.policy_reach import Subject

from .book import Book

is_blank = use("exchange.is_blank")
Grants = use("support.Grants")
types = use("exchange.types")
ask_of = use("support.ask_of")
obligations = use("support.obligations")
price_rule = use("support.price_rule")
stated_price = use("support.stated_price")
used = use("support.used")

UNIT = "certificate"
#: Below this many certificates there is only rounding.
_NOTHING = 1e-9


class Obliged:
    """What is owed and held in a year. Without rows in the two sheets it does nothing and returns no states."""

    def __init__(self, tables: Tables, year: int) -> None:
        self.year, self._on, self._kinds = year, used(tables), types(tables)
        self.rows: list[Obligation] = obligations(tables, year) if self._on else []
        self._rule = price_rule(tables, year) if self._on else ""
        self._tables, self._grants = tables, Grants(tables)
        self._owed = {(str(r["obligation"]), str(r["actor"])): float(r["mwh"]) for r in tables.get("state_obligations") or [] if int(r["year"]) == year}
        self._held = [dict(r) for r in tables.get("state_certificates") or []]
        self._years = [dict(r) for r in tables.get("state_certificate_years") or []]

    def __bool__(self) -> bool:
        return self._on

    def count(self, base: str, actor: str, mwh: float, carrier: str = "") -> None:
        """Add energy (MWh) of an actor to the obligations that count it."""
        for o in self.rows:
            if o.base == base and carrier not in o.left_out and mwh and o.holds_for(actor, self._kinds):
                self._owed[o.name, actor] = self._owed.get((o.name, actor), 0.0) + mwh

    def issue(self, plant: Subject, free: float, under: Iterable[tuple[str, str, float]], payer: str | None = None) -> None:
        """The certificates of a plant.

        Args:
            plant: The plant and its owner.
            free: MWh that no contract covers.
            under: ``ppa`` or ``cfd``, its buyer and the MWh under it.
            payer: Who pays the plant for the certificates of ``free`` under a policy; they are then its own.
        """
        grant = self._grants.of(plant, self.year)
        if grant is None:
            return
        ask = ask_of(grant.number, grant.row) if self._rule == "found" else grant.ask_price
        to = [(payer or plant.actor, free)]
        for kind, buyer, mwh in under:
            if mwh > 0 and (who := grant.under(kind, plant.name)) != "none":
                to.append((plant.actor if who == "seller" else buyer, mwh))
        for actor, mwh in to:
            if mwh <= 0 or not grant.weight or actor not in self._kinds:
                continue
            row = next((r for r in self._held if (r["actor"], r["plant"], int(r["issued"])) == (actor, plant.name, self.year)), None)
            if row is None:
                row = {"actor": actor, "plant": plant.name, "issued": self.year, "number": 0.0}
                self._held.append(row)
            row |= {"number": row["number"] + mwh * grant.weight, "ask_price": ask, "until": self.year + grant.valid_years}

    def close(self, book: Book) -> None:
        """Serve the obligations of the year, and pay for certificates and for what is missing."""
        if not self._on:
            return
        owed = [{"o": o, "actor": a, "left": self._owed[o.name, a] * o.share} for o in self.rows for (name, a) in self._owed if name == o.name]
        whole = sum(d["left"] for d in owed)
        held = sorted((r for r in self._held if int(r["until"]) >= self.year), key=lambda r: (int(r["until"]), int(r["issued"])))
        for d in sorted(owed, key=lambda d: -d["o"].penalty_price):  # what an actor has serves its dearest obligation first
            for r in held:
                if r["actor"] == d["actor"]:
                    part = min(r["number"], d["left"])
                    r["number"], d["left"] = r["number"] - part, d["left"] - part
        own = whole - sum(d["left"] for d in owed)
        price, bought, sold = self._cleared([d for d in owed if d["left"] > _NOTHING], [r for r in held if r["number"] > _NOTHING])
        traded = sum(bought)
        buyers, sellers = [d for d in owed if d["left"] > _NOTHING], [r for r in held if r["number"] > _NOTHING]
        for d, x in zip(buyers, bought, strict=True):
            for r, y in zip(sellers, sold, strict=True):
                if x > 0 and y > 0:
                    book.pay(d["actor"], r["actor"], "certificates", d["o"].name, x * y / traded * price, x * y / traded, UNIT)
        for d, x in zip(buyers, bought, strict=True):
            d["left"] -= x
            if d["left"] > _NOTHING:
                book.pay(d["actor"], d["o"].penalty_to, "certificate_shortfall", d["o"].name, d["left"] * d["o"].penalty_price, d["left"], UNIT)
        for r, y in zip(sellers, sold, strict=True):
            r["number"] -= y
        self._held = [r for r in self._held if int(r["until"]) > self.year and r["number"] > _NOTHING]
        self._owed = {}
        self._years = [r for r in self._years if int(r["year"]) != self.year] + [{
            "year": self.year, "price": price, "rule": self._rule, "obliged": whole, "own": own, "traded": traded,
            "short": sum(d["left"] for d in owed if d["left"] > _NOTHING), "left": sum(r["number"] for r in self._held)}]

    def _cleared(self, buyers: list[dict[str, Any]], sellers: list[Row]) -> tuple[float, list[float], list[float]]:
        """The price, and what each buyer and each seller trades."""
        wants = [(d["o"].penalty_price, d["left"]) for d in buyers]
        has = [(0.0 if is_blank(r.get("ask_price")) else float(r["ask_price"]), float(r["number"])) for r in sellers]
        if self._rule == "stated":
            price = stated_price(self._tables, self.year)
            assert price is not None
            wants, has = [(p, q if p >= price else 0.0) for p, q in wants], [(a, q if a <= price else 0.0) for a, q in has]
            traded = min(sum(q for _, q in wants), sum(q for _, q in has))
            return price, _cut(wants, traded), _cut(has, traded)
        traded = 0.0
        demand, supply = _steps(wants, dearest=True), _steps(has, dearest=False)
        last = 0.0
        while demand and supply and supply[0][0] <= demand[0][0]:
            part = min(demand[0][1], supply[0][1])
            traded, last = traded + part, supply[0][0]
            for side in (demand, supply):
                side[0][1] -= part
                if side[0][1] <= _NOTHING:
                    side.pop(0)
        price = demand[0][0] if demand else last
        return price, _in_order(wants, traded, dearest=True), _in_order(has, traded, dearest=False)

    def state(self) -> Tables:
        """The states after the call; none in a project without certificates."""
        if not self._on:
            return {}
        return {
            "state_obligations": [{"obligation": o, "actor": a, "year": self.year, "mwh": mwh} for (o, a), mwh in self._owed.items()],
            "state_certificates": self._held, "state_certificate_years": self._years,
        }


def _steps(offers: list[tuple[float, float]], *, dearest: bool) -> list[list[float]]:
    """Quantities added up by price, in the order in which they trade."""
    sums: dict[float, float] = {}
    for price, q in offers:
        sums[price] = sums.get(price, 0.0) + q
    return [[p, sums[p]] for p in sorted(sums, reverse=dearest)]


def _cut(offers: list[tuple[float, float]], traded: float) -> list[float]:
    """Each its share of what is traded."""
    whole = sum(q for _, q in offers)
    return [q * traded / whole if whole else 0.0 for _, q in offers]


def _in_order(offers: list[tuple[float, float]], traded: float, *, dearest: bool) -> list[float]:
    """What each trades when they are served by price; those with one price share what is left for them."""
    got: dict[float, float] = {}
    for price, q in _steps(offers, dearest=dearest):
        part = min(q, traded)
        got[price], traded = (part / q if q else 0.0), traded - part
    return [q * got[price] for price, q in offers]

