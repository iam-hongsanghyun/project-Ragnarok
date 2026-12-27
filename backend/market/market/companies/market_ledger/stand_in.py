r"""The end of a year whose days are not run: what is taken from the year that stands for it, and what is its own.

What the days of year :math:`L` paid is booked in year :math:`y` month by month, unchanged. What goes on from year to year is worked out for :math:`y` itself, from the
quantities of :math:`L` and with the terms and the balances of :math:`y`, so nothing is counted twice and no balance stands still:

* a settlement period of a ppa: the energy of the same period of :math:`L`, charged with the credit that :math:`y` begins with;
* a ppa settled hour by hour: the payments of :math:`L`, but no more energy is made up than was paid for before;
* carbon that is a payment of its own: what the days of :math:`L` paid and what the end of :math:`L` gave back or sold, once more. Emissions, output and the prices of the days
  are those of :math:`L`, so its terms go with them; where the carbon rows of :math:`y` are others, a remark says so;
* a tariff that follows cost: what was used in :math:`L`, at the tariff that was found for :math:`y`. The days of :math:`L` hold the addition of :math:`L`, so the difference is paid;
  the capacity part, the grid fee, the deficit and the tariff of the next year are worked out from the sums of :math:`y` as in every year;
* refunds: those that the days of :math:`L` paid are of the year before :math:`L` and are left out. What :math:`y-1` left is paid, on the use of the whole year at once;
* obligations and certificates: the energy counted and the certificates issued in :math:`L` as of :math:`y`, served and cleared with the share, the penalties and the bank of :math:`y`.

Algorithm:
    $$ S_{c,p}^{y} = S_{c,p}^{L},\quad K_{c,p} = K_{c,p-1} + X_{c,p} - Y_{c,p}; \qquad Y_c^{y} = \min(Y_c^{L},\, K_c + X_c^{L}); \qquad B_{o,a}^{y} = B_{o,a}^{L},\quad I_k^{y} = I_k^{L}; \qquad T_u^{y} = T_u^{L} + M_u^{L}\,(a_{g,y} - a_{g,L}) $$
    ASCII: S[c,p] of y = S[c,p] of L, K' = K + X - Y;  hour by hour: Y[y] = min(Y[L], K + X[L]);  B[o,a] and I[k] of y = those of L;  T[u] of y = T[u] of L + M[u]*(a[g,y] - a[g,L])

    S: sums of a period (MWh, currency), K: energy paid for and not taken (MWh), X, Y: energy paid for and not taken, and made up (MWh), B: energy an obligation counts (MWh), I: certificates issued, T: bill of a use (currency), M: its energy (MWh),
    a: addition to the stated tariff of its group (currency/MWh)
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from . import refunds
from .allowances import REASONS as CARBON
from .book import Book, accounts_after
from .contracts import Contract
from .periods import STATE as PERIODS
from .periods import Periods, sums_of
from .year_sums import USE, wanted

is_blank = use("exchange.is_blank")
BLOCK = use("carbon.BLOCK")
obligations = use("support.obligations")
used = use("support.used")
acting = use("support.acting")
entries = use("support.entries")
holds_in = use("support.holds_in")
SHARES = use("contracts_market.SHARES")
STATE = use("contracts_market.STATE")
Found = use("contracts_market.Found")
Users = use("contracts_market.Users")
TARIFFS = use("contracts_market.SHEET")

#: What the clock hands over of the year that stands for another: its states as they were before it was closed, under these names with :data:`OF` before them.
KEPT = (PERIODS, "state_obligations", "state_certificates", USE)
OF = "like_"
#: States that a year which is not run has from :func:`begin`, besides those that its close works out.
TAKEN = (USE, STATE, SHARES)
#: Digits of a day. A payment with a shorter time is that of a period, which is charged anew.
_DAY = 10


def of_days(ledger: list[Row]) -> list[Row]:
    """The payments of a day that belong to the day itself, not to a settlement period that ended before it, nor to the refunds of an earlier year."""
    return [r for r in ledger if len(str(r["time"])) >= _DAY and r["reason"] != "refund"]


def of_close(ledger: list[Row]) -> list[Row]:
    """The payments of the end of a year that settle what its days began and that no state carries on: the carbon of the year."""
    return [dict(r) for r in ledger if r["reason"] in CARBON]


def handed_over(tables: Tables) -> Tables:
    """The states of a year before it is closed, as :func:`begin` reads them for a year it stands for."""
    return {OF + n: [dict(r) for r in tables.get(n) or []] for n in KEPT}


def begin(tables: Tables, year: int, like: int) -> tuple[list[Row], Tables]:
    """The payments of the days of ``like`` as those of ``year``, and the tables with the states as they are after them.

    ``ledger`` holds them by month, and those of :func:`of_close` by year. They reach the accounts month by month, not day by day, so a debt within a month is not seen.
    """
    rows, periods = _made_up(tables)
    out: list[Row] = []
    accounts = tables.get("state_accounts") or []
    for month in sorted({str(r["time"])[5:7] for r in rows}, key=lambda m: m or "13"):
        mine = [r | {"time": f"{year:04d}-{month}" if month else f"{year:04d}"} for r in rows if str(r["time"])[5:7] == month]
        accounts = accounts_after(tables | {"state_accounts": accounts}, mine)
        out += mine
    found: Tables = {}
    if wanted(tables):
        more, found = _use(tables | {"state_accounts": accounts}, year, like)
        accounts = accounts_after(tables | {"state_accounts": accounts}, more)
        out += more
    shift = year - like
    owed = [r | {"year": year} for r in tables.get(f"{OF}state_obligations") or [] if int(r["year"]) == like]
    issued = [r | {"issued": year, "until": int(r["until"]) + shift} for r in tables.get(f"{OF}state_certificates") or [] if int(r["issued"]) == like]
    return out, tables | found | {
        "state_accounts": [dict(r) for r in accounts], PERIODS: periods, "state_obligations": owed,
        "state_certificates": [*(tables.get("state_certificates") or []), *issued],
    }


def _use(tables: Tables, year: int, like: int) -> tuple[list[Row], Tables]:
    """What the uses of ``like`` pay more or less at the tariffs found for ``year``, the refunds that the year before left, and the states with both."""
    book, found, users = Book(f"{year:04d}"), Found(tables), Users(tables)
    uses = [dict(r) | {"year": year} for r in tables.get(OF + USE) or [] if int(r["year"]) == like]
    for u in uses:
        if not u.get("contract"):
            continue
        now, then = (found.of(str(u["seller"]), str(u["demand"]), str(u["site"]), y)[0] for y in (year, like))
        more = float(u["mwh"]) * (now - then)
        if more:
            book.pay(users.actor(str(u["site"])), str(u["seller"]), "tariff", str(u["contract"]), more, 0.0)
            u["bill"] = float(u["bill"]) + more
    states = {USE: uses} | refunds.day(tables | {USE: []}, {USE: uses}, book, year)
    return book.rows(), states


def _stated_otherwise(tables: Tables, year: int, like: int) -> list[str]:
    """The tariffs whose stated price is another one in the two years or in those after them."""
    def held(r: Row, y: int) -> bool:
        return (is_blank(r.get("from_year")) or float(r["from_year"]) <= y) and (is_blank(r.get("to_year")) or y <= float(r["to_year"]))

    return list(dict.fromkeys(str(r["contract"]) for r in tables.get(TARIFFS) or [] if any(held(r, year + k) != held(r, like + k) for k in (0, 1))))


def _made_up(tables: Tables) -> tuple[list[Row], list[Row]]:
    """The payments of the days with no more energy made up than was paid for, and the open periods with the credit that is left. For contracts settled hour by hour."""
    ledger, periods = tables.get("ledger") or [], [dict(r) for r in tables.get(PERIODS) or []]
    share: dict[str, float] = {}
    for r in periods:
        paid, made = (sum(float(x["quantity"]) for x in ledger if x["reason"] == reason and x["subject"] == r["contract"]) for reason in ("take_or_pay", "carry_over"))
        if made <= 0 and (paid <= 0 or _untaken(tables, str(r["contract"])) != "carry_over"):
            continue
        used_up = min(made, float(r["credit"]) + paid)
        share[r["contract"]] = used_up / made if made else 1.0
        r["credit"] = float(r["credit"]) + paid - used_up
    cut = [r | {k: r[k] * share[r["subject"]] for k in ("amount", "quantity")} if r["reason"] == "carry_over" and r["subject"] in share else r for r in ledger]
    return [r for r in cut if r["amount"]], periods


def _untaken(tables: Tables, contract: str) -> object:
    return next((c.get("untaken") for c in tables.get("RAGNAROK_SimContracts") or [] if str(c["contract"]) == contract), None)


def add_periods(tables: Tables, periods: Periods, contracts: list[Contract], year: int) -> None:
    """The settlement periods of the year that stands for this one, in their order, each with the contract as it is now. A contract that is not in force has none."""
    mine = {c.name: c for c in contracts if c.terms.periodic and c.terms.settlement != "hour"}
    for r in sorted(tables.get(OF + PERIODS) or [], key=lambda r: str(r["period"])):
        if (c := mine.get(r["contract"])) is not None:
            periods.add(c, f"{year:04d}{str(r['period'])[4:]}", sums_of(r))


def remarks(tables: Tables, year: int, like: int, policy: object = None) -> list[str]:
    """What the year that stands for another does not know of it, besides its plants and contracts."""
    rows = [] if is_blank(policy) else [(i, r) for i, r in acting(tables, policy) if entries()[str(r["instrument"])]["block"] == BLOCK]
    odd = [str(i) for i, r in rows if holds_in(i, r, year) != holds_in(i, r, like)]
    said = [(f"{year}: a tonne of CO2 costs what it did in {like}, because the prices and the output of its days go with that; row {', '.join(odd)} of the policies would "
            "change it")] if odd else []
    if other := _stated_otherwise(tables, year, like):
        said.append(f"{year}: {', '.join(other)} states other prices than in {like}, and its use is paid at those of {like}, with what the tariff rule adds for {year}")
    if not used(tables):
        return said
    then = {o.name for o in obligations(tables, like)}
    new = list(dict.fromkeys(o.name for o in obligations(tables, year) if o.name not in then))
    out = [*said, f"{year}: obligations count the energy and the certificates of {like}, with the share, the penalty and the certificates left over of their own year"]
    return out + ([f"{year}: {', '.join(new)} did not hold in {like}, so its energy was not counted and nothing is owed under it"] if new else [])


__all__ = ["KEPT", "OF", "TAKEN", "add_periods", "begin", "handed_over", "of_close", "of_days", "remarks"]
