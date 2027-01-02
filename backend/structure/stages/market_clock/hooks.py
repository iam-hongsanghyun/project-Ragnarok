"""What the simulation of companies declares (see :mod:`backend.app.hook_registry.module_hooks`): that it is one of the things Run can start."""
from __future__ import annotations

from fastapi import APIRouter

from backend.app.hook_registry.table import use

Inputs = use("hook_registry.Inputs")
keys_of = use("exchange.keys_of")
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
mh.register("inputs", "market-clock", lambda: [
    Inputs("MarketSim", settings=("ragnarok:market:settings",), kept_at={"ragnarok:market:settings": "ragnarok:market:settings"}, sheets=keys_of(
        "RAGNAROK_SimActors",
        "RAGNAROK_SimProjects",
        "RAGNAROK_SimSites",
        "RAGNAROK_SimDemands",
        "RAGNAROK_SimShapes",
        "RAGNAROK_SimMoves",
        "RAGNAROK_SimOutlooks",
        "RAGNAROK_SimOutlookValues",
        "RAGNAROK_SimOutlookDays",
        "RAGNAROK_SimMustRun",
        "RAGNAROK_SimDemandPath",
        "RAGNAROK_SimBaseline",
        "RAGNAROK_SimBaselinePeriods",
    )),
], module=MODULE)


def _routes() -> list[APIRouter]:
    from ..market_baseline import routes as market_baseline
    from ..market_dispatch import routes as market_dispatch
    from ..market_game import routes as market_game
    from ..market_price_outlook import routes as market_price_outlook
    from . import routes

    return [market_dispatch.router, market_price_outlook.router, market_baseline.router, routes.router, market_game.router]


mh.register("routes", "market-clock", _routes, module=MODULE)
