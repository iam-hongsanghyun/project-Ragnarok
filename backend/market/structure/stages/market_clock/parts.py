"""Which functions a run calls: the parts of the simulation, by import path, and where the decisions come from.

``RAGNAROK_MARKET_PARTS`` adds or replaces connections: ``name=module:function`` with commas between, for ``dispatch``, ``finance``,
``ledger``, ``pasa``, ``outlook``, ``ppa`` (finds the contracts of that policy, :data:`backend.market.policy.support.policy_choice.Matcher`) and ``actors.<name>``. The power pack is ``actors.mago`` (:mod:`.pack`); ``actors.whole`` and
``actors.yearly`` are the optimisation baselines, which decide in the place of the actors. This package holds no rule of an actor.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from backend.app.exchange import Part, Row, Tables
from backend.app.hook_registry.table import use
from backend.market.policy.support.policy_choice import Matcher

from ..market_dispatch.demand import in_mw
from . import pack
from .settings import DECIDING, STAGES
from .state import opening_rows

ExchangeError = use("exchange.ExchangeError")
find_partners = use("policy_choice.find_partners")

ENV = "RAGNAROK_MARKET_PARTS"
#: Decisions from the project sheet ``RAGNAROK_Sim_decisions``, by step number.
TABLE = "table"
_PATHS = {
    "dispatch": "backend.market.structure.stages.market_dispatch:run",
    "finance": "backend.market.market.companies.project_finance:run",
    "ledger": "backend.market.market.companies.market_ledger:run",
    "pasa": "backend.market.structure.stages.market_pasa:run",
    "outlook": "backend.market.structure.stages.market_price_outlook:expected",
    "ppa": "backend.market.policy.support.policy_choice:find_partners",
    f"actors.{pack.NAME}": "backend.market.structure.stages.market_clock.pack:decide",
    "actors.whole": "backend.market.structure.stages.market_baseline:run_whole",
    "actors.yearly": "backend.market.structure.stages.market_baseline:run_yearly",
}
#: ``pasa(tables, step) -> [{"item": region, "value": MW short, "time": month, ..}]``: rows of the table ``pasa``; all but ``value`` may be left out.
Pasa = Callable[[Tables, Row], list[Row]]
#: ``places(tables, step, assets) -> {asset: region}``, the attribute ``places`` of a ``pasa`` that has regions of its own.
Places = Callable[[Tables, Row, list[str]], dict[str, str]]
#: ``outlook(tables, step, years) -> ({"prices", "dispatch", "step"}, remarks)``: the prices of these start-up years for LT, in the shape of
#: :data:`.runner.History`. ``tables`` and ``step`` are those the finance part gets. Empty tables: it can say nothing.
Outlook = Callable[[Tables, Row, Collection[int]], tuple[Tables, list[str]]]
_NAMES = ("dispatch", "finance", "ledger", "pasa", "outlook", "ppa")


@dataclass(frozen=True)
class Parts:
    """The functions of a run. Without ``finance`` nothing can be built; without ``pasa`` nobody checks adequacy; without ``outlook`` LT has only
    the prices ST worked out and those the project states; without ``matcher`` no contract of ``ppa`` is found. ``actors``, ``dispatch`` and ``ledger``
    may be missing when no stage that runs calls them."""

    actors: Part | None
    dispatch: Part | None
    ledger: Part | None
    finance: Part | None = None
    pasa: Pasa | None = None
    outlook: Outlook | None = None
    matcher: Matcher | None = find_partners

    @property
    def places(self) -> Places | None:
        """Where PASA counts an asset, if it says so."""
        return getattr(self.pasa, "places", None)


def paths() -> dict[str, str]:
    """name -> ``module:function`` of every connection that is stated."""
    out = dict(_PATHS)
    for item in filter(None, (s.strip() for s in os.environ.get(ENV, "").split(","))):
        name, _, path = item.partition("=")
        if ":" not in path or not (name.startswith("actors.") or name in _NAMES):
            raise ExchangeError(f"{ENV}: {item!r} is not name=module:function with name {', '.join(_NAMES)} or actors.<name>")
        out[name] = path
    return out


def _load(path: str) -> Callable[..., Any] | None:
    """The function, or ``None`` when its module does not have it or what it needs is not installed."""
    if path == _PATHS[f"actors.{pack.NAME}"] and pack.unavailable():
        return None
    module, _, name = path.partition(":")
    try:
        found = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name and module.startswith(exc.name):
            return None
        raise
    return getattr(found, name, None)


def connected() -> dict[str, bool]:
    """Every connection, and whether its function is there."""
    found = {name: _load(path) is not None for name, path in paths().items()}
    return {"outlook": False} | found | {f"actors.{TABLE}": True}


def decides_lines(actors: str | None) -> str | None:
    """How a source of decisions decides the lines itself (its attribute ``decides_lines``); ``None``: it leaves them to their owners."""
    path = paths().get(f"actors.{actors}")
    return None if path is None else getattr(_load(path), "decides_lines", None)


def not_connected(actors: str) -> str:
    """What to tell a user whose source of decisions is not there."""
    if actors == pack.NAME and paths()[f"actors.{actors}"] == _PATHS[f"actors.{actors}"] and (reason := pack.unavailable()):
        return f"actors: {actors!r} is not connected: {reason}"
    known = sorted(n.removeprefix("actors.") for n, there in connected().items() if n.startswith("actors.") and there)
    return f"actors: {actors!r} is not connected; connected: {', '.join(known)}"


def table_actors(sheets: Tables) -> Part:
    """Decisions the user wrote down beforehand. A step without rows decides nothing."""
    rows = [in_mw(r) for r in opening_rows(sheets, "decisions")]

    def run(tables: Tables, step: Row) -> Tables:
        return {"decisions": [dict(r) for r in rows if r["step"] == step["step"]]}

    return run


def needed(stages: Collection[str], solved: Collection[str] = ()) -> tuple[str, ...]:
    """The parts without which a run of these stages cannot begin. ``solved``: those of them that are optimised, which need no dispatch of a day."""
    return tuple(name for name, there in (("dispatch", "ST" in set(stages) - set(solved)), ("ledger", {"LT", "ST"} & set(stages))) if there)


def resolve(sheets: Tables, actors: str | None, stages: Collection[str] = STAGES, solved: Collection[str] = ()) -> Parts:
    """The parts of a run of ``stages`` whose decisions come from ``actors``. In those that are ``solved`` (optimised) nobody decides."""
    stated = paths()

    def get(name: str) -> Any:
        return _load(stated[name]) if name in stated else None

    who = table_actors(sheets) if actors == TABLE else get(f"actors.{actors}")
    if who is None and set(DECIDING) & set(stages) - set(solved):
        raise ExchangeError(not_connected(str(actors)))
    if hasattr(who, "with_sheets"):
        who = who.with_sheets(sheets)
    for name in needed(stages, solved):
        if get(name) is None:
            raise ExchangeError(f"{name}: the part is not connected ({stated[name]})")
    return Parts(who, get("dispatch"), get("ledger"), get("finance"), get("pasa"), get("outlook"), get("ppa"))
