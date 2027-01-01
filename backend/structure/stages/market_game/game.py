"""The game to its end: Mago asks for profiles, each is dispatched and settled, until it answers. A profile is one markup of each company."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.exchange import Row
from backend.app.hook_registry.table import use

from ..market_clock import pack
from .day import Day, rounded
from .settings import options

ExchangeError = use("exchange.ExchangeError")

#: Tables of the answer that are kept.
ANSWER = ("starts", "points", "steps", "cycle", "equilibria", "mixed")


@dataclass(frozen=True)
class Valued:
    """A profile that was dispatched: markup and payoff of each company, and figures of the whole system."""

    moves: dict[str, Any]
    payoffs: dict[str, float]
    figures: dict[str, Any]
    seconds: float

    @property
    def key(self) -> tuple[tuple[str, float], ...]:
        return key_of(self.moves)


def key_of(moves: dict[str, Any]) -> tuple[tuple[str, float], ...]:
    return tuple(sorted((a, float(m)) for a, m in moves.items()))


def count(lists: dict[str, list[float]], settings: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    r"""How many dispatches the search may take.

    Algorithm:
        $$C = \prod_i n_i, \qquad S = \sum_i (n_i - 1), \qquad N \le \min\big(C,\ k\,(F + R\,\rho)\big)$$
        ASCII: C = product of n_i;  S = sum of (n_i - 1);  N <= min(C, k * (F + R * rho))
        n: length of the list of company i, P: companies, k: starts, R: most rounds (all counts, -).
        ``all``: N = C.  ``round`` in turn: F = 1 + S, rho = (P - 1) S.  ``least`` in turn: F = 1, rho = S.  At once: F = 0, rho = 1 + S.
        One more is the day with everyone at cost.
    """
    how = defaults | options(settings)
    sizes = [len(v) for v in lists.values()]
    whole, beside = math.prod(sizes), sum(sizes) - len(sizes)
    out = {"companies": lists, "ask": how["ask"], "combinations": whole, "at_cost": 1}
    if how["ask"] == "all":
        return out | {"first": whole, "per_round": 0, "rounds": 0, "starts": 0, "most": whole + 1}
    if how["turn"] == "at once":
        first, per_round = 0, 1 + beside
    elif how["ask"] == "least":
        first, per_round = 1, beside
    else:
        first, per_round = 1 + beside, (len(sizes) - 1) * beside
    starts = max(len({r["start"] for r in how.get("starts") or []}), 1) + how["random_starts"]
    bound = min(whole, starts * (first + how["most_rounds"] * per_round))
    return out | {"first": first, "per_round": per_round, "rounds": how["most_rounds"], "starts": starts, "most": bound + 1}


def look(day: Day, settings: dict[str, Any]) -> dict[str, Any]:
    """The companies with their markups, and how many dispatches the search may take. Nothing is dispatched."""
    defaults = pack.game_defaults()
    # Asked round by round, the first call names every markup of every company, however long the lists are.
    reply = pack.offers_game(day.given, [], {"ask": "round"})
    lists: dict[str, list[float]] = {}
    for r in reply["tables"]["to_value"]:
        markups = lists.setdefault(r["player"], [])
        if float(r["move"]) not in markups:
            markups.append(float(r["move"]))
    _fits(lists, settings)
    return count(lists, settings, defaults)


def _fits(lists: dict[str, list[float]], settings: dict[str, Any]) -> None:
    """Refuse an order or a start that the companies of the day cannot follow; the search itself would stop at it."""
    there, order = ", ".join(lists), str(settings.get("order") or "random").strip()
    if order != "random" and sorted(n.strip() for n in order.split(",")) != sorted(lists):
        raise ExchangeError(f"order: {order!r} must name each company that plays once ({there}), or be random")
    begun: dict[str, set[str]] = {}
    for r in settings.get("starts") or []:
        start, player = str(r["start"]), str(r["player"])
        if player not in lists:
            raise ExchangeError(f"starts: start {start} names {player!r}, which does not play; there are {there}")
        try:
            fits = float(r["move"]) in lists[player]
        except (TypeError, ValueError):
            fits = False
        if not fits:
            raise ExchangeError(f"starts: start {start} gives {player} the markup {r['move']!r}, which is not in its list: {', '.join(f'{m:g}' for m in lists[player])}")
        if player in begun.setdefault(start, set()):
            raise ExchangeError(f"starts: start {start} names {player} twice")
        begun[start].add(player)
    for start, players in begun.items():
        if lacking := [n for n in lists if n not in players]:
            raise ExchangeError(f"starts: start {start} has no markup of {lacking[0]}")


def _rows(known: list[Valued]) -> list[Row]:
    return [{"profile": k, "player": a, "move": m, "payoff": v.payoffs[a]} for k, v in enumerate(known, start=1) for a, m in v.moves.items()]


def _named(moves: dict[str, Any]) -> str:
    return ", ".join(f"{a} {float(m):g}" for a, m in moves.items())


def play(day: Day, settings: dict[str, Any], known: list[Valued], base: Valued | None, keep: Callable[[Valued, bool], None],
         stopped: Callable[[], bool]) -> dict[str, Any] | None:
    """Value what is asked for until there is an answer.

    Args:
        day: the day that is played.
        settings: the settings of the search.
        known: the profiles valued before, in their order; new ones are added.
        base: the day with everyone at cost, when it was valued before.
        keep: gets every new profile, and whether it is the one at cost.
        stopped: asked before every dispatch.

    Returns:
        The answer of Mago: ``said``, ``complete``, ``profiles`` and its tables; ``None`` when it was stopped.
    """
    have = {v.key for v in known}
    while True:
        reply = pack.offers_game(day.given, _rows(known), options(settings))
        tables = reply["tables"]
        if reply["status"] == "done":
            return {k: reply.get(k) for k in ("said", "mixed_said", "complete", "profiles")} | {"tables": {k: tables.get(k, []) for k in ANSWER}}
        moves: dict[Any, dict[str, Any]] = {}
        decided: dict[Any, list[Row]] = {}
        for r in tables["to_value"]:
            moves.setdefault(r["profile"], {})[r["player"]] = r["move"]
        for d in tables["decisions"]:
            decided.setdefault(d["profile"], []).append({k: v for k, v in d.items() if k != "profile"})
        wanted = [p for p in moves if key_of(moves[p]) not in have]
        if not wanted:
            raise ExchangeError("power pack: it asks again for profiles that were valued")
        for p in wanted:
            if stopped():
                return None
            dispatch, one = _value(day, moves[p], decided[p], settings.get("roundTo"))
            known.append(one)
            have.add(one.key)
            keep(one, False)
            if base is None:
                base = _at_cost(day, moves[p], decided[p], dispatch, settings.get("roundTo"))
                keep(base, True)


def _at_cost(day: Day, moves: dict[str, Any], decisions: list[Row], dispatch: list[Row], to: float | None) -> Valued:
    """The same day with everyone at cost. Where the market does not take such offers (a floor above a cost), the reason stands in ``figures``."""
    nobody = dict.fromkeys(moves, 0.0)
    try:
        return _value(day, nobody, day.at_cost(decisions, dispatch), to, "everyone at cost")[1]
    except ExchangeError as exc:
        return Valued(nobody, {}, {"error": str(exc)}, 0.0)


def _value(day: Day, moves: dict[str, Any], decisions: list[Row], to: float | None, name: str = "") -> tuple[list[Row], Valued]:
    begun = time.perf_counter()
    try:
        tables, earned, figures = day.value(decisions)
    except ExchangeError as exc:
        raise ExchangeError(f"{name or 'markups ' + _named(moves)}: {exc}") from exc
    return tables["dispatch"], Valued(moves, {a: rounded(earned.get(a, 0.0), to) for a in moves}, figures, time.perf_counter() - begun)
