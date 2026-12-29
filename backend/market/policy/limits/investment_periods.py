r"""Limits of a chain over several investment periods: what LT applies, and what each single year gets (docs/optimisation-chain.md, step d).

``RAGNAROK_PeriodBudgets``: a row belongs to the investment periods whose snapshots lie in its dates (``investment_period``, optional, narrows them).
One period: the row holds for the modelled year, in LT and in the year, as it is. Several: one limit over all their years, as a global constraint.

Custom constraints of the scenario count one modelled year of every period, in LT as in any pathway run. Energy and emission totals are divided. Limits on
capacity are LT's alone, because the years have fixed capacities. Ratios are refused (:func:`check_custom`): LT keeps them over all periods together, so a
single year has no limit of its own.

Algorithm:
    $$ \sum_{p \in P_b} y_p \sum_{t \in T_p \cap T_b} w_t \sum_g a_g\,p_{g,t} \;\{\le,\ge,=\}\; B, \qquad L_p = B_p / y_p, \qquad \sum_p B_p = B $$
    ASCII: sum_p y[p] * sum_t w[t] * sum_g a[g] * p[g,t]  (<=, >=, ==)  B;  L[p] = B[p] / y[p];  sum(B[p]) = B

    :math:`P_b`: periods of the limit, :math:`y_p`: years of the period (a), 1 for a limit that counts one modelled year of each period, :math:`T_b`: its
    dates, :math:`w_t`: snapshot weight (h), :math:`a_g`: use per MWh (1, or tCO2/MWh), :math:`p_{g,t}`: dispatch (MW), :math:`B`: the limit
    (MWh or tCO2), :math:`B_p`: part of a period (:func:`backend.market.structure.stages.chain.periods.split`), :math:`L_p`: limit of its single year.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use as from_table

from ..constraints.constraint_dsl import ParsedConstraint, Term
from . import carrier_output_cap, period_budgets

per_generator_emission_factor = from_table("emission_charges.per_generator_emission_factor")
periods = from_table("chain.periods")
parse_snapshot_labels = from_table("network_engine.parse_snapshot_labels")
shedding_names = from_table("utils.shedding_names")
_ENERGY_KINDS = from_table("constraints._ENERGY_KINDS")
DslParseError = from_table("constraints.DslParseError")
_selected_gens = from_table("constraints._selected_gens")
_spec_to_parsed = from_table("constraints._spec_to_parsed")
parse_line = from_table("constraints.parse_line")
text_beside_specs = from_table("constraints.text_beside_specs")

#: Option of a single year of a pathway: ``{"scenario": the constraints of this year or None, "notes": [text]}``.
OPTION_KEY = "chainYearLimits"
_TOTALS = {"carrier_max_gen": "<=", "carrier_min_gen": ">=", "max_load_shed": "<="}
_CAPACITY = ("carrier_max_cap", "carrier_min_cap", "carrier_max_cap_share", "carrier_min_cap_share")
_FLIP = {"<=": ">=", ">=": "<=", "==": "=="}


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Chain over investment periods: {detail}")


# ── RAGNAROK_PeriodBudgets ───────────────────────────────────────────────────


def budget_periods(model: dict[str, Any], found: list[int]) -> dict[int, list[int]]:
    """Row of the sheet -> the investment periods it limits; empty when its dates hold no snapshot of the run. ``found``: periods of the run."""
    budgets = period_budgets.read_sheet(model)
    if not budgets:
        return {}
    times = {p: pd.DatetimeIndex(parse_snapshot_labels([str(r.get("snapshot")) for r in periods.snapshots_of(model, p)])) for p in found}
    out = {}
    for b in budgets:
        where = f"{period_budgets.SHEET} row {b.row + 1} ({b.name})"
        if unknown := [p for p in b.investment_periods if p not in found]:
            raise _bad(f"{where} states investment_period {unknown[0]}, which is not in the pathway. Correct it, or remove the row.")
        hit = [p for p in b.investment_periods or found if period_budgets.in_period(times[p], b).any()]
        if set(b.investment_periods) - set(hit):
            raise _bad(f"{where}: its dates hold no snapshot of a period in its investment_period. Correct one of the two.")
        out[b.row] = hit
    return out


def state_periods(model: dict[str, Any], found: list[int]) -> dict[str, Any]:
    """``model`` with the periods of every budget written out, read from the snapshots before LT makes them longer."""
    of_row = budget_periods(model, found)
    if not of_row:
        return model
    rows = [{**r, "investment_period": ", ".join(map(str, of_row[i]))} if i in of_row else r for i, r in enumerate(model[period_budgets.SHEET])]
    return {**model, period_budgets.SHEET: rows}


def budgets_of_year(model: dict[str, Any], found: list[int], year: int, parts: dict[str, float]) -> list[dict[str, Any]]:
    """The sheet's rows for the single year ``year``. ``parts``: row -> limit of this year, for the rows over several periods. A row whose dates hold
    no snapshot stays, so that the run names it."""
    out = []
    for i, of_row in budget_periods(model, found).items():
        row = model[period_budgets.SHEET][i]
        own = {**{k: v for k, v in row.items() if k != "investment_period"}, "name": str(row.get("name") or "").strip() or f"row{i + 1}"}
        if len(of_row) > 1:
            if str(i) in parts:
                out.append({**own, "value": parts[str(i)]})
        elif not of_row or of_row == [year]:
            out.append(own)
    return out


def check_output_limits(model: dict[str, Any], found: list[int]) -> None:
    """A 400 for an output cap or floor that cannot be read, or that no period would get."""
    for sheet in carrier_output_cap.SHEETS:
        rows = model.get(sheet) or []
        stated = [r.get("period") not in (None, "") for r in rows]
        if any(stated) and not all(stated):
            raise _bad(f"{sheet} row {stated.index(False) + 1} has no period, but other rows have one. State it in every row, or in none.")
        for p in found:
            carrier_output_cap.read_caps({sheet: periods.rows_of(rows, p)}, sheet)


# ── custom constraints of the scenario ───────────────────────────────────────


@dataclass
class Custom:
    """One active constraint. ``kind``: ``total`` (can be divided), ``capacity`` (LT only) or ``other``."""

    key: str  # "constraints" | "constraintSpecs"
    index: int  # position in the scenario's list
    label: str
    kind: str
    sense: str = "<="
    value: float = 0.0  # MWh or tCO2, one modelled year of every period together
    metric: str = ""
    carrier: str = ""
    terms: list[Term] = field(default_factory=list)  # of a spec or DSL line, all with a factor above 0
    why: str = "is not a plain total, and LT keeps it over all periods together"


def _from_parsed(pc: ParsedConstraint, index: int) -> Custom:
    out = Custom("constraintSpecs", index, pc.raw, "other")
    both = [*pc.lhs, *(replace(t, coef=-t.coef) for t in pc.rhs)]
    terms, bound = [t for t in both if t.kind != "const"], -sum(t.coef for t in both if t.kind == "const")
    if terms and all(t.kind == "cap" or (t.kind == "of" and str(t.attribute).endswith("_nom")) for t in terms):
        out.kind = "capacity"
    elif terms and all(t.kind in _ENERGY_KINDS for t in terms) and (all(t.coef > 0 for t in terms) or all(t.coef < 0 for t in terms)):
        sign = 1.0 if terms[0].coef > 0 else -1.0
        out.kind, out.sense, out.value = "total", pc.sense if sign > 0 else _FLIP[pc.sense], sign * bound
        out.terms = [replace(t, coef=sign * t.coef) for t in terms]
    return out


def custom(scenario: dict[str, Any]) -> list[Custom]:
    """The active constraints of a scenario, as the constraints module reads them: ``constraintSpecs`` and the lines of ``customDsl`` beside them."""
    out = []
    for i, c in enumerate(scenario.get("constraints") or []):
        if not isinstance(c, dict) or not c.get("enabled"):
            continue
        metric = str(c.get("metric") or "")
        one = Custom("constraints", i, str(c.get("label") or metric), "other", metric=metric, carrier=str(c.get("carrier") or ""))
        if metric in _CAPACITY:
            one.kind = "capacity"
        elif metric in _TOTALS:
            try:
                one.kind, one.sense, one.value = "total", _TOTALS[metric], float(c.get("value"))
            except (TypeError, ValueError):
                one.kind, one.why = "other", f"has no number as value ({c.get('value')!r})"
        out.append(one)
    specs = scenario.get("constraintSpecs") or []
    text = text_beside_specs(specs, str(scenario.get("customDsl") or ""))
    lines = [(n, line) for n, raw in enumerate(text.splitlines(), start=1) if (line := raw.split("#", 1)[0].strip())]
    for index, (n, raw) in enumerate([*enumerate(specs, start=1), *lines]):
        try:
            out.append(_from_parsed(parse_line(raw, n) if isinstance(raw, str) else _spec_to_parsed(raw, n), index))
        except (DslParseError, TypeError, ValueError, AttributeError) as exc:
            label = str(raw.get("id") or f"spec {n}") if isinstance(raw, dict) else str(raw)
            out.append(Custom("constraintSpecs", index, label, "other", why=f"cannot be read ({exc})"))
    return out


def check_custom(scenario: dict[str, Any], found: list[int]) -> None:
    """A 400 that names the constraints that cannot be divided between the periods. With one period nothing is divided."""
    wrong = [c for c in custom(scenario) if c.kind == "other"] if len(found) > 1 else []
    if wrong:
        raise _bad(
            "; ".join(f"the custom constraint '{c.label}' {c.why}" for c in wrong) + ". It cannot be divided between the periods. State it as a total "
            "(generation in MWh, emissions in tCO2), or as a limit of one period in global_constraints (investment_period), or switch it off."
        )


def _factors(n: Any, c: Custom, emissions_factors: dict[str, float], model: dict[str, Any] | None = None) -> pd.Series:
    """What one MWh of each generator counts in the total (1, or tCO2/MWh with its sign, times the factor of its term)."""
    gens = n.generators
    shed = shedding_names(gens)
    if c.key == "constraints":
        return pd.Series(1.0, index=shed if c.metric == "max_load_shed" else gens.index[gens["carrier"].astype(str) == c.carrier], dtype=float)
    context: Any = SimpleNamespace(network=n, workbook=model, supply_gens=[g for g in gens.index if g not in set(shed)])
    out = pd.Series(0.0, index=gens.index)
    for t in c.terms:
        names = shed if t.kind == "load_shed" else _selected_gens(context, t)
        per_mwh = per_generator_emission_factor(n, emissions_factors) if t.kind == "emissions" else pd.Series(1.0, index=gens.index)
        out[names] += t.coef * per_mwh[names]
    return out[out != 0]


# ── the division ─────────────────────────────────────────────────────────────


def divide(
    n: Any, model: dict[str, Any], scenario: dict[str, Any], years: dict[int, float], absent: dict[int, set[tuple[str, str]]],
    emissions_factors: dict[str, float], *, solved: bool = True,
) -> dict[int, dict[str, Any]]:
    """Per period ``{"budgets": {row: limit of one year}, "custom": {"scenario", "notes"}}`` for the single-year model.

    Args:
        n: the network over all periods: LT's solved one, or the built one without an LT stage.
        model: its workbook; the budgets state their periods (:func:`state_periods`).
        scenario: the run's scenario.
        years: years of each period (a).
        absent: period -> the ``(sheet, name)`` that do not exist in it.
        emissions_factors: carrier -> tCO2 per MWh of fuel.
        solved: whether there is a use to go by.
    """
    out: dict[int, dict[str, Any]] = {p: {"budgets": {}, "custom": {"scenario": None, "notes": []}} for p in years}
    by = "by what LT used" if solved else "by years, because there is no LT stage"

    def where_active(sheet: str, names: list[str], of: list[int]) -> list[int]:
        """The periods in which a unit exists that counts; all when there is none, so that the run of the year says so."""
        return [p for p in of if any((sheet, g) not in absent[p] for g in names)] or of

    for b in period_budgets.read_sheet(model, n.generators, n.storage_units):
        if len(b.investment_periods) < 2:
            continue
        active = where_active("storage_units" if b.component == "StorageUnit" else "generators", b.generators, list(b.investment_periods))
        use = period_budgets.use_over_periods(n, b) if solved else {}
        parts = periods.split(b.value, {p: use.get(p, 0.0) for p in active}, {p: years[p] for p in active}, b.sense)
        for p in b.investment_periods:
            text = f"{period_budgets.SHEET} '{b.name}' is one limit over all years of {len(b.investment_periods)} investment periods, {b.sense} {b.value:g}"
            if p in parts:
                out[p]["budgets"][str(b.row)] = parts[p] / years[p]
                text += f". Divided {by}; this year keeps {b.sense} {parts[p] / years[p]:g}."
            else:
                text += ". None of its units exists in this year, so it has no part."
            out[p]["custom"]["notes"].append(text)

    active_constraints = custom(scenario) if len(years) > 1 else []
    if not active_constraints:
        return out
    for p in years:
        out[p]["custom"]["scenario"] = {
            "constraints": [{**c, "enabled": False} if isinstance(c, dict) else c for c in scenario.get("constraints") or []], "constraintSpecs": [],
        }
    for c in active_constraints:
        parts = {}
        if c.kind == "total":
            factors = _factors(n, c, emissions_factors, model)
            active = where_active("generators", list(factors.index), list(years))
            use = periods.use_by_period(n, factors) if solved else {}
            # It counts one modelled year of every period, as e_sum_max does.
            parts = periods.split(c.value, {p: use.get(p, 0.0) for p in active}, dict.fromkeys(active, 1.0), c.sense)
        for p in years:
            mine = out[p]["custom"]
            if c.kind == "capacity":
                mine["notes"].append(f"Constraint '{c.label}' limits capacity. " + (
                    "LT applied it; the capacities are fixed here." if solved else "Not applied: there is no LT stage, so the capacities are those of the model."))
            elif p not in parts:
                mine["notes"].append(f"Constraint '{c.label}' " + (
                    "has no part in this year: none of its units exists." if c.kind == "total" else f"{c.why}. Not applied in this year."))
            else:
                mine["notes"].append(f"Constraint '{c.label}' counts one year of every investment period together, {c.sense} {c.value:g}. "
                                     + (f"Divided {by}" if solved else "Divided equally, because there is no LT stage") + f"; this year keeps {c.sense} {parts[p]:g}.")
                if c.key == "constraints":
                    mine["scenario"]["constraints"][c.index] = {**scenario["constraints"][c.index], "value": parts[p]}
                else:
                    mine["scenario"]["constraintSpecs"].append({
                        "id": f"{c.label} [{p}: {c.sense} {parts[p]:g}]", "sense": c.sense, "rhs": [{"coef": parts[p], "kind": "const"}],
                        "lhs": [{k: v for k, v in vars(t).items() if v is not None} for t in c.terms],
                    })
    return out


def scenario_of(scenario: dict[str, Any], options: dict[str, Any] | None) -> dict[str, Any]:
    """The scenario whose constraints this run applies: in a single year of a pathway, the parts of that year."""
    given = (options or {}).get(OPTION_KEY)
    own = given.get("scenario") if isinstance(given, dict) else None
    return scenario if own is None else {**scenario, **own, "customDsl": ""}


def notes_of(options: dict[str, Any] | None) -> list[str]:
    """What a single year of a pathway says about its parts."""
    given = (options or {}).get(OPTION_KEY)
    return [f"Chain: {x}" for x in given.get("notes") or []] if isinstance(given, dict) else []
