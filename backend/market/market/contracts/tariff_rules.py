r"""Supply tariffs that follow cost: the rule of a seller, the groups its users are in, and what was found for a year.

Algorithm:
    $$ p_{g,t} = p^{stated}_t + a_{g,y}, \qquad \text{at the end of the year}\quad k_{g,y}\,\hat P_u $$
    ASCII: price[g,t] = stated[t] + a[g,y];  capacity charge = k[g,y] * highest MW of the use in the year

    :math:`a`: addition of group :math:`g` in year :math:`y` (currency/MWh), :math:`k`: capacity price (currency/MW/yr), :math:`\hat P_u`: highest MW of a use :math:`u` at a site. Both are 0 until the
    first year of the run is over. How they are found: :mod:`..companies.market_ledger.supply_tariff`.
"""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
is_named = use("exchange.is_named")
number = use("exchange.number")
types = use("exchange.types")

RULES, GROUPS = "RAGNAROK_SimTariffRules", "RAGNAROK_SimTariffGroups"
PRICES, YEARS = "state_tariff_prices", "state_tariff_years"
BY = ("use", "voltage", "site", "actor", "type", "all")
#: What a word in ``costs`` stands for: reasons of the ledger. ``grid`` is no payment but the yearly cost of the grid. Any other word is a reason itself.
COSTS: dict[str, tuple[str, ...]] = {
    "purchases": ("energy", "constrained_on", "constrained_off"),
    "capacity": ("capacity", "reduction"),
    "contracts": ("ppa", "cfd", "take_or_pay", "carry_over", "resale", "shortfall", "replacement"),
    "certificates": ("certificates", "certificate_shortfall"),
    "charges": ("grid_charge", "other_charge"),
    "grid": (),
}


def words(value: Any) -> tuple[str, ...]:
    """The words of a cell with commas between."""
    return () if is_blank(value) else tuple(dict.fromkeys(w.strip() for w in str(value).split(",") if w.strip()))


def between(sheet: str, i: int, r: Row, column: str, most: float = 1.0, **more: Any) -> float:
    """A number of a cell from 0 to ``most``."""
    value = number(sheet, i, r, column, **more)
    if not 0 <= value <= most:
        raise ExchangeError(f"{sheet}, row {i}: {column} is {value:g}, not from 0 to {most:g}")
    return value


def of_policy(tables: Tables, sheet: str, policy: Any, key: str) -> dict[str, tuple[int, Row]]:
    """The rows of a sheet that hold with a policy set, by ``key``: a row that names the set stands before one that holds with every set."""
    out: dict[str, tuple[int, Row]] = {}
    for named in (False, True):
        for i, r in enumerate(tables.get(sheet) or [], start=1):
            if (not is_blank(r.get("policy"))) == named and (not named or str(r["policy"]) == str(policy)):
                out[str(r[key])] = (i, r)
    return out


class Users:
    """Where a use belongs, by its use, voltage, site, owner or type."""

    def __init__(self, tables: Tables) -> None:
        self._sites = {str(s["site"]): s for s in tables.get("RAGNAROK_SimSites") or []}
        self._uses = {str(d["demand"]): str(d.get("use")) for d in tables.get("RAGNAROK_SimDemands") or []}
        self._volts = {str(b["name"]): b.get("v_nom") for b in tables.get("buses") or []}
        self._kinds = types(tables)

    def actor(self, site: str) -> str:
        return str(self._sites[site]["actor"])

    def isin(self, by: str, value: Any, demand: str, site: str) -> bool:
        """Whether a use at a site is one of the ``value`` (names with commas between, or kV) of ``by``."""
        if by == "all":
            return True
        listed, actor = words(value), self.actor(site)
        if by == "voltage":
            volts = self._volts.get(str(self._sites[site]["bus"]))
            if is_blank(volts):
                raise ExchangeError(f"buses: v_nom of {self._sites[site]['bus']} is blank (kV), and a group goes by voltage")
            return any(abs(float(v) - float(volts)) < 1e-9 for v in listed)
        return {"use": self._uses[demand], "site": site, "actor": actor, "type": self._kinds.get(actor)}[by] in listed


def check_group(sheet: str, i: int, r: Row) -> None:
    """The columns ``by`` and ``value`` of a row that names a group of users."""
    if r.get("by") not in BY:
        raise ExchangeError(f"{sheet}, row {i}: by is {r.get('by')!r}, not one of {', '.join(BY)}")
    if r["by"] != "all" and not words(r.get("value")):
        raise ExchangeError(f"{sheet}, row {i}: value is blank, and the group goes by {r['by']}")
    if r["by"] == "voltage":
        for v in words(r["value"]):
            try:
                float(v)
            except ValueError:
                raise ExchangeError(f"{sheet}, row {i}: value {v!r} is no voltage in kV") from None


class Groups:
    """The groups of a seller's users. A seller without rows has one group, ``all``."""

    def __init__(self, tables: Tables) -> None:
        self.users = Users(tables)
        self._rows: dict[str, list[tuple[int, Row]]] = {}
        for i, r in enumerate(tables.get(GROUPS) or [], start=1):
            check_group(GROUPS, i, r)
            self._rows.setdefault(str(r["seller"]), []).append((i, r))

    def of(self, seller: str, demand: str, site: str) -> str:
        """The one group of a use; none or two stop the calculation."""
        if seller not in self._rows:
            return "all"
        found = [(i, r) for i, r in self._rows[seller] if self.users.isin(r["by"], r.get("value"), demand, site)]
        if len({r["group"] for _, r in found}) != 1:
            what = f"is in {', '.join(str(r['group']) for _, r in found)}" if found else "is in no group"
            raise ExchangeError(f"{GROUPS}: {demand} at {site} {what} of {seller}. Every use a tariff serves has one group")
        return str(found[0][1]["group"])

    def weight(self, seller: str, group: str) -> float:
        """How much of the cost a MWh or MW of the group carries beside those of others."""
        rows = [(i, r) for i, r in self._rows.get(seller, []) if str(r["group"]) == group]
        values = {number(GROUPS, i, r, "weight") for i, r in rows}
        if len(values) > 1:
            raise ExchangeError(f"{GROUPS}, row {rows[-1][0]}: {group} of {seller} has two weights")
        return values.pop() if values else 1.0


class Found:
    """What was found for a seller and a group: the latest year that has come. ``(0, 0)`` before."""

    def __init__(self, tables: Tables) -> None:
        self._rows = tables.get(PRICES) or []
        self._groups = Groups(tables) if self._rows else None
        self._kinds = types(tables)

    def __bool__(self) -> bool:
        return bool(self._rows)

    def of(self, seller: str, demand: str, site: str, year: int) -> tuple[float, float]:
        """Addition to the stated price (currency/MWh) and capacity price (currency/MW/yr) of a use in a year."""
        if self._groups is None:
            return 0.0, 0.0
        rows = [r for r in self._rows if int(r["year"]) <= year and is_named(seller, str(r["seller"]), self._kinds)]
        sellers = {str(r["seller"]) for r in rows}
        if len(sellers) > 1:
            raise ExchangeError(f"{PRICES}: {', '.join(sorted(sellers))} are all {seller}, so the tariff of {demand} is not known")
        if not rows:
            return 0.0, 0.0
        group = self._groups.of(sellers.pop(), demand, site)
        mine = [r for r in rows if str(r["group"]) == group]
        if not mine:
            return 0.0, 0.0
        last = max(mine, key=lambda r: int(r["year"]))
        return float(last["adder"]), float(last["capacity_price"])


def lacking(tables: Tables, policy: Any) -> tuple[list[str], list[str]]:
    """What the rules miss, and remarks on them."""
    out: list[str] = []
    notes: list[str] = []
    for seller, (i, r) in of_policy(tables, RULES, policy, "seller").items():
        try:
            costs = words(r.get("costs"))
            if not costs:
                raise ExchangeError(f"{RULES}, row {i}: costs is blank: name what the tariff has to cover ({', '.join(COSTS)}, or reasons of the ledger)")
            if own := [c for c in costs if c not in COSTS]:
                notes.append(f"{RULES}, row {i}: {', '.join(own)} in costs: no group of costs, so read as a reason of the ledger")
            if "grid" in costs:
                if not words(r.get("line_owners")):
                    raise ExchangeError(f"{RULES}, row {i}: line_owners is blank, and costs names grid")
                if not tables.get("RAGNAROK_SimGridFinance"):
                    raise ExchangeError(f"{RULES}, row {i}: costs names grid, and RAGNAROK_SimGridFinance has no rows, so its yearly cost is not known")
            number(RULES, i, r, "margin")
            between(RULES, i, r, "energy_share")
            between(RULES, i, r, "follow")
            if not is_blank(r.get("recover_years")) and (number(RULES, i, r, "recover_years") < 1 or number(RULES, i, r, "recover_years") % 1):
                raise ExchangeError(f"{RULES}, row {i}: recover_years is {r['recover_years']}, not a whole number from 1 up; blank = not recovered")
            if is_blank(r.get("recover_years")):
                notes.append(f"{RULES}, row {i}: recover_years is blank, so what a year's income of {seller} falls short of its costs is not in the tariff of any later year")
            if not is_blank(r.get("most_change")) and number(RULES, i, r, "most_change") < 0:
                raise ExchangeError(f"{RULES}, row {i}: most_change is below 0")
            groups = Groups(tables)
            for c in tables.get("RAGNAROK_SimContracts") or []:
                if c.get("kind") != "tariff" or not is_named(c.get("seller"), seller, types(tables)):
                    continue
                for d in tables.get("RAGNAROK_SimDemands") or []:
                    site = str(d.get("site"))
                    if is_named(c.get("buyer"), groups.users.actor(site), types(tables)) and c.get("subject") in (None, "", d["demand"]):
                        groups.weight(seller, groups.of(seller, str(d["demand"]), site))
        except (ExchangeError, KeyError) as exc:
            out.append(str(exc) if isinstance(exc, ExchangeError) else f"{RULES}, row {i}: {exc} is not in RAGNAROK_SimSites")
    return out, notes
