"""Refunds to consumers: what the user states, and what a refund is worth to a consumer that decides.

Two kinds are kept apart, because only one of them changes what a further MWh costs. Per MWh (``mwh``), and as a share of the bill of the same year (``bill`` paid at
``year_end``), a refund lowers the price at the margin. Per customer, per site, or by the bill of a year that is over, it is a lump sum: it does not depend on what is used now.
"""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .tariff_rules import Found, Users, between, check_group, of_policy, words

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
number = use("exchange.number")

RULES, STATE, SHARES = "RAGNAROK_SimRefunds", "state_refunds", "state_refund_shares"
WAYS, WHEN = ("customer", "site", "mwh", "bill"), ("year_end", "next_year")


def at_margin(way: Any, pay: Any) -> bool:
    """Whether a refund changes what a further MWh costs."""
    return way == "mwh" or (way == "bill" and pay == "year_end")


def refunds(tables: Tables, year: int, policy: Any) -> list[tuple[int, Row]]:
    """The refunds of the incomes of a year, in the order of the sheet."""
    return sorted((i, r) for i, r in of_policy(tables, RULES, policy, "refund").values()
                  if number(RULES, i, r, "from_year", blank=year) <= year <= number(RULES, i, r, "to_year", blank=year))


def check(tables: Tables, i: int, r: Row) -> None:
    """Whether a row says all that is needed."""
    check_group(RULES, i, r)
    for column, known in (("way", WAYS), ("pay", WHEN)):
        if r.get(column) not in known:
            raise ExchangeError(f"{RULES}, row {i}: {column} is {r.get(column)!r}, not one of {', '.join(known)}")
    if is_blank(r.get("share")) == is_blank(r.get("amount")):
        raise ExchangeError(f"{RULES}, row {i}: state share (of the incomes) or amount (currency a year), one of the two")
    if not is_blank(r.get("share")):
        between(RULES, i, r, "share")
    elif number(RULES, i, r, "amount") < 0:
        raise ExchangeError(f"{RULES}, row {i}: amount is below 0")
    if not words(r.get("incomes")) and (is_blank(r.get("rest_payer")) or is_blank(r.get("amount"))):
        raise ExchangeError(f"{RULES}, row {i}: incomes is blank: name the reasons of the ledger under which {r.get('payer')} gets the money, or an amount with a rest_payer")
    if r["way"] == "customer":
        for n, s in enumerate(tables.get("RAGNAROK_SimSites") or [], start=1):
            number("RAGNAROK_SimSites", n, s, "customers", why=f"{r['refund']} of {RULES} is paid per customer; 0 = none")


def lacking(tables: Tables, policy: Any) -> list[str]:
    """What the refunds miss."""
    out = []
    for i, r in of_policy(tables, RULES, policy, "refund").values():
        try:
            check(tables, i, r)
            users = Users(tables)
            for d in tables.get("RAGNAROK_SimDemands") or []:
                users.isin(r["by"], r.get("value"), str(d["demand"]), str(d["site"]))
        except (ExchangeError, KeyError) as exc:
            out.append(str(exc) if isinstance(exc, ExchangeError) else f"{RULES}, row {i}: {exc} is not in RAGNAROK_SimSites")
    return out


class Worth:
    """What the refunds found last are worth to a use: per MWh at the margin."""

    def __init__(self, tables: Tables) -> None:
        self._rows = [r for r in tables.get(STATE) or [] if at_margin(r["way"], r["pay"])]
        self._users, self._found = Users(tables), Found(tables)

    def __bool__(self) -> bool:
        return bool(self._rows)

    def per_mwh(self, demand: str, site: str, year: int, price: Any) -> Any:
        """Currency/MWh in a year, for a use that pays ``price`` (a number or one by hour). Taken from the newest incomes before that year, as long as the refund goes on."""
        out: Any = 0.0
        newest: dict[str, Row] = {}
        for r in self._rows:
            if int(r["year"]) < year and int(r["year"]) >= int(newest.get(str(r["refund"]), r)["year"]):
                newest[str(r["refund"])] = r
        for r in newest.values():
            last = None if is_blank(r.get("to_year")) else int(r["to_year"]) + (r["pay"] == "next_year")
            if (last is None or year <= last) and self._users.isin(r["by"], r.get("value"), demand, site):
                out = out + float(r["rate"]) * (price if r["way"] == "bill" else 1.0)
        return out
