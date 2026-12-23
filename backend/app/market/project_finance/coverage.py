r"""What ppas cover in a typical year, hour by hour, before it is simulated: the same order and the same limits as the ledger uses on a day.

Algorithm:
    Contracts in the order of their table, each on what the ones before left of the output of its plants and of the use of its buyer:

    $$ s_{c,t} = \min\Big(\sum_{g \in c} \big(P_g a_{g,t} - \sum_{k<c} x_{k,g,t}\big),\ Q_c\Big), \qquad x_{c,t} = \min\Big(s_{c,t},\ d_{b,t} - \sum_{k<c} x_{k,b,t}\Big) $$
    ASCII: s[c,t] = min(output left of its plants, Q[c]);  x[c,t] = min(s[c,t], use left of its buyer)

    The part of an on-site ppa that its own site uses comes before all of them.
    :math:`P`: size (MW), :math:`a`: available share (-), :math:`Q`: most power of the contract (MW), :math:`d`: use (MW), :math:`s`: offered (MW), :math:`x`: taken (MW).

The year is that of the snapshots: hours add up to a whole year, so a day that stands for several counts that often. The use is today's, in the shape of
the demand; what a company will use later is not known here.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

import numpy as np

from ..exchange import OUTSIDE, ExchangeError, Row, Tables, is_blank
from ..exchange.contract_terms import Due, Sums, Terms, charge, hours_of, period_of
from ..exchange.contract_terms import read as terms_of
from ..exchange.demands import Shapes, is_open
from ..exchange.lookups import is_named, types
from ..exchange.policy_instruments import closed_contracts
from .inputs import CONTRACTS, HOURS, MARKET, PROJECTS, Case, Cells, find, rows_of
from .inputs import unit_of as money_unit
from .outlook import History

Array = np.ndarray


@dataclass
class Take:
    """What a contract covers, hour by hour (MW). ``parts``: what is offered, by plant."""

    offered: Array
    taken: Array
    on_site: Array  # of ``taken``: without the grid
    parts: dict[str, Array]


class Year:
    """The output of plants and the use of companies in a typical year."""

    def __init__(self, tables: Tables, history: History, year: int) -> None:
        """``year``: the year sites must be open in."""
        self.tables, self.history, self.year = tables, history, year
        labels = [str(r["snapshot"]) for r in tables.get("snapshots") or []]
        if not labels:
            raise ExchangeError("snapshots: the sheet has no rows, and what a ppa covers is worked out hour by hour")
        years = sorted({t[:4] for t in labels})
        of = f"{year:04d}" if f"{year:04d}" in years else years[-1]
        self.labels = [t for t in labels if t.startswith(of)]
        hours = np.array([history.weight(t) for t in self.labels])
        self.hours = hours * HOURS / hours.sum()
        self.kinds = types(tables)
        self.pool = {str(c.row["value"]) for c in rows_of(tables, MARKET) if c.row["name"] == "buyer" and c.has("value")}
        self.uses = self._uses(int(of))
        self.sizes = {str(a["asset"]): float(a["mw"]) for a in tables.get("state_assets") or [] if a["status"] != "retired"}
        self._output: dict[str, Array] = {}

    def _uses(self, of: int) -> dict[tuple[str, str], Array]:
        """(actor, site) -> MW."""
        out: dict[tuple[str, str], Array] = {}
        sites = {s["site"]: (i, s) for i, s in enumerate(self.tables.get("RAGNAROK_SimSites") or [], start=1)}
        shapes = Shapes(self.tables, of)
        for i, d in enumerate(self.tables.get("RAGNAROK_SimDemands") or [], start=1):
            j, site = sites[d["site"]]
            if is_open(site, j, self.year):
                key = (str(site["actor"]), str(d["site"]))
                out[key] = out.get(key, np.zeros(len(self.labels))) + np.array([shapes.base(d, i, t, {}) for t in self.labels])
        return out

    def share(self, name: str) -> Array:
        """Available share of a project or a generator (MW per MW)."""
        project = next((c for c in rows_of(self.tables, PROJECTS) if str(c.row["project"]) == name), None)
        if project is None:
            state = next((a for a in self.tables.get("state_assets") or [] if str(a["asset"]) == name), None)
            if state is not None and not is_blank(state.get("project")):
                return self.share(str(state["project"]))
            plant = find(self.tables, "generators", "name", name, CONTRACTS)
            series = self.tables.get("generators-p_max_pu") or []
            if any(name in r for r in series):
                at = self.history._lookup(series, name, "generators-p_max_pu")
                return np.array([at(t) for t in self.labels])
            return np.full(len(self.labels), plant.optional("p_max_pu", 1.0, 0))
        at = self.history.availability(project)
        return np.array([at(t) for t in self.labels])

    def output(self, name: str) -> Array:
        """MW of a plant that stands, or what was set for it."""
        if name not in self._output:
            if name not in self.sizes:
                self.sizes[name] = find(self.tables, "generators", "name", name, CONTRACTS).number_in("p_nom", 0)
            self._output[name] = self.sizes[name] * self.share(name)
        return self._output[name]

    def set_output(self, name: str, mw: Array) -> None:
        self._output[name] = mw

    def mwh(self, mw: Array) -> float:
        """Energy of a year (MWh)."""
        return float((mw * self.hours).sum())


def plants_of(year: Year, c: Cells, also: tuple[str, str] | None = None) -> list[str]:
    """The plants a contract row is about. ``also``: a project with the actor who would build it."""
    owners = {str(a["asset"]): (str(a["actor"]), str(a["asset"] if is_blank(a.get("project")) else a["project"]))
              for a in year.tables.get("state_assets") or [] if a["status"] != "retired" and a["component"] == "generators"}
    if not year.tables.get("state_assets"):
        owners = {str(g["name"]): (str(g["owner"]), str(g["name"])) for g in year.tables.get("generators") or [] if not is_blank(g.get("owner")) and not is_blank(g.get("name"))}
    if also is not None:
        owners[also[0]] = (also[1], also[0])
    seller = str(c.row["seller"])
    return [p for p, (actor, project) in owners.items() if seller in (actor, year.kinds.get(actor), "all") and (not c.has("subject") or str(c.row["subject"]) in (p, project))]


def cap_of(c: Cells) -> tuple[float | None, float]:
    """Most power of a contract (MW; ``None`` = no limit) and its stated quantity as a power (MW)."""
    if not c.has("quantity"):
        return None, 0.0
    unit, size = money_unit(c.text("quantity_unit")), c.number_in("quantity", 0)
    if unit not in ("MW", "MWh/year"):
        raise c.stop(f"quantity_unit of a ppa is {c.row['quantity_unit']!r}; it must be MW or MWh/year")
    return (size, size) if unit == "MW" else (None, size / HOURS)


def ppas(tables: Tables, year: int, named: str | None = None, online: dict[str, int] | None = None) -> list[Cells]:
    """The ppas in force in a year, in the order of the table. ``named``: the contract that the policy opens. ``online``: plant or project -> its first year."""
    opened = closed_contracts(tables)
    first = {str(a[k]): int(a["online_year"]) for a in tables.get("state_assets") or [] for k in ("asset", "project") if not is_blank(a.get(k)) and not is_blank(a.get("online_year"))}
    first |= online or {}
    out = []
    for c in rows_of(tables, CONTRACTS):
        name = str(c.row["contract"])
        if str(c.row["kind"]) != "ppa" or c.row.get("status") == "offered" or (name in opened and name != named):
            continue
        if not c.optional("from_year", year) <= year <= c.optional("to_year", year):
            continue
        if c.has("years") and c.has("subject") and str(c.row["subject"]) in first:
            begins = first[str(c.row["subject"])]
            if not begins <= year < begins + c.whole("years", 1):
                continue
        out.append(c)
    return out


def allocate(year: Year, contracts: list[Cells], also: tuple[str, str] | None = None) -> tuple[dict[str, Take], dict[str, Array], dict[tuple[str, str], Array]]:
    """What every contract covers, and what is left of the output of each plant and of the use at each site (MW)."""
    n, zero = len(year.labels), np.zeros(len(year.labels))
    output: dict[str, Array] = {}
    use = {k: v.copy() for k, v in year.uses.items()}
    out: dict[str, Take] = {}
    left: dict[str, float] = {}
    read = [(c, terms_of(c.row, c.number, year.kinds), plants_of(year, c, also), *cap_of(c)) for c in contracts]

    def cut(name: str, mw: Array, limit: bool, stated: float) -> Array:
        """What is left of a yearly quantity: it lasts from the first hour until it is used up."""
        if not limit:
            return mw
        rest = left.setdefault(name, stated * HOURS)
        used = mw * year.hours
        got = np.clip(rest - np.concatenate(([0.0], np.cumsum(used)[:-1])), 0.0, used)
        left[name] = rest - float(got.sum())
        return got / year.hours

    def give(plants: list[str], taken: Array) -> None:
        have = sum((output[p] for p in plants), zero)
        ratio = np.divide(taken, have, out=np.zeros(n), where=have > 0)
        for p in plants:
            output[p] = output[p] * (1 - ratio)

    def use_up(keys: Collection[tuple[str, str]], taken: Array) -> None:
        need = sum((use[k] for k in keys), zero)
        ratio = np.divide(taken, need, out=np.zeros(n), where=need > 0)
        for k in keys:
            use[k] = use[k] * (1 - ratio)

    for _, _, plants, _, _ in read:
        for p in plants:
            output.setdefault(p, np.maximum(year.output(p), 0.0))
    site_part: dict[str, tuple[Array, dict[str, Array]]] = {}
    for c, terms, plants, cap, stated in read:
        if terms.on_site is None:
            continue
        keys = [k for k in use if k[1] == terms.on_site]
        have, need = sum((output[p] for p in plants), zero), sum((use[k] for k in keys), zero)
        name = str(c.row["contract"])
        x = cut(name, np.minimum(np.minimum(have, need), np.inf if cap is None else cap), cap is None and stated > 0, stated)
        site_part[name] = (x, {p: output[p] * np.divide(x, have, out=np.zeros(n), where=have > 0) for p in plants})
        give(plants, x)
        use_up(keys, x)
    for c, _terms, plants, cap, stated in read:
        name, buyer = str(c.row["contract"]), str(c.row["buyer"])
        here, here_parts = site_part.get(name, (zero, {}))
        have = sum((output[p] for p in plants), zero)
        offered = have if cap is None else np.minimum(have, np.maximum(cap - here, 0.0))
        rest = left.get(name, stated * HOURS)
        if buyer in year.pool:
            keys, taken = [], offered
        else:
            keys = [k for k in use if buyer != OUTSIDE and is_named(buyer, k[0], year.kinds)]
            taken = np.minimum(offered, sum((use[k] for k in keys), zero))
        taken = cut(name, taken, cap is None and stated > 0, stated)
        if cap is None and stated > 0:  # offered while the yearly quantity lasts
            used = np.concatenate(([0.0], np.cumsum(taken * year.hours)[:-1]))
            offered = np.minimum(offered, np.maximum(rest - used, 0.0) / year.hours)
        ratio = np.divide(offered, have, out=np.zeros(n), where=have > 0)
        parts = {p: output[p] * ratio + here_parts.get(p, zero) for p in plants}
        give(plants, taken)
        use_up(keys, taken)
        out[name] = Take(offered + here, taken + here, here, parts)
    return out, output, use


@dataclass(frozen=True)
class Settled:
    """A contract over a typical year (MWh and currency)."""

    offered: float
    taken: float
    on_site: float
    due: Due
    credit: float


def settle_year(year: Year, terms: Terms, take: Take, stated: float, cap: float | None, curtailed: Array | None = None, sold_at: Array | None = None,
                bought_at: Array | None = None, credit: float = 0.0) -> Settled:
    """The periods of a year charged by the same function as in the ledger; ``credit``: MWh paid for in earlier years and not taken."""
    zero = np.zeros(len(year.labels))
    due = Due(credit=credit)
    if terms.periodic:
        rows = hours_of(terms, hours=year.hours, stated=np.full(len(zero), stated), offered=take.offered, curtailed=zero if curtailed is None else curtailed, taken=take.taken,
                        sold_at=zero if sold_at is None else sold_at, bought_at=zero if bought_at is None else bought_at, cap=cap)
        periods: dict[object, Sums] = {}
        for i, (label, row) in enumerate(zip(year.labels, rows, strict=True)):
            periods.setdefault(i if terms.settlement == "hour" else period_of(terms, label), Sums()).add(row)
        parts = []
        for sums in periods.values():
            due = charge(terms, sums, due.credit)
            parts.append(due)
        total = {k: sum(getattr(d, k) for d in parts) for k in ("unused", "made_up", "resale", "shortfall", "penalty", "replaced", "replacement_cost")}
        due = Due(credit=due.credit, **total)
    return Settled(year.mwh(take.offered), year.mwh(take.taken), year.mwh(take.on_site), due, due.credit)


def stated_terms(row: Row) -> bool:
    """Whether a contract row states one of the optional terms of a ppa."""
    return terms_of(row, 0).stated if str(row.get("kind")) == "ppa" else False



@dataclass(frozen=True)
class Paid:
    """What a ppa is to a project in an operating year, per MW of it."""

    mwh: float  # energy at the contract price that the market does not pay the project for as well (MWh/MW)
    price: float  # currency/MWh
    fixed: float  # payments beside it: energy paid for and not taken, less penalties and energy made up (currency/MW)


def of_project(case: Case, life: int, energy: float, lost: float, compensated: bool, named: str | None, history: History) -> list[dict[str, Paid]]:
    """The ppas of a project by operating year, from the same terms and the same settlement as in the ledger.

    Args:
        case: The project, its actor and its size.
        life: Operating years.
        energy: What it is paid for (MWh per MW and year).
        lost: What the grid holds back (MWh per MW and year).
        compensated: Whether ``energy`` holds the energy that was held back.
        named: The contract that the policy opens for it.
        history: Hours and availability.
    """
    year = Year(case.tables, history, case.start)
    share = year.share(case.name)
    whole = year.mwh(share)
    out = share * case.size * ((energy - (lost if compensated else 0.0)) / whole if whole else 0.0)
    held = share * case.size * (lost / whole if whole else 0.0)
    year.set_output(case.name, out)
    me = (case.name, case.actor)
    found: list[dict[str, Paid]] = []
    known: dict[tuple[str, ...], tuple[list[Cells], dict[str, Take]]] = {}
    done: dict[tuple[str, tuple[str, ...], float], Settled] = {}
    credit: dict[str, float] = {}
    for t in range(life):
        rows = ppas(case.tables, case.start + t, named, {case.name: case.start})
        key = tuple(str(c.row["contract"]) for c in rows)
        if key not in known:
            known[key] = (rows, allocate(year, rows, me)[0])
        here: dict[str, Paid] = {}
        for c in known[key][0]:
            name = str(c.row["contract"])
            take = known[key][1][name]
            if case.name not in take.parts:
                continue
            terms, (cap, stated), before = terms_of(c.row, c.number, year.kinds), cap_of(c), credit.get(name, 0.0)
            slot = (name, key, before)
            if slot not in done:
                done[slot] = settle_year(year, terms, take, stated, cap, curtailed=held, credit=before)
            s, price = done[slot], c.number_in("price")
            credit[name] = s.credit
            mine = year.mwh(take.parts[case.name]) / s.offered / case.size if s.offered else 1.0 / case.size
            due = s.due
            sold = s.taken + due.replaced + (due.unused if terms.untaken == "buyer" else 0.0)
            fixed = (0.0 if terms.untaken == "buyer" else due.unused * price) - due.made_up * price - due.penalty
            here[name] = Paid(sold * mine, price, fixed * mine)
        found.append(here)
    return found
