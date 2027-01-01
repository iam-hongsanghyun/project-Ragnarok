"""What the simulation of companies declares (see :mod:`backend.app.hook_registry.module_hooks`): that it is one of the things Run can start."""
from __future__ import annotations

from backend.app.hook_registry.table import use

mh = use("hook_registry.module_hooks")

MODULE = "market_clock"


def _problems(session_id: str) -> list[str]:
    from . import routes  # the worker of a run has the hooks and not the routes

    return routes.start_problems(session_id)


mh.register("run_choice", "market-clock", lambda: [
    mh.RunChoice("companies", "what", "Simulation of companies over the years", "Companies invest, offer and settle, year after year.",
                 place="Structure > Stages > Actor market", item="MarketSim", way="companies", entry="actor-market-stages", check=_problems,
                 alone="The simulation of companies reads none of the options of a run: its years, stages and market rules are settings of its own (Structure > Stages > Actor market).",
                 without={
                     "dryRun": "It is checked here and on its own page (Structure > Stages > Actor market), not built as a dry run.",
                     "forceLp": "How each stage is solved is a setting of its own page.",
                     "exportLp": "It solves many problems in turn, so there is no single LP file.",
                     "queueNext": "It runs beside the queue and starts at once.",
                     "scenario": "A scenario holds the settings of one run, and this has settings of its own.",
                 }),
], module=MODULE, order=20)
