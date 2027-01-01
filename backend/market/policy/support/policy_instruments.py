"""The instruments a row of ``RAGNAROK_SimPolicies`` may have: ``policy_instruments.json`` is the one list, with meaning, units and limits.

Every part takes its instruments, their units and limits from here, and asks here whether a row is switched on. ``instruments`` have ``name``, ``block``
(those of a block only work together), ``kind`` (number, whole, contract, offer, actor), ``units``, ``need`` (``yes``: the block needs it; ``stated``: where
the loan terms of the project are stated; ``no``), ``from_risk`` (what it is where the loan terms follow from risk: ``unused`` or ``optional``), ``least``,
``rate`` (a rate, real or nominal), ``plants`` (the component sheets whose standing plants it acts on), ``plant_year`` (``decided``: for a
plant whose year of decision is known that one counts, not the year of operation), ``above`` (a number has to be more than this), ``most`` (the most a number may be; ``null``: no such limit), ``bid`` (the units in which a company can bid for it), ``lines`` (it is for lines of the grid only), ``formulas`` (names in ``project_finance/formulas.py``), ``about`` and
``unstated`` (what holds without a row). ``meaning`` is the same in the words of ``docs/market-exchange.md``. A share (unit ``0-1``) is 1 at most, unless ``most`` says otherwise.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
NO = use("exchange.NO")
YES = use("exchange.YES")

SHEET = "RAGNAROK_SimPolicies"
#: Sets the required return of equity of the projects it reaches, in place of that of their finance row. What is compared then differs by it too, which the results show.
EQUITY_RETURN = "equity_return"
#: Other spellings of unit words that a sheet may hold. The escapes are the Korean words for currency, won, year, actor, contract and offer, which earlier sheets have.
_WORDS = {"\ud1b5\ud654": "currency", "\uc6d0": "currency", "\ub144": "year", "yr": "year", "\uc8fc\uccb4": "actor", "\uacc4\uc57d": "contract", "\uc81c\uc548": "offer", "tco2": "t"}


@lru_cache(maxsize=1)
def listed() -> dict[str, list[dict[str, Any]]]:
    """``groups`` (what an instrument changes), ``blocks`` and ``instruments``, each in the order of the list."""
    return json.loads(Path(__file__).with_name("policy_instruments.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def entries() -> dict[str, dict[str, Any]]:
    """Every instrument with what is known of it."""
    return {e["name"]: e for e in listed()["instruments"]}


def entry(name: str) -> dict[str, Any]:
    """What is known of an instrument a part reads. One that is not in the list is a mistake in the code, not in the sheet."""
    try:
        return entries()[name]
    except KeyError:
        raise LookupError(f"{name!r} is not in policy_instruments.json, the list of instruments of {SHEET}") from None


@lru_cache(maxsize=1)
def blocks() -> dict[str, tuple[str, ...]]:
    """Block -> its instruments. An instrument that works by itself is a block of one."""
    return {b["block"]: tuple(n for n, e in entries().items() if e["block"] == b["block"]) for b in listed()["blocks"]}


def for_lines(name: Any) -> bool:
    """Whether an instrument is for the lines of the grid, not for plants and projects."""
    return bool(entries().get(str(name), {}).get("lines"))


def use_of(name: str, from_risk: bool) -> str:
    """``needed``, ``optional`` or ``unused``: what an instrument is to its block for a project whose loan terms follow from risk, or are stated."""
    e = entry(name)
    if e["need"] == "stated":
        return e["from_risk"] if from_risk else "needed"
    return "needed" if e["need"] == "yes" else "optional"


def pays_lines(block: str) -> bool:
    """Whether a policy pays for lines of the grid. No company builds one as a project, so nobody chooses it, applies for it or bids for it."""
    return any(for_lines(n) for n in blocks()[block])


def needed(block: str, from_risk: bool) -> tuple[str, ...]:
    """What a block needs to work."""
    return tuple(n for n in blocks()[block] if use_of(n, from_risk) == "needed")


def unit_of(text: Any) -> str:
    """A unit in one spelling: ``currency/MW/yr`` and ``currency/MW/year`` are the same."""
    return "/".join(_WORDS.get(w.strip().lower(), w.strip()) for w in str(text).split("/"))


def is_on(row: Row, number: int) -> bool:
    """Whether row ``number`` (from 1) is switched on: a blank ``active`` is on. A row that is off keeps its numbers and does nothing."""
    if is_blank(row.get("active")):
        return True
    said = str(row["active"]).strip().lower()
    if said not in (*YES, *NO):
        raise ExchangeError(f"{SHEET}, row {number}: active is {row['active']!r}; it can be yes or no, blank = yes")
    return said in YES


def rows_of_set(tables: Tables, policy: object) -> list[tuple[int, Row]]:
    """The rows of a policy set with their numbers (from 1), those that are off among them. No name has no rows."""
    return [] if is_blank(policy) else [(i, r) for i, r in enumerate(tables.get(SHEET) or [], start=1) if str(r.get("policy")) == str(policy)]


def refuse_unknown_set(tables: Tables, policy: object) -> None:
    """Refuse a policy set that has no row. Blank is the case without one.

    Raises:
        ExchangeError: There is none of this name.
    """
    if not is_blank(policy) and not rows_of_set(tables, policy):
        raise ExchangeError(f"{SHEET}: no row with policy {policy!r}. Leave the policy blank for the case without one")


def acting(tables: Tables, policy: object, instrument: str | None = None) -> list[tuple[int, Row]]:
    """The rows of a policy set that are switched on, or those of one instrument: what every part reads."""
    return [(i, r) for i, r in rows_of_set(tables, policy) if (instrument is None or r.get("instrument") == instrument) and is_on(r, i)]


def switched_on(rows: list[Row]) -> list[Row]:
    """The rows of the sheet without those that are off."""
    return [r for i, r in enumerate(rows, start=1) if is_on(r, i)]


def closed_contracts(tables: Tables, policy: object = None) -> set[str]:
    """Contracts that only a policy opens (``long_contract``) and this one does not. A row that is off still says so, and opens nothing."""
    named = {str(r["value"]) for r in tables.get(SHEET) or [] if r.get("instrument") == "long_contract"}
    return named - {str(r["value"]) for _, r in acting(tables, policy, "long_contract")}


def limits(name: str, unit: str) -> tuple[float | None, float | None]:
    """The least and the most a number may be in a unit; ``None``: no such limit."""
    e = entry(name)
    return e.get("least"), e.get("most", 1 if unit == "0-1" else None)


def cell(name: str, value: Any, unit: str) -> Any:
    """A value as the sheet should hold it. Raises ``ValueError`` with what the instrument may have where it does not fit."""
    e = entry(name)
    if unit_of(unit) not in e["units"]:
        raise ValueError(f"unit of {name} is {unit!r}; it can be {', '.join(e['units'])}")
    if is_blank(value) or not str(value).strip():
        raise ValueError(f"{name}: the value is blank")
    if e["kind"] in ("contract", "offer", "actor"):
        return str(value).strip()
    try:
        out = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        out = math.nan
    if not math.isfinite(out):
        raise ValueError(f"{name}: {value!r} is not a number")
    if e["kind"] == "whole" and not out.is_integer():
        raise ValueError(f"{name}: {value!r} is not a whole number")
    least, most = limits(name, unit_of(unit))
    if (least is not None and out < least) or (most is not None and out > most):
        raise ValueError(f"{name}: {out:g} must be " + " and ".join(t for t in (f"{least:g} or more" if least is not None else "", f"{most:g} or less" if most is not None else "") if t))
    if (above := e.get("above")) is not None and out <= above:
        raise ValueError(f"{name}: {out:g} must be above {above:g}")
    return int(out) if out.is_integer() else out
