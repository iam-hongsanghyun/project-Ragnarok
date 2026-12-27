"""LT optimised: what is built, widened and closed at least cost, as decisions that the finance part takes like those of the companies.

The solves are those of :mod:`backend.market.structure.stages.market_baseline` (equations there). They need nothing of the other stages but the state, so LT can be
optimised while PASA, MT and ST are simulated.
"""

from __future__ import annotations

import json

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_baseline import ways
from ..market_baseline.demand import yearly_decisions
from ..market_baseline.inputs import settings_of
from . import notes, policy

ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
is_blank = use("exchange.is_blank")
AGE = use("retirement_app.AGE")
RULE_COLUMN = use("retirement_app.RULE_COLUMN")

#: ``yearly``: solved at every LT step with what is known then. ``whole``: all years to ``last_year`` in the first step, carried out year by year.
WAYS = ("yearly", "whole")


def lt(tables: Tables, step: Row, way: str) -> Tables:
    """The decisions of the years of ``step``.

    Args:
        tables: the project's sheets of all years, ``state_assets`` and ``state_memory``.
        step: the ``LT`` step; its years are those of ``start`` and ``end``. What is decided for all of them is decided on what is known in the first.
        way: one of :data:`WAYS`.

    Returns:
        ``decisions`` (``build``, ``expand_line``, ``retire``, ``annual_demand``; ``time`` is the year they belong to, which for a longer step can be a later one:
        see :func:`of_year`) and ``state_memory`` (what the solve expects of each year, the plan of ``whole``, notes).

    Raises:
        ExchangeError: a value is missing or wrong, or the demand cannot be met.
    """
    if way not in WAYS:
        raise ExchangeError(f"LT optimised: way is {way!r}, not one of {', '.join(WAYS)}")
    first, last = int(str(step["start"])[:4]), int(str(step["end"])[:4])
    said = str(step.get("policy")) if not is_blank(step.get("policy")) else ""
    settings, memory, decided = settings_of(tables), [], []
    texts = policy.notes(tables, step, "LT")
    if way == "yearly":
        choice, answers = ways.decide_year(tables, first, said, last - first + 1)
        memory = ways.expected("yearly", answers)
        texts += [t for a in answers.values() for t in a.notes]
        for year in range(first, last + 1) if answers else ():
            decided += ways.decisions(tables, step, choice, answers, year)
    else:
        known = tables
        for year in range(first, last + 1):
            found = ways.whole_year(known, step, year)
            memory += found["state_memory"]
            known = {**known, "state_memory": [*(known.get("state_memory") or []), *found["state_memory"]]}
            decided += found["decisions"]
        texts += [t for r in memory if r["decision"] == ways.EXPECTED for t in json.loads(r["value"])["notes"]]
    decided, again = _once(tables, decided)
    if again:
        texts.append(f"Decided before in the same year and not again: {', '.join(again)}.")
    for year in range(first, last + 1):
        decided += yearly_decisions(tables, settings, step, year)
    out = {"decisions": decided, "state_memory": [*memory, *notes.rows("LT", step, list(dict.fromkeys(texts)))]}
    for name, rows in out.items():
        check(name, rows)
    return out


def _once(tables: Tables, decided: list[Row]) -> tuple[list[Row], list[str]]:
    """Without what an earlier LT step of the same year has decided: finance takes one decision per project, owner and year."""
    before = {(str(a["project"]), int(a["decided_year"])) for a in tables.get("state_assets") or [] if not is_blank(a.get("project")) and not is_blank(a.get("decided_year"))}
    closing = {str(a["asset"]) for a in tables.get("state_assets") or [] if not is_blank(a.get("retire_year")) and a.get(RULE_COLUMN) != AGE}
    kept, again = [], []
    for r in decided:
        done = str(r["subject"]) in closing if r["kind"] == "retire" else (str(r["subject"]), int(r["time"])) in before
        (again if done else kept).append(r)
    return kept, [str(r["subject"]) for r in again]


def of_year(decisions: list[Row], year: int) -> list[Row]:
    """The decisions finance takes in ``year``. Closing is told in the year it is decided; the rows of a later year wait for its turn."""
    return [r for r in decisions if r["kind"] == "retire" or int(str(r["time"])[:4]) == year]
