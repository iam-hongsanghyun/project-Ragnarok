"""The power pack (mago-ragnarok) as the source of the actors' decisions: ``actors`` = ``mago`` in the settings of a run.

The pack and Mago are imported when a step or a check needs them, not before. This module holds no rule of an actor; it hands the tables over,
and says in the words of the tables what the pack misses. The pack's side of the exchange is ``docs/exchange.md`` of mago-ragnarok.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..exchange import ExchangeError, Row, Tables, is_blank

NAME = "mago"
_NEEDS = "see the two pins in backend/requirements.txt"
#: What the pack reads to say which rules a project uses and what they miss.
_RULE_SHEETS = ("RAGNAROK_SimActors", "RAGNAROK_SimRules", "RAGNAROK_SimRuleValues", "RAGNAROK_SimRuleDocuments")


def unavailable() -> str | None:
    """Why the pack cannot be used, or ``None``. Looks at what is installed without importing it."""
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
    """``decisions`` and ``state_memory`` of one step from the pack.

    A market without a rule on ``offers_published`` is handed over as one that says ``no``: the pack wants it said.
    """
    market = tables.get("RAGNAROK_SimMarket", [])
    if not any(r.get("name") == "offers_published" and is_blank(r.get("from_date")) for r in market):
        market = [*market, {"name": "offers_published", "value": "no"}]
    act = _function("step", "decide")
    try:
        return act(tables | {"RAGNAROK_SimMarket": market}, step)
    except (ValueError, RuntimeError) as exc:
        raise ExchangeError(f"power pack: {exc}") from exc


def rules(sheets: Tables) -> tuple[list[str], dict[str, set[str]]]:
    """What the rules of a project miss, with table, row and column, and the names of ``seen`` each rule asks for."""
    try:
        said = _function("operations", "market_rules")({n: sheets.get(n, []) for n in _RULE_SHEETS})
    except RuntimeError as exc:
        raise ExchangeError(f"power pack: {exc}") from exc
    laid = {t["name"]: [dict(zip(t["columns"], r)) for r in t["rows"]] for t in said["tables"]}
    asks: dict[str, set[str]] = {}
    for r in laid["asks"]:
        if r["kind"] == "seen":
            asks.setdefault(r["rule"], set()).add(r["name"])
    lacks = [f"{r['table']}{'' if r['row'] is None else ', row ' + str(r['row'])}, column {r['column']}: {r['what']}" for r in laid["missing"]]
    return lacks, asks
