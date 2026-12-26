r"""Which sellers and buyers sign a ppa in a year, for how much and at what price.

Algorithm:
    $$ G_{ij} = (p^{high}_{ij} - p^{low}_{ij})\,Q_{ij}, \qquad (i,j)^* = \arg\max_{p^{low} \le p^{high}} G_{ij}, \qquad p = p^{low} + \sigma\,(p^{high} - p^{low}) $$
    ASCII: gain = (p_high - p_low)*Q;  sign the pair with the largest gain among those with p_low <= p_high;  price = p_low + sigma*(p_high - p_low)

    :math:`Q`: energy taken in the first year (MWh) of what output and use the contracts before leave, :math:`\sigma`: share of the seller (0, 1, 0.5 or ``ppa_seller_share``).

After a signature every pair with the same plant or the same buyer is worked out again on what is left, until none fits. Contracts in the table are in
force before any new one, so only what they leave is judged: a contract lasts its term. Nothing is written: the rows found are the answer.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from backend.app.hook_registry.table import use

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.market.market.companies.project_finance.inputs import Case
from backend.market.market.companies.project_finance.outlook import History
from .ranges import OFFERS, Pair, Plant, judge, names, offers_in

thermal_basis_factor = use("emission_charges.thermal_basis_factor")
ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
is_open = use("exchange.is_open")
is_named = use("exchange.is_named")
market_value = use("exchange.market_value")
rows_of = use("exchange.rows_of")
types = use("exchange.types")
choices = use("exchange.choices")
limits = use("exchange.limits")
left_by_name = use("project_finance.left_by_name")
CONTRACTS = use("project_finance.CONTRACTS")
PROJECTS = use("project_finance.PROJECTS")
actors_of = use("project_finance.actors_of")
check_inputs = use("project_finance.check_inputs")
find = use("project_finance.find")

SHARES = {"seller_lowest": 0.0, "buyer_highest": 1.0, "middle": 0.5}


@dataclass(frozen=True)
class Signed:
    """A pair that signs: the row to add to ``RAGNAROK_SimContracts``, and the range it came from."""

    contract: Row
    pair: Pair


@dataclass(frozen=True)
class Matches:
    """What a year brings. ``pairs``: every pair as it was before any new contract."""

    signed: list[Signed]
    pairs: list[Pair]

    @property
    def missing(self) -> list[str]:
        """Inputs that kept pairs from being judged, each once. A caller that needs all pairs must stop on them."""
        return list(dict.fromkeys(p.why for p in self.pairs if p.missing))


def seller_share(tables: Tables, year: int) -> float:
    """The share of the gain that goes to the seller, by the rule of the market."""
    step: Row = {"start": f"{year}-01-01"}
    rule = market_value(tables, "ppa_price_rule", step, choices("ppa_price_rule"))
    if rule in SHARES:
        return SHARES[str(rule)]
    share = market_value(tables, "ppa_seller_share", step)
    least, most = limits("ppa_seller_share")["least"], limits("ppa_seller_share")["most"]
    try:
        value = float(str(share))
    except ValueError:
        value = -1.0
    if not least <= value <= most:
        raise ExchangeError(f"RAGNAROK_SimMarket: ppa_seller_share is {share!r}, not a number from {least:g} to {most:g}")
    return value


def _new(tables: Tables, year: int, policy: str) -> list[Plant]:
    """Projects with MW left, one for each actor who may build them."""
    out = []
    for p in rows_of(tables, PROJECTS):
        name = str(p.row["project"])
        left = left_by_name(p, tables.get("state_assets") or [])
        if left > 1e-9:
            out += [Plant(name, actor, Case(tables, p, actor, kind, year, policy, mw=left), True) for actor, kind in actors_of(tables, p)]
    return out


def _efficiency(tables: Tables, plant: Cells) -> object:
    """Efficiency of a generator, the mean of its series where it has one."""
    name = str(plant.row["name"])
    stated = [float(r[name]) for r in tables.get("generators-efficiency") or [] if not is_blank(r.get(name))]
    return sum(stated) / len(stated) if stated else plant.row.get("efficiency")


def _standing(tables: Tables, year: int, policy: str) -> list[Plant]:
    """Generators that stand or are being built, each with its owner."""
    kinds, projects = types(tables), {str(c.row["project"]): c for c in rows_of(tables, PROJECTS)}
    states = [(i, a) for i, a in enumerate(tables.get("state_assets") or [], start=1)]
    if not states:
        states = [(i, {"asset": g["name"], "component": "generators", "actor": g["owner"], "status": "running", "mw": g["p_nom"]})
                  for i, g in enumerate(tables.get("generators") or [], start=1) if not is_blank(g.get("owner")) and not is_blank(g.get("p_nom"))]
    series = tables.get("generators-p_max_pu") or []
    factors = {str(c.row.get("name")): c.optional("co2_emissions", 0.0) for c in rows_of(tables, "carriers")}
    out = []
    for i, a in states:
        if a["component"] != "generators" or a["status"] == "retired" or is_blank(a.get("actor")) or float(a["mw"]) <= 0:
            continue
        name = str(a["asset"])
        project = projects.get(name if is_blank(a.get("project")) else str(a["project"]))
        if project is not None:
            row = {k: project.row.get(k) for k in ("bus", "carrier", "availability", "availability_like", "variable_cost")} | {"built_from": project.row["project"]}
            row["co2"] = project.row["co2"] if project.has("co2") else factors.get(str(project.row.get("carrier")), 0.0)  # as the daily market has it
        else:
            plant = find(tables, "generators", "name", name, "state_assets")
            row = {"bus": plant.row.get("bus"), "carrier": plant.row.get("carrier"), "variable_cost": plant.row.get("marginal_cost")}
            row["co2"] = thermal_basis_factor(factors.get(str(plant.row.get("carrier")), 0.0), _efficiency(tables, plant), unit=f"Generator '{name}'")
            row |= {"availability_like": name} if any(name in r for r in series) else {"availability": plant.optional("p_max_pu", 1.0, 0)}
        running = a["status"] == "running"
        if not running and is_blank(a.get("online_year")):
            raise ExchangeError(f"state_assets, row {i}: online_year of {name} is blank")
        lead = 0 if running else max(int(float(a["online_year"])) - year, 0)
        case = Case(tables, Cells("state_assets", i, row | {"project": name, "lead_years": lead}), str(a["actor"]), kinds.get(str(a["actor"]), ""), year, policy, mw=float(a["mw"]))
        out.append(Plant(name, str(a["actor"]), case, False, running))
    return out


def plants_in(tables: Tables, year: int, policy: str = "") -> list[Plant]:
    """Everything a ppa of the year could be about."""
    return _new(tables, year, policy) + _standing(tables, year, policy)


def buyers_in(tables: Tables, year: int) -> list[str]:
    """The actors with an open site that has a demand."""
    with_use = {str(d["site"]) for d in tables.get("RAGNAROK_SimDemands") or []}
    return list(dict.fromkeys(str(s["actor"]) for i, s in enumerate(tables.get("RAGNAROK_SimSites") or [], start=1) if str(s["site"]) in with_use and is_open(s, i, year)))


Key = tuple[int, str, str, str]
Pairs = dict[Key, tuple[Cells, Plant, str]]


def _pairs(tables: Tables, year: int, plants: list[Plant], only: Iterable[str]) -> Pairs:
    kinds, buyers = types(tables), buyers_in(tables, year)
    standing = {p.name for p in plants if not p.new}
    out: Pairs = {}
    for offer in offers_in(tables, year, only):
        subjects = names(offer.row.get("subject"))
        known = {p.name for p in plants} | {str(p.case.project.row.get("built_from")) for p in plants}
        if lost := [s for s in subjects if s not in known and not _exists(tables, s)]:
            raise offer.stop(f"subject names {', '.join(lost)}, which is no project and no generator")
        for plant in plants:
            if plant.new and plant.name in standing:
                continue  # a part of it stands under the same name: a contract row could not tell the two apart
            if not is_named(offer.row.get("seller"), plant.seller, kinds) or (subjects and plant.name not in subjects and str(plant.case.project.row.get("built_from")) not in subjects):
                continue
            for buyer in buyers:
                if buyer != plant.seller and is_named(offer.row.get("buyer"), buyer, kinds):
                    out[offer.number, plant.name, plant.seller, buyer] = (offer, plant, buyer)
    return out


def offered_to(case: Case, only: Iterable[str]) -> list[str]:
    """The offers among ``only`` that are for a project and a buyer with use in the year of the decision, whatever their price."""
    return list(dict.fromkeys(str(o.row["offer"]) for o, _, _ in _pairs(case.tables, case.year, [Plant(case.name, case.actor, case, True)], only).values()))


def _exists(tables: Tables, name: str) -> bool:
    return any(str(r.get(k)) == name for sheet, k in ((PROJECTS, "project"), ("generators", "name")) for r in tables.get(sheet) or [])


def _checked(tables: Tables, year: int) -> None:
    check_inputs(tables, (OFFERS, "RAGNAROK_SimTariffs", "RAGNAROK_SimSites", "RAGNAROK_SimDemands", "RAGNAROK_SimCertificates"))


def ranges(tables: Tables, year: int, policy: str = "", *, only: Iterable[str] = (), others: Mapping[tuple[str, str], float] | None = None) -> list[Pair]:
    """The price range of every pair of a year on what the contracts in force leave, without signing any.

    Args:
        tables: The exchanged tables.
        year: Year of the decision.
        policy: The policy set the sellers decide under; blank = none.
        only: Names of offers; none = all.
        others: ``(plant, seller)`` -> the worth of its best other way of selling, where that is not the market (see :func:`.ranges.seller_lowest`).
    """
    _checked(tables, year)
    history, others = History(tables), others or {}
    return [judge(offer, plant, buyer, history, others.get((plant.name, plant.seller))) for offer, plant, buyer in _pairs(tables, year, plants_in(tables, year, policy), only).values()]


def match(tables: Tables, year: int, policy: str = "", *, only: Iterable[str] = (), others: Mapping[tuple[str, str], float] | None = None) -> Matches:
    """The contracts signed in a year. The arguments are those of :func:`ranges`.

    Raises:
        ExchangeError: ``ppa_price_rule`` is not stated, or a sheet is not right. What a single pair lacks is in :attr:`Matches.missing`.
    """
    _checked(tables, year)
    share = seller_share(tables, year)
    return _sign(_pairs(tables, year, plants_in(tables, year, policy), only), share, History(tables), dict(others or {}))


def match_projects(tables: Tables, year: int, wanted: list[tuple[Case, tuple[str, ...]]], history: History, others: Mapping[tuple[str, str], float]) -> Matches:
    """The contracts of projects that are not built, all of a year at once: no two of them get the same use of a buyer.

    Args:
        tables: The exchanged tables.
        year: Year of the decision.
        wanted: Each project as it would be built, with its size and policies, and the names of its offers.
        history: Of the same tables. What it knows of projects that sign is as before afterwards.
        others: As in :func:`match`.
    """
    pairs: Pairs = {}
    for case, only in wanted:
        pairs |= _pairs(tables, year, [Plant(case.name, case.actor, case, True)], only)
    before = dict(history.coming)
    try:
        return _sign(pairs, seller_share(tables, year), history, dict(others))
    finally:
        history.coming = before


def _sign(pairs: Pairs, share: float, history: History, others: dict[tuple[str, str], float]) -> Matches:
    """Sign the pair with the largest gain, judge the rest again on what it leaves, and so on."""
    own = {k: p.case.tables for k, (_, p, _) in pairs.items()}
    now = {k: judge(o, p, b, history, others.get((p.name, p.seller))) for k, (o, p, b) in pairs.items()}
    first, signed, added = list(now.values()), list[Signed](), list[Row]()
    while fits := [k for k, p in now.items() if p.fits]:
        best = max(fits, key=lambda k: now[k].gain)
        pair = now.pop(best)
        assert pair.lowest is not None and pair.highest is not None
        price = pair.lowest.price + share * (pair.highest.price - pair.lowest.price)
        row = {**pair.contract, "price": price}
        signed.append(Signed(row, pair))
        added.append(row)
        _, plant, seller, buyer = best
        sold = pairs[best][1]
        if sold.new:
            history.coming[plant] = (seller, sold.case.size, sold.case.start)
        for k in list(now):
            if k[1] == plant and k[2] != seller:
                del now[k]  # another actor can no longer build it
                continue
            offer, p, b = pairs[k]
            p = replace(p, case=replace(p.case, tables={**own[k], CONTRACTS: [*(own[k].get(CONTRACTS) or []), *added]}))
            pairs[k] = (offer, p, b)
            if k[1] == plant or k[3] == buyer:  # with a contract signed, the other way of the plant is the market for the rest
                now[k] = judge(offer, p, b, history, None if k[1] == plant else others.get((p.name, p.seller)))
    return Matches(signed, first)
