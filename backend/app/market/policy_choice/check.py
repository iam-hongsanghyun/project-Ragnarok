"""What would stop a run with policies that are not mandatory, found before it begins."""

from __future__ import annotations

from dataclasses import replace

from ..exchange import ExchangeError, Tables, is_blank
from ..exchange.policy_instruments import acting
from ..exchange.policy_reach import Reach
from ..exchange.policy_rules import PRIORITY, RULES
from ..market_contracts import seller_share
from ..project_finance.inputs import PROJECTS, Case, actors_of, policy_rows, rows_of
from .options import allowed
from .partners import PPA
from .step import active, faults


def problems(tables: Tables, policy: str, years: list[int]) -> tuple[list[str], list[str]]:
    """``(problems, notes)`` of the rules of a policy set for decisions in ``years``. Nothing where every policy is mandatory and none has a limit."""
    try:
        rules = Reach(tables).rules(policy)
    except ExchangeError as exc:
        return [str(exc)], []
    out = faults(rules, tables)
    if not active(tables, {"policy": policy}):
        return out, []
    if any(rules.rules[b].allocation == PRIORITY for b in rules.limited):
        blank = [str(p.row.get("project")) for p in rows_of(tables, PROJECTS) if is_blank(p.row.get("priority"))]
        if blank:
            out.append(f"{PROJECTS}: priority of {', '.join(blank)} is blank, and a limit is shared out by priority ({RULES})")
    # A row acts in the same years for everyone, so only years in which one begins or ends can be new.
    turns = {int(float(r[c])) + more for _, r in acting(tables, policy) for c, more in (("from_year", 0), ("to_year", 1)) if not is_blank(r.get(c))}
    if acting(tables, policy, PPA):
        for year in dict.fromkeys(years):
            try:
                seller_share(tables, year)
            except ExchangeError as exc:
                out.append(str(exc))
    most = 0
    for year in [y for k, y in enumerate(years) if k == 0 or y in turns]:
        for p in rows_of(tables, PROJECTS):
            for actor, kind in actors_of(tables, p):
                case = Case(tables, p, actor, kind, year, policy)
                found = allowed(rules, case)
                most = max(most, len({c for _, c in found}))
                for block in sorted({b for _, c in found for b in c}):
                    try:
                        policy_rows(replace(case, taken=frozenset({block})))
                    except ExchangeError as exc:
                        out.append(str(exc))
    return list(dict.fromkeys(out)), [f"policy: a project may have up to {most} combinations of policies, and the finance of each is worked out in every yearly step"]
