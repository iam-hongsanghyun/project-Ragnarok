"""The finance of one project, and what each instrument of a policy does to it."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from backend.app.exchange import Row, Tables
from .cashflow import (
    Array,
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
from .certificate_income import Income
from .formulas_used import used_by
from .inputs import (
    HOURS,
    POLICIES,
    PROJECTS,
    Case,
    Held,
    Setup,
    actors_of,
    basis,
    carbon_rows,
    check_inputs,
    emissions_of,
    finance_row,
    find,
    follows_risk,
    lever,
    one_basis,
    policy_rows,
    rec_income,
    setup,
    switched_on,
    variable_cost,
)
from .outlook import Expected, History, look
from .payers import who_pays
from .risk import EquityReturn, LoanTermsError, Settled, equity_return, needed_with_return, settle

discount_factors = use("discounting.discount_factors")
present_value = use("discounting.present_value")
ExchangeError = use("exchange.ExchangeError")
rows_of = use("exchange.rows_of")
BLOCK = use("carbon.BLOCK")
acting = use("support.acting")
blocks = use("support.blocks")
entries = use("support.entries")
Reach = use("support.Reach")
CHOSEN = use("support.CHOSEN")
MATCHED = use("support.MATCHED")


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
    loan: Settled | None = None  # loan terms at the needed price, where they follow from risk
    expected_loan: Settled | None = None  # the same at the expected prices
    at_expected_terms: Terms | None = None  # the terms ``at_expected`` was made with
    equity: EquityReturn | None = None  # the required return of equity at the needed price, where it follows from risk
    held: Held | None = None  # what the grid holds back, for who reads its contracts again


def _path(s: Setup, market: float) -> np.ndarray:
    """Price of the energy by operating year: the contract for its share, the market and its certificates for the rest."""
    covered = np.asarray(s.sale.covered)
    path = covered * np.asarray(s.sale.price) + (1 - covered) * price_path(s.terms, market + s.rec if s.rec else market)
    return path + np.asarray(s.certificates) * price_path(s.terms, 1.0) if any(s.certificates) else path


def _level(terms: Terms, path: np.ndarray) -> float:
    """The one price, in money of the start-up day, worth as much as the path at the return of equity."""
    worth = discount_factors(terms.equity_return, np.arange(1.0, terms.life + 1))
    return float((path * worth).sum() / (price_path(terms, 1.0) * worth).sum())


def solve_needed(s: Setup) -> tuple[Terms, float, Settled | None]:
    """The needed price and the terms it goes with: those of the loan and the required return of equity (currency/MWh in money of the start-up day).

    Where the return follows from risk, it is found with the price in one search (:func:`.risk.needed_with_return`), for each loan that is tried.

    Raises:
        NoAnswer: no price pays for the project.
        LoanTermsError: the loan terms or the return of equity cannot follow from the stated risk.
    """
    equity = s.equity_risk
    if s.risk is None:
        return (s.terms, needed_price(s.terms), None) if equity is None else (*needed_with_return(s.terms, equity), None)

    def priced(terms: Terms) -> tuple[Array, Array]:
        path = price_path(terms, needed_price(terms) if equity is None else needed_with_return(terms, equity)[1])
        return path, path

    # the cash flow does not depend on the return of equity, so any may stand in ``terms`` until the price is found
    loan = settle(s.terms if equity is None else replace(s.terms, equity_return=equity.risk_free), s.risk, priced)
    if equity is not None:
        terms = needed_with_return(loan.terms, equity)[0]
        loan = replace(loan, terms=terms, flow=cash_flow(terms, loan.flow.price))
    return loan.terms, float(loan.flow.price[0]) / (1 + loan.terms.inflation), loan


def _with_loan(s: Setup, terms: Terms, loan: Settled | None) -> Setup:
    """The setup with the loan terms that were found, for what is read from it afterwards."""
    if loan is None or s.risk is None:
        return s
    pays = loan.paying
    tenor = int(s.items["tenor"][0])
    items = s.items | {
        "spread": (loan.spread, "0-1"), "loan_rate": (sum(x.share * x.rate for x in terms.loans), "0-1"),
        "cv": (float(np.nanmean(loan.cv[pays])) if pays.any() else 0.0, "-"),
        "shortfall_chance": (float(loan.chance[pays].mean()) if pays.any() else 0.0, "0-1"), "default_rate": (loan.default_rate, "0-1"),
    }
    if terms.cushion:
        items["dscr"] = (1 / float(np.mean(terms.cushion[:tenor])), "-")
    return replace(s, terms=terms, items=items, default_rate=loan.default_rate, loss_share=s.risk.loss_share)


def _held(case: Case, history: History, outlook: Expected | None) -> Held:
    """What the grid holds back, for contracts that count it as supplied."""
    if outlook is None:
        return Held(history=history)
    return Held(HOURS * history.yearly_availability(case.project) * outlook.sold_share * outlook.curtailed_share, outlook.compensated, history)


def prepare(case: Case, history: History, date: str, expect: bool = True) -> tuple[Setup, Expected | None]:
    """The terms of the cash flow and what the project can expect to sell; ``expect`` = False leaves the second out."""
    rows = policy_rows(case)
    certificates = Income.of(case)
    free = 0.0 if rec_income(rows) else certificates.free
    carbon, subject = carbon_rows(case), case.subject()

    def offered(year: int) -> float:
        terms = carbon.terms(subject, year)  # type: ignore[union-attr]
        return float(terms.offered(emissions_of(case).read())) if terms.paid else 0.0

    cost, paid = variable_cost(case, rows), rec_income(rows) + free
    outlook = history.once(("outlook", case.name, case.actor, case.actor_type, case.year, date, cost, paid, None if carbon is None else carbon.key),
                           lambda: look(case, history, cost, basis(finance_row(case)), date, paid, offered if carbon else None)) if expect else None
    energy = outlook.energy if outlook else HOURS * history.yearly_availability(case.project)
    s = setup(case, rows, energy, _held(case, history, outlook))
    if s.rec and outlook and outlook.delivered < 1:
        s = replace(s, rec=s.rec * outlook.delivered)
    if certificates:
        each = certificates.by_year(s.sale, energy, outlook.delivered if outlook else 1.0, paid_by_policy=bool(s.rec))
        s = replace(s, certificates=each, certificate_free=free * (outlook.delivered if outlook else 1.0), notes=(*s.notes, *certificates.notes),
                    items=s.items | {"certificate_income": (sum(each) / len(each), "currency/MWh")})
    return s, outlook


def _terms_at(s: Setup, outlook: Expected, path: Array) -> tuple[Terms, Settled | None]:
    """The terms at the expected prices, with the loan terms that follow from risk where they do."""
    if s.risk is None:
        return s.terms, None
    market = price_path(s.terms, outlook.price + s.rec + s.certificate_free)
    loan = settle(s.terms, s.risk, lambda _terms: (path, market), refuse=False)
    return loan.terms, loan


def _with_return(s: Setup, solved: Terms) -> Setup:
    """The setup with the required return of equity that was found at the needed price. It holds at every price: it is what the owners ask for."""
    return s if s.equity_risk is None else replace(s, terms=replace(s.terms, equity_return=solved.equity_return))


def equity_value(s: Setup, outlook: Expected) -> float:
    """Worth of the equity on the start-up day at the expected prices and contracts (currency/MW), at the required return of the needed price."""
    if s.equity_risk is not None:
        s = _with_return(s, solve_needed(s)[0])
    path = _path(s, outlook.price)
    return cash_flow(_terms_at(s, outlook, path)[0], path).npv_equity


def work_out(case: Case, history: History, date: str, expect: bool = True) -> Finance:
    """Finance of the project for its actor, the year of the decision and the policy.

    ``expect`` = False leaves the outlook out: all available energy is sold and there is no expected price.

    Raises:
        NoPrice: the outlook looks at a year without a price.
        ExchangeError: a value is missing or does not fit.
        NoAnswer: the project sells nothing, or no price pays for it.
    """
    s, outlook = prepare(case, history, date, expect)
    path = _path(s, outlook.price) if outlook else None
    expected_loan = None
    try:
        terms, needed, loan = history.once(("needed", s.terms, s.risk, s.equity_risk), lambda: solve_needed(s))
        s = _with_return(s, terms)
        given = s.terms
        if loan is not None and path is not None and outlook is not None:
            given, expected_loan = _terms_at(s, outlook, path)
        at_expected = None if path is None else history.once(("flow", given, path.tobytes()), lambda: cash_flow(given, path))
    except LoanTermsError as why:
        raise finance_row(case).stop(f"{case.name}{f' under {case.policy}' if case.policy else ''}: {why}") from why
    s = _with_loan(s, terms, loan)
    flow = loan.flow if loan else cash_flow(terms, price_path(terms, needed))
    equity = None if s.equity_risk is None else equity_return(s.equity_risk, terms, flow, flow.price)
    return Finance(case, s, needed, flow, wacc(terms, flow), outlook, _level(terms, path) if path is not None else None,
                   at_expected, loan, expected_loan, given if path is not None else None, equity, _held(case, history, outlook))


def guarantee_cost(s: Setup, flow: CashFlow) -> dict[str, float]:
    """What the guarantor bears over the loan, worth on the start-up day at the base rate (currency/MW).

    ``mean_loss`` is default rate x loss share x guaranteed balance. ``with_risk_price`` adds the stated yearly price of risk
    on the same balance: what a lender would ask for bearing it.
    """
    balance = s.guaranteed * (1 - s.foreign_share) * flow.balances.get("market", np.zeros(s.terms.life + 1))[:-1]
    worth = present_value(s.base_rate, balance, np.arange(1.0, s.terms.life + 1))
    mean = s.default_rate * s.loss_share * worth
    return {"mean_loss": mean, "with_risk_price": mean + s.risk_price * worth}


def _public(s: Setup, flow: CashFlow) -> dict[str, float]:
    """Money of others behind the policy, worth on the start-up day at the base rate (currency/MW)."""
    worth = discount_factors(s.base_rate, np.arange(1.0, s.terms.life + 1))
    out = {"subsidy": s.terms.subsidy * float((s.terms.index(flow.spend_times) * discount_factors(s.base_rate, flow.spend_times)).mean())}
    rates = {x.name: x.rate for x in s.terms.loans}
    none = np.zeros(s.terms.life + 1)
    market, policy = flow.balances.get("market", none)[:-1], flow.balances.get("policy", none)[:-1]
    home = 1 - s.foreign_share  # support, fee and guarantee are for the domestic part of the market loan
    out["public_connection"] = s.public_connection * float((s.terms.index(flow.spend_times) * discount_factors(s.base_rate, flow.spend_times)).mean())
    out["interest_support"] = s.support * home * float((market * worth).sum())
    out["guarantee_fee"] = -s.fee * home * float((market * worth).sum()) if s.fee else 0.0
    out["cheap_loan"] = (s.base_rate - rates["policy"]) * float((policy * worth).sum()) if "policy" in rates else 0.0
    return out | {f"guarantee_{k}": v for k, v in guarantee_cost(s, flow).items()}


def _numbers(f: Finance) -> dict[str, Any]:
    """The headline numbers. WACC and yearly cost belong to the needed price."""
    s, flow = f.setup, f.flow
    cost = yearly_cost(s.terms, f.needed)
    no_connection = replace(s, terms=replace(s.terms, connection=0.0))
    by_annuity = yearly_cost_by_annuity(s.terms, f.wacc.first_year)
    unit = s.terms.variable_level
    without = solve_needed(no_connection) if s.terms.subsidy <= s.terms.capex else None
    return {
        "needed_price": f.needed, "expected_price": f.expected, "wacc_after_tax": f.wacc.after_tax, "wacc_before_tax": f.wacc.before_tax,
        "wacc_first_year": f.wacc.first_year, "debt_share": flow.debt_share, "loan_rate": f.wacc.parts["loan_rate"], "debt_per_mw": flow.debt,
        "debt_limited_by": flow.limited_by, "lowest_dscr": flow.lowest_dscr, "interest_during_building": flow.building_interest,
        "net_investment": s.terms.net_investment, "energy_per_mw": s.terms.energy, "yearly_cost": cost,
        "yearly_cost_without_connection": yearly_cost(without[0], without[1]) if without else None,
        "yearly_cost_by_annuity": by_annuity, "price_by_annuity": unit + by_annuity / s.terms.energy,
        "equity_value_at_expected_price": f.at_expected.npv_equity if f.at_expected else None,
    }


def _loan_terms(loan: Settled | None, f: Finance) -> dict[str, Any] | None:
    """The steps from risk to the loan; ``None`` where the loan terms are stated."""
    if loan is None or f.setup.risk is None:
        return None
    pays, risk = loan.paying, f.setup.risk

    def mean(values: Array) -> float | None:
        return float(values[pays].mean()) if pays.any() else None

    def number(value: float) -> float | None:
        return None if np.isnan(value) else float(value)

    cushion = loan.terms.cushion
    return {
        "cv": mean(loan.cv), "dscr": loan.flow.lowest_dscr, "shortfall_chance": mean(loan.chance), "accepted_shortfall": risk.accepted,
        "default_calibration": risk.calibration, "default_rate": loan.default_rate, "loss_given_default": risk.loss_share, "guaranteed_share": risk.guaranteed,
        "lender_margin": risk.margin, "spread": loan.spread, "guarantee_fee": risk.rate.fee, "domestic_rate": risk.rate.domestic(loan.spread),
        "market_loan_rate": risk.rate.of(loan.spread), "debt_share": loan.flow.debt_share, "debt_limited_by": loan.flow.limited_by,
        "by_year": [{"year": f.case.start + t, "cv": number(loan.cv[t]), "dscr": number(loan.dscr[t]), "shortfall_chance": float(loan.chance[t]),
                     "required_dscr": (1 / cushion[t] if cushion[t] > 0 else None) if cushion else None} for t in range(loan.terms.life) if pays[t]],
    }


def _equity_risk(f: Finance, prefix: str = "") -> dict[str, Any]:
    """From risk to the required return of equity; nothing where it is stated. ``loan_base_rate`` is no part of it: it stands beside ``risk_free_rate`` to show both. ``years`` names those the volatility is taken over (``counted`` by year)."""
    risk, found = f.setup.equity_risk, f.equity
    if risk is None or found is None:
        return {}
    return {f"{prefix}equity_risk": {
        "equity_return": found.rate, "risk_free_rate": risk.risk_free, "loan_base_rate": f.setup.base_rate, "equity_risk_price": risk.price, "equity_volatility": found.volatility, "years": risk.years,
        "by_year": [{"year": f.case.start + t, "equity_volatility": None if np.isnan(v) else float(v), "equity": float(f.flow.equity[t]), "counted": bool(found.counted[t])}
                    for t, v in enumerate(found.by_year)]}}


def _table(f: Finance, flow: CashFlow) -> list[Row]:
    columns = {"price": flow.price, "revenue": flow.revenue, "operating_cost": flow.operating_cost, "depreciation": flow.depreciation, "interest": flow.interest,
               "tax": flow.tax, "cfads": flow.cfads, "repaid": flow.repaid, "debt_service": flow.service, "equity": flow.equity,
               "loan_left": sum(flow.balances.values(), np.zeros(f.setup.terms.life + 1))[1:]}
    return [{"year": f.case.start + t, **{k: float(v[t]) for k, v in columns.items()}} for t in range(f.setup.terms.life)]


def _carbon(f: Finance) -> dict[str, Any]:
    """What carbon costs the project by year (currency/MW as paid), where the policy says more than a price; nothing else."""
    t = f.setup.terms
    if not t.carbon:
        return {}
    cost = t.carbon_cost(t.energy) * t.index(np.arange(1, t.life + 1))
    return {"carbon": [{"year": f.case.start + i, "price": c.market, "floor": c.floor, "allowance_price": c.price, "top_up": c.top_up, "emissions_t": t.co2 * t.energy,
                        "free_t": c.free(t.energy, t.co2 * t.energy), "sells_surplus": c.buyer is not None, "cost": float(cost[i])} for i, c in enumerate(t.carbon)]}


def _elsewhere(case: Case) -> list[str]:
    """Instruments of the policy that this part does not use: they act in the market, the grid or a tariff."""
    return sorted({str(r["instrument"]) for _, r in acting(case.tables, case.policy)} - set(entries()))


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
                  "return_of_equity": "after tax" if f.setup.terms.tax_rate else "no tax", "equity_return": f.setup.terms.equity_return,
                  **({} if not f.setup.return_by_policy else {"equity_return_without_policy": f.setup.own_equity_return})},
        "numbers": _numbers(f), "items": {k: {"value": v, "unit": u} for k, (v, u) in (_items(f.setup) if f.setup.return_by_policy else f.setup.items).items()},
        "contracts": list(f.setup.sale.names), "public_money": _public(f.setup, f.flow),
        "loan_terms": "from_risk" if follows_risk(finance_row(case)) else "stated",
        "from_risk": _loan_terms(f.loan, f), "from_risk_at_expected_price": _loan_terms(f.expected_loan, f),
        "who_pays": who_pays(f.setup, f.flow, look_.price if look_ else None), "formulas": used_by(f.setup, f.loan is not None),
        "outlook": None if look_ is None else {"market_price": look_.price, "sold_share": look_.sold_share, "curtailed_share": look_.curtailed_share,
                                               "curtailed_is_paid": look_.compensated, "price_change_by_building": look_.from_building, "years": list(look_.years)},
        "cash_flow": _table(f, f.flow), "cash_flow_at_expected_price": _table(f, f.at_expected) if f.at_expected else None,
        "not_used_here": _elsewhere(case), **_equity_risk(f), **_carbon(f),
        "notes": [*f.setup.notes, *_no_loan(f), *not_counted(case), *([] if look_ else ["RAGNAROK_SimOutlooks has no row for the project: all available energy is sold and there is no expected price."])],
    }


def not_counted(case: Case) -> list[str]:
    """Said where a policy is for the project and only holds once its company chooses it."""
    if not case.policy or case.taken is not None:
        return []
    rules = Reach(case.tables).rules(case.policy)
    held = {lever(str(c.row["instrument"])) for c in switched_on(case.tables, case.policy)}
    partner = [f"Not counted: {b}, whose contract is found together with the other projects of the year." for b in MATCHED if b in held and rules.applies(b) != CHOSEN]
    left = [b for b in rules.order if b in held and rules.applies(b) == CHOSEN]
    return partner + ([f"Not counted, because a company has to choose it: {', '.join(left)}."] if left else [])


def _no_loan(f: Finance) -> list[str]:
    """Said where the bank would lend at the needed price but not at the expected one."""
    loan = f.expected_loan
    if loan is None or f.flow.drawn <= 0 or loan.flow.drawn > 0:
        return []
    return ["At the expected prices no DSCR meets the accepted chance of a shortfall, or CFADS is not above 0, so there is no loan at them."]


def _items(s: Setup) -> dict[str, tuple[float, str]]:
    """The items a policy can move, with the required return of equity where it is stated; one that follows from risk is a result."""
    return s.items if s.equity_risk is not None else s.items | {"equity_return": (s.terms.equity_return, "0-1")}


def _return_moved(base: Finance, moved: Finance) -> dict[str, Any]:
    """The return of equity that follows from risk and the volatility behind it, as results of the policy. No volatility where the return is stated."""
    a, b = base.setup.terms.equity_return, moved.setup.terms.equity_return
    u, v = (None if f.equity is None else f.equity.volatility for f in (base, moved))
    return {"equity_return": {"from": a, "to": b, "change": b - a}, "equity_volatility": {"from": u, "to": v, "change": None if u is None or v is None else v - u}}


def _step(base: Finance, moved: Finance) -> dict[str, Any]:
    """What changed from one finance to the other: the items first, then what follows from them."""
    before, after = _items(base.setup), _items(moved.setup)
    from_risk = moved.equity is not None
    if not from_risk:  # a stated return is an item, also where the one it replaces follows from risk
        before = before | {"equity_return": (base.setup.terms.equity_return, "0-1")}
    a, b = _numbers(base), _numbers(moved)
    same = 1e-9 if base.loan or moved.loan or base.equity or moved.equity else 1e-12  # loan terms that follow from risk are found by steps, so their last digits are not a change
    return {
        "items": [{"item": k, "from": before[k][0], "to": after[k][0], "change": after[k][0] - before[k][0], "unit": after[k][1]}
                  for k in after if k in before and abs(after[k][0] - before[k][0]) > same * max(1.0, abs(before[k][0]))],
        "results": {k: {"from": a[k], "to": b[k], "change": b[k] - a[k] if a[k] is not None and b[k] is not None else None}
                    for k in ("wacc_after_tax", "wacc_before_tax", "debt_share", "loan_rate", "needed_price", "expected_price", "yearly_cost")}
        | (_return_moved(base, moved) if from_risk else {}),
    }


def _named(tables: Tables, actor: str | None) -> list[str]:
    """Every project, or those the actor may build."""
    return [str(p.row["project"]) for p in rows_of(tables, PROJECTS) if actor is None or actor in [a[0] for a in actors_of(tables, p)]]


def compare(tables: Tables, projects: list[str], policies: list[str], year: int, actor: str | None = None, against: str = "") -> dict[str, Any]:
    """Each policy against no policy, or against the policy ``against``, for each project, with the path of every instrument.

    No ``projects`` means all the actor may build, no ``policies`` all of ``RAGNAROK_SimPolicies``.

    ``alone`` is one instrument set as in the policy on the base case by itself, so its effect does not depend on an order. ``together`` is the
    whole policy. ``interaction`` is what is left between the sum of the first and the second. Where a policy sets the required return of equity, that is an item
    like the others (``equity_return``), so a difference that comes from it is seen as such. A price of risk of equity cannot act without a risk-free rate, so where
    the finance row has none, that of the policy is a part of the path of ``equity_risk_price``.
    """
    check_inputs(tables)
    policies = policies or [p for p in dict.fromkeys(str(c.row["policy"]) for c in rows_of(tables, POLICIES)) if p != against]
    found = [cases(tables, name, year, against, actor) for name in projects or _named(tables, actor)]
    if not found:
        raise ExchangeError(f"{PROJECTS}: no project{f' that {actor} may build' if actor else ''}")
    terms, inflation, money_year = one_basis(tables, [c.project.text("finance") for c in found])
    history, date = History(tables), f"{year}-01-01"
    out = []
    for case in found:
        base = work_out(case, history, date)
        own = policy_rows(case)
        base_pays = who_pays(base.setup, base.flow, base.outlook.price if base.outlook else None)
        results = []
        for policy in policies:
            whole = Case(**{**case.__dict__, "policy": policy})
            full = work_out(whole, history, date)
            together = _step(base, full)
            alone = []
            theirs = policy_rows(whole)
            by_year = carbon_rows(whole) is not None or carbon_rows(case) is not None  # rows of later years count too
            differ = [name for name in dict.fromkeys([*(lever(i) for i in (*theirs, *own)), *([BLOCK] if by_year else [])])
                      if (by_year and name == BLOCK) or {i: c.row for i, c in own.items() if lever(i) == name} != {i: c.row for i, c in theirs.items() if lever(i) == name}]
            pair = {"equity_risk_price", "risk_free_rate"}
            joined = pair <= set(differ) and not finance_row(case).has("risk_free_rate")
            for name in differ:
                if name in blocks() and not (joined and name == "risk_free_rate"):
                    levers = frozenset(pair if joined and name in pair else {name})
                    alone.append({"instrument": name, **_step(base, work_out(Case(**{**whole.__dict__, "levers": levers, "against": against}), history, date))})
            left = {k: together["results"][k]["change"] - sum(x["results"][k]["change"] for x in alone)
                    for k in ("wacc_after_tax", "needed_price") if together["results"][k]["change"] is not None and all(x["results"][k]["change"] is not None for x in alone)}
            results.append({"policy": policy, "numbers": _numbers(full), "public_money": _public(full.setup, full.flow),
                            "from_risk": _loan_terms(full.loan, full), "who_pays": who_pays(full.setup, full.flow, full.outlook.price if full.outlook else None, base_pays),
                            "formulas": used_by(full.setup, full.loan is not None), "contracts": list(full.setup.sale.names),
                            "alone": alone, "together": together, "interaction": left, "not_used_here": _elsewhere(whole), **_equity_risk(full), **_carbon(full), "notes": [*full.setup.notes, *_no_loan(full), *not_counted(whole)]})
        out.append({"project": case.name, "actor": case.actor, "equity_return": base.setup.terms.equity_return, "base": _numbers(base), "policies": results,
                    "loan_terms": "from_risk" if follows_risk(finance_row(case)) else "stated", "base_from_risk": _loan_terms(base.loan, base), "base_who_pays": base_pays,
                    "base_notes": [*base.setup.notes, *_no_loan(base)], "formulas": used_by(base.setup, base.loan is not None), **_equity_risk(base, "base_"), **{f"base_{k}": v for k, v in _carbon(base).items()}})
    return {"year": year, "against": against, "money": {"terms": terms, "inflation": inflation, "money_year": money_year}, "projects": out}
