"""One day: energy at the market rule, contracts, fuel and moved demand (equations in ``docs/ALGORITHM.md``, Market ledger).

Algorithm:
    $$R_g = \\sum_t h_t\\big[\\min(q_{g,t}, m_{g,t})\\,\\pi_{b,t} + \\max(q_{g,t}-m_{g,t},0)\\,u_{g,t} + \\max(m_{g,t}-q_{g,t},0)\\max(\\pi_{b,t}-c_{g,t},0)\\big]$$
    ASCII: R[g] = sum_t h * ( min(q,m)*price + max(q-m,0)*u + max(m-q,0)*max(price-c,0) )
    With ``payment_rule`` = ``as_offered`` the price of the seller is its own offer o, and users share what the energy of the hour cost:
    $$\\bar\\pi_t = \\Big(\\sum_g o_{g,t}\\,m_{g,t} + \\sum_c \\kappa_c x_{c,t}\\Big) \\Big/ \\sum_d P_{d,t}$$
    ASCII: mean[t] = (sum_g o*m + sum_c k*x) / sum_d P    m: here without what a contract took, x: output the market's buyer took under a ppa at price k (MW)
    q: actual output (MW), m: output without grid limits (MW), h: hours (h), price and running cost c in currency/MWh,
    u: c, price or 0 by the rule ``constrained_on``; the last term only with ``constrained_off`` = ``lost_margin``
    Certificates of the policy, on what is sold in the market and no contract covers:
    $$C_g = w_g P^{REC}_g \\sum_t h_t\\max(\\min(q_{g,t}, m_{g,t}) - x_{g,t}, 0)$$
    ASCII: C[g] = weight * P_rec * sum_t h * max(min(q,m) - x, 0)    x: output under a ppa or a cfd (MW), P_rec in currency/MWh, weight without a unit
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use as from_table
from backend.market.market.contracts.contract_terms import Sums

from .allowances import Allowances
from .book import Book, accounts_after
from .certificates import Obliged
from .contracts import (
    Contract,
    Covered,
    balances_after,
    in_force,
    selected_prices,
)
from .periods import Periods
from .year_sums import Uses

OUTSIDE = from_table("exchange.OUTSIDE")
ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
hours_of = from_table("contracts_market.hours_of")
period_of = from_table("contracts_market.period_of")
total = from_table("contracts_market.total")
decided_demand = from_table("exchange.decided_demand")
PLANT_SHEETS = from_table("exchange.PLANT_SHEETS")
Plants = from_table("exchange.Plants")
hours_in_year = from_table("exchange.hours_in_year")
market_value = from_table("exchange.market_value")
number = from_table("exchange.number")
step_year = from_table("exchange.step_year")
types = from_table("exchange.types")
window = from_table("exchange.window")
choices = from_table("exchange.choices")
Certificates = from_table("support.Certificates")
acts_on = from_table("support.acts_on")
Found = from_table("contracts_market.Found")
Tariffs = from_table("contracts_market.Tariffs")

Hours = np.ndarray


@dataclass
class _Supply:
    """What one asset sells. ``open_mw``: the part no contract has taken over yet, settled at the market price."""

    name: str
    actor: str
    bus: str
    actual: Hours
    market: Hours
    available: Hours
    open_mw: Hours
    cost: Hours
    is_reduction: bool
    project: str | None = None
    online: int | None = None
    commitment: float = 0.0
    offer: Hours | None = None
    #: Output that a cfd covers. It is still settled at the market price, and the contract price is its whole income.
    cfd_mw: Hours | float = 0.0
    #: Market output that the grid held back.
    refused: Hours | float = 0.0
    #: The part of ``cost`` that is carbon (currency/MWh) and the emissions (t/MWh), where carbon is a payment of its own.
    carbon: Hours | float = 0.0
    co2: Hours | None = None
    #: Output under contracts: kind, buyer and MW.
    under: list[tuple[str, str, Hours]] = field(default_factory=list)


@dataclass
class _Use:
    """What one demand draws at one site; ``open_mw`` as above."""

    demand: str
    actor: str
    bus: str
    open_mw: Hours
    total: Hours
    site: str = ""


@dataclass
class _Open:
    """A ppa with a settlement period on this day, until the prices of use are known. Arrays in MW."""

    supplies: list[_Supply]
    offered: Hours
    taken: Hours
    parts: list[Hours]  # what is offered, by plant
    uses: list[tuple[str, Hours]]  # bus and MW taken


class _Day:
    """The tables of a day as arrays over its snapshots."""

    def __init__(self, tables: Tables, step: Row) -> None:
        self.tables, self.step = tables, step
        self.year = step_year(step)
        self.weight = number("step", 1, step, "weight", blank=1.0)
        spans = window(tables, step)
        self.at = {label: i for i, (label, _) in enumerate(spans)}
        self.labels = [label for label, _ in spans]
        self.hours = np.array([h for _, h in spans])
        self.kinds = types(tables)
        self.pool = str(market_value(tables, "buyer", step))
        self.zonal = market_value(tables, "price_rule", step, choices("price_rule")) == "zonal"
        offers = market_value(tables, "offer_rule", step, choices("offer_rule"), needed=False) == "offer"  # at cost there is only the market price
        self.as_offered = market_value(tables, "payment_rule", step, choices("payment_rule"), needed=offers) == "as_offered"
        self.ppa_cost = np.zeros(len(self.labels))
        self._mean_offer: Hours | None = None
        self.sites = {r["site"]: r for r in tables.get("RAGNAROK_SimSites", [])}
        self.demands = {r["demand"]: (i, r) for i, r in enumerate(tables.get("RAGNAROK_SimDemands", []), start=1)}
        self._plants, self._states = Plants(tables), {r["asset"]: r for r in tables.get("state_assets", [])}
        self.covered, self.tariffs = Covered(tables, step, self._plants), Tariffs(tables)
        self.on_site: dict[int, tuple[Hours, list[Hours]]] = {}
        self.periodic: list[tuple[Contract, _Open]] = []
        self._certificates = Certificates(tables, step.get("policy"))
        self.sold: dict[str, float] = {}  # MWh under tariffs, by seller
        self.found, self.year_uses = Found(tables), Uses(tables, self.year, self.weight)
        self._prices = self._read_prices()
        self.uses = self._read_uses()
        self.supplies = self._read_supplies()

    def contract_price(self, c: Contract, supplies: list[_Supply], parts: list[Hours]) -> Hours | float:
        """Price of a contract for what each plant sells under it: a plant selected by its bid has the price it was selected at. Plants with different prices: their mean in the hour, by ``parts``."""
        paid = [self.covered.paid(c, s.name) for s in supplies]
        prices = [c.price if p is None else p for p in paid]
        if len(set(prices)) <= 1:
            return prices[0] if prices else c.price
        total = sum(parts, np.zeros(len(self.labels)))
        worth = sum((p * price for p, price in zip(parts, prices, strict=True)), np.zeros(len(self.labels)))
        return np.divide(worth, total, out=np.full(len(self.labels), float(np.mean(prices))), where=total > 0)

    def certificates(self, s: _Supply) -> tuple[float, str] | None:
        """What a MWh of a plant earns by certificates (currency/MWh) and who pays it."""
        if not self._certificates or s.is_reduction or not acts_on("rec_price", str(self._states[s.name]["component"])):
            return None
        return self._certificates.of(*self.covered.target(s.name, "rec_price"))

    def generates(self, s: _Supply) -> bool:
        """Whether an asset makes electricity: a generator, or a link. What storage gives back was made before."""
        return str(self._states[s.name]["component"]) in ("generators", "links")

    def _slot(self, table: str, i: int, row: Row) -> int:
        slot = self.at.get(str(row["snapshot"]))
        if slot is None:
            raise ExchangeError(f"{table}, row {i}: {row['snapshot']} is not in step {self.step['step']}")
        return slot

    def _read_prices(self) -> dict[str, Hours]:
        wanted = "zone" if self.zonal else "smp"
        out: dict[str, Hours] = {}
        for i, r in enumerate(self.tables.get("prices", []), start=1):
            if r["name"] == wanted:
                place = "" if is_blank(r.get("place")) else str(r["place"])
                out.setdefault(place, np.full(len(self.labels), np.nan))[self._slot("prices", i, r)] = number("prices", i, r, "value")
        return out

    def price(self, bus: str) -> Hours:
        """Market price at a bus, currency/MWh."""
        name, place = ("zone", bus) if self.zonal else ("smp", "")
        found = self._prices.get(place)
        if found is None:
            raise ExchangeError(f"prices: no {name} price" + (f" for {bus}" if self.zonal else ""))
        gap = np.isnan(found)
        if gap.any():
            raise ExchangeError(f"prices: no {name} price{f' for {bus}' if self.zonal else ''} at {self.labels[int(gap.argmax())]}")
        return found

    def paid(self, s: _Supply) -> Hours:
        """What a seller gets for a MWh of energy: the market price, or its own offer with ``payment_rule`` = ``as_offered``."""
        if not self.as_offered:
            return self.price(s.bus)
        offer = np.full(len(self.labels), np.nan) if s.offer is None else s.offer
        gap = np.isnan(offer) & (np.maximum(s.actual, s.market) > 0)
        if gap.any():
            raise ExchangeError(f"dispatch: offer_price of {s.name} is blank at {self.labels[int(gap.argmax())]}, and payment_rule is as_offered")
        return np.nan_to_num(offer)

    def share_offers(self) -> None:
        """With ``as_offered``: the price of use of each hour, so that users together pay the sum of the accepted offers.

        Accepted is the output without grid limits; what the grid changes is the buyer's cost, as with a market price. Called when sales to users and called reductions under contract are out, and before tariffs: who has a tariff draws from the market too.
        """
        if not self.as_offered:
            return
        cost, mw = self.ppa_cost.copy(), sum((u.open_mw for u in self.uses), np.zeros(len(self.labels)))
        for s in self.supplies:
            cost += (np.maximum(s.open_mw, 0) + np.maximum(s.market - s.actual, 0)) * self.paid(s)
            mw = mw + np.maximum(-s.open_mw, 0)  # storage that charges is a user
        self._mean_offer = np.divide(cost, mw, out=np.zeros_like(cost), where=mw > 0)

    def charged(self, bus: str) -> Hours:
        """What a user pays for a MWh from the market: the market price at its bus, or the mean of the offers taken in the hour."""
        return self.price(bus) if self._mean_offer is None else self._mean_offer

    def _read_uses(self) -> list[_Use]:
        rows = self.tables.get("demand") or decided_demand(self.tables, self.step)
        found: dict[tuple[str, str], _Use] = {}
        for i, r in enumerate(rows, start=1):
            key = (r["demand"], r["site"])
            if key not in found:
                site = self.sites[r["site"]]
                found[key] = _Use(r["demand"], site["actor"], str(site["bus"]), np.zeros(len(self.labels)), np.zeros(len(self.labels)), str(r["site"]))
            found[key].open_mw[self._slot("demand", i, r)] = number("demand", i, r, "mw")
        for use in found.values():
            use.total = use.open_mw.copy()
        self.demand_rows = rows
        return list(found.values())

    def _read_supplies(self) -> list[_Supply]:
        plants, n = self._plants, len(self.labels)
        rows: dict[str, tuple[Hours, Hours, Hours]] = {}
        stated: dict[str, Hours] = {}
        offers: dict[str, Hours] = {}
        refused: dict[str, Hours] = {}
        commitment: dict[str, float] = {}
        carbon: dict[str, dict[str, Hours]] = {"carbon_cost": {}, "co2": {}}
        for i, r in enumerate(self.tables.get("dispatch", []), start=1):
            arrays = rows.setdefault(r["asset"], (np.zeros(n), np.zeros(n), np.zeros(n)))
            for array, column in zip(arrays, ("mw", "market_mw", "available_mw")):
                # without a schedule of its own (an optimised ST) the market is what was done: nothing was constrained
                array[self._slot("dispatch", i, r)] = number("dispatch", i, r, "mw" if column == "market_mw" and is_blank(r.get(column)) else column)
            if not is_blank(r.get("cost")):
                stated.setdefault(r["asset"], np.full(n, np.nan))[self._slot("dispatch", i, r)] = number("dispatch", i, r, "cost")
            if not is_blank(r.get("offer_price")):
                offers.setdefault(r["asset"], np.full(n, np.nan))[self._slot("dispatch", i, r)] = number("dispatch", i, r, "offer_price")
            schedule = r["mw"] if is_blank(r.get("market_mw")) else r["market_mw"]
            held = max(float(schedule) - float(r["mw"]), 0.0) if is_blank(r.get("refused_grid_mw")) else number("dispatch", i, r, "refused_grid_mw")
            refused.setdefault(r["asset"], np.zeros(n))[self._slot("dispatch", i, r)] = held
            for column, found in carbon.items():
                if not is_blank(r.get(column)):
                    found.setdefault(r["asset"], np.full(n, np.nan))[self._slot("dispatch", i, r)] = number("dispatch", i, r, column)
            commitment[r["asset"]] = commitment.get(r["asset"], 0.0) + number("dispatch", i, r, "commitment_cost", blank=0.0)
        out = []
        for name, (actual, market, available) in rows.items():
            if name in self.demands:
                out.append(self._reduction(name, actual, market, available, offers.get(name)))
                continue
            plant = plants.get(name, "dispatch")
            if plant.sheet not in (*PLANT_SHEETS, "links"):
                raise ExchangeError(f"dispatch: {name} is in {plant.sheet}; only {', '.join(PLANT_SHEETS)}, links and sold reductions are settled")
            if plant.sheet in ("storage_units", "stores"):
                market = actual  # storage is paid for what it does: a changed schedule has no output of its own to pay for
            cost = stated.get(name, np.full(n, np.nan))
            if plant.sheet == "links":  # its own marginal_cost is per MWh of fuel and leaves the fuel out
                gap = np.isnan(cost) & (np.maximum(actual, market) > 0)
                if gap.any():
                    raise ExchangeError(f"dispatch: cost of {name} is blank at {self.labels[int(gap.argmax())]}; the cost of a link comes with its fuel from the dispatch")
                cost = np.nan_to_num(cost)
            else:
                cost = np.array([plants.running_cost(plant, t) if np.isnan(c) else c for t, c in zip(self.labels, cost)])
            out.append(_Supply(name, plant.actor, plant.bus, actual, market, available, np.minimum(actual, market), cost, False,
                               self.covered.project(name), self.covered.online(name), commitment[name], offers.get(name), refused=refused[name],
                               carbon=np.nan_to_num(carbon["carbon_cost"].get(name, np.zeros(n))), co2=carbon["co2"].get(name)))
        return out

    def _reduction(self, name: str, actual: Hours, market: Hours, available: Hours, offer: Hours | None) -> _Supply:
        """A sold reduction: supply of the demand's owner, and as much less use, shared over its sites by their use."""
        mine = [u for u in self.uses if u.demand == name]
        total = sum((u.open_mw for u in mine), np.zeros(len(self.labels)))
        if (actual > total * (1 + 1e-9) + 1e-6).any():
            raise ExchangeError(f"dispatch: {name} is reduced by more than it uses")
        keep = 1 - np.divide(actual, total, out=np.zeros_like(total), where=total > 0)
        for u in mine:
            u.open_mw = u.open_mw * np.clip(keep, 0, 1)
            u.total = u.open_mw.copy()
        _, demand = self.demands[name]
        site = self.sites[demand["site"]]
        return _Supply(name, site["actor"], str(site["bus"]), actual, market, available, np.minimum(actual, market), self._asked(name), True, offer=offer)

    def _asked(self, name: str) -> Hours:
        """The price a reduction was offered at, currency/MWh; not a number where it was not offered."""
        out = np.full(len(self.labels), np.nan)
        for i, r in enumerate(self.tables.get("decisions", []), start=1):
            if r["kind"] == "sell_reduction" and r["step"] == self.step["step"] and r["subject"] == name and not is_blank(r.get("price")):
                slots = slice(None) if is_blank(r.get("time")) else self.at[str(r["time"])]
                out[slots] = number("decisions", i, r, "price")
        return out


def settle(tables: Tables, step: Row) -> Tables:
    """The ledger of one day. ``step.weight`` multiplies every amount and quantity: a day may stand for several."""
    day = _Day(tables, step)
    book = Book(str(step["start"])[:10], day.weight)
    contracts = in_force(tables, day.year, step.get("policy"))
    selected_prices(tables, contracts, day.covered)
    periods = Periods(tables, contracts)
    periods.close(but=day.labels[0])
    for contract in contracts:
        if contract.terms.on_site and contract.kind == "ppa":
            _on_site(day, book, contract)
    acts = {"ppa": _ppa, "reduction": _reduction_sold, "tariff": _tariff, "cfd": _cfd, "capacity": _capacity}
    order, shared = sorted(contracts, key=lambda c: (c.turn, list(acts).index(c.kind))), False
    for contract in order:
        if contract.kind not in ("ppa", "reduction") and not shared:
            day.share_offers()
            shared = True
        elif shared and day.as_offered:
            raise ExchangeError(f"RAGNAROK_SimContracts, row {contract.index}: a {contract.kind} comes after a contract that is no ppa or reduction. With payment_rule as_offered the "
                                "price of use is the mean of what is left after all of them, so it is not known before. Give it a smaller priority")
        acts[contract.kind](day, book, contract)
    if not shared:
        day.share_offers()
    _run_periods(day, periods)
    allowances = Allowances(tables, step, day.covered)
    _market(day, book, allowances)
    _certificates(day, book)
    obliged = Obliged(tables, day.year)
    if obliged:
        _obligations(day, obliged)
    _moves(day, book)
    ledger = book.rows() + periods.ledger + allowances.ledger
    return {"ledger": ledger, "state_accounts": accounts_after(tables, ledger), "state_balances": balances_after(tables, contracts, day.year), **periods.state(), **obliged.state(),
            **allowances.state(), **day.year_uses.state()}


def _share(parts: list[Hours], taken: Hours) -> list[Hours]:
    """``taken`` divided over ``parts`` in proportion to them, hour by hour."""
    total = sum(parts, np.zeros_like(taken))
    ratio = np.divide(taken, total, out=np.zeros_like(total), where=total > 0)
    return [p * ratio for p in parts]


def _sold_by(day: _Day, c: Contract, *, reductions: bool = False) -> list[_Supply]:
    """The assets of the seller the contract is about; of a contract that a policy opens those that its row holds for."""
    mine = [s for s in day.supplies if s.is_reduction == reductions]
    if not reductions:
        names = set(day.covered.plants_of(c, [(s.name, s.actor) for s in mine]))
        return [s for s in mine if s.name in names]
    found = [s for s in mine if s.actor == c.seller and c.subject in (None, s.name)]
    if found and c.years is not None:
        raise ExchangeError(f"state_assets: online_year of {found[0].name} is blank (contract {c.name} runs for {c.years} years from it)")
    return found


def _bought_by(day: _Day, c: Contract) -> list[_Use]:
    """The uses the contract can cover: those of its buyer, or the one it names."""
    named = c.subject if c.subject in day.demands else None
    return [u for u in day.uses if c.buys(u.actor, day.kinds) and named in (None, u.demand)]


def _worth(quantity: Hours, price: Hours | float) -> float:
    """What quantities by hour cost at one price, or at one price an hour."""
    return float((quantity * price).sum()) if isinstance(price, np.ndarray) else float(quantity.sum()) * price


def _standing(day: _Day, book: Book, c: Contract, buyer: str, mw: Hours, reason: str, price: Hours | float | None = None) -> None:
    """A price per MW and year, paid for the hours of the day."""
    parts = mw * day.hours / hours_in_year(day.year)
    part = float((mw * day.hours).sum()) / hours_in_year(day.year)
    price = c.price if price is None else price
    book.pay(buyer, c.seller, reason, c.name, _worth(parts, price) if isinstance(price, np.ndarray) else part * price, part, "MW-year")


def _one_buyer(day: _Day, c: Contract) -> str:
    """The buyer of a contract that does not follow anyone's use: it must be an actor, not a type."""
    if c.buyer not in day.kinds:
        raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: buyer {c.buyer!r} of a {c.kind} must be one actor")
    return c.buyer


def _charges(book: Book, c: Contract, payer: str, mwh: float, through_grid: float) -> None:
    """The grid charge and the other charge of the buyer (currency/MWh, 0 where none is stated)."""
    if c.terms.grid_charge_to:
        book.pay(payer, c.terms.grid_charge_to, "grid_charge", c.name, through_grid * c.terms.grid_charge, through_grid)
    if c.terms.other_charge_to:
        book.pay(payer, c.terms.other_charge_to, "other_charge", c.name, mwh * c.terms.other_charge, mwh)


def _on_site(day: _Day, book: Book, c: Contract) -> None:
    """The part of an on-site ppa that its own site uses. It comes before every other contract, and pays no grid charge."""
    if c.per_mw_year:
        raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: a ppa has a price per MWh")
    supplies, zero = _sold_by(day, c), np.zeros(len(day.labels))
    bus = str(day.sites[c.terms.on_site]["bus"])
    if away := [s for s in supplies if s.bus != bus]:
        raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: {away[0].name} is at {away[0].bus}, not at the site {c.terms.on_site} ({bus}). Name the plant of the site in subject")
    uses = [u for u in day.uses if u.site == c.terms.on_site]
    output, need = [np.maximum(s.open_mw, 0) for s in supplies], [u.open_mw for u in uses]
    taken = c.take(np.minimum(sum(output, zero), sum(need, zero)), day.hours, day.weight)
    for use, part in zip(uses, _share(need, taken)):
        mwh = float((part * day.hours).sum())
        book.pay(use.actor, c.seller, "ppa", c.name, mwh * c.price, mwh)
        _charges(book, c, use.actor, mwh, 0.0)
        use.open_mw = use.open_mw - part
    parts = _share(output, taken)
    for supply, part in zip(supplies, parts):
        supply.open_mw = supply.open_mw - part
        supply.under.append(("ppa", c.buyer, part))
    day.on_site[c.index] = (taken, parts)


def _ppa(day: _Day, book: Book, c: Contract) -> None:
    """The seller's output goes to the buyer at the contract price instead of through the market.

    With the market's ``buyer`` as buyer it only changes the price of that output. With a consumer, output and use must be there in the
    same hour, and neither is settled at the market price. What the terms charge at the end of a period is added in :func:`_run_periods`.
    """
    if c.per_mw_year:
        raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: a ppa has a price per MWh")
    supplies, zero = _sold_by(day, c), np.zeros(len(day.labels))
    output = [np.maximum(s.open_mw, 0) for s in supplies]
    have = sum(output, zero)
    here, here_parts = day.on_site.get(c.index, (None, [zero] * len(supplies)))
    left = c.left_mwh
    if c.buyer == day.pool:
        taken = c.take(have, day.hours, day.weight, here)
        mwh = float((taken * day.hours).sum())
        price = day.contract_price(c, supplies, output)
        book.pay(day.pool, c.seller, "ppa", c.name, _worth(taken * day.hours, price), mwh)
        _charges(book, c, day.pool, mwh, mwh)
        day.ppa_cost += taken * price
        buyers = [(c.buyer, taken)]
        bought = [(s.bus, p) for s, p in zip(supplies, _share(output, taken))]
    else:
        uses = _bought_by(day, c)
        need = [u.open_mw for u in uses]
        taken = c.take(np.minimum(have, sum(need, zero)), day.hours, day.weight, here)
        price = day.contract_price(c, supplies, output)
        buyers, bought = [], []
        for use, part in zip(uses, _share(need, taken)):
            mwh = float((part * day.hours).sum())
            book.pay(use.actor, c.seller, "ppa", c.name, _worth(part * day.hours, price), mwh)
            _charges(book, c, use.actor, mwh, mwh)
            use.open_mw = use.open_mw - part
            buyers.append((use.actor, part))
            bought.append((use.bus, use.total))
    if c.terms.periodic and supplies:
        offered = c.offered(c.capped(have, here), taken, day.hours, day.weight, left)
        of_site = zero if here is None else here
        day.periodic.append((c, _Open(supplies, offered + of_site, taken + of_site, [a + b for a, b in zip(_share(output, offered), here_parts)], bought)))
    for supply, part in zip(supplies, _share(output, taken)):
        supply.open_mw = supply.open_mw - part
        supply.under += [("ppa", actor, share) for (actor, _), share in zip(buyers, _share([mw for _, mw in buyers], part))]


def _mean(values: list[Hours], weights: list[Hours], n: int) -> Hours:
    """The mean of prices by MW, hour by hour; the plain mean in an hour without MW."""
    weight = sum(weights, np.zeros(n))
    plain = sum(values, np.zeros(n)) / max(len(values), 1)
    return np.divide(sum((v * w for v, w in zip(values, weights)), np.zeros(n)), weight, out=plain, where=weight > 0)


def _run_periods(day: _Day, periods: Periods) -> None:
    """Put the day of every ppa with a take-or-pay share or a minimum supply into its period; hours that are settled one by one are charged now."""
    n = len(day.labels)
    for c, open_ in day.periodic:
        sold = _mean([day.paid(s) for s in open_.supplies], open_.parts, n)
        bought = _mean([day.charged(bus) for bus, _ in open_.uses], [mw for _, mw in open_.uses], n) if open_.uses else _mean([day.charged(s.bus) for s in open_.supplies], open_.parts, n)
        held = sum((np.asarray(s.refused) * np.ones(n) for s in open_.supplies), np.zeros(n))
        rows: list[Sums] = hours_of(
            c.terms, hours=day.hours * day.weight, stated=np.full(n, c.stated_mw), offered=open_.offered, curtailed=held, taken=open_.taken,
            sold_at=sold, bought_at=bought, cap=c.cap_mw,
        )
        if c.terms.settlement == "hour":
            periods.hour(c, day.labels[0][:10], rows)
        else:
            for period in dict.fromkeys(period_of(c.terms, t) for t in day.labels):  # a step of several days may reach into the next one
                periods.add(c, period, total(r for t, r in zip(day.labels, rows, strict=True) if period_of(c.terms, t) == period))


def _tariff(day: _Day, book: Book, c: Contract) -> None:
    """The buyer's use at the contract price. A seller that is not the market's ``buyer`` pays that one for it as any user does."""
    if c.per_mw_year:
        if c.cap_mw is None:
            raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: quantity is blank (MW, for a price per MW and year)")
        _standing(day, book, c, _one_buyer(day, c), np.full(len(day.labels), c.cap_mw), "tariff")
        return
    uses = _bought_by(day, c)
    need = [u.open_mw for u in uses]
    taken = c.take(sum(need, np.zeros(len(day.labels))), day.hours, day.weight)
    prices = day.tariffs.prices(c.name, day.labels) if day.tariffs.has(c.name) else None
    then = _stated_next(day, c) if day.year_uses.on else None
    for use, part in zip(uses, _share(need, taken)):
        mwh = float((part * day.hours).sum())
        bill = (mwh * c.price if prices is None else float((part * day.hours * prices).sum())) + mwh * day.found.of(c.seller, use.demand, use.site, day.year)[0]
        book.pay(use.actor, c.seller, "tariff", c.name, bill, mwh)
        day.year_uses.count(c.seller, c.name, use.demand, use.site, part, day.hours, bill, float((part * day.hours * then).sum()) if then is not None else 0.0)
        day.sold[c.seller] = day.sold.get(c.seller, 0.0) + mwh
        if c.seller != day.pool:
            book.pay(c.seller, day.pool, "energy", c.name, float((part * day.hours * day.charged(use.bus)).sum()), mwh)
        use.open_mw = use.open_mw - part


def _stated_next(day: _Day, c: Contract) -> Hours:
    """The stated price of a tariff in the next year at the hours of the day, or this year's where none is stated for it (currency/MWh)."""
    if not day.tariffs.has(c.name):
        return np.full(len(day.labels), c.price)
    try:
        return day.tariffs.prices(c.name, day.labels, day.year + 1)
    except ExchangeError:
        return day.tariffs.prices(c.name, day.labels)


def _cfd(day: _Day, book: Book, c: Contract) -> None:
    """The difference between the contract price and the market price, on the output (or use) the contract names or on a fixed MW."""
    if c.per_mw_year:
        raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: a cfd has a price per MWh")
    buyer = _one_buyer(day, c)
    supplies: list[_Supply] = []
    prices: list[Hours | float] = []
    if c.subject in day.demands:
        legs = [(u.bus, u.total) for u in day.uses if u.demand == c.subject]
    else:
        supplies = _sold_by(day, c)
        legs = [(s.bus, np.maximum(s.actual, 0)) for s in supplies]
        if c.by_policy and not legs and _sold_by(day, replace(c, by_policy=False)):
            return  # there are plants it could be for, and the policy opens it for none of them
        prices = [day.contract_price(c, [s], [mw]) for s, (_, mw) in zip(supplies, legs)]
    if c.cap_mw is not None:  # a fixed quantity does not depend on the output
        buses = {bus for bus, _ in legs}
        if day.zonal and len(buses) != 1:
            raise ExchangeError(f"RAGNAROK_SimContracts, row {c.index}: subject must name one asset, because prices differ by bus")
        output = [mw for _, mw in legs]
        prices = [day.contract_price(c, supplies, output)] if supplies else []
        for s, part in zip(supplies, _share(output, np.minimum(sum(output, np.zeros(len(day.labels))), c.cap_mw))):
            s.cfd_mw = s.cfd_mw + part
            s.under.append(("cfd", buyer, part))
        legs = [(buses.pop() if buses else "", np.full(len(day.labels), c.cap_mw))]
    for i, (bus, mw) in enumerate(legs):
        taken = mw if c.cap_mw is not None else c.take(mw, day.hours, day.weight)
        if supplies and c.cap_mw is None:
            supplies[i].cfd_mw = supplies[i].cfd_mw + taken
            supplies[i].under.append(("cfd", buyer, taken))
        mwh = taken * day.hours
        price = prices[i] if prices else c.price
        book.pay(buyer, c.seller, "cfd", c.name, float((mwh * (price - day.price(bus))).sum()), float(mwh.sum()))


def _capacity(day: _Day, book: Book, c: Contract) -> None:
    """A price for what the seller's assets could have produced, up to the quantity."""
    buyer = _one_buyer(day, c)
    supplies = _sold_by(day, c)
    ready = sum((s.available for s in supplies), np.zeros(len(day.labels)))
    taken = c.take(ready, day.hours, day.weight)
    price = day.contract_price(c, supplies, [s.available for s in supplies])
    if c.per_mw_year:
        _standing(day, book, c, buyer, taken, "capacity", price)
        return
    mwh = float((taken * day.hours).sum())
    book.pay(buyer, c.seller, "capacity", c.name, _worth(taken * day.hours, price), mwh)


def _reduction_sold(day: _Day, book: Book, c: Contract) -> None:
    """The contract price for the reduction that was called, or per MW and year for having offered it."""
    buyer = _one_buyer(day, c)
    supplies = _sold_by(day, c, reductions=True)
    if c.per_mw_year:
        offered = sum((s.available for s in supplies), np.zeros(len(day.labels)))
        _standing(day, book, c, buyer, c.take(offered, day.hours, day.weight), "reduction")
        return
    called = [s.actual for s in supplies]
    taken = c.take(sum(called, np.zeros(len(day.labels))), day.hours, day.weight)
    mwh = float((taken * day.hours).sum())
    book.pay(buyer, c.seller, "reduction", c.name, mwh * c.price, mwh)
    for supply, part in zip(supplies, _share(called, taken)):
        supply.actual = supply.actual - part
        supply.market = np.minimum(supply.market, supply.actual)
        supply.open_mw = np.minimum(supply.open_mw, supply.actual)


def _market(day: _Day, book: Book, allowances: Allowances) -> None:
    """What no contract covers, at the market price or as offered, with the payments for grid limits and the running cost.

    Carbon is a part of the fuel cost, or a payment of its own where the policy says more than a price (:mod:`.allowances`).
    """
    for s in day.supplies:
        price = day.paid(s)
        mwh = s.open_mw * day.hours
        worth = np.where(mwh < 0, day.charged(s.bus), price)
        book.pay(day.pool, s.actor, "energy", s.name, float((mwh * worth).sum()), float(mwh.sum()))
        more = np.maximum(s.actual - s.market, 0) * day.hours
        less = np.maximum(s.market - s.actual, 0) * day.hours
        if more.any():
            rule = market_value(day.tables, "constrained_on", day.step, choices("constrained_on"))
            if rule == "cost" and np.isnan(s.cost[more > 0]).any():
                raise ExchangeError(f"decisions: {s.name} was reduced for the grid, but the price it was offered at is blank")
            if rule != "none":
                book.pay(day.pool, s.actor, "constrained_on", s.name, float((more * (np.nan_to_num(s.cost) if rule == "cost" else price)).sum()), float(more.sum()))
        if less.any() and not s.is_reduction and market_value(day.tables, "constrained_off", day.step, choices("constrained_off")) == "lost_margin":
            book.pay(day.pool, s.actor, "constrained_off", s.name, float((less * np.maximum(price - s.cost, 0)).sum()), float(less.sum()))
        if s.is_reduction:
            continue
        burnt = np.maximum(s.actual, 0) * day.hours
        own = allowances.of(s.name) is not None
        if own:
            co2 = np.full(len(burnt), np.nan) if s.co2 is None else s.co2
            if (np.isnan(co2) & (burnt > 0)).any():
                raise ExchangeError(f"dispatch: co2 of {s.name} is blank, and the policy says what its emissions cost")
            allowances.add(s.name, s.actor, float(burnt.sum()) * day.weight, float((burnt * np.nan_to_num(co2)).sum()) * day.weight, float(day.hours.sum()) * day.weight)
        book.pay(s.actor, OUTSIDE, "fuel", s.name, float((burnt * (s.cost - s.carbon if own else s.cost)).sum()), float(burnt.sum()))
        book.pay(s.actor, OUTSIDE, "commitment", s.name, s.commitment, 0.0, "-")
    for u in day.uses:
        mwh = u.open_mw * day.hours
        bill = float((mwh * day.charged(u.bus)).sum())
        book.pay(u.actor, day.pool, "energy", u.demand, bill, float(mwh.sum()))
        if mwh.any():
            day.year_uses.count(day.pool, None, u.demand, u.site, u.open_mw, day.hours, bill, bill)


def _certificates(day: _Day, book: Book) -> None:
    """Certificates of the policy for what a plant sold in the market without a contract. A contract price is the whole income of its energy."""
    for s in day.supplies:
        if (paid := day.certificates(s)) is not None:
            mwh = float((np.maximum(s.open_mw - s.cfd_mw, 0) * day.hours).sum())
            book.pay(paid[1], s.actor, "certificates", s.name, mwh * paid[0], mwh)


def _obligations(day: _Day, obliged: Obliged) -> None:
    """What the day adds to the obligations, and the certificates of its output. Energy under a ppa counts there, and under a cfd only as far as no ppa took it."""
    def mwh(mw: Hours) -> float:
        return float((np.maximum(mw, 0) * day.hours).sum()) * day.weight

    for u in day.uses:
        obliged.count("use", u.actor, mwh(u.total))
    for seller, energy in day.sold.items():
        obliged.count("sales", seller, energy * day.weight)
    for s in day.supplies:
        if s.is_reduction or not day.generates(s):
            continue
        plant, _ = day.covered.target(s.name, "rec_price")
        obliged.count("generation", s.actor, mwh(s.actual), plant.carrier)
        rest = np.maximum(s.open_mw, 0)
        by_cfd = np.divide(np.minimum(s.cfd_mw, rest), s.cfd_mw, out=np.zeros(len(day.labels)), where=np.asarray(s.cfd_mw) > 0)
        under = [(kind, buyer, mwh(mw * by_cfd if kind == "cfd" else mw)) for kind, buyer, mw in s.under]
        paid = day.certificates(s)
        obliged.issue(plant, mwh(rest - s.cfd_mw), under, paid[1] if paid else None)


def _moves(day: _Day, book: Book) -> None:
    """What moving demand costs its owner: to another site (``cost`` of the pair) and to another time (``shift_cost``)."""
    pairs = {(r["demand"], r["to_site"]): (i, r) for i, r in enumerate(day.tables.get("RAGNAROK_SimMoves", []), start=1)}
    work: dict[str, Hours] = {}
    base: dict[str, Hours] = {}
    for r in day.demand_rows:
        name, slot = r["demand"], day.at[str(r["snapshot"])]
        index, demand = day.demands[name]
        work.setdefault(name, np.zeros(len(day.labels)))
        base.setdefault(name, np.zeros(len(day.labels)))
        base[name][slot] += float(r["base_mw"])
        if r["site"] == demand["site"]:
            work[name][slot] += float(r["mw"])
            continue
        if r["mw"] == 0:
            continue
        if (name, r["site"]) not in pairs:
            raise ExchangeError(f"demand: {name} is at {r['site']}, which is not in RAGNAROK_SimMoves")
        i, pair = pairs[name, r["site"]]
        moved = float(r["mw"]) / number("RAGNAROK_SimMoves", i, pair, "factor", blank=1.0)
        work[name][slot] += moved
        mwh = moved * day.hours[slot]
        owner = day.sites[demand["site"]]["actor"]
        book.pay(owner, OUTSIDE, "move", name, mwh * number("RAGNAROK_SimMoves", i, pair, "cost", blank=0.0), mwh)
    for name, before in base.items():
        shifted = float((np.maximum(before - work[name], 0) * day.hours).sum())
        if shifted > 1e-9:
            index, demand = day.demands[name]
            cost = number("RAGNAROK_SimDemands", index, demand, "shift_cost", blank=0.0)
            book.pay(day.sites[demand["site"]]["actor"], OUTSIDE, "shift", name, shifted * cost, shifted)
