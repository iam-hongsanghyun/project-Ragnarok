"""Settlement and the accounts of the actors.

``run(tables, step)`` is one call: a day (stage ``ST``) from its ``dispatch`` and ``prices``, or the end of a year (the year's ``LT``
step). It returns ``ledger``, ``state_accounts`` and ``state_balances``; ``state_contract_periods`` where a ppa has a settlement
period (:mod:`.periods`), and the three states of certificates where the project has them (:mod:`.certificates`). Where a tariff follows cost the sums of the year and the tariff of the next one come with them (:mod:`.supply_tariff`), and refunds are paid (:mod:`.refunds`). Every payment has a payer and a receiver, so all payments sum
to 0; ``outside`` stands for whoever is not in the model.
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from . import daily, refunds, supply_tariff, yearly
from .book import Book, accounts_after
from .year_sums import MONEY, money_after, wanted

ExchangeError = use("exchange.ExchangeError")
runs_in = use("exchange.runs_in")
step_year = use("exchange.step_year")


def run(tables: Tables, step: Row) -> Tables:
    """Settle one day or close one year (see the module text)."""
    if step["stage"] == "ST":
        out = daily.settle(tables, step)
        return out | _refund(tables, step, out) if wanted(tables) else out
    if step["stage"] == "LT":
        out = yearly.close(tables, step)
        # Without ST nobody knows what was used or earned, so no tariff follows cost and nothing is refunded.
        return out | _follow_up(tables | out, step, out["ledger"]) if wanted(tables) and runs_in(step, "ST") else out
    raise ExchangeError(f"step {step['step']}: the ledger settles a day (ST) or a year (LT), not {step['stage']}")


def _refund(tables: Tables, step: Row, out: Tables) -> Tables:
    """The refunds of a day, and the sums of the year with it."""
    year, book = step_year(step), Book(str(step["start"])[:10])
    states = refunds.day(tables, out, book, year)
    more = book.rows()
    ledger = out["ledger"] + more
    return {"ledger": ledger, "state_accounts": accounts_after(tables | out, more), MONEY: money_after(tables, year, ledger), **states}


def _follow_up(tables: Tables, step: Row, ledger: list[Row]) -> Tables:
    """What only the whole ledger of a year can tell: grid fees, capacity charges, refunds and the tariffs of the next year."""
    year, policy = step_year(step), step.get("policy")
    book = Book(f"{year:04d}")
    grid = supply_tariff.fees(tables, book, money_after(tables, year, ledger), year, policy)
    charges = supply_tariff.capacity_charges(tables, book, year)
    back = refunds.close(tables, book, money_after(tables, year, ledger + book.rows()), charges, year, policy)
    more = book.rows()
    money = money_after(tables, year, ledger + more)
    return {"ledger": ledger + more, "state_accounts": accounts_after(tables, more), MONEY: money, **back, **supply_tariff.next_year(tables, money, grid, year, policy)}
