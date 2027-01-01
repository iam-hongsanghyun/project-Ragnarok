r"""Handing incomes back to consumers: per customer, per site, per MWh or by the bill.

Algorithm:
    $$ W = \begin{cases}\theta\,I\\ A\end{cases}, \qquad F = \min(W, I - \text{what refunds before it took}), \qquad H = W - F \text{ if somebody pays the rest, else } 0, \qquad
       x_u = (F + H)\,\frac{b_u}{\sum_v b_v} $$
    ASCII: W = share*I or the stated amount;  F = min(W, what is left of I);  H = W - F with a rest_payer, else 0;  x[u] = (F+H) * b[u] / sum(b)

    :math:`I`: incomes of the payer in the year under the stated reasons, less what it paid under them (currency), :math:`b_u`: customers, sites, MWh bought or bill (currency) of a use :math:`u` in the group,
    :math:`x_u`: its refund (currency). By the bill nobody gets more than its bill.

``year_end`` pays when the year closes. ``next_year`` keeps the money for the year after: a lump sum on its first simulated day, and per MWh at the rate :math:`(F+H)/\sum b` on every MWh bought
until the money is used up; what is not used stays with the payer. MWh under a ppa get no refund, they were not bought under a tariff or in the market.
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.market.contracts.tariff_rules import Users

from .book import Book
from .year_sums import USE, received

is_blank = use("exchange.is_blank")
number = use("exchange.number")
RULES = use("contracts_market.refund_rules_RULES")
SHARES = use("contracts_market.SHARES")
STATE = use("contracts_market.STATE")
check = use("contracts_market.check")
refunds = use("contracts_market.refunds")
words = use("contracts_market.words")

_UNIT = {"customer": "customers", "site": "sites", "mwh": "MWh", "bill": "-"}


def _pay(book: Book, r: Row, actor: str, amount: float, quantity: float) -> None:
    """One refund, from the payer and whoever pays the rest, in the proportion of what they put in."""
    whole = float(r["fund"]) + float(r["rest"])
    for who, part in ((r["payer"], float(r["fund"])), (r.get("rest_payer"), float(r["rest"]))):
        if part > 0:
            book.pay(str(who), actor, "refund", str(r["refund"]), amount * part / whole, quantity * part / whole, _UNIT[str(r["way"])])


def _bases(tables: Tables, users: Users, r: Row, charges: dict[tuple[str, str, str], float]) -> dict[str, float]:
    """Site -> what the refund is divided by."""
    sites = {str(s["site"]): (i, s) for i, s in enumerate(tables.get("RAGNAROK_SimSites") or [], start=1)}
    out: dict[str, float] = {}
    for u in tables.get(USE) or []:
        site, demand = str(u["site"]), str(u["demand"])
        if not users.isin(r["by"], r.get("value"), demand, site):
            continue
        if r["way"] == "mwh":
            out[site] = out.get(site, 0.0) + float(u["mwh"])
        elif r["way"] == "bill":
            out[site] = out.get(site, 0.0) + float(u["bill"]) + charges.get((str(u.get("contract")), demand, site), 0.0)
        else:
            out[site] = 1.0 if r["way"] == "site" else number("RAGNAROK_SimSites", sites[site][0], sites[site][1], "customers")
    return {s: b for s, b in out.items() if b > 0}


def close(tables: Tables, book: Book, money: list[Row], charges: dict[tuple[str, str, str], float], year: int, policy: object) -> Tables:
    """The refunds of the incomes of a year: those paid now, and those kept for the next one."""
    rows = [dict(r) for r in tables.get(STATE) or [] if int(r["year"]) != year]
    shares = [dict(r) for r in tables.get(SHARES) or [] if int(r["year"]) != year]
    users, taken = Users(tables), {}
    for i, r in refunds(tables, year, policy):
        check(tables, i, r)
        payer, reasons, left = str(r["payer"]), words(r.get("incomes")), {}
        came = {x: max(received(money, payer, [x]), 0.0) for x in reasons}
        for x in reasons:
            left[x] = max(came[x] - taken.get((payer, x), 0.0), 0.0)
        want = number(RULES, i, r, "share") * sum(came.values()) if is_blank(r.get("amount")) else number(RULES, i, r, "amount")
        bases = _bases(tables, users, r, charges)
        whole = sum(bases.values())
        notes = []
        if reasons and not any(came.values()):
            notes.append(f"{r['refund']}: {payer} received nothing under {', '.join(reasons)} in {year}")
        if not bases and want > 0:
            want, _ = 0.0, notes.append(f"{r['refund']}: nobody of its group bought anything in {year}, so nothing is refunded")
        if r["way"] == "bill" and want > whole:
            want, _ = whole, notes.append(f"{r['refund']}: the bills of {year} are {whole:g}, and no more than that is refunded")
        fund = min(want, sum(left.values()))
        rest = 0.0 if is_blank(r.get("rest_payer")) else want - fund
        if want - fund - rest > 1e-9 * max(want, 1.0):
            notes.append(f"{r['refund']}: {want:g} was to be refunded for {year}, {payer} had {fund:g} left of {', '.join(reasons)}, and no rest_payer is named")
        for x in reasons:
            taken[payer, x] = taken.get((payer, x), 0.0) + (fund * left[x] / sum(left.values()) if sum(left.values()) else 0.0)
        one = {"year": year, "refund": str(r["refund"]), "payer": payer, "income": sum(came.values()), "fund": fund, "rest_payer": r.get("rest_payer"), "rest": rest, "way": r["way"], "pay": r["pay"],
               "by": r["by"], "value": r.get("value"), "to_year": r.get("to_year"), "base": whole, "rate": (fund + rest) / whole if whole else 0.0, "paid": 0.0, "note": "; ".join(notes) or None}
        for site, b in bases.items():
            amount, now = one["rate"] * b, r["pay"] == "year_end"
            if now:
                _pay(book, one, users.actor(site), amount, b)
                one["paid"] += amount
            if r["way"] != "mwh" or now:
                shares.append({"year": year, "refund": one["refund"], "site": site, "actor": users.actor(site), "base": b, "amount": amount, "paid": now})
        rows.append(one)
    return {STATE: rows, SHARES: shares}


def day(before: Tables, after: Tables, book: Book, year: int) -> Tables:
    """What a day pays of the refunds that the year before left: the lump sums once, and the rate on the MWh of the day."""
    rows = [dict(r) for r in before.get(STATE) or []]
    shares = [dict(r) for r in before.get(SHARES) or []]
    due = {str(r["refund"]): r for r in rows if int(r["year"]) == year - 1 and r["pay"] == "next_year"}
    if not due:
        return {}
    users = Users(before)
    for s in shares:
        r = due.get(str(s["refund"]))
        if r is not None and int(s["year"]) == year - 1 and not s["paid"]:
            _pay(book, r, str(s["actor"]), float(s["amount"]), float(s["base"]))
            r["paid"], s["paid"] = float(r["paid"]) + float(s["amount"]), True
    old = {(u["seller"], u.get("contract"), u["demand"], u["site"]): float(u["mwh"]) for u in before.get(USE) or [] if int(u["year"]) == year}
    for r in (r for r in due.values() if r["way"] == "mwh"):
        used: dict[str, float] = {}
        for u in after[USE]:
            if users.isin(r["by"], r.get("value"), str(u["demand"]), str(u["site"])):
                mwh = float(u["mwh"]) - old.get((u["seller"], u.get("contract"), u["demand"], u["site"]), 0.0)
                used[users.actor(str(u["site"]))] = used.get(users.actor(str(u["site"])), 0.0) + mwh
        whole, left = sum(used.values()), float(r["fund"]) + float(r["rest"]) - float(r["paid"])
        cut = min(1.0, left / (float(r["rate"]) * whole)) if whole > 0 and float(r["rate"]) > 0 else 0.0
        for actor, mwh in used.items():
            if cut > 0:
                _pay(book, r, actor, mwh * cut * float(r["rate"]), mwh * cut)
        r["paid"] = float(r["paid"]) + whole * cut * float(r["rate"])
    return {STATE: rows, SHARES: shares}
