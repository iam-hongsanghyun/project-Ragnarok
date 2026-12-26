"""Who signs the ppas of the projects that apply for them.

One function answers both questions. Asked for one project alone it is the first look that a company is shown: what the project could sign if no other project of the
year wanted the same buyers. Asked for all that were selected it is the answer that counts: the pair with the largest gain signs first, and the others get what is left
(:mod:`backend.market.market.contracts.market_contracts.matching`), so no use of a buyer is sold twice. Contracts that are in force come before any new one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from backend.app.hook_registry.table import use
from backend.app.exchange import Row
from backend.market.market.contracts.market_contracts import Pair
from backend.market.market.companies.project_finance.inputs import Case
from backend.market.market.companies.project_finance.outlook import History

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
names_in = use("exchange.names_in")
match_projects = use("market_contracts.match_projects")
ASSETS = use("project_finance.ASSETS")
policy_rows = use("project_finance.policy_rows")

PPA = "ppa"


@dataclass(frozen=True)
class Want:
    """A project that would sell under a ppa, with its size and the policies of its combination."""

    case: Case
    #: Worth of the equity on the start-up day in the best way to sell without a ppa (currency/MW).
    other: float


@dataclass(frozen=True)
class Match:
    """What was found for one project: the seller's lowest and the buyer's highest price (currency/MWh), and the contracts; none: ``why``."""

    lowest: float | None = None
    highest: float | None = None
    #: Rows of ``RAGNAROK_SimContracts`` with their prices.
    contracts: tuple[Row, ...] = ()
    why: str | None = None
    mw: float = 0.0  # largest MW taken
    mwh: float = 0.0  # energy taken in the first year
    #: The place of each contract among all that were signed together. An earlier one takes its output and use first.
    places: tuple[int, ...] = ()
    price: float | None = None  # mean of the contracts by energy (currency/MWh)

    def cells(self) -> Row:
        """The contracts as columns of a result table."""
        if not self.contracts:
            return {}
        return {"buyer": ", ".join(dict.fromkeys(str(c["buyer"]) for c in self.contracts)), "contract_price": self.price,
                "contract_mw": self.mw, "contract_mwh": self.mwh}


#: ``matcher(wants, history, date) -> [Match]``, one for each, all at once. ``history`` has the tables before any new contract.
Matcher = Callable[[list[Want], History, str], list[Match]]


def stands(case: Case) -> bool:
    return any(case.name in (str(a["asset"]), str(a.get("project"))) and a["status"] != "retired" for a in case.tables.get(ASSETS) or [])


def _why(mine: list[Pair]) -> str:
    """Why a project signed nothing."""
    if not mine:
        return f"{PPA}: no offer is for this project and a buyer with use in this year"
    if any(p.fits for p in mine):
        return f"{PPA}: projects with a larger gain signed first, and their contracts take the use of the buyers"
    said = [p.why or (f"the lowest price of the seller, {p.lowest.price:.6g}, is above the highest of {p.buyer}, {p.highest.price:.6g}" if p.lowest and p.highest else "") for p in mine]
    return f"{PPA}: {'; '.join(dict.fromkeys(filter(None, said)))}"


def find_partners(wants: list[Want], history: History, date: str) -> list[Match]:
    """The ppas of projects that are not built, all at once.

    Raises:
        ExchangeError: an input that a pair needs is missing, so it is not known who would sign.
    """
    if not wants:
        return []
    tables, year = history.tables, wants[0].case.year
    free = [w for w in wants if not stands(w.case)]
    asked = [(w.case, names_in(policy_rows(w.case)[PPA].row["value"])) for w in free]
    found = match_projects(tables, year, asked, history, {(w.case.name, w.case.actor): w.other for w in free})
    if found.missing:
        raise ExchangeError(found.missing[0])
    out = []
    for w in wants:
        if stands(w.case):
            out.append(Match(why=f"{PPA}: a part of {w.case.name} stands already, and a contract could not tell the two apart"))
            continue
        me = (w.case.name, w.case.actor)
        mine = [p for p in found.pairs if (p.plant, p.seller) == me]
        signed = [(i, s) for i, s in enumerate(found.signed) if (s.pair.plant, s.pair.seller) == me]
        if not signed:
            near = max((p for p in mine if p.lowest and p.highest), key=lambda p: p.gain, default=None)
            out.append(Match(near.lowest.price if near and near.lowest else None, near.highest.price if near and near.highest else None, why=_why(mine)))
            continue
        first, mwh = signed[0][1].pair, sum(s.pair.mwh for _, s in signed)
        assert first.lowest is not None and first.highest is not None
        out.append(Match(first.lowest.price, first.highest.price, tuple(s.contract for _, s in signed), mw=sum(s.pair.mw for _, s in signed), mwh=mwh,
                         places=tuple(i for i, _ in signed), price=sum(float(s.contract["price"]) * s.pair.mwh for _, s in signed) / mwh))
    return out


def with_plants(contracts: list[Row], assets: list[Row], stated: set[str]) -> list[Row]:
    """The contracts without those the run signed for a project that is not built, or no longer stands. ``stated``: the names the user gave, which stay as they are."""
    there = {str(a[k]) for a in assets for k in ("asset", "project") if a["status"] != "retired" and not is_blank(a.get(k))}
    return [c for c in contracts if c["kind"] != PPA or str(c["contract"]) in stated or is_blank(c.get("subject")) or str(c["subject"]) in there]


__all__ = ["PPA", "Match", "Matcher", "Want", "find_partners", "with_plants"]
