"""Finance of candidate projects (WACC, needed price) and projects under construction.

The yearly step asks this part twice: before the decisions, for what the actors may see, and after them, to apply them. Both
are the same call, :func:`run`; it applies the decisions of the step that the tables hold, and never one twice.
"""

from __future__ import annotations

import logging

from ..exchange import ExchangeError, Row, Tables, is_blank
from ..exchange.policy_bids import paid_of, with_paid
from ..exchange.policy_reach import applicants, chooses
from ..exchange.policy_rules import awards
from .assets import (
    ASSETS,
    LOANS,
    PAYMENTS,
    advance,
    build,
    carry_loans,
    expand,
    finish_lines,
    new_loans,
    retire,
    start_building,
)
from .cashflow import NoAnswer
from .inputs import (
    GRID,
    PROJECTS,
    Case,
    actors_of,
    check_inputs,
    contracts_offered_by_policy,
    find,
    one_basis,
    rows_of,
)
from .outlook import History, year_of
from .project import compare, describe, work_out
from .risk import LoanTermsError

__all__ = ["NoAnswer", "compare", "contracts_offered_by_policy", "describe", "run"]
_log = logging.getLogger("pypsa.solver")


def run(tables: Tables, step: Row) -> Tables:
    """The yearly step: what is online, what is being built, new loans, and the needed and expected price of each project.

    Args:
        tables: The exchanged tables: inputs, state, the prices and dispatch of the years the outlook looks at, and ``decisions``
            once they are made. They are not changed.
        step: The row of ``step``. A step of another stage than ``LT`` returns nothing.

    Returns:
        Whole ``state_assets``, ``state_loans`` and ``state_loan_payments``, and this part's rows of ``seen``. A project that
        is built to its full size has no rows in ``seen``, nor has one that sells nothing (logged).

    Raises:
        ExchangeError: a value is missing, does not fit, or a decision breaks a rule.
    """
    if step["stage"] != "LT":
        return {}
    check_inputs(tables, (ASSETS, LOANS, PAYMENTS, "decisions"))
    date, year = str(step["start"]), year_of(step["start"])
    policy = "" if is_blank(step.get("policy")) else str(step["policy"])
    assets, loans, payments = ([dict(r) for r in tables.get(name) or []] for name in (ASSETS, LOANS, PAYMENTS))

    names = {str(p.row["project"]) for p in rows_of(tables, PROJECTS)}
    for a in assets:
        if is_blank(a.get("project")) and str(a["asset"]) in names:
            a["project"] = a["asset"]  # a blank project means the one of the same name

    finish_lines(tables, assets, year)
    advance(assets, year)
    retire(tables, step, assets, year)
    expand(tables, step, assets, year)
    build(tables, step, assets, year)
    begun = start_building(tables, assets, year)
    now = {**tables, ASSETS: assets}
    history, selected, by_bid = History(now), awards(now, policy), paid_of(now, policy)

    for asset in begun:
        project = find(now, PROJECTS, "project", asset["project"], ASSETS)
        kind = next(k for n, k in actors_of(now, project) if n == asset["actor"])
        # The plant itself is not competition for its own price.
        others = {**now, ASSETS: [a for a in assets if a is not asset]}
        try:
            key = (str(asset["project"]), str(asset["actor"]), int(asset["decided_year"])) if selected and not is_blank(asset.get("decided_year")) else None
            own = None if key is None else selected.get(key)
            terms = with_paid(others, policy, None if key is None else by_bid.get(key))
            case = Case(terms, project, str(asset["actor"]), kind, year, policy, mw=float(asset["mw"]), taken=own,
                        selected=None if own is None or key is None else key[2])
            found = work_out(case, History(others), date)
        except NoAnswer as why:
            raise project.stop(str(why)) from why
        if found.at_expected is None and found.setup.terms.loans:
            raise project.stop("RAGNAROK_SimOutlooks has no row for it, so its loan cannot be sized")
        if found.at_expected is not None:
            new_loans(asset, found, loans, payments)
    carry_loans(loans, payments, year)

    seen: list[Row] = []
    building: dict[str, float] = {}
    for a in assets:
        if a["status"] in ("waiting", "building") and a["component"] not in GRID:
            carrier = history.place(a)[1]
            building[carrier] = building.get(carrier, 0.0) + float(a["mw"])
    seen += [{"actor": "all", "name": "under_construction", "item": c, "time": year, "value": mw, "unit": "MW"} for c, mw in building.items()]

    projects = rows_of(now, PROJECTS)
    if projects:
        one_basis(now, [p.text("finance") for p in projects])
    chosen = chooses(now, policy) or bool(applicants(now))
    for p in projects:
        name = str(p.row["project"])
        left = p.number_in("max_mw", 0) - sum(float(a["mw"]) for a in assets if a.get("project") == name and a["status"] != "retired")
        if left <= 0:
            continue
        for actor, kind in actors_of(now, p):
            try:
                f = work_out(Case(now, p, actor, kind, year, policy, mw=left), history, date)
            except (NoAnswer, ExchangeError) as why:
                # Where companies choose among policies, one of those may be what brings the loan, so a project without one is not a fault.
                if isinstance(why, ExchangeError) and not (chosen and isinstance(why.__cause__, LoanTermsError)):
                    raise
                _log.warning("project finance: %s cannot be built by %s in %d: %s", name, actor, year, why)
                seen.append({"actor": actor, "name": "buildable_mw", "item": name, "time": year, "value": 0, "unit": "MW"})
                continue
            if f.expected is None:
                raise p.stop("RAGNAROK_SimOutlooks has no row for it, so it has no expected price")
            seen += [{"actor": actor, "name": n, "item": name, "time": f.case.start, "value": v, "unit": u} for n, v, u in (
                ("needed_price", f.needed, "currency/MWh"), ("expected_price", f.expected, "currency/MWh"), ("buildable_mw", left, "MW"))]
    _log.info("project finance %d: %d assets, %d begun, %d loans, %d rows seen", year, len(assets), len(begun), len(loans), len(seen))
    return {"seen": seen, ASSETS: assets, LOANS: loans, PAYMENTS: payments}
