"""The names ``RAGNAROK_SimMarket`` may hold: ``market_names.json`` is the one list, with meaning, unit, choices and limits.

Every part takes a name, its choices and its limits from here, so a part cannot read a name that no user is shown. An entry has ``name``,
``group``, ``kind`` (choice, yesno, number, whole, text), ``unit``, ``about`` and, where they apply, ``need`` (``yes``: a run stops without it),
``when`` (when else it must be stated), ``unstated`` (what holds without a row), ``choices``, ``least``/``most`` (the limit itself is allowed),
``above``/``below`` (it is not), ``from`` (which names of the project fit) and ``product`` (whether a named reserve product has it).
``meaning`` and ``blank`` are the same in the words of ``docs/market-exchange.md``.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

SHEET = "RAGNAROK_SimMarket"
#: ``reserve.<item>`` and ``reserve.<product>.<item>``: settings of the reserves module.
RESERVE = "reserve."
#: How a cell says yes or no.
YES, NO = ("true", "yes", "1", "1.0"), ("false", "no", "0", "0.0")
#: The kind of a setting of the reserves module that is a list, which a cell cannot hold.
ROWS = "rows"


@lru_cache(maxsize=1)
def _read() -> dict[str, Any]:
    return json.loads(Path(__file__).with_name("market_names.json").read_text(encoding="utf-8"))


def groups() -> list[dict[str, str]]:
    """The groups in their order: ``group``, ``title`` and ``meaning``."""
    return _read()["groups"]


@lru_cache(maxsize=1)
def entries() -> dict[str, dict[str, Any]]:
    """Every name with what is known of it, in the order of the list."""
    return {e["name"]: e for e in _read()["names"]}


def entry(name: str) -> dict[str, Any]:
    """What is known of a name a part reads. A name that is not in the list is a mistake in the code, not in the sheet."""
    try:
        return entries()[name]
    except KeyError:
        raise LookupError(f"{name!r} is not in market_names.json, the list of names of {SHEET}") from None


def choices(name: str) -> tuple[str, ...]:
    """The words a name may have; empty where it is no choice."""
    return tuple(c["value"] for c in entry(name).get("choices", ()))


def limits(name: str) -> dict[str, float]:
    """``least`` and ``most`` of a number, those that are stated."""
    return {k: entry(name)[k] for k in ("least", "most") if k in entry(name)}


def needed() -> tuple[str, ...]:
    """The names without which no run starts."""
    return tuple(n for n, e in entries().items() if e.get("need") == "yes")


def find(name: str) -> dict[str, Any] | None:
    """The entry a name in the sheet belongs to: its own, or for ``reserve.<product>.<item>`` that of ``reserve.<item>``."""
    if name in entries():
        return entries()[name] if entries()[name].get("product") != "only" else None
    if not name.startswith(RESERVE):
        return None
    product, _, item = name[len(RESERVE):].rpartition(".")
    found = entries().get(f"{RESERVE}{item}")
    return found if product.strip() and found and found.get("product") != "never" else None


def _limit(e: dict[str, Any]) -> str:
    said = {"least": "{:g} or more", "above": "above {:g}", "most": "{:g} or less", "below": "below {:g}"}
    return " and ".join(text.format(e[k]) for k, text in said.items() if k in e)


def cell(name: str, value: Any) -> Any:
    """A value as the sheet should hold it. Raises ``ValueError`` with what the name may have where it does not fit."""
    e = find(name)
    if e is None or e["kind"] == ROWS:
        raise ValueError(f"{name}: {'no such name in ' + SHEET if e is None else e['about']}")
    kind, text = e["kind"], str(value).strip()
    if not text:
        raise ValueError(f"{name}: the value is blank")
    if kind == "choice":
        if text not in (known := choices(e["name"])):
            raise ValueError(f"{name}: {value!r} is not one of {', '.join(known)}")
        return text
    if kind == "yesno":
        if text.lower() not in (*YES, *NO):
            raise ValueError(f"{name}: {value!r} is not yes or no")
        return "yes" if text.lower() in YES else "no"
    if kind == "text":
        return text
    try:
        number = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number):
        raise ValueError(f"{name}: {value!r} is not a number")
    if kind == "whole" and not number.is_integer():
        raise ValueError(f"{name}: {value!r} is not a whole number")
    if number < e.get("least", -math.inf) or number > e.get("most", math.inf) or number <= e.get("above", -math.inf) or number >= e.get("below", math.inf):
        raise ValueError(f"{name}: {number:g} must be {_limit(e)}")
    return int(number) if number.is_integer() else number
