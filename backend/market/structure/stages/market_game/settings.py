"""How the game is searched: a project setting (``_app_state``). A blank one is left to Mago, whose own value then holds.

================  ==========================================================================================================
``ask``           ``all``: every combination of markups, for every pure equilibrium of the lists; ``round``: every markup of every
                  company against the present ones, round by round; ``least``: only those of the company whose turn it is
``turn``          ``in turn`` or ``at once``: when companies answer each other
``order``         names of the companies in the order of their turns, with commas, or ``random``
``gain``          a company moves only for more than this (currency a day)
``mostRounds``    rounds after which the search ends without an answer
``ties``          which of equally good markups is taken: ``first``, ``last``, ``random``
``starts``        ``[{start, player, move}]``: markups to start from; blank = the first of each list
``randomStarts``  how many more starts are drawn
``seed``          whole number, for all that is drawn
``roundTo``       payoffs are rounded to this (currency a day), so that equal ones count as equal; blank = 6 digits
================  ==========================================================================================================
"""

from __future__ import annotations

import json
import math
from typing import Any

from backend.app.hook_registry.table import use

from ..market_clock.settings import SettingsError

is_blank = use("exchange.is_blank")

#: The key in the project's app state (the screen's ``localStorage`` key).
STATE_KEY = "ragnarok:market:game"
WORDS = {"ask": ("all", "round", "least"), "turn": ("in turn", "at once"), "ties": ("first", "last", "random")}
_NAMES = {"ask": "ask", "turn": "turn", "order": "order", "gain": "gain", "mostRounds": "most_rounds", "ties": "ties", "starts": "starts",
          "randomStarts": "random_starts", "seed": "seed"}
KEYS = (*_NAMES, "roundTo")
_LEAST = {"mostRounds": 1, "randomStarts": 0, "seed": 0}


def clean(values: dict[str, Any]) -> dict[str, Any]:
    """The stated settings, checked. A blank one is left out."""
    if unknown := sorted(set(values) - set(KEYS)):
        raise SettingsError(f"unknown setting of the offers game {', '.join(unknown)}; known: {', '.join(KEYS)}")
    out: dict[str, Any] = {}
    for key, value in values.items():
        if is_blank(value) or value == []:
            continue
        if key in WORDS:
            if value not in WORDS[key]:
                raise SettingsError(f"{key}: {value!r} is not one of {', '.join(WORDS[key])}")
            out[key] = value
        elif key == "starts":
            if not isinstance(value, list) or not all(isinstance(r, dict) and set(r) == {"start", "player", "move"} for r in value):
                raise SettingsError("starts: must be a list of rows with start, player and move")
            out[key] = value
        elif key == "order":
            out[key] = str(value)
        else:
            out[key] = _number(key, value)
    return out


def _number(key: str, value: Any) -> float | int:
    try:
        x = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        x = math.nan
    if not math.isfinite(x):
        raise SettingsError(f"{key}: {value!r} is not a number")
    if key in _LEAST:
        if not x.is_integer() or x < _LEAST[key]:
            raise SettingsError(f"{key}: {value!r} is not a whole number from {_LEAST[key]}")
        return int(x)
    if x < 0 or (key == "roundTo" and x == 0):
        raise SettingsError(f"{key}: {value!r} must be {'above 0' if key == 'roundTo' else '0 or more'}")
    return x


def options(settings: dict[str, Any]) -> dict[str, Any]:
    """The settings as the options of the pack's ``offers_game``."""
    return {name: settings[key] for key, name in _NAMES.items() if key in settings}


def stored(state: dict[str, str] | None) -> dict[str, Any]:
    """The settings of the project."""
    raw = (state or {}).get(STATE_KEY)
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except ValueError:
        raise SettingsError(f"project setting {STATE_KEY} is not JSON") from None
    if not isinstance(values, dict):
        raise SettingsError(f"project setting {STATE_KEY} is not an object")
    return clean(values)
