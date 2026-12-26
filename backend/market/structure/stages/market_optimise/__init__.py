"""The stages LT, PASA, MT and ST solved for the least cost of the whole system, each in the place of its simulated version.

In a run of the market every stage is off, optimised or simulated, in any combination. A stage gives the same tables whoever made them, so the next stage does not ask.
An optimised stage calls the parts of the optimisation chain (:mod:`backend.market.structure.stages.chain`, :mod:`backend.market.structure.stages.chain`) and of the baselines
(:mod:`backend.market.structure.stages.market_baseline`); nothing is solved by a method of its own.

==========  ==========================================================  =====================================================================
Function    Takes besides the project's sheets                          Gives
==========  ==========================================================  =====================================================================
``lt``      ``state_assets``, ``state_memory``, the way                 ``decisions`` (build, retire, ``annual_demand``), ``state_memory``
``pasa``    ``state_assets``, outages decided before                    ``decisions`` (outage), ``pasa``, ``state_memory``
``mt``      ``state_assets``, ``state_operation``, outages, look-ahead  ``RAGNAROK_ChainPaths``, ``state_memory``
``st``      the same, ``demand``, the plan of MT, window, look-ahead    ``dispatch``, ``prices``, ``shortage``, ``state_operation``, ``state_memory``
``settle``  the results of ``st``, contracts, accounts                  ``ledger``, ``state_accounts``, ``state_balances``
==========  ==========================================================  =====================================================================

Every step has a start and an end and may be of any length. What a stage could not do, and which instruments of the policy do not reach it, is in ``state_memory``
(:mod:`.notes`). :mod:`.policy` says which instrument is a part of which cost.
"""

from __future__ import annotations

from .lt import lt, of_year
from .mt import mt
from .pasa import pasa
from .st import settle, st

__all__ = ["lt", "mt", "of_year", "pasa", "settle", "st"]
