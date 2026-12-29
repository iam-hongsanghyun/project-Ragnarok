"""Annual-budgets module: yearly energy and emission budgets, written into PyPSA as horizon totals.

PyPSA's ``e_sum_min`` / ``e_sum_max`` (generators) and the ``constant`` of a ``GlobalConstraint``
(``primary_energy`` CO2 cap, ``operational_limit``) are TOTALS over the weighted modelled snapshots; they
are never scaled to the horizon. A budget stated per year must therefore be multiplied by the horizon
before PyPSA sees it. This module keeps the per-year value in the model sheet ``RAGNAROK_AnnualBudgets`` and
writes the horizon value into the PyPSA column, visibly: in the run notes, in ``annualBudgets`` of the
results, and in the workbook through the Apply action.

Algorithm:
    For a budget with annual value :math:`A` over a set of snapshots :math:`S`

    $$ V = A \\cdot \\frac{\\sum_{t\\in S} w_t\\, y_{p(t)}}{8760} $$

    ASCII: value = annual * sum_t(w[t] * y[period(t)]) / 8760

    :math:`w_t` is the ``generators`` snapshot weighting (hours each snapshot represents): the weighting
    PyPSA itself applies inside the ``e_sum`` and ``primary_energy`` constraints, and the SAME one the
    spacing check compares with the timestamps. :math:`y_p` is the investment-period ``years`` weighting that
    ``primary_energy`` / ``operational_limit`` apply in a multi-period run (1 for ``e_sum``, which PyPSA does
    not weight by years, and outside pathways).

    A row may state the hours of its year (``year_hours``) in the place of 8760: a number, or ``calendar`` for the hours each
    year of the run has (8760 or 8784), so that a full leap year gets exactly :math:`A`. Blank stays 8760.

    * single period: :math:`S` = every modelled snapshot, :math:`y=1` -> ``annual * hours / 8760``;
    * pathway, ``e_sum`` (whole horizon): :math:`S` = all periods -> ``annual * total hours / 8760``;
      PyPSA gives one total for the whole horizon, so energy may move between periods. A per-period
      split needs a global constraint with ``investment_period``;
    * pathway, global constraint with ``investment_period = p``: :math:`S` = that period ->
      ``annual * H_p / 8760 * years_p``, a total over that period's ``years_p`` years;
    * pathway, global constraint without ``investment_period``: all periods, each weighted by its years.
"""
from __future__ import annotations

import calendar
import math
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use
from backend.market.policy.limits.shares import annual_to_run

add_limit = use("engine.add_limit")
share_of = use("engine.share_of")
spacing_mismatch = use("utils.spacing_mismatch")

SHEET = "RAGNAROK_AnnualBudgets"
META_KEY = "ragnarok_annual_budgets"

#: sheet -> (PyPSA frame, columns that can carry an annual budget)
TARGETS: dict[str, tuple[str, tuple[str, ...]]] = {
    "generators": ("generators", ("e_sum_min", "e_sum_max")),
    "global_constraints": ("global_constraints", ("constant",)),
}
_PLACEHOLDER = 1e9
CALENDAR = "calendar"


@dataclass(frozen=True)
class BudgetRow:
    component: str
    name: str
    attribute: str
    annual: float
    year_hours: float | str | None = None  # hours of the year ``annual`` is for; "calendar" = of each calendar year; None = 8760


def _year_hours(value: Any) -> float | str | None:
    """The ``year_hours`` cell. Raises ``ValueError`` for what is neither a number above 0 nor ``calendar``."""
    if value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value)):
        return None
    if str(value).strip().lower() == CALENDAR:
        return CALENDAR
    number = _num(value)
    if number is None or not 0 < number < math.inf:
        raise ValueError(f"year_hours must be a number of hours above 0, 'calendar' or blank (8760), got {value!r}")
    return number


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) else out


def read_rows(model: dict[str, Any]) -> list[BudgetRow]:
    """The module's rows. Raises ``ValueError`` naming every row that cannot be read."""
    out: list[BudgetRow] = []
    problems: list[str] = []
    for i, row in enumerate(model.get(SHEET) or []):
        if not isinstance(row, dict):
            continue
        comp = str(row.get("component", "")).strip()
        name = str(row.get("name", "")).strip()
        attr = str(row.get("attribute", "")).strip()
        annual = _num(row.get("annual"))
        if not (comp or name or attr) and annual is None:
            continue
        try:
            year_hours = _year_hours(row.get("year_hours"))
        except ValueError as exc:
            problems.append(f"row {i + 1}: {exc}")
            continue
        if comp not in TARGETS or attr not in TARGETS[comp][1]:
            problems.append(f"row {i + 1}: {comp}.{attr} is not a budget target (allowed: "
                            + ", ".join(f"{c}.{a}" for c, (_, attrs) in TARGETS.items() for a in attrs) + "; for other limits use RAGNAROK_PeriodBudgets, or a custom constraint such as link.p(...) <= ...)")
        elif not name:
            problems.append(f"row {i + 1}: no name")
        elif annual is None:
            problems.append(f"row {i + 1}: annual must be a number")
        else:
            out.append(BudgetRow(comp, name, attr, float(annual), year_hours))
    if problems:
        raise ValueError(f"{SHEET}: " + "; ".join(problems))
    return out


def _frame(network: pypsa.Network, component: str) -> pd.DataFrame:
    return getattr(network, TARGETS[component][0])


def _weights(network: pypsa.Network) -> pd.Series:
    return network.snapshot_weightings["generators"].reindex(network.snapshots).fillna(1.0).astype(float)


def _pathway(network: pypsa.Network) -> bool:
    s = network.snapshots
    return isinstance(s, pd.MultiIndex) and "period" in (s.names or [])


def _run_years(w: pd.Series, year_hours: float | str | None) -> float:
    """Length of the snapshots in years: hours over 8760, over the hours stated, or over those of each calendar year."""
    if year_hours is None:
        return annual_to_run(1.0, float(w.sum()))
    if year_hours != CALENDAR:
        return float(w.sum()) / float(year_hours)
    index = w.index
    if isinstance(index, pd.MultiIndex):
        year = index.get_level_values("period").astype(int)
    elif isinstance(index, pd.DatetimeIndex):
        year = index.year
    else:
        raise ValueError(f"{SHEET}: year_hours = calendar needs snapshots with dates")
    hours = pd.Series(w.to_numpy(), index=year).groupby(level=0).sum()
    return float(sum(h / (8784.0 if calendar.isleap(int(y)) else 8760.0) for y, h in hours.items()))


def horizon_value(
    network: pypsa.Network, annual: float, *, years_weighted: bool, period: Any = None, year_hours: float | str | None = None
) -> tuple[float, float]:
    """``(value, equivalent years)`` of an annual budget over the network's snapshots (see module docs)."""
    w = _weights(network)
    if _pathway(network):
        level = network.snapshots.get_level_values("period")
        if period is not None:
            keep = level == int(period)
            w = w[keep]
            level = level[keep]
        if years_weighted:
            y = network.investment_period_weightings["years"].reindex(level).fillna(1.0).to_numpy()
            w = w * y
    years = _run_years(w, year_hours)
    return annual * years, years


def compute_table(network: pypsa.Network, rows: list[BudgetRow]) -> list[dict[str, Any]]:
    """What the module writes: one dict per budget row (``value`` is the horizon value for PyPSA).

    Raises:
        ValueError: a row names a component that is not in the network.
    """
    table: list[dict[str, Any]] = []
    missing: list[str] = []
    gc = network.global_constraints
    for r in rows:
        frame = _frame(network, r.component)
        if r.name not in frame.index:
            missing.append(f"{r.component}.{r.name}")
            continue
        period = None
        years_weighted = r.component == "global_constraints"
        scope = "whole horizon"
        if r.component == "global_constraints" and _pathway(network):
            raw = _num(gc.at[r.name, "investment_period"]) if "investment_period" in gc.columns else None
            if raw is not None:
                period = int(raw)
                scope = f"period {period} (total over its years)"
            else:
                scope = "all periods, each weighted by its years"
        elif _pathway(network):
            scope = "all periods together (PyPSA: one whole-horizon total)"
        value, years = horizon_value(network, r.annual, years_weighted=years_weighted, period=period, year_hours=r.year_hours)
        table.append({
            "component": r.component, "name": r.name, "attribute": r.attribute, "annual": r.annual,
            "horizonYears": years, "value": value, "scope": scope + ("" if r.year_hours is None else (
                "; hours of each calendar year" if r.year_hours == CALENDAR else f"; a year of {r.year_hours:g} h")),
            **({} if r.year_hours is None else {"yearHours": r.year_hours}),
        })
    if missing:
        raise ValueError(f"{SHEET} names components that are not in the model: {', '.join(missing)}")
    return table


def apply_to_network(
    network: pypsa.Network, model: dict[str, Any], notes: list[str], *, check_spacing: bool = True, enabled: bool = True,
    rolling: bool = False,
) -> list[dict[str, Any]]:
    """Write the horizon values into the PyPSA columns of ``network`` and say so in ``notes``.

    A no-op without the sheet. Also warns (never changes anything) when the timestamp spacing
    disagrees with the weighting the totals are built on.
    """
    rows = read_rows(model) if enabled else []
    if not rows:
        return []
    table = compute_table(network, rows)
    for t in table:
        _frame(network, t["component"]).loc[t["name"], t["attribute"]] = t["value"]
    if rolling:
        # PyPSA's rolling-horizon helper would apply e_sum and GlobalConstraint constants to EACH window. The run
        # turns them into period budgets tracked window by window (market/policy/limits/period_budgets.py) before solving.
        for t in table:
            t["scope"] += "; tracked per rolling window from what is left of the budget"
            t["tracked"] = True
    network.meta[META_KEY] = table
    w = _weights(network)
    notes.append(
        f"Annual budgets: {len(table)} value(s) written as horizon totals = annual x sum(w)/8760 (or the year_hours of the row), with the "
        f"'generators' snapshot weighting (sum {float(w.sum()):g} h over {len(w)} snapshots)"
        + ("; " + "; ".join(f"{t['component']}.{t['name']}.{t['attribute']} {t['annual']:g}/yr -> {t['value']:.6g} ({t['scope']})" for t in table))
        + (" ..." if len(table) > 6 else "") + "."
    )
    if check_spacing:
        warn = spacing_mismatch(network.snapshots, w.to_numpy(), where="Annual budgets: ")
        if warn:
            notes.append("Warning: " + warn["message"])
    return table


def migrate_e_sum(model: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Schema 2 -> 3: ``e_sum_*`` values of generator rows had ANNUAL semantics; move them to the sheet.

    Finite values below the 1e9 placeholder move to ``RAGNAROK_AnnualBudgets`` (blanked in the row);
    inf / placeholders (1e9 or more, "no limit") stay, and the upgrade names them. The input is not mutated. Returns ``(model, moved)``.
    """
    out = dict(model)
    moved: list[dict[str, Any]] = []
    rows = [dict(r) if isinstance(r, dict) else r for r in (out.get("generators") or [])]
    for row in rows:
        if not isinstance(row, dict):
            continue
        for attr in ("e_sum_min", "e_sum_max"):
            v = _num(row.get(attr))
            if v is None or math.isinf(v) or abs(v) >= _PLACEHOLDER:
                continue
            moved.append({"component": "generators", "name": str(row.get("name", "")), "attribute": attr, "annual": v})
            row.pop(attr, None)
    if not moved:
        return out, []
    out["generators"] = rows
    existing = [r for r in (out.get(SHEET) or []) if isinstance(r, dict)]
    out[SHEET] = existing + [dict(m) for m in moved]
    return out, moved


def extra_functionality(n: pypsa.Network, snapshots: Any = None) -> None:
    """Rolling horizon only: add each window's share of a generator ``e_sum`` budget as a declared constraint.

    Algorithm:
        $$ \\sum_{t\\in W} w_t\\,p_{g,t} \\le V_g\\,\\frac{H^{commit}_W}{H^{run}} $$
        ASCII: sum_{t in window} w[t] p[g,t] <= value * committed_hours(window) / run_hours

    :math:`V_g` the horizon total written by this module, :math:`H^{commit}_W` the weighted hours the window
    commits (horizon minus overlap), :math:`H^{run}` the run's weighted hours: the shares of the windows add up to
    exactly 1 (the rule ``custom_constraints.ModelContext.window_fraction`` uses for DSL budgets). The reverse
    sense for ``e_sum_min``. Real time uses what its day-ahead window has left (:class:`backend.run.engine.rolling.Share`).
    A no-op outside rolling horizon.
    """
    step = n.meta.get("ragnarok_rolling_step") if isinstance(n.meta, dict) else None
    table = n.meta.get(META_KEY) if isinstance(n.meta, dict) else None
    if not step or not table:
        return
    m = n.model
    p = m["Generator-p"]
    idx = p.indexes["snapshot"]
    full = _weights(n)
    w = full.reindex(idx).fillna(1.0)
    window = share_of(n, idx)
    fraction = float(full.iloc[window.first:window.committed].sum()) / float(full.sum())
    done = n.generators_t.p[window.known].mul(full[window.known], axis=0).sum() if window.has() else pd.Series(dtype=float)
    import xarray as xr

    wda = xr.DataArray(w.to_numpy(), coords={"snapshot": idx}, dims=("snapshot",))
    for t in table:
        if t.get("tracked") or t["component"] != "generators" or t["name"] not in set(p.indexes["name"]):
            continue
        energy = (p.sel(name=t["name"]) * wda).sum("snapshot")
        rhs = t["value"] * fraction - float(done.get(t["name"], 0.0))
        name = f"annual_budget-{t['name']}-{t['attribute']}"
        add_limit(n, energy, "<=" if t["attribute"] == "e_sum_max" else ">=", rhs, name, label=f"{t['name']} {t['attribute']}")
