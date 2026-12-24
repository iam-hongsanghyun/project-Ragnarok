r"""One entry for every unit that closes: which, when, by which rule, and the fixed cost that ends. The ledger, the market runs and the results use it.

Algorithm:
    $$ E_i = f_i\, P_i $$
    ASCII: E = f * P

    :math:`E_i`: fixed cost that ends with the closing (currency per year), :math:`f_i`: fixed cost of the unit (currency per MW and year,
    :func:`.fixed_cost.per_year`), :math:`P_i`: capacity that closes (MW).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .age import end_year

#: Why a unit closed. ``economics``: whoever decides (its owner, or the least-cost plan) closed it. ``age``: ``build_year`` + ``lifetime`` is reached.
#: ``stated``: the year of closing was given with the fleet, and it is not the end of its lifetime.
ECONOMICS, AGE, STATED = "economics", "age", "stated"
RULES = (ECONOMICS, AGE, STATED)
#: Column of ``state_assets`` that keeps the rule until the year of closing comes.
RULE_COLUMN = "retire_rule"


def rule_of(asset: dict[str, Any], row: dict[str, Any]) -> str:
    """The rule by which an asset with a ``retire_year`` closes. ``row``: its row of the component sheet."""
    kept = str(asset.get(RULE_COLUMN) or "")
    if kept in RULES:
        return kept
    return AGE if end_year(row) == float(asset["retire_year"]) else STATED


def entry(*, year: int | None, component: str, name: str, carrier: str, mw: float, rule: str, per_mw: float, **more: Any) -> dict[str, Any]:
    """One closing as the results show it. MW; currency per MW and year, and per year."""
    return {"year": year, "component": component, "name": name, "carrier": carrier, "mw": mw, "rule": rule, "fixedCostPerMwYear": per_mw, "fixedCostEnds": per_mw * mw, **more}


def by_age(rows: Iterable[tuple[str, dict[str, Any], float]], periods: list[int], cost: Callable[[str, dict[str, Any]], float], **more: Any) -> list[dict[str, Any]]:
    """The units that reach the end of their lifetime within a run with investment periods.

    Args:
        rows: ``(component, row, MW)`` of the units; ``row`` with ``name``, ``carrier``, ``build_year`` and ``lifetime``.
        periods: the investment periods (calendar years), in order.
        cost: fixed cost of a unit (currency per MW and year).
        more: further fields of every entry.

    Returns:
        :func:`entry` per unit, first closed first, with ``period``: the first period that is without it. Units that are gone before the first period closed before the run.
    """
    out = []
    for component, row, mw in rows:
        end = end_year(row)
        without = next((p for p in periods if end is not None and p >= end), None)
        if end is None or without is None or without == periods[0] or not mw > 0:
            continue
        out.append(entry(year=int(end), component=component, name=str(row["name"]), carrier=str(row.get("carrier") or ""), mw=mw, rule=AGE,
                         per_mw=cost(component, row), period=without, **more))
    return sorted(out, key=lambda e: e["year"])
