"""Finance of candidate projects (WACC, needed price) and projects under construction.

The yearly step asks this part twice: before the decisions, for what the actors may see, and after them, to apply them. Both
are the same call, :func:`run`; it applies the decisions of the step that the tables hold, and never one twice.

In a run without LT the same call only carries out what is due. In a run without ST a year may have no price: then the projects have a WACC and
a needed price, and no expected price.
"""

from __future__ import annotations

import logging

from backend.app.exchange import ExchangeError, Row, Tables, is_blank
from backend.app.exchange.lookups import is_optimised, runs_in
from backend.policy.support.policy_bids import paid_of, with_paid
from backend.policy.support.policy_reach import applicants, chooses
from backend.policy.support.policy_rules import awards
from backend.app.market.project_finance.assets import (
    ASSETS,
    LOANS,
    NEVER,
    PAYMENTS,
    advance,
    begin_within_limits,
    build,
    carry_loans,
    expand,
    finish_lines,
    name_projects,
    retire,
    waiting_in_order,
)
from .cashflow import NoAnswer
from .grid import STATE, Grid
from .grid import used as grid_is_financed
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
from .outlook import History, NoPrice, year_of
from .project import Finance, compare, describe, work_out
from .risk import LoanTermsError
from backend.app.expansion import total_limits  # the module, not its names: it may be half loaded here

__all__ = ["NoAnswer", "compare", "contracts_offered_by_policy", "describe", "run"]
_log = logging.getLogger("pypsa.solver")


def run(tables: Tables, step: Row) -> Tables:
    """The yearly step: what is online, what is being built, new loans, and the needed and expected price of each project.

    Args:
        tables: The exchanged tables: inputs, state, the prices and dispatch of the years the outlook looks at, and ``decisions``
            once they are made. They are not changed.
        step: The row of ``step``. A step of another stage than ``LT`` returns nothing.

    Returns:
        Whole ``state_assets``, ``state_loans`` and ``state_loan_payments``, ``state_grid`` where the project says who finances the grid, this part's rows of ``seen``, and
        ``project_finance`` with the numbers behind them. A project that is built to its full size has no rows, and one that sells nothing only says why.

    Raises:
        ExchangeError: a value is missing, does not fit, or a decision breaks a rule.
    """
    if step["stage"] != "LT":
        return {}
    check_inputs(tables, (ASSETS, LOANS, PAYMENTS, "decisions"))
    date, year = str(step["start"]), year_of(step["start"])
    policy = "" if is_blank(step.get("policy")) else str(step["policy"])
    assets, loans, payments = ([dict(r) for r in tables.get(name) or []] for name in (ASSETS, LOANS, PAYMENTS))

    name_projects(tables, assets)
    finish_lines(tables, assets, year)
    advance(assets, year)
    retire(tables, step, assets, year)
    grid = Grid(tables, policy, loans, payments, assets) if grid_is_financed(tables) else None
    if grid is not None:
        grid.stand(year)
    expand(tables, step, assets, year, grid)
    build(tables, step, assets, year)
    now = {**tables, ASSETS: assets}
    selected, by_bid = awards(now, policy), paid_of(now, policy)

    def terms(asset: Row) -> Finance | None:
        """What a plant that begins now costs and borrows, at the price its owner expects."""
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
            found, no_price = _worked_out(case, History(others), date, step)
        except NoAnswer as why:
            raise project.stop(str(why)) from why
        if no_price is not None and found.setup.terms.loans:
            raise project.stop(f"{asset['asset']} begins to be built, and its loan is sized at the expected price. {no_price}") from no_price
        if found.at_expected is None and found.setup.terms.loans:
            raise project.stop("RAGNAROK_SimOutlooks has no row for it, so its loan cannot be sized")
        return None if found.at_expected is None else found

    begun = begin_within_limits(tables, assets, year, loans, payments, [] if grid is None else grid.rows, terms)
    history, financed = History(now), {} if grid is None else {STATE: grid.rows}
    carry_loans(loans, payments, year)
    if not runs_in(step, "LT"):
        _log.info("project finance %d: LT does not run; %d assets, %d begun, %d loans", year, len(assets), len(begun), len(loans))
        return {"seen": [], ASSETS: assets, LOANS: loans, PAYMENTS: payments, **financed}

    seen: list[Row] = []
    numbers: list[Row] = []
    building: dict[str, float] = {}
    for a in assets:
        if a["status"] in ("waiting", "building") and a["component"] not in GRID:
            carrier = history.place(a)[1]
            building[carrier] = building.get(carrier, 0.0) + float(a["mw"])
    seen += [{"actor": "all", "name": "under_construction", "item": c, "time": year, "value": mw, "unit": "MW"} for c, mw in building.items()]

    totals = total_limits.Totals(now)
    held = totals.queue(assets, waiting_in_order(assets, year), year)[0] if totals else []
    if totals:
        seen += _limits_seen(totals, assets, held, year)

    projects = rows_of(now, PROJECTS)
    if projects:
        one_basis(now, [p.text("finance") for p in projects])
    chosen = chooses(now, policy) or bool(applicants(now))
    for p in projects:
        name = str(p.row["project"])
        left = p.number_in("max_mw", 0) - sum(float(a["mw"]) for a in assets if a.get("project") == name and a["status"] != "retired")
        if left <= 0:
            continue
        if totals:
            left = min(left, totals.room(totals.of_project(p), year + p.whole("lead_years"), held))
            if left <= 0:  # it may be decided again when there is room
                seen += [{"actor": actor, "name": "buildable_mw", "item": name, "time": year, "value": 0, "unit": "MW"} for actor, _ in actors_of(now, p)]
                continue
        for actor, kind in actors_of(now, p):
            try:
                f, _ = _worked_out(Case(now, p, actor, kind, year, policy, mw=left), history, date, step)
            except (NoAnswer, ExchangeError) as why:
                # Where companies choose among policies, one of those may be what brings the loan, so a project without one is not a fault.
                if isinstance(why, ExchangeError) and not (chosen and isinstance(why.__cause__, LoanTermsError)):
                    raise
                _log.warning("project finance: %s cannot be built by %s in %d: %s", name, actor, year, why)
                seen.append({"actor": actor, "name": "buildable_mw", "item": name, "time": year, "value": 0, "unit": "MW"})
                numbers.append({"time": year, "project": name, "actor": actor, "start_year": year + p.whole("lead_years"), "mw": left, "note": str(why)})
                continue
            if f.expected is None and _is_read(step):
                raise p.stop("RAGNAROK_SimOutlooks has no row for it, so it has no expected price")
            seen += [{"actor": actor, "name": n, "item": name, "time": f.case.start, "value": v, "unit": u} for n, v, u in (
                ("needed_price", f.needed, "currency/MWh"), ("expected_price", f.expected, "currency/MWh"), ("buildable_mw", left, "MW")) if v is not None]
            numbers.append({"time": year, "project": name, "actor": actor, "start_year": f.case.start, "mw": left, "needed_price": f.needed,
                            "expected_price": f.expected, "wacc_after_tax": f.wacc.after_tax, "wacc_before_tax": f.wacc.before_tax,
                            "debt_share": f.flow.debt_share, "loan_rate": f.wacc.parts["loan_rate"], "dscr": f.flow.lowest_dscr})
    _log.info("project finance %d: %d assets, %d begun, %d loans, %d rows seen", year, len(assets), len(begun), len(loans), len(seen))
    return {"seen": seen, "project_finance": numbers, ASSETS: assets, LOANS: loans, PAYMENTS: payments, **financed}


def _is_read(step: Row) -> bool:
    """Whether companies decide by the expected price, which ST can give."""
    return runs_in(step, "ST") and not is_optimised(step, "LT")


def _worked_out(case: Case, history: History, date: str, step: Row) -> tuple[Finance, NoPrice | None]:
    """The finance of a project, and why it has no expected price: only where nobody decides by it, or without ST, may a run go on without one."""
    try:
        return work_out(case, history, date), None
    except NoPrice as why:
        if _is_read(step):
            raise
        return work_out(case, history, date, expect=False), why


def _limits_seen(totals: total_limits.Totals, assets: list[Row], held: list[total_limits.Held], year: int) -> list[Row]:
    """What is left of each total, to all; and to its owner the MW of a decision that ended this year or last because there is no room. ``note`` of its row says why."""
    out = [{"actor": "all", "name": "room_mw", "item": item, "time": year, "value": mw, "unit": "MW"} for item, mw in totals.left(held, year).items()]
    for a in assets:
        if str(a.get("note") or "").startswith(NEVER) and int(a["retire_year"]) >= year - 1:
            out.append({"actor": a["actor"], "name": "not_begun_mw", "item": a["asset"], "time": a["retire_year"], "value": float(a["mw"]), "unit": "MW"})
    for text in totals.exceeded(held, year):
        _log.warning("project finance: %s", text)
    return out
