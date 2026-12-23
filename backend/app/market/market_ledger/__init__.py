"""Settlement and the accounts of the actors.

``run(tables, step)`` is one call: a day (stage ``ST``) from its ``dispatch`` and ``prices``, or the end of a year (the year's ``LT``
step). It returns ``ledger``, ``state_accounts`` and ``state_balances``; ``state_contract_periods`` where a ppa has a settlement
period (:mod:`.periods`), and the three states of certificates where the project has them (:mod:`.certificates`). Every payment has a payer and a receiver, so all payments sum
to 0; ``outside`` stands for whoever is not in the model.
"""

from __future__ import annotations

from ..exchange import ExchangeError, Row, Tables
from . import daily, yearly


def run(tables: Tables, step: Row) -> Tables:
    """Settle one day or close one year (see the module text)."""
    if step["stage"] == "ST":
        return daily.settle(tables, step)
    if step["stage"] == "LT":
        return yearly.close(tables, step)
    raise ExchangeError(f"step {step['step']}: the ledger settles a day (ST) or a year (LT), not {step['stage']}")
