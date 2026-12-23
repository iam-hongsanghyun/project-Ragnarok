"""The finance of one project, and what each instrument of a policy does to it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from ..exchange import ExchangeError, Row, Tables
from .cashflow import (
    CashFlow,
    Terms,
    Wacc,
    cash_flow,
    needed_price,
    price_path,
    wacc,
    yearly_cost,
    yearly_cost_by_annuity,
)
from .inputs import (
    HOURS,
    INSTRUMENTS,
    POLICIES,
    PROJECTS,
    Case,
    Setup,
    actors_of,
    basis,
    check_inputs,
    finance_row,
    find,
    lever,
    one_basis,
    policy_rows,
    rows_of,
    setup,
    variable_cost,
)
from .outlook import Expected, History, look


@dataclass(frozen=True)
class Finance:
    """A project worked out: its terms, needed price, cost of capital and outlook."""

    case: Case
    setup: Setup
    needed: float  # money of the start-up day (currency/MWh)
    flow: CashFlow  # at the needed price
    wacc: Wacc
    outlook: Expected | None
    expected: float | None  # price with contracts, level in money of the start-up day (currency/MWh)
    at_expected: CashFlow | None


def _path(s: Setup, market: float) -> np.ndarray:
    """Price of the energy by operating year: the contract for its share, the market for the rest."""
    covered = np.asarray(s.sale.covered)
    return covered * np.asarray(s.sale.price) + (1 - covered) * price_path(s.terms, market)


def _level(terms: Terms, path: np.ndarray) -> float:
    """The one price, in money of the start-up day, worth as much as the path at the return of equity."""
    worth = (1 + terms.equity_return) ** -np.arange(1.0, terms.life + 1)
    return float((path * worth).sum() / (price_path(terms, 1.0) * worth).sum())


def work_out(case: Case, history: History, date: str) -> Finance:
    """Finance of the project for its actor, the year of the decision and the policy.

    Raises:
        ExchangeError: a value is missing or does not fit.
        NoAnswer: the project sells nothing, or no price pays for it.
    """
    rows = policy_rows(case)
    outlook = look(case, history, variable_cost(case, rows), basis(finance_row(case)), date)
    energy = outlook.energy if outlook else HOURS * history.yearly_availability(case.project)
    s = setup(case, rows, energy)
    needed = needed_price(s.terms)
    flow = cash_flow(s.terms, price_path(s.terms, needed))
    path = _path(s, outlook.price) if outlook else None
    return Finance(case, s, needed, flow, wacc(s.terms, flow), outlook, _level(s.terms, path) if path is not None else None,
                   cash_flow(s.terms, path) if path is not None else None)


def guarantee_cost(s: Setup, flow: CashFlow) -> dict[str, float]:
    """What the guarantor bears over the loan, worth on the start-up day at the base rate (currency/MW).

    ``mean_loss`` is default rate x loss share x guaranteed balance. ``with_risk_price`` adds the stated yearly price of risk
    on the same balance: what a lender would ask for bearing it.
    """
    balance = s.guaranteed * flow.balances.get("market", np.zeros(s.terms.life + 1))[:-1]
    worth = float((balance * (1 + s.base_rate) ** -np.arange(1.0, s.terms.life + 1)).sum())
    mean = s.default_rate * s.loss_share * worth
    return {"mean_loss": mean, "with_risk_price": mean + s.risk_price * worth}


def _public(s: Setup, flow: CashFlow) -> dict[str, float]:
    """Money of others behind the policy, worth on the start-up day at the base rate (currency/MW)."""
    worth = (1 + s.base_rate) ** -np.arange(1.0, s.terms.life + 1)
    out = {"subsidy": s.terms.subsidy * float((s.terms.index(flow.spend_times) * (1 + s.base_rate) ** -flow.spend_times).mean())}
    rates = {x.name: x.rate for x in s.terms.loans}
    none = np.zeros(s.terms.life + 1)
    market, policy = flow.balances.get("market", none)[:-1], flow.balances.get("policy", none)[:-1]
    out["interest_support"] = s.support * float((market * worth).sum())
    out["cheap_loan"] = (s.base_rate - rates["policy"]) * float((policy * worth).sum()) if "policy" in rates else 0.0
    return out | {f"guarantee_{k}": v for k, v in guarantee_cost(s, flow).items()}


def _numbers(f: Finance) -> dict[str, Any]:
    """The headline numbers. WACC and yearly cost belong to the needed price."""
    s, flow = f.setup, f.flow
    cost = yearly_cost(s.terms, f.needed)
    no_connection = Terms(**{**s.terms.__dict__, "connection": 0.0})
    by_annuity = yearly_cost_by_annuity(s.terms, f.wacc.first_year)
    unit = s.terms.variable_cost * float(s.terms.index(0))
    return {
        "needed_price": f.needed, "expected_price": f.expected, "wacc_after_tax": f.wacc.after_tax, "wacc_before_tax": f.wacc.before_tax,
        "wacc_first_year": f.wacc.first_year, "debt_share": flow.debt_share, "loan_rate": f.wacc.parts["loan_rate"], "debt_per_mw": flow.debt,
        "debt_limited_by": flow.limited_by, "lowest_dscr": flow.lowest_dscr, "interest_during_building": flow.building_interest,
        "net_investment": s.terms.net_investment, "energy_per_mw": s.terms.energy, "yearly_cost": cost,
        "yearly_cost_without_connection": yearly_cost(no_connection, needed_price(no_connection)) if s.terms.subsidy <= s.terms.capex else None,
        "yearly_cost_by_annuity": by_annuity, "price_by_annuity": unit + by_annuity / s.terms.energy,
        "equity_value_at_expected_price": f.at_expected.npv_equity if f.at_expected else None,
    }


def _table(f: Finance, flow: CashFlow) -> list[Row]:
    columns = {"price": flow.price, "revenue": flow.revenue, "operating_cost": flow.operating_cost, "depreciation": flow.depreciation, "interest": flow.interest,
               "tax": flow.tax, "cfads": flow.cfads, "repaid": flow.repaid, "debt_service": flow.service, "equity": flow.equity,
               "loan_left": sum(flow.balances.values(), np.zeros(f.setup.terms.life + 1))[1:]}
    return [{"year": f.case.start + t, **{k: float(v[t]) for k, v in columns.items()}} for t in range(f.setup.terms.life)]


def _elsewhere(case: Case) -> list[str]:
    """Instruments of the policy that this part does not use: they act in the market, the grid or a tariff."""
    return sorted({str(r["instrument"]) for r in case.tables.get(POLICIES) or [] if case.policy and str(r["policy"]) == case.policy} - set(INSTRUMENTS))


def cases(tables: Tables, project: str, year: int, policy: str, actor: str | None = None, mw: float | None = None) -> Case:
    """The case of a named project; the actor is the only one who may build it, or must be named."""
    row = find(tables, PROJECTS, "project", project, "the request")
    may = actors_of(tables, row)
    if actor is not None and actor not in [a[0] for a in may]:
        raise row.stop(f"{actor!r} may not build it; {', '.join(a[0] for a in may)} may")
    if actor is None and len(may) > 1:
        raise row.stop(f"{len(may)} actors may build it, so name one: {', '.join(a[0] for a in may)}")
    name, kind = next(a for a in may if actor in (None, a[0]))
    return Case(tables, row, name, kind, year, policy, mw=mw)


def describe(tables: Tables, project: str, year: int, policy: str = "", actor: str | None = None, mw: float | None = None) -> dict[str, Any]:
    """Finance of one project as numbers per MW and by year.

    Args:
        tables: The exchanged tables.
        project: Name in ``RAGNAROK_SimProjects``.
        year: Year of the decision.
        policy: Name in ``RAGNAROK_SimPolicies``; blank = none.
        actor: Who would build it, when more than one may.
        mw: Size; blank = ``max_mw``. It matters for contracts of a stated quantity.

    Returns:
        Headline numbers, the items a policy can move, the public money behind the policy and the yearly cash flow.
    """
    check_inputs(tables)
    case = cases(tables, project, year, policy, actor, mw)
    f = work_out(case, History(tables), f"{year}-01-01")
    terms, inflation, money_year = basis(finance_row(case))
    look_ = f.outlook
    return {
        "project": case.name, "actor": case.actor, "policy": policy, "year": year, "start_year": case.start, "mw": case.size,
        "money": {"terms": terms, "inflation": inflation, "money_year": money_year, "prices": f"money of 1 January {case.start}" if terms == "nominal" else "real",
                  "return_of_equity": "after tax" if f.setup.terms.tax_rate else "no tax", "equity_return": f.setup.terms.equity_return},
        "numbers": _numbers(f), "items": {k: {"value": v, "unit": u} for k, (v, u) in f.setup.items.items()},
        "contracts": list(f.setup.sale.names), "public_money": _public(f.setup, f.flow),
        "outlook": None if look_ is None else {"market_price": look_.price, "sold_share": look_.sold_share, "curtailed_share": look_.curtailed_share,
                                               "curtailed_is_paid": look_.compensated, "price_change_by_building": look_.from_building, "years": list(look_.years)},
        "cash_flow": _table(f, f.flow), "cash_flow_at_expected_price": _table(f, f.at_expected) if f.at_expected else None,
        "not_used_here": _elsewhere(case),
        "notes": [*f.setup.notes, *([] if look_ else ["RAGNAROK_SimOutlooks has no row for the project: all available energy is sold and there is no expected price."])],
    }


def _step(base: Finance, moved: Finance) -> dict[str, Any]:
    """What changed from one finance to the other: the items first, then what follows from them."""
    before, after = base.setup.items, moved.setup.items
    a, b = _numbers(base), _numbers(moved)
    return {
        "items": [{"item": k, "from": before[k][0], "to": after[k][0], "change": after[k][0] - before[k][0], "unit": after[k][1]}
                  for k in after if abs(after[k][0] - before[k][0]) > 1e-12 * max(1.0, abs(before[k][0]))],
        "results": {k: {"from": a[k], "to": b[k], "change": b[k] - a[k] if a[k] is not None and b[k] is not None else None}
                    for k in ("wacc_after_tax", "wacc_before_tax", "debt_share", "loan_rate", "needed_price", "expected_price", "yearly_cost")},
    }


def _named(tables: Tables, actor: str | None) -> list[str]:
    """Every project, or those the actor may build."""
    return [str(p.row["project"]) for p in rows_of(tables, PROJECTS) if actor is None or actor in [a[0] for a in actors_of(tables, p)]]


def compare(tables: Tables, projects: list[str], policies: list[str], year: int, actor: str | None = None) -> dict[str, Any]:
    """Each policy against no policy, for each project, with the path of every instrument.

    No ``projects`` means all the actor may build, no ``policies`` all of ``RAGNAROK_SimPolicies``.

    ``alone`` is one instrument put on the base case by itself, so its effect does not depend on an order. ``together`` is the
    whole policy. ``interaction`` is what is left between the sum of the first and the second.
    """
    check_inputs(tables)
    policies = policies or list(dict.fromkeys(str(c.row["policy"]) for c in rows_of(tables, POLICIES)))
    found = [cases(tables, name, year, "", actor) for name in projects or _named(tables, actor)]
    if not found:
        raise ExchangeError(f"{PROJECTS}: no project{f' that {actor} may build' if actor else ''}")
    terms, inflation, money_year = one_basis(tables, [c.project.text("finance") for c in found])
    history, date = History(tables), f"{year}-01-01"
    out = []
    for case in found:
        base = work_out(case, history, date)
        results = []
        for policy in policies:
            whole = Case(**{**case.__dict__, "policy": policy})
            full = work_out(whole, history, date)
            together = _step(base, full)
            alone = []
            for name in dict.fromkeys(lever(i) for i in policy_rows(whole)):
                if name in {lever(i) for i in INSTRUMENTS}:
                    alone.append({"instrument": name, **_step(base, work_out(Case(**{**whole.__dict__, "levers": frozenset({name})}), history, date))})
            left = {k: together["results"][k]["change"] - sum(x["results"][k]["change"] for x in alone)
                    for k in ("wacc_after_tax", "needed_price") if together["results"][k]["change"] is not None and all(x["results"][k]["change"] is not None for x in alone)}
            results.append({"policy": policy, "numbers": _numbers(full), "public_money": _public(full.setup, full.flow), "contracts": list(full.setup.sale.names),
                            "alone": alone, "together": together, "interaction": left, "not_used_here": _elsewhere(whole), "notes": list(full.setup.notes)})
        out.append({"project": case.name, "actor": case.actor, "equity_return": base.setup.terms.equity_return, "base": _numbers(base), "policies": results})
    return {"year": year, "money": {"terms": terms, "inflation": inflation, "money_year": money_year}, "projects": out}
