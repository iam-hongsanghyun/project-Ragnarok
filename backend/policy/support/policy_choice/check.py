"""What would stop a run with policies that are not mandatory, found before it begins."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace

from backend.app.exchange import ExchangeError, Tables, is_blank
from backend.app.exchange.lookups import Cells, names_in, rows_of
from ..policy_instruments import acting
from ..policy_reach import Reach
from ..policy_rules import PRIORITY, RULES
from backend.market.contracts.market_contracts import offered_to, seller_share
from backend.market.companies.project_finance.inputs import (
    HOURS,
    PROJECTS,
    Case,
    Held,
    Need,
    actors_of,
    basis,
    co2_need,
    contracts_of,
    covered_by,
    finance_row,
    loan_needs,
    policy_rows,
)
from backend.market.companies.project_finance.outlook import History
from .options import allowed
from .partners import PPA, stands
from .step import active, faults


def blanks(tables: Tables, policy: str, year: int, projects: Collection[str], choose: bool = True) -> list[str]:
    """Cells that may be blank in general and that the finance of a project needs in a year, in the words the run would stop with.

    What is needed is said by the functions the finance itself reads by (:func:`backend.market.companies.project_finance.inputs.loan_needs`, :func:`backend.market.companies.project_finance.inputs.co2_need`),
    asked for every actor who may build the project and every combination of policies it may have. Only blanks are looked for: another fault of a row is found elsewhere.

    Args:
        tables: The sheets of the year, with ``state_assets``.
        policy: The policy set; blank = none.
        year: Year of the decision.
        projects: Names of the projects whose finance is worked out in it.
        choose: Whether companies choose among policies in this run.
    """
    out: dict[tuple[str, int, str], str] = {}
    history, choose = History(tables), choose and active(tables, {"policy": policy})
    for p in rows_of(tables, PROJECTS):
        if str(p.row["project"]) not in projects:
            continue
        for actor, kind in actors_of(tables, p):
            plain = Case(tables, p, actor, kind, year, policy)
            try:
                f = finance_row(plain)
                if all(p.has(c) for c in ("debt_energy", "co2")) and all(f.has(c) for c in ("contract_dscr", "contract_spread")):
                    continue
                more = {c for _, c in allowed(Reach(tables).rules(policy), plain)} if choose else set()
            except ExchangeError:
                continue
            for case in (plain, *(replace(plain, taken=c, selected=year) for c in sorted(more, key=sorted))):
                for need in _needs(case, f, history):
                    if need.blank:
                        out.setdefault((need.cells.table, need.cells.number, need.column), need.said())
    return list(out.values())


def _needs(case: Case, finance: Cells, history: History) -> list[Need]:
    """What the finance of one combination needs. A part that has a fault of its own asks for nothing."""
    try:
        rows = policy_rows(case)
    except ExchangeError:
        return []
    out: list[Need] = []
    try:
        out += [n] if (n := co2_need(case, rows)) else []
    except ExchangeError:
        pass
    covered = ""
    if not (finance.has("contract_dscr") and finance.has("contract_spread")):
        try:
            covered = _covered(case, rows, finance, history)
        except (ExchangeError, ValueError):
            pass
    try:
        out += loan_needs(case, covered).values()
    except ExchangeError:
        pass
    return out


def _covered(case: Case, rows: dict[str, Cells], finance: Cells, history: History) -> str:
    """Which contract covers energy of the project: one that is stated or that a policy opens, or a ppa it may sign."""
    energy = HOURS * history.yearly_availability(case.project)
    sale = contracts_of(case, energy, case.project.whole("life_years", 1), basis(finance)[0], rows, Held(history=history))
    if said := covered_by(case, sale):
        return said
    if case.taken and PPA in case.taken and PPA in rows and not stands(case) and (offers := offered_to(case, names_in(rows[PPA].row["value"]))):
        return f"a {PPA} by offer {', '.join(offers)} may cover {case.name}"
    return ""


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
