"""The optimisation baselines of the market simulation and the comparison of the three ways (``docs/ALGORITHM.md``, Optimisation baselines).

``whole`` solves all years at once and knows all of them; ``yearly`` solves again every year with what is known then; ``actors`` is the simulation. The first two take
the place of the actors in the clock: ``RAGNAROK_MARKET_PARTS=actors.whole=backend.market.structure.stages.market_baseline:run_whole,actors.yearly=...:run_yearly``.
"""

from __future__ import annotations

from .compare import compare
from .results import InMemory, Results, Stored
from .solve import Answer, Task, check_hours, solve
from .ways import WAYS, decide_all, decide_year, decisions, run_whole, run_yearly

#: The yearly way has the shape of the actors: ``run(tables, step) -> {"decisions", "state_memory"}``.
run = run_yearly

__all__ = ["WAYS", "Answer", "InMemory", "Results", "Stored", "Task", "check_hours", "compare", "decide_all", "decide_year", "decisions", "run", "run_whole", "run_yearly",
           "solve"]
