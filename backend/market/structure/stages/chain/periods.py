r"""Investment periods of a chain: what LT solves together, taken apart into single years (docs/optimisation-chain.md, step d).

LT is one pathway solve over every period. After it the periods do not depend on each other: each one is a year of its own with the assets
active in it (:func:`backend.run.engine.results.pathway_periods.active_assets`), and goes through PASA, MT and ST.

**Limits.** PyPSA multiplies the use in a period by the period's ``years``, so a limit with an ``investment_period`` covers all years of it.

Algorithm:
    $$ L_p = \frac{B_p}{y_p}, \qquad B_p = U_p + (B - \textstyle\sum_q U_q)\,\frac{y_p}{\sum_q y_q} \;\; (\le), \qquad B_p = B\,\frac{U_p}{\sum_q U_q} \;\; (\ge, =) $$
    ASCII: L[p] = B[p] / y[p]; "<=": B[p] = U[p] + (B - sum(U)) * y[p] / sum(y); ">=" and "==": B[p] = B * U[p] / sum(U)

    :math:`L_p`: limit of the single year ``p`` (MWh or tCO2 per year), :math:`B_p`: limit of all years of ``p`` (MWh or tCO2), as stated or as split
    here, :math:`B`: a limit over all periods, :math:`U_p`: what LT used of it in all years of ``p``, :math:`y_p`: ``years`` of the period (a).

The parts always add up to :math:`B`. With ``<=`` each year gets what LT used, and what LT left over goes to the periods by their years: a period in
which LT used nothing must not end with a limit of 0 while there is room. With ``>=`` no year has to do more than LT did.

**Passing on what is left** (setting ``carryLimits``). After ST of period :math:`p`, for a ``<=`` limit over all periods:

    $$ R_p = (L_p - u_p)\,y_p, \qquad L_q \leftarrow L_q + \frac{R_p}{\sum_{r>p} y_r} \quad (q > p) $$
    ASCII: R[p] = (L[p] - u[p]) * y[p]; L[q] += R[p] / sum(y[r] for r > p), for every later q

    :math:`u_p`: what ST used in the single year (MWh or tCO2 per year), :math:`R_p`: what all years of ``p`` leave unused (MWh or tCO2), below 0 when
    ST used more. In totals this is the rule above: the rest goes to the later periods by their years, so the parts still add up to :math:`B`.

**Cost.**
    $$ C = \sum_p \omega_p\,(I_p + C_p) $$
    ASCII: C = sum(w[p] * (I[p] + C[p]))

    :math:`\omega_p`: the period's ``objective`` weight (-), :math:`I_p`: investment and fixed cost of the assets LT sized that are active in ``p``
    (currency per year modelled), :math:`C_p`: operating cost of the year (currency).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use
from backend.run.engine.pathway import PathwayConfig

parse_pathway_config = use("engine.parse_pathway_config")
active_assets = use("results_engine.active_assets")
number = use("utils.number")

#: sheet -> capacity column of every component that has a build year
NOMINAL = {
    "generators": "p_nom", "links": "p_nom", "processes": "p_nom", "storage_units": "p_nom", "stores": "e_nom", "lines": "s_nom", "transformers": "s_nom",
}
#: storage -> the column of its level before the first snapshot (MWh)
START_LEVEL = {"storage_units": "state_of_charge_initial", "stores": "e_initial"}
#: What is left of a limit counts as solver noise below this share of the limit.
_NOISE = 1e-6
#: storage -> the flag that starts every period at the stated level
_START = {"storage_units": "state_of_charge_initial_per_period", "stores": "e_initial_per_period"}


@dataclass(frozen=True)
class Period:
    """One investment period. ``weight``: its factor in the objective; ``years``: how many years it stands for."""

    period: int
    weight: float
    years: float


def config(options: dict[str, Any] | None) -> PathwayConfig:
    return parse_pathway_config((options or {}).get("pathwayConfig"))


def of(options: dict[str, Any] | None) -> list[Period]:
    """The investment periods of a run; empty for a run of one year."""
    found = config(options)
    return [Period(p.period, p.objective_weight, p.years_weight) for p in found.periods] if found.enabled else []


def with_period_column(model: dict[str, Any], options: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(model, options)`` in which every snapshot states its period. The other mapping uses the same snapshots in every period."""
    if config(options).snapshot_mapping_mode == "explicit_period_column":
        return model, options
    rows = model.get("snapshots") or []
    return (
        {**model, "snapshots": [{**r, "period": p.period} for p in of(options) for r in rows]},
        {**options, "pathwayConfig": {**options["pathwayConfig"], "snapshotMappingMode": "explicit_period_column"}},
    )


def snapshots_of(model: dict[str, Any], period: int) -> list[dict[str, Any]]:
    return rows_of(model.get("snapshots") or [], period)


def rows_of(rows: list[dict[str, Any]], period: int) -> list[dict[str, Any]]:
    """Rows of one period, without the column. A sheet without the column holds for every period."""
    if not any(r.get("period") not in (None, "") for r in rows):
        return rows
    return [{k: v for k, v in r.items() if k != "period"} for r in rows if r.get("period") not in (None, "") and int(number(r["period"])) == period]


def for_lt(model: dict[str, Any], *, carry_storage: bool = False) -> dict[str, Any]:
    """LT's model: every storage starts each period at its stated level, as the single years do. PyPSA would carry the level of one period into
    the next, and LT's cost would then not be a lower bound for the years solved apart. With ``carry_storage`` the years carry it, so LT does too."""
    return {**model, **{sheet: [{**r, flag: not carry_storage} for r in model[sheet]] for sheet, flag in _START.items() if model.get(sheet)}}


def split(limit: float, used: dict[int, float], years: dict[int, float], sense: str) -> dict[int, float]:
    """A limit over all periods as one limit per period; the module docstring has the rule.

    Args:
        limit: the limit over all periods (MWh or tCO2).
        used: what LT used in each period, all its years together (same unit).
        years: how many years each period stands for.
        sense: ``<=``, ``>=`` or ``==``.
    """
    total, span = math.fsum(used.values()), math.fsum(years.values())
    if sense == "<=" or total <= 0:
        base = used if sense == "<=" else dict.fromkeys(used, 0.0)
        rest = limit - math.fsum(base.values())
        return {p: base[p] + rest * (years[p] / span if span else 1.0 / len(used)) for p in used}
    return {p: limit * u / total for p, u in used.items()}


def carry(period: int, used: float, parts: dict[int, float], years: dict[int, float]) -> tuple[float, dict[int, float]]:
    """What ``period`` leaves unused of a ``<=`` limit over all periods, passed on to the later ones; the module docstring has the rule.

    Args:
        period: the period that ST has solved.
        used: what ST used in its single year (MWh or tCO2 per year).
        parts: limit of the single year of this period and of every later one (same unit).
        years: how many years each of these periods stands for.

    Returns:
        ``(what all years of the period leave, the limits of the later single years)``; 0 and the same limits when the rest is solver noise.
    """
    later = {p: part * years[p] for p, part in parts.items() if p != period}
    rest = (parts[period] - used) * years[period]
    if not later or abs(rest) <= _NOISE * max(abs(parts[period]) * years[period], *map(abs, later.values())):
        return 0.0, {p: parts[p] for p in later}
    new = split(math.fsum(later.values()) + rest, later, {p: years[p] for p in later}, "<=")
    return rest, {p: total / years[p] for p, total in new.items()}


def use_by_period(n: Any, factors: pd.Series) -> dict[int, float]:
    """What the generators of ``factors`` (unit of the limit per MWh) used in one year of each period of the solved network."""
    power = n.generators_t.p.reindex(columns=factors.index).fillna(0.0)
    hourly = (power * factors).sum(axis=1) * n.snapshot_weightings["generators"]
    return {int(p): float(v) for p, v in hourly.groupby(level="period").sum().items()}


def inactive(n: Any, period: int) -> list[list[str]]:
    """``[sheet, name]`` of every asset that does not exist in this period."""
    out = []
    for sheet in NOMINAL:
        mask = active_assets(n, sheet, period)
        out += [[sheet, str(name)] for name in mask.index[~mask.astype(bool)]]
    return out


def single_year(model: dict[str, Any], period: int, *, gone: list[list[str]], limits: dict[str, float], energy: dict[str, dict[str, float]],
                is_series: Any, start: dict[str, dict[str, float]] | None = None) -> dict[str, Any]:
    """The model of one period as an ordinary single-year model; the input is not changed.

    An asset that does not exist in the period keeps its row, so that everything that names it still finds it, but has no capacity, is not active and
    needs no maintenance.

    Args:
        model: the workbook of all periods, with the capacities fixed.
        period: the period.
        gone: ``[sheet, name]`` of the assets that do not exist in it (:func:`inactive`).
        limits: global constraint -> its limit in this year (MWh or tCO2).
        energy: generator -> ``{e_sum_max / e_sum_min: MWh}`` in this year, where the row states one.
        is_series: ``is_series(sheet name)``: whether a sheet has one row per snapshot.
        start: sheet -> storage -> its level before the first snapshot (MWh), where the period before hands one over.
    """
    out = {sheet: rows_of(rows, period) if rows and (sheet == "snapshots" or is_series(sheet)) else rows for sheet, rows in model.items()}
    absent = {(sheet, name) for sheet, name in gone}
    for sheet, attr in NOMINAL.items():
        if any(s == sheet for s, _ in absent):
            out[sheet] = [
                {**r, attr: 0.0, "active": False, **({"maintainable": False} if "maintainable" in r else {})} if (sheet, str(r.get("name"))) in absent else r
                for r in out[sheet]
            ]
    if energy:
        out["generators"] = [{**r, **energy.get(str(r.get("name")), {})} for r in out["generators"]]
    for sheet, levels in (start or {}).items():
        out[sheet] = [{**r, START_LEVEL[sheet]: levels[str(r.get("name"))]} if str(r.get("name")) in levels else r for r in out[sheet]]
    if out.get("global_constraints"):
        kept = []
        for r in out["global_constraints"]:
            own = number(r.get("investment_period"), None)
            if own is None or int(own) == period:
                kept.append({**{k: v for k, v in r.items() if k != "investment_period"}, **({"constant": limits[str(r.get("name"))]} if str(r.get("name")) in limits else {})})
        out["global_constraints"] = kept
    return out


def weighted_total(rows: list[dict[str, Any]]) -> float | None:
    """Sum of ``weight * yearCost`` over the periods (currency); ``None`` when a year has no cost."""
    costs = [r["yearCost"] for r in rows]
    return None if any(c is None for c in costs) else math.fsum(r["weight"] * r["yearCost"] for r in rows)
