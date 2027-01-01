"""The power pack (mago-ragnarok) as the source of the actors' decisions: ``actors`` = ``mago`` in the settings of a run.

The pack and Mago are imported when a step or a check needs them, not before. This module holds no rule of an actor; it hands the tables over,
and says in the words of the tables what the pack misses. The pack's side of the exchange is ``docs/exchange.md`` of mago-ragnarok.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
runs_in = use("exchange.runs_in")
mago_gate = use("project_settings.mago_gate")

NAME = "mago"
_NEEDS = "see optional private extension backend/requirements-mago.txt.example"
#: What the pack reads to say which rules a project uses and what they miss.
_RULE_SHEETS = ("RAGNAROK_SimActors", "RAGNAROK_SimRules", "RAGNAROK_SimRuleValues", "RAGNAROK_SimRuleDocuments")
#: Where the pack looks for what a value of a rule needs besides. One that is not handed over is not looked at.
_LOOKED_AT = ("RAGNAROK_SimMarket", "RAGNAROK_ForecastLoad")


def unavailable() -> str | None:
    """Why the pack cannot be used, or ``None``. Looks at the gate and what is installed without importing it."""
    if not mago_gate.mago_enabled():
        return str(mago_gate.mago_capability()["reason"])
    for package, what in (("mago", "Mago (MAGOHalmi)"), ("mago_ragnarok", "the power pack mago-ragnarok")):
        spec = importlib.util.find_spec(package)
        if spec is None:
            return f"{what} is not installed; {_NEEDS}"
    if not any((Path(place) / "step.py").is_file() for place in spec.submodule_search_locations or []):
        return f"the installed power pack mago-ragnarok is older than the market simulation needs; {_NEEDS}"
    return None


def _function(module: str, name: str) -> Callable[..., Any]:
    """A function of the pack, or an error that says what is missing or old."""
    if reason := unavailable():
        raise ExchangeError(f"actors: {reason}")
    try:
        if not hasattr(importlib.import_module("mago.ops"), "model_run_package"):
            raise ExchangeError(f"actors: the installed Mago is older than the power pack needs; {_NEEDS}")
        return getattr(importlib.import_module(f"mago_ragnarok.{module}"), name)
    except (ImportError, AttributeError) as exc:
        raise ExchangeError(f"actors: the installed Mago and power pack do not fit each other ({exc}); {_NEEDS}") from exc


def decide(tables: Tables, step: Row) -> Tables:
    """``decisions`` and ``state_memory`` of one step from the pack."""
    act = _function("step", "decide")
    if step["stage"] == "LT" and not runs_in(step, "ST"):
        tables = _with_price_only(tables)
    try:
        return act(_said_publishing(tables), step)
    except (ValueError, RuntimeError) as exc:
        raise ExchangeError(f"power pack: {exc}") from exc


def _with_price_only(tables: Tables) -> Tables:
    """In a run without ST a project may have no expected price. A build rule that reads one is handed that project as one that cannot be built in this
    year (``buildable_mw`` 0), which the pack leaves out of the choice; the other projects stay in it."""
    of = {n: {(r["actor"], r.get("item")) for r in tables["seen"] if r["name"] == n} for n in ("needed_price", "expected_price")}
    without = of["needed_price"] - of["expected_price"]
    if not without:
        return tables
    asks = rules(tables)[1]
    chosen = {str(r["applies_to"]): r for r in tables["RAGNAROK_SimRules"] if (r.get("stage"), r.get("decision")) == ("LT", "build")}
    kinds = {str(a["actor"]): str(a.get("type")) for a in tables["RAGNAROK_SimActors"]}
    row_of = {actor: chosen.get(actor) or chosen.get(kinds.get(actor, "")) for actor, _ in without}
    out = {(a, i) for a, i in without if (row := row_of[a]) and "expected_price" in asks.get(str(row["rule"]), ())}
    seen = [r for r in tables["seen"] if r["name"] != "needed_price" or (r["actor"], r.get("item")) not in out]
    return tables | {"seen": [r | {"value": 0} if r["name"] == "buildable_mw" and (r["actor"], r.get("item")) in out else r for r in seen]}


def _said_publishing(tables: Tables) -> Tables:
    """A market without a rule on ``offers_published`` is handed over as one that says ``no``: the pack wants it said."""
    market = tables.get("RAGNAROK_SimMarket", [])
    if any(r.get("name") == "offers_published" and is_blank(r.get("from_date")) for r in market):
        return tables
    return tables | {"RAGNAROK_SimMarket": [*market, {"name": "offers_published", "value": "no"}]}


def _game() -> Callable[..., Any]:
    """The pack's game of a day's offers, or an error that says what is too old for it."""
    if reason := unavailable():
        raise ExchangeError(f"offers game: {reason}")
    if importlib.util.find_spec("mago_ragnarok.game") is None:
        raise ExchangeError(f"offers game: the installed power pack mago-ragnarok is older than the offers game needs; {_NEEDS}")
    if not hasattr(importlib.import_module("mago.ops"), "model_game_players"):
        raise ExchangeError(f"offers game: the installed Mago is older than the offers game needs; {_NEEDS}")
    return _function("game", "offers_game")


def offers_game(given: Tables, valued: list[Row], how: dict[str, Any]) -> dict[str, Any]:
    """One call of the game: the profiles it wants valued, or its answer."""
    play = _game()
    try:
        return play(_said_publishing(given), valued, **how)
    except (ValueError, RuntimeError) as exc:
        raise ExchangeError(f"power pack: {exc}") from exc


def game_defaults() -> dict[str, Any]:
    """What Mago takes for an option of the game that is not stated."""
    _game()
    stated = inspect.signature(importlib.import_module("mago.ops").model_game_players).parameters
    return {name: stated[name].default for name in ("turn", "gain", "most_rounds", "ties", "random_starts", "seed")} | {"ask": "round"}


def market_rules(sheets: Tables) -> Tables:
    """The pack's tables ``rules`` (the rules a company can decide by, the user's own among them), ``asks`` (what each needs) and ``missing``
    (what the project's rules lack: table, row, column, what). A sheet of ``_LOOKED_AT`` that is not in ``sheets`` is not known here, so nothing is said of it."""
    try:
        said = _function("operations", "market_rules")({n: sheets.get(n, []) for n in _RULE_SHEETS} | {n: sheets[n] for n in _LOOKED_AT if n in sheets})
    except RuntimeError as exc:
        raise ExchangeError(f"power pack: {exc}") from exc
    return {t["name"]: [dict(zip(t["columns"], r)) for r in t["rows"]] for t in said["tables"]}


def lack(r: Row) -> str:
    """A row of ``missing`` as a sentence."""
    return f"{r['table']}{'' if r['row'] is None else ', row ' + str(r['row'])}, column {r['column']}: {r['what']}"


def rules(sheets: Tables) -> tuple[list[str], dict[str, set[str]]]:
    """What the rules of a project miss, with table, row and column, and the names of ``seen`` each rule asks for. ``sheets`` is the whole project: a sheet
    that is not in it is an empty one."""
    laid = market_rules({n: [] for n in _LOOKED_AT} | sheets)
    asks: dict[str, set[str]] = {}
    for r in laid["asks"]:
        if r["kind"] == "seen":
            asks.setdefault(r["rule"], set()).add(r["name"])
    return [lack(r) for r in laid["missing"]], asks
