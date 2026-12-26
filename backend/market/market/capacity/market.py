r"""Capacity market: a requirement with a price, or a stated payment, in the same solve that sizes the units.

Algorithm:
    **Clearing.** All credited capacity, what stands and what the run builds or keeps, meets one requirement:

    $$ \sum_{i \in V} \kappa_i P_i + \sum_{i \in F} \kappa_i \bar P_i + s \ge R, \qquad R = (1 + m)\,\max_t L_t \ \text{ or stated}, \qquad
       \text{objective} \mathrel{+}= \pi^{max}\, y\, s $$
    ASCII: sum_V kappa[i]*P[i] + sum_F kappa[i]*Pbar[i] + s >= R;  R = (1+m)*max(L) or MW;  objective += pmax*y*s

    $$ \pi = \mu / y, \qquad 0 \le \pi \le \pi^{max} $$
    ASCII: price = dual / y

    **Fixed payment.** No requirement; the payment lowers what a unit costs to build or keep:

    $$ \text{objective} \mathrel{-}= \sum_{i \in V} \bar\pi\, y\, \kappa_i P_i, \qquad \pi = \bar\pi $$
    ASCII: objective -= sum_V payment*y*kappa[i]*P[i];  price = payment

    **Income**, in both:

    $$ A_i = \pi\,\kappa_i P_i, \qquad A_i^{run} = y\,A_i, \qquad \text{paid by consumers} = \sum_i A_i $$
    ASCII: income[i] = price*kappa[i]*P[i] per year; in the run: times y; consumers pay the sum

    :math:`V` / :math:`F`: units whose size the run chooses / whose size is fixed, :math:`P_i` / :math:`\bar P_i`: their capacity (MW),
    :math:`\kappa_i`: credited MW per MW of capacity (the stated credit times the MW that reach the electric buses per MW of capacity),
    :math:`s`: missing capacity (MW), :math:`R`: requirement (MW), :math:`m`: margin (share), :math:`L_t`: load of the electric buses (MW),
    :math:`y`: length of the run (years), :math:`\mu`: dual of the requirement (currency per MW in the run),
    :math:`\pi`: capacity price, :math:`\pi^{max}`: shortfall price, :math:`\bar\pi`: payment (all currency per credited MW and year).

    At the solution the size of a unit that is neither at its floor nor at its limit earns exactly its fixed cost: :math:`\pi \kappa_i` is what the energy
    margin leaves open, the missing money.

**Units whose size is fixed** stand on both sides of the requirement. They change neither what is built nor the price. They are counted so that the
requirement is the whole one, and because they are paid too.

**With the reliability target of the chain** (requirement ``target``) no second row is added. The row of :mod:`backend.market.structure.stages.chain.adequacy_loop` holds only the
units LT can size, because fixed ones add the same number to both sides, so its dual already is the price. The requirement shown adds the fixed units
back, with PASA's credits.

**A payment is a transfer** from consumers to owners, no cost of the system. It is in no line of the cost breakdown. What is missing at the shortfall price is a
cost, like unserved load.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from backend.app.hook_registry.table import use

from .config import CREDIT_COLUMN, FIXED, PEAK, PEAK_KEY, Config, share

split_mw = use("utils.split_mw")
is_shedding = use("utils.is_shedding")

ROW = "capacity-market-requirement"
SHORTFALL = "capacity-market-shortfall"
COMPONENTS = ("generators", "storage_units", "links", "processes")
#: ``p_nom_max`` from here on is no limit (the build snaps such placeholders to infinity).
_NO_LIMIT = 1e9


@dataclass
class Unit:
    """One unit that takes part. ``per_mw``: credited MW per MW of capacity; ``credit``: the credit as stated."""

    component: str
    name: str
    carrier: str
    credit: float
    per_mw: float
    sized: bool


@dataclass
class Solved:
    """What the constraints hook leaves for the results."""

    units: list[Unit] = field(default_factory=list)
    left: list[dict[str, str]] = field(default_factory=list)
    requirement: float | None = None
    peak: float | None = None
    firm: dict[str, Any] | None = None  # requirement ``target``: the row PASA asked for


def peak_mw(model: dict[str, Any], options: dict[str, Any]) -> float:
    """Highest load of the electric buses in the run window (MW), on the workbook's own snapshots. LT solves means over longer steps, which hide it."""
    run_times = use("network_engine.run_times")
    electric_buses = use("utils.electric_buses")
    build_components = use("network_engine.build_components")

    n, _ = build_components(model)
    n.set_snapshots(run_times(model, options))
    electric = electric_buses(n)
    loads = n.loads.index[n.loads["bus"].isin(electric) & n.loads["active"].astype(bool)]
    return float(n.get_switchable_as_dense("Load", "p_set")[loads].sum(axis=1).max()) if len(loads) and len(n.snapshots) else 0.0


def units_of(n: Any, model: dict[str, Any], config: Config) -> tuple[list[Unit], list[dict[str, str]]]:
    """``(units with a credit, [{component, name, reason}] without one)``. A credit outside 0 to 1, or one for a carrier nobody has, is a ``ValueError``."""
    electric_buses = use("utils.electric_buses")
    electric_share = use("utils.electric_share")

    electric = electric_buses(n)
    out: list[Unit] = []
    left: list[dict[str, str]] = []
    seen: set[str] = set()
    for component in COMPONENTS:
        rows = {str(r.get("name")): r for r in model.get(component) or [] if isinstance(r, dict)}
        for name, s in n.components[component].static.iterrows():
            row, name, carrier = rows.get(str(name)), str(name), str(s.get("carrier") or "")
            seen.add(carrier)
            if row is None or not bool(s.get("active", True)) or (component == "generators" and is_shedding(name, carrier)):
                continue
            credit = share(row.get(CREDIT_COLUMN), f"{component} {name}: {CREDIT_COLUMN}")
            if credit is None:
                credit = config.credits.get(carrier)
            electricity = (1.0 if s["bus"] in electric else 0.0) if component == "storage_units" else electric_share(n, component, name, electric)
            if electricity <= 0 and not credit:
                continue  # fuel supply, water, lines between zones: nobody expects a credit
            if not credit or electricity <= 0:
                reason = "no credit is stated" if credit is None else "its credit is 0" if not credit else "it gives no power to the electric system"
                left.append({"component": component, "name": name, "reason": reason})
                continue
            out.append(Unit(component, name, carrier, credit, credit * electricity, bool(s["p_nom_extendable"])))
    if unknown := sorted(set(config.credits) - seen):
        raise ValueError(f"no unit has the carrier {', '.join(unknown)} of the credit table.")
    if not out:
        raise ValueError(f"no unit has a capacity credit. State one by carrier in the settings, or per unit in the column {CREDIT_COLUMN}.")
    return out, left


def credited_mw(n: Any, units: list[Unit]) -> tuple[float, Any | None]:
    """``(credited MW of the units of a fixed size, the same of those the run sizes as an expression or None)``."""
    fixed: float = 0.0
    variable: Any | None = None
    for component in dict.fromkeys(u.component for u in units):
        own, c = [u for u in units if u.component == component], n.components[component]
        sized = [u.name for u in own if u.sized]
        some, more = split_mw(c.static, [u.name for u in own], n.model[f"{c.name}-p_nom"] if sized else None, sized=sized, per_mw={u.name: u.per_mw for u in own},
                              blank_is_zero=False)
        fixed += some
        if more is not None:
            variable = more if variable is None else variable + more
    return fixed, variable


def add_requirement(n: Any, config: Config, solved: Solved) -> None:
    """The requirement row, and what missing capacity costs."""
    fixed, left = credited_mw(n, solved.units)
    if config.shortfall_price is not None:
        missing = n.model.add_variables(lower=0.0, name=SHORTFALL)
        left = left + missing
        n.model.objective.expression = n.model.objective.expression + config.shortfall_price * float(n.nyears) * missing
    n.model.add_constraints(left >= solved.requirement - fixed, name=ROW)


def add_payment(n: Any, config: Config, solved: Solved) -> None:
    """The payment, as less cost for each credited MW the run builds or keeps."""
    sized = [u for u in solved.units if u.sized]
    if sized and config.payment:
        n.model.objective.expression = n.model.objective.expression - config.payment * float(n.nyears) * credited_mw(n, sized)[1]


def check_bounded(n: Any, config: Config, units: list[Unit]) -> None:
    """A payment that covers the whole fixed cost of a unit without an upper limit builds it without end: a ``ValueError`` before the solve."""
    years, endless = float(n.nyears), []
    for component in COMPONENTS:
        own = [u for u in units if u.component == component and u.sized]
        if not own:
            continue
        c = n.components[component]
        cost = c.periodized_cost.to_series()
        for u in own:
            if float(c.static.at[u.name, "p_nom_max"]) >= _NO_LIMIT and config.payment * u.per_mw * years >= float(cost[u.name]) * (1 - 1e-9):
                endless.append(f"{component} {u.name} ({float(cost[u.name]) / years:,.6g} per MW and year)")
    if endless:
        raise ValueError(f"the payment covers the whole fixed cost of {', '.join(endless[:4])}{' ...' if len(endless) > 4 else ''}, which has no upper limit, so the run would build "
                         "it without end. State p_nom_max, or lower the payment or its credit.")


def requirement_mw(n: Any, model: dict[str, Any], options: dict[str, Any], config: Config) -> tuple[float, float | None]:
    """``(requirement, highest load)`` (MW)."""
    if config.requirement != PEAK:
        return config.requirement_mw, None
    stated = options.get(PEAK_KEY)
    peak = float(stated) if stated is not None else peak_mw(model, options)
    return peak * (1.0 + config.margin), peak


def _price(n: Any, row: str) -> tuple[float | None, str | None]:
    """``(price in currency per MW and year, why there is none)`` from the dual of a requirement."""
    if len(n.model.binaries) or len(n.model.integers):
        return None, ("The run has whole-number decisions (whole units or unit commitment), so its requirement has no price. The capacities hold. For a price, switch whole units off "
                      "and relax the unit commitment (Force LP, or in a chain the unit commitment of LT).")
    dual = float(n.model.constraints[row].dual)
    if math.isnan(dual):
        return None, "The solver gave no dual for the requirement."
    return max(0.0, dual) / float(n.nyears), None


def report(n: Any, config: Config, solved: Solved, firm_row: str) -> dict[str, Any]:
    """Result block ``capacityMarket``. MW; prices in currency per MW and year; income per year and for the run (``incomeRun``)."""
    years = float(n.nyears)
    reason = None
    price: float | None
    if config.mode == FIXED:
        price = config.payment
    elif config.by_target and solved.firm is None:
        price = 0.0
        reason = "The first build already met the reliability target, so nothing was required and capacity has no price."
    else:
        price, reason = _price(n, firm_row if config.by_target else ROW)
    rows = []
    for u in solved.units:
        static = n.components[u.component].static
        mw = max(0.0, float(static.at[u.name, "p_nom_opt" if u.sized else "p_nom"]))
        income = None if price is None else price * u.per_mw * mw
        rows.append({
            "component": u.component, "name": u.name, "carrier": u.carrier, "capacityMw": mw, "credit": u.credit, "creditPerMw": u.per_mw,
            "creditedMw": u.per_mw * mw, "sized": u.sized, "incomePerYear": income, "incomeRun": None if income is None else income * years,
        })
    missing = float(n.model[SHORTFALL].solution) if SHORTFALL in n.model.variables else 0.0
    required = solved.requirement
    if solved.firm is not None:
        required = float(solved.firm["need"]) + sum(r["creditedMw"] for r in rows if not r["sized"])
    total = None if price is None else sum(r["incomePerYear"] for r in rows)
    return {
        "mode": config.mode, "requirementType": None if config.mode == FIXED else config.requirement, "price": price, "priceReason": reason, "peakMw": solved.peak,
        "marginPct": 100.0 * config.margin if config.clears and config.requirement == PEAK else None, "requirementMw": required,
        "creditedMw": sum(r["creditedMw"] for r in rows), "shortfallMw": max(0.0, missing), "shortfallPrice": config.shortfall_price,
        "shortfallCostRun": (config.shortfall_price or 0.0) * years * max(0.0, missing), "years": years,
        "rows": sorted(rows, key=lambda r: -r["creditedMw"]), "left": solved.left, "paidPerYear": total, "paidRun": None if total is None else total * years, "from": None,
    }
