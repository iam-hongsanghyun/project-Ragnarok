"""Procurement portfolio optimizer (PP2) — pure math, no I/O.

A buyer with an hourly load faces spot-price risk and can hedge with a menu of
instruments: a fixed-price PPA (as-produced or flat profile), a flat forward
block, and a full-requirements retail tariff. The residual is settled at spot
(net: excess contracted energy sells back at spot). Deterministic min-cost is
trivial (100 % on the cheapest instrument) — the substance is RISK: scenarios
(bootstrap of the observed price, load and output together + user stress cases,
:mod:`.scenarios`) and a CVaR budget on total spend.

Algorithm (Rockafellar–Uryasev CVaR linearization):
    $$ \\min_{x,\\zeta,u} \\; \\tfrac{1}{S}\\sum_s c_s(x)
       \\;\\; \\text{s.t.} \\;\\; \\zeta + \\tfrac{1}{(1-\\alpha)S}\\sum_s u_s \\le B,
       \\;\\; u_s \\ge c_s(x) - \\zeta, \\; u_s \\ge 0 $$
    ASCII: minimize the mean scenario cost subject to CVaR_alpha(cost) <= B,
    with u_s the excess of scenario s's cost over the VaR proxy zeta.

Per-scenario cost is linear in the decisions (PPA MW ``p``, forward MW ``f``,
retail share ``y``):
    $$ c_s = \\sum_t h_t \\left[ L_{st} P_{st} + p\\, g_{st} (K - P_{st}) + f (F - P_{st}) + y\\, L_{st} (R - P_{st}) \\right],
       \\quad (P, L, g)_{st} = (P, L, g)_{\\tau_s(t)} $$
    c_s = sum_t h_t L_st P_st                  (full spot exposure)
        + p * sum_t h_t g_st (K - P_st)        (PPA replaces spot at strike K)
        + f * sum_t h_t (F - P_st)             (forward block at price F)
        + y * sum_t h_t L_st (R - P_st)        (retail tariff at rate R)
Load and every profile are taken from the same source snapshot tau_s(t) as the price, so a scenario never
pairs the price of one hour with the load or output of another. In the observed and the stress cases tau_s(t) = t.

Further instruments (``instruments["others"]``, any number, each ``x`` MW between its bounds; below 0 = sold):
    $$ c_s \\mathrel{+}= x \\sum_t h_t\\, g_{st} \\begin{cases} K - P_{st} & \\text{swap} \\\\ m - \\max(P_{st} - K, 0) & \\text{cap}
       \\\\ m - \\max(K - P_{st}, 0) & \\text{floor} \\end{cases} $$
    ASCII: swap g*(K-P); cap g*(m - max(P-K,0)); floor g*(m - max(K-P,0)), with g_st and weighted with h_t, summed over t, times x
    with m the premium (currency/MWh of the profile g). A swap with a profile of the peak hours is a peak forward.

Solved with scipy.optimize.linprog (HiGHS) — a small LP (instruments + S + 1 variables).
Symbols: h_t hours that the price stands for (h; 1 for an hourly series), L_st load (MW), P_st price (currency/MWh) and g_st
capacity factor of the PPA or contract (0–1) in scenario s, tau_s(t) source snapshot, K/F/R instrument prices (currency/MWh), alpha CVaR tail level.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy.optimize import linprog

from backend.app.hook_registry.table import use

from backend.market.procurement.scenarios import Scenarios, generate_scenarios

__all__ = ["KINDS", "Scenarios", "empirical_cvar", "generate_scenarios", "optimize_portfolio"]

required = use("required_inputs.required")


_PLACE = "Results > Contracts > Procurement"


def empirical_cvar(costs: np.ndarray, alpha: float) -> float:
    """CVaR of equally likely scenario costs, by the same definition as the linear program of :func:`_solve`.

    Reference: R. T. Rockafellar and S. Uryasev, "Conditional value-at-risk for general loss distributions",
    Journal of Banking & Finance 26 (2002) 1443-1471: the minimum over zeta below, which for scenarios is the mean of the worst
    (1 - alpha) S of them, where the scenario at the edge of the tail counts with the part of it that lies inside.

    Algorithm:
        $$ \\mathrm{CVaR}_\\alpha = \\min_\\zeta \\Big[ \\zeta + \\tfrac{1}{n} \\sum_s (c_s - \\zeta)^+ \\Big]
           = \\tfrac{1}{n} \\Big[ \\sum_{i \\le \\lfloor n \\rfloor} c_{(i)} + (n - \\lfloor n \\rfloor)\\, c_{(\\lfloor n \\rfloor + 1)} \\Big], \\quad n = (1-\\alpha) S $$
        ASCII: ``CVaR = (sum of the floor(n) largest costs + (n - floor(n)) * the next) / n, n = (1 - alpha) * S``

        Symbols: $c_s$ cost of scenario s and $c_{(i)}$ the i-th largest [currency], $S$ number of scenarios [-], $\\alpha$ tail level [-],
        $\\zeta$ value at risk [currency], $n$ scenarios in the tail [-].
    """
    if len(costs) == 0:
        return 0.0
    n = (1.0 - alpha) * len(costs)
    inside = np.clip(n - np.arange(len(costs)), 0.0, 1.0)  # part of each scenario, from the worst, that lies in the tail
    return float(inside @ np.sort(costs)[::-1] / n)


KINDS = ("swap", "cap", "floor")


def _profile(values: Any, T: int, name: str) -> np.ndarray:
    """The hourly factors of an instrument; none given = 1 in every hour, one value holds for all hours.

    Raises:
        ValueError: the series is shorter than the prices.
    """
    if values is None or len(values) == 0:
        return np.ones(T)
    out = np.asarray(values, dtype=float)
    if len(out) == 1:
        return np.full(T, float(out[0]))
    if len(out) < T:
        raise ValueError(f"The profile of {name} has {len(out)} values and the prices {T}: give one value for each price, or 24 by hour of the day.")
    return out[:T]


def _bounds(instrument: dict[str, Any], name: str) -> tuple[float, float]:
    """``(least, most)`` MW of an instrument; the most has to be given, the least is 0 unless stated."""
    return float(instrument.get("minMw") or 0.0), required(instrument.get("maxMw"), f"The largest volume of {name} (MW)", _PLACE)


def _cost_coefficients(
    scenarios: Scenarios,
    load: np.ndarray,  # (T,), MW in the order of the observed series
    instruments: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, list[str], list[tuple[float, float]]]:
    """Per-scenario constants (full spot) + linear coefficients per instrument.

    Returns (spot_cost (S,), coeff (S, N), names, bounds) where N is the number
    of ENABLED instruments in order [ppa, forward, retail, others...].

    Load and profiles are given by snapshot of the observed series; each scenario reads them from the snapshots its prices come from.

    Raises:
        ValueError: the load is shorter than the prices, or an instrument cannot be read.
    """
    prices, h = scenarios.prices, scenarios.hours
    S, T = prices.shape
    if len(load) < T:
        raise ValueError(f"The load has {len(load)} values and the prices {T}: give one value for each price.")

    def energy(series: np.ndarray) -> np.ndarray:
        """A series (T,) as MWh of each scenario and position (S, T)."""
        return scenarios.along(series) * h

    bought = energy(load)
    spot_cost = (prices * bought).sum(axis=1)  # (S,)
    coeffs: list[np.ndarray] = []
    names: list[str] = []
    bounds: list[tuple[float, float]] = []

    ppa = instruments.get("ppa") or {}
    if ppa.get("enabled"):
        profile = _profile(ppa.get("profile"), T, "the PPA")
        strike = required(ppa.get("strike"), "The strike price of the PPA (per MWh)", _PLACE)
        coeffs.append(((strike - prices) * energy(profile)).sum(axis=1))  # (S,)
        names.append("ppa")
        bounds.append(_bounds(ppa, "the PPA"))

    fwd = instruments.get("forward") or {}
    if fwd.get("enabled"):
        price = required(fwd.get("price"), "The price of the forward (per MWh)", _PLACE)
        coeffs.append(price * float(h.sum()) - prices @ h)
        names.append("forward")
        bounds.append(_bounds(fwd, "the forward"))

    retail = instruments.get("retail") or {}
    if retail.get("enabled"):
        rate = required(retail.get("price"), "The price of the retail tariff (per MWh)", _PLACE)
        coeffs.append(rate * bought.sum(axis=1) - spot_cost)
        names.append("retail")
        bounds.append((0.0, 1.0))  # share of load

    for i, other in enumerate(instruments.get("others") or []):
        kind = str(other.get("kind") or "swap")
        if kind not in KINDS:
            raise ValueError(f"instrument kind {kind!r} is not one of {', '.join(KINDS)}.")
        name = str(other.get("name") or f"{kind} {i + 1}")
        profile = _profile(other.get("profile"), T, name)
        strike = required(other.get("strike"), f"The strike price of {name} (per MWh)", _PLACE)
        premium = float(other.get("premium") or 0.0) if kind == "swap" else required(other.get("premium"), f"The premium of {name} (per MWh)", _PLACE)
        if kind == "swap":
            per_mwh = strike + premium - prices
        elif kind == "cap":
            per_mwh = premium - np.maximum(prices - strike, 0.0)
        else:
            per_mwh = premium - np.maximum(strike - prices, 0.0)
        coeffs.append((per_mwh * energy(profile)).sum(axis=1))
        names.append(name if name not in names else f"{name} ({i + 1})")
        bounds.append(_bounds(other, name))

    crossed = [n for n, (low, high) in zip(names, bounds) if low > high]
    if crossed:
        raise ValueError(f"The least MW is above the most MW for: {', '.join(crossed)}.")

    coeff = np.column_stack(coeffs) if coeffs else np.zeros((S, 0))
    return spot_cost, coeff, names, bounds


def _solve(
    spot_cost: np.ndarray,
    coeff: np.ndarray,
    limits: list[tuple[float, float]],
    alpha: float,
    cvar_budget: float | None,
    minimize_cvar: bool = False,
) -> tuple[np.ndarray, np.ndarray] | None:
    """One LP solve. Variables: [decisions (N), zeta, u (S)]. Returns
    (decisions, scenario_costs) or None if infeasible."""
    S, N = coeff.shape
    n_var = N + 1 + S
    tail = 1.0 / ((1.0 - alpha) * S)

    if minimize_cvar:
        c = np.zeros(n_var)
        c[N] = 1.0
        c[N + 1:] = tail
    else:
        c = np.zeros(n_var)
        c[:N] = coeff.mean(axis=0)

    # Tail constraint block: u_s ≥ C_s − ζ where C_s = spot_s + coeff_s·x is the
    # TOTAL scenario cost. Moving the spot constant to the RHS:
    #     coeff_s·x − ζ − u_s ≤ −spot_s
    a_rows = [np.concatenate([coeff[s], [-1.0], -np.eye(S)[s]]) for s in range(S)]
    b_rows = list(-spot_cost)
    if cvar_budget is not None and not minimize_cvar:
        # CVaR_α(total cost) = ζ + tail·Σ u_s ≤ B (Rockafellar–Uryasev).
        row = np.zeros(n_var)
        row[N] = 1.0
        row[N + 1:] = tail
        a_rows.append(row)
        b_rows.append(float(cvar_budget))

    bounds = list(limits) + [(None, None)] + [(0.0, None)] * S
    res = linprog(c, A_ub=np.vstack(a_rows), b_ub=np.array(b_rows), bounds=bounds, method="highs")
    if not res.success:
        return None
    x = res.x[:N]
    scenario_costs = spot_cost + coeff @ x
    return x, scenario_costs


def optimize_portfolio(
    scenarios: Scenarios,
    load: np.ndarray,
    instruments: dict[str, Any],
    *,
    alpha: float = 0.95,
    cvar_budget: float | None = None,
    frontier_points: int = 8,
) -> dict[str, Any]:
    """Optimal instrument mix + cost-vs-risk efficient frontier.

    Returns a JSON-safe dict: the optimal portfolio under ``cvar_budget`` (or
    the unconstrained expected-cost minimum when None), the spot-only baseline,
    and the efficient frontier from the minimum-CVaR portfolio to the
    unconstrained optimum. ``load`` (MW) and the profiles are in the order of the observed series.
    """
    spot_cost, coeff, names, bounds = _cost_coefficients(scenarios, np.asarray(load, dtype=float), instruments)

    def portfolio(x: np.ndarray, costs: np.ndarray) -> dict[str, Any]:
        mix = {names[i]: round(float(x[i]), 4) for i in range(len(names))}
        return {
            "mix": mix,
            "expectedCost": round(float(costs.mean()), 2),
            "cvar": round(empirical_cvar(costs, alpha), 2),
            "worstCost": round(float(costs.max()), 2),
            "bestCost": round(float(costs.min()), 2),
        }

    baseline_costs = spot_cost
    baseline = {
        "expectedCost": round(float(baseline_costs.mean()), 2),
        "cvar": round(empirical_cvar(baseline_costs, alpha), 2),
        "worstCost": round(float(baseline_costs.max()), 2),
    }

    if coeff.shape[1] == 0:
        return {"baseline": baseline, "optimal": None, "frontier": [],
                "error": "No instruments enabled."}

    # Anchor points: unconstrained expected-cost minimum and minimum-CVaR.
    unc = _solve(spot_cost, coeff, bounds, alpha, None)
    mincv = _solve(spot_cost, coeff, bounds, alpha, None, minimize_cvar=True)
    if unc is None or mincv is None:
        return {"baseline": baseline, "optimal": None, "frontier": [],
                "error": "Portfolio LP infeasible."}
    cvar_hi = empirical_cvar(unc[1], alpha)
    cvar_lo = empirical_cvar(mincv[1], alpha)

    frontier: list[dict[str, Any]] = []
    if cvar_hi - cvar_lo > 1e-6 and frontier_points > 1:
        for budget in np.linspace(cvar_lo, cvar_hi, frontier_points):
            sol = _solve(spot_cost, coeff, bounds, alpha, float(budget))
            if sol is None:
                continue
            frontier.append({"budget": round(float(budget), 2), **portfolio(*sol)})
    else:
        frontier.append({"budget": round(cvar_hi, 2), **portfolio(*unc)})

    if cvar_budget is not None:
        chosen = _solve(spot_cost, coeff, bounds, alpha, float(cvar_budget))
        optimal = portfolio(*chosen) if chosen is not None else None
        if optimal is None:
            optimal = {**portfolio(*mincv), "note": "Risk budget below the minimum achievable CVaR — showing the minimum-risk portfolio."}
    else:
        optimal = portfolio(*unc)

    # Cost distribution of the chosen portfolio (for the histogram).
    x_opt = np.array([optimal["mix"].get(n, 0.0) for n in names])
    dist = spot_cost + coeff @ x_opt

    return {
        "alpha": alpha,
        "instrumentNames": names,
        "baseline": baseline,
        "optimal": optimal,
        "frontier": frontier,
        "scenarioCosts": [round(float(v), 2) for v in dist],
        "riskRange": {"minCvar": round(cvar_lo, 2), "maxCvar": round(cvar_hi, 2)},
    }
