"""The offers of a day as a game between companies: how many dispatches it takes, play it, follow it, and read where nobody gains by moving alone.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.client import RagnarokAPIError
from backend.mcp.server import _EDIT, _RO, _SUBMIT, _needs_confirm, _preview, get_client, mcp


async def _call_mago(coro: Awaitable[Any]) -> Any:
    """Return a structured disabled dict when the backend replies HTTP 501."""
    try:
        return await coro
    except RagnarokAPIError as exc:
        if exc.status == 501:
            return {
                "disabled": True,
                "status": 501,
                "error": "mago_disabled",
                "reason": exc.detail,
            }
        raise


@mcp.tool(
    annotations=_RO,
    description=(
        "How many dispatches the game of a day's offers may take (size of the game), before it is started: the companies with their lists of markups, all combinations, "
        "and the most the search can need. Nothing is dispatched. Players are the companies whose offer rule in RAGNAROK_SimRules has a list of markups "
        "(RAGNAROK_SimRuleValues markup/1, markup/2, ...); needs offer_rule = offer in RAGNAROK_SimMarket. day = YYYY-MM-DD. run = a stored market run, whose state before that day counts; "
        "blank = the opening state of the project, as if nothing had been decided before. settings={...} tries settings without saving them (see set_market_game_settings)."
    ),
)
async def check_market_game(day: str, run: str = "", settings: dict[str, Any] | None = None) -> Any:
    return await _call_mago(get_client().check_market_game({"day": day, "run": run, "settings": settings or {}}))


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Change how the game of a day's offers is searched, saved in the project; null removes one, and a blank one is left to Mago. ask: all (every combination, for every pure equilibrium), "
        "round (every markup of every company against the present ones), least (only those of the company whose turn it is). turn: 'in turn' or 'at once'. order: company names with commas, or random. "
        "gain: a company moves only for more than this (currency a day). mostRounds. ties: first, last, random. starts: [{start, player, move}]. randomStarts, seed. "
        "roundTo: payoffs are rounded to this (currency a day), so that equal ones count as equal; blank = 6 digits. {} returns the settings as they are."
    ),
)
async def set_market_game_settings(settings: dict[str, Any]) -> Any:
    return await _call_mago(get_client().set_market_game_settings(settings))


@mcp.tool(
    annotations=_SUBMIT,
    description=(
        "Play the offers of a day as a game (market game, Nash equilibrium, markup): each set of markups is dispatched and settled as in a market run, so the grid, contracts and payment rules count, "
        "until no company earns more by changing its own markup alone. It works in its own process and changes neither the project nor the run; follow it with get_market_game. "
        "Arguments as in check_market_game. GUARDED: without confirm=true it returns how many dispatches it may take; tell the user that number."
    ),
)
async def start_market_game(day: str, run: str = "", settings: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    client, asked = get_client(), {"day": day, "run": run, "settings": settings or {}}
    if _needs_confirm(cheap=False) and not confirm:
        found = await _call_mago(client.check_market_game(asked))
        if isinstance(found, dict) and found.get("disabled"):
            return found
        return _preview(f"play the offers of {day} as a game, with at most {found['count']['most']} dispatches", asked) | {"check": found}
    return await _call_mago(client.start_market_game(asked))


@mcp.tool(
    annotations=_RO,
    description=(
        "One game of a day's offers, or all stored ones without game. status, dispatches done of at most count.most, seconds. result, when done: equilibria (markup and payoff in currency a day of each company, "
        "price, running cost, load not served), starts (settled, going round with its cycle, or not settled after the most rounds), at_cost (the day with everyone offering at cost, to compare), mixed. "
        "Always tell the user result.holds: it holds for the listed markups and that day only. include_valued=true adds every set of markups that was dispatched."
    ),
)
async def get_market_game(game: str = "", include_valued: bool = False) -> Any:
    if not game:
        return await _call_mago(get_client().list_market_games())
    found = await _call_mago(get_client().get_market_game(game))
    if isinstance(found, dict) and not found.get("disabled") and not include_valued:
        found.pop("valued", None)
    return found


@mcp.tool(annotations=_EDIT, description="Ask a game of a day's offers to stop after the dispatch it is in. What was dispatched is kept, and continue_market_game goes on from there.")
async def stop_market_game(game: str) -> Any:
    return await _call_mago(get_client().stop_market_game(game))


@mcp.tool(annotations=_SUBMIT, description="Go on with a game of a day's offers that was stopped, interrupted or failed. What was dispatched is not dispatched again.")
async def continue_market_game(game: str) -> Any:
    return await _call_mago(get_client().continue_market_game(game))


@mcp.tool(annotations=_EDIT, description="Delete a stored game of a day's offers for good. GUARDED: without confirm=true it returns what would be deleted.")
async def delete_market_game(game: str, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        found = await _call_mago(client.get_market_game(game))
        if isinstance(found, dict) and found.get("disabled"):
            return found
        return _preview(f"delete the game of {found['day']} with {found['done']} dispatches; it cannot be undone", {"game": game})
    return await _call_mago(client.delete_market_game(game))


# Tool areas (see catalogue.py).
declare_areas(
    dict.fromkeys(
        ("check_market_game", "set_market_game_settings", "start_market_game", "get_market_game", "stop_market_game", "continue_market_game", "delete_market_game"),
        "market",
    )
)
