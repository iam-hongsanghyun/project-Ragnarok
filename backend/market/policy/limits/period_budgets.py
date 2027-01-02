"""Period budgets: energy or emission limits over a stated period (a month, a year, any range), right in every
run mode that dispatches window by window.

Two sources become the same budget:

* the ``RAGNAROK_PeriodBudgets`` sheet (one row per limit: a month's hydro generation, a year's CO2 ...);
* under rolling horizon, the model's own WHOLE-RUN limits, which PyPSA would otherwise apply in full to every
  window: a ``primary_energy`` CO2 ``GlobalConstraint``, an ``operational_limit`` ``GlobalConstraint`` on a
  generator carrier, and a generator's finite ``e_sum_max`` / ``e_sum_min`` (:func:`carry_whole_run_limits`).

Sheet columns (one row per budget):

=============  ===================================================================================
``name``       label used in the constraint name and the notes (optional)
``measure``    ``energy`` (MWh of generator output), ``emissions`` (tCO2) or ``dispatch`` (MWh a storage
               unit discharges, ``StorageUnit-p_dispatch``; pumping not counted)
``carrier``    generator carrier(s) — storage-unit carrier(s) for ``dispatch`` — comma separated; blank = every
               generator (``emissions`` only)
``generator``  generator name(s), comma separated; when given it replaces ``carrier``
``storage_unit`` storage-unit name(s) for ``dispatch``, comma separated (``generator`` is read the same way when
               this column is blank); when given it replaces ``carrier``
``period``     ``YYYY-MM`` (a month), ``YYYY`` (a year) or blank with ``start`` / ``end``
``start``      first instant of the period (inclusive); blank = start of the run
``end``        end of the period (exclusive); blank = end of the run
``sense``      ``<=``, ``>=`` or ``==``
``value``      the period TOTAL: MWh for ``energy`` and ``dispatch``, tCO2 for ``emissions``
``investment_period`` a run over investment periods only: the period(s) the row limits, comma separated; blank = every
               period with snapshots in its dates (:mod:`.investment_periods`)
=============  ===================================================================================

Algorithm:
    For a budget with total :math:`B` over period :math:`P` and the window :math:`W` being optimised:

    $$ \\sum_{t\\in P\\cap W} w_t \\sum_{g\\in G} a_g\\, p_{g,t} \\;\\lessgtr\\; B_W,\\qquad
       B_W = (B - U_W)\\,\\frac{H_{P\\cap W}}{H_{P,\\,t\\ge t_0(W)}} $$

    ASCII: sum_{t in P and W} w[t] * sum_g a[g] * p[g,t]  (<=, >=, ==)  (B - U) * H(P in W) / H(P from window start)

    * :math:`w_t` the ``generators`` snapshot weighting (h), :math:`p_{g,t}` generator dispatch (MW);
    * :math:`a_g = 1` for ``energy`` (MWh) or :math:`a_g = e_{c(g)}/\\eta_g` for ``emissions`` (tCO2/MWh_el, the
      carrier's ``co2_emissions`` over the efficiency - PyPSA's ``primary_energy`` rule for generators). A yearly limit of
      another pollutant (:mod:`backend.market.policy.carbon.emissions.limits`) is such a budget with its own :math:`a_g` (t/MWh_el);
    * :math:`U_W` what the period has already used in the snapshots before the window, from the dispatch the
      earlier windows committed; :math:`H` weighted hours.

    A single solve has one window covering the run: :math:`U = 0`, :math:`B_W = B`, the exact period constraint.
    Under rolling horizon each window gets what is LEFT of the budget in proportion to the hours of the period it
    sees, so what a window under-spends carries over to the next and the run never overspends; a period that lies
    inside one window (monthly windows, monthly budgets) is constrained exactly as in a single solve. A ``<=`` share
    is never below 0, unless a unit takes emissions back (a factor below 0): then what earlier windows used too much has to
    come back. Overlapping rows are re-solved by the next window and counted only once they are committed.

    A limit that has a plan in ``RAGNAROK_ChainPaths`` follows it instead of the hour share, with the same running total
    ``U`` (:mod:`backend.run.engine.plan_paths`).

In a pathway (multi-period) run a row holds for the periods with snapshots in its dates, narrowed by ``investment_period``
(:mod:`.investment_periods` has the equation); a stochastic run keeps every limit in each scenario
(:mod:`backend.market.policy.constraints.scenario_view`). Power-flow and contingency modes, which solve no LP, are refused.
"""
from __future__ import annotations

import functools
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use as from_table
from backend.run.engine import plan_paths as chain_paths
from backend.run.engine.rolling import Share

use_on = from_table("utils.use_on")
window_share = from_table("utils.window_share")
periods = from_table("engine.plan_periods")
chain_settings = None
with mh.part_may_be_absent():
    chain_settings = from_table("chain.settings")
pollutants = from_table("emission_charges.pollutants")
carrier_emission_factors = from_table("emission_charges.accounting_carrier_emission_factors")
thermal_basis_factor = from_table("emission_charges.accounting_thermal_basis_factor")
parse_snapshot_labels = from_table("network_engine.parse_snapshot_labels")
scenario_view = from_table("constraints.scenario_view")
missed = from_table("engine.missed")
share_of = from_table("engine.share_of")
shedding_names = from_table("utils.shedding_names")

SHEET = "RAGNAROK_PeriodBudgets"
CONSTRAINT_PREFIX = "period_budget_"
META_KEY = "ragnarok_period_budgets"
#: ``n.meta`` key of a run over the rest of another one: what is left of its limits, by :func:`key_of`.
META_LEFT = "ragnarok_budgets_left"
#: ``RunContext.state`` key: the run's budgets by the name of their constraint, for hooks that read the duals.
STATE_BUDGETS = "period_budgets_by_constraint"
_SENSES = {"<=": "<=", "≤": "<=", "max": "<=", ">=": ">=", "≥": ">=", "min": ">=", "==": "==", "=": "==", "eq": "=="}


@dataclass
class Budget:
    """One limit, resolved to generator names and a time range (``start`` inclusive, ``end`` exclusive)."""

    name: str
    measure: str  # "energy" | "emissions" | "dispatch"
    generators: list[str]
    sense: str  # "<=" | ">=" | "=="
    value: float
    start: pd.Timestamp | None = None
    end: pd.Timestamp | None = None
    source: str = SHEET
    label: str = field(default="")
    component: str = "Generator"  # "StorageUnit" for measure dispatch: ``generators`` then holds storage-unit names
    row: int = -1  # position in the sheet
    investment_periods: tuple[int, ...] = ()  # as stated in the sheet
    pollutant: str | None = None  # measure emissions: what is counted, None = CO2 (market/policy/carbon/emissions/limits.py)
    goes_on: bool = False  # other rows, not in this network, count too: with a plan, reaching ``end`` does not close the limit

    @property
    def unit(self) -> str:
        if self.measure != "emissions":
            return "MWh"
        return "tCO2" if self.pollutant is None else f"t {self.pollutant}"


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def _names(value: Any) -> list[str]:
    return [] if _blank(value) else [s.strip() for s in str(value).split(",") if s.strip()]


@functools.lru_cache(maxsize=4096)
def _instant(text: str) -> pd.Timestamp:
    """One ``start`` / ``end`` cell. Cached: daily budgets repeat the same few hundred instants thousands of times."""
    return pd.Timestamp(parse_snapshot_labels([text])[0])


def _period_bounds(row: dict[str, Any], where: str) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    period = row.get("period")
    if not _blank(period):
        text = str(period).strip()
        try:
            if len(text) == 4 and text.isdigit():
                start = pd.Timestamp(f"{text}-01-01")
                return start, start + pd.DateOffset(years=1)
            start = pd.Timestamp(f"{text}-01") if len(text) == 7 else pd.Timestamp(text)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail=f"{where}: period {period!r} is not YYYY-MM or YYYY.") from None
        if len(text) == 7:
            return start, start + pd.DateOffset(months=1)
        raise HTTPException(status_code=400, detail=f"{where}: period {period!r} is not YYYY-MM or YYYY; use start/end for other ranges.")
    bounds: list[pd.Timestamp | None] = []
    for key in ("start", "end"):
        raw = row.get(key)
        if _blank(raw):
            bounds.append(None)
            continue
        try:
            bounds.append(_instant(str(raw)))
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail=f"{where}: {key} {raw!r} is not a date/time.") from None
    if bounds[0] is not None and bounds[1] is not None and bounds[1] <= bounds[0]:
        raise HTTPException(status_code=400, detail=f"{where}: end must be after start.")
    return bounds[0], bounds[1]


def _investment_periods(row: dict[str, Any], where: str) -> tuple[int, ...]:
    raw = row.get("investment_period")
    try:
        return tuple(int(float(x)) for x in _names(raw))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{where}: investment_period {raw!r} is not a year, or years with commas.") from None


def _budget(i: int, r: dict[str, Any], generators: pd.DataFrame | None, storage_units: pd.DataFrame | None) -> Budget:
    """Row ``i`` as a budget; ``HTTPException(400)`` with what is wrong with it."""
    where = f"{SHEET} row {i + 1}"
    faults: list[str] = []
    measure = "" if _blank(r.get("measure")) else str(r["measure"]).strip().lower()
    if measure not in ("energy", "emissions", "dispatch"):
        faults.append(f"{where}: measure must be energy, emissions or dispatch, got {r.get('measure')!r}.")
    sense = None if _blank(r.get("sense")) else _SENSES.get(str(r["sense"]).strip().lower())
    if sense is None:
        faults.append(f"{where}: sense must be <=, >= or ==, got {r.get('sense')!r}.")
    value = math.nan
    try:
        value = float(r.get("value"))
    except (TypeError, ValueError):
        faults.append(f"{where}: value {r.get('value')!r} is not a number.")
    else:
        if not math.isfinite(value):
            faults.append(f"{where}: value must be finite.")
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(faults))
    start, end = _period_bounds(r, where)
    of_periods = _investment_periods(r, where)
    carriers, gens = _names(r.get("carrier")), _names(r.get("generator"))
    if measure == "dispatch":
        units = _names(r.get("storage_unit")) or gens
        if not carriers and not units:
            raise HTTPException(status_code=400, detail=f"{where}: a dispatch budget needs a carrier or a storage_unit.")
        names = units
        if storage_units is not None:
            if units:
                missing = [u for u in units if u not in storage_units.index]
                if missing:
                    raise HTTPException(status_code=400, detail=f"{where}: no storage unit named {', '.join(missing)}.")
            else:
                names = storage_units.index[storage_units["carrier"].astype(str).isin(carriers)].tolist()
        label = str(r.get("name") or "").strip() or f"row{i + 1}"
        return Budget(
            name=label, measure=measure, generators=names, sense=sense, value=value, start=start, end=end,
            component="StorageUnit", row=i, investment_periods=of_periods,
            label=f"{label} (storage dispatch {sense} {value:g} MWh over {_describe(start, end)}; {', '.join(units or carriers)})",
        )
    if measure == "energy" and not carriers and not gens:
        raise HTTPException(status_code=400, detail=f"{where}: an energy budget needs a carrier or a generator.")
    names: list[str] = gens
    if generators is not None:
        if gens:
            missing = [g for g in gens if g not in generators.index]
            if missing:
                raise HTTPException(status_code=400, detail=f"{where}: no generator named {', '.join(missing)}.")
        elif carriers:
            names = generators.index[generators["carrier"].astype(str).isin(carriers)].tolist()
        else:
            names = generators.index.tolist()
    label = str(r.get("name") or "").strip() or f"row{i + 1}"
    return Budget(
        name=label, measure=measure, generators=names, sense=sense, value=value, start=start, end=end, row=i, investment_periods=of_periods,
        label=f"{label} ({measure} {sense} {value:g} {'MWh' if measure == 'energy' else 'tCO2'}"
        f" over {_describe(start, end)}; {', '.join(gens or carriers) or 'all generators'})",
    )


def read_sheet(model: dict[str, Any] | None, generators: pd.DataFrame | None = None,
               storage_units: pd.DataFrame | None = None) -> list[Budget]:
    """The sheet's rows as budgets. With ``generators`` (the built network's table) carriers are resolved to names;
    ``storage_units`` likewise for ``dispatch`` rows.

    Raises ``HTTPException(400)`` naming every row that cannot be read, and all that is wrong with it: a limit that is mis-read must stop the run, not
    loosen it.
    """
    out: list[Budget] = []
    faults: list[str] = []
    for i, r in enumerate((model or {}).get(SHEET) or []):
        if not isinstance(r, dict) or all(_blank(v) for v in r.values()):
            continue
        try:
            out.append(_budget(i, r, generators, storage_units))
        except HTTPException as exc:
            faults.append(str(exc.detail))
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(faults))
    return out


def _describe(start: pd.Timestamp | None, end: pd.Timestamp | None) -> str:
    if start is None and end is None:
        return "the whole run"
    return f"{'' if start is None else start}..{'' if end is None else end}"


def has_rows(model: dict[str, Any] | None) -> bool:
    return any(isinstance(r, dict) and any(not _blank(v) for v in r.values()) for r in ((model or {}).get(SHEET) or []))


def is_lt(ctx: mh.RunContext) -> bool:
    """The LT stage of a chain, which knows the limits of investment periods (:mod:`.investment_periods`)."""
    stage = (ctx.options or {}).get("chainStage")
    return isinstance(stage, dict) and stage.get("kind") == "invest"


def refused_modes(ctx: mh.RunContext) -> list[str]:
    """Modes that optimise no dispatch, so that a limit on it would do nothing."""
    modes = []
    if ctx.pf_enabled:
        modes.append("power-flow")
    if ctx.contingency_enabled:
        modes.append("contingency")
    return modes


def guard(ctx: mh.RunContext) -> None:
    if not has_rows(ctx.model):
        return
    modes = refused_modes(ctx)
    if modes:
        raise HTTPException(
            status_code=400,
            detail=f"{SHEET} holds period budgets, which cannot be applied in {', '.join(modes)} mode. "
            "They optimise no dispatch, so nothing could be limited. Clear the sheet or run an optimisation.",
        )
    read_sheet(ctx.model)  # a malformed row is a 400 before anything is built


def to_meta(b: Budget) -> dict[str, Any]:
    """A budget as plain data (``n.meta`` is exported with the network)."""
    return {
        "name": b.name, "measure": b.measure, "generators": list(b.generators), "sense": b.sense, "value": b.value,
        "start": None if b.start is None else b.start.isoformat(), "end": None if b.end is None else b.end.isoformat(),
        "source": b.source, "label": b.label, "component": b.component,
        **({"investment_periods": list(b.investment_periods)} if b.investment_periods else {}),
        **({"pollutant": b.pollutant} if b.pollutant is not None else {}),
        **({"goes_on": True} if b.goes_on else {}),
    }


def from_meta(d: dict[str, Any]) -> Budget:
    return Budget(
        name=str(d["name"]), measure=str(d["measure"]), generators=list(d["generators"]), sense=str(d["sense"]),
        value=float(d["value"]), start=None if d.get("start") is None else pd.Timestamp(d["start"]),
        end=None if d.get("end") is None else pd.Timestamp(d["end"]), source=str(d.get("source", SHEET)),
        label=str(d.get("label", "")), component=str(d.get("component", "Generator")),
        investment_periods=tuple(int(p) for p in d.get("investment_periods") or ()), pollutant=d.get("pollutant"),
        goes_on=bool(d.get("goes_on", False)),
    )


# ── whole-run limits under rolling horizon ────────────────────────────────────────


def _emitting_non_generators(n: Any) -> list[str]:
    """Components other than generators whose carrier has a CO2 factor (PyPSA's primary_energy counts them too)."""
    factors = carrier_emission_factors(n)
    out = []
    for list_name in ("storage_units", "stores", "links"):
        frame = getattr(n, list_name, None)
        if frame is None or not len(frame) or "carrier" not in frame.columns:
            continue
        hit = [str(c) for c in frame["carrier"].unique() if abs(float(factors.get(str(c), 0.0) or 0.0)) > 0]
        if hit:
            out.append(f"{list_name} ({', '.join(sorted(set(hit)))})")
    return out


def carry_whole_run_limits(n: Any, notes: list[str], rolling: bool = True) -> list[Budget]:
    """Rolling horizon (and the MT run that plans for one, ``rolling=False``): turn the model's whole-run limits into tracked budgets, so each window gets its share.

    Converted (and removed from the PyPSA tables, so PyPSA does not also apply them to every window):

    * ``primary_energy`` ``GlobalConstraint`` on ``co2_emissions`` without an ``investment_period`` -> an
      ``emissions`` budget on every generator, when no storage / store / link carries an emitting carrier
      (PyPSA would count those too);
    * ``operational_limit`` ``GlobalConstraint`` on a carrier that only generators carry -> an ``energy`` budget;
    * a generator's finite ``e_sum_max`` / ``e_sum_min`` -> an ``energy`` budget on that generator.

    Anything else is left in place, and the rolling check reports it.
    """
    budgets: list[Budget] = []
    gc = n.global_constraints
    drop: list[str] = []
    for name, row in gc.iterrows():
        kind = str(row.get("type", ""))
        attr = str(row.get("carrier_attribute", ""))
        period = row.get("investment_period")
        if period is not None and not (isinstance(period, float) and math.isnan(period)) and str(period).strip():
            continue
        sense = _SENSES.get(str(row.get("sense", "<=")).strip())
        try:
            value = float(row.get("constant"))
        except (TypeError, ValueError):
            continue
        if sense is None or not math.isfinite(value):
            continue
        if kind == "primary_energy" and attr == "co2_emissions":
            others = _emitting_non_generators(n)
            if others:
                notes.append(
                    f"Rolling horizon: CO2 limit '{name}' also counts {'; '.join(others)}, which a window budget does not "
                    "track - it is left as a PyPSA constraint (and refused)."
                )
                continue
            budgets.append(Budget(name=str(name), measure="emissions", generators=n.generators.index.tolist(), sense=sense,
                                  value=value, source="global_constraints",
                                  label=f"{name} (CO2 {sense} {value:g} t over the whole run)"))
            drop.append(str(name))
        elif kind == "operational_limit" and attr:
            carried_elsewhere = [
                ln for ln in ("storage_units", "stores", "links")
                if len(getattr(n, ln)) and "carrier" in getattr(n, ln).columns and (getattr(n, ln)["carrier"].astype(str) == attr).any()
            ]
            if carried_elsewhere:
                continue
            gens = n.generators.index[n.generators["carrier"].astype(str) == attr].tolist()
            budgets.append(Budget(name=str(name), measure="energy", generators=gens, sense=sense, value=value,
                                  source="global_constraints",
                                  label=f"{name} ({attr} energy {sense} {value:g} MWh over the whole run)"))
            drop.append(str(name))
    if drop:
        n.remove("GlobalConstraint", drop)
    gens = n.generators
    for col, sense in (("e_sum_max", "<="), ("e_sum_min", ">=")):
        if col not in gens.columns:
            continue
        values = pd.to_numeric(gens[col], errors="coerce")
        for gname, v in values.items():
            if v is None or not np.isfinite(v):
                continue
            budgets.append(Budget(name=f"{gname}-{col}", measure="energy", generators=[str(gname)], sense=sense, value=float(v),
                                  source="generators", label=f"{gname}.{col} ({sense} {float(v):g} MWh over the whole run)"))
            n.generators.loc[gname, col] = np.inf if col == "e_sum_max" else -np.inf
    if budgets:
        n.meta[META_KEY] = [*(n.meta.get(META_KEY) or []), *(to_meta(b) for b in budgets)]
        if rolling:
            notes.append(
                "Rolling horizon: " + "; ".join(b.label for b in budgets[:6]) + (" ..." if len(budgets) > 6 else "")
                + " applied per window from what is left of each limit (period budget rule), not in full to every window."
            )
    return budgets


def tracks_limits(ctx: mh.RunContext) -> bool:
    """Whole-run limits become period budgets: in a rolling run, and in the MT run that plans for one, so that both know a
    limit by the same name. An LT run over investment periods keeps PyPSA's own limits, which know the periods."""
    options = ctx.options or {}
    return bool(getattr(ctx.rolling, "enabled", False)) or (bool(options.get("chainStage")) and not periods.of(options))


def track_energy_totals(ctx: mh.RunContext, constraints: list[dict]) -> frozenset[int] | None:
    """Rolling horizon: the custom constraints that are plain energy totals (``carrier_max_gen``, ``carrier_min_gen``,
    ``max_load_shed``) become period budgets, so what a window leaves unused carries over, as it does for the same limit
    typed as a budget.

    Returns their positions in ``constraints``, which the user's constraints then leave out; ``None`` when this run does not follow limits over windows."""
    n = ctx.network
    if n is None or not tracks_limits(ctx):
        return None
    if refused_modes(ctx):
        return frozenset()
    tracked: dict[int, Budget] = {}
    for i, c in enumerate(constraints):
        metric = c.get("metric")
        if not c.get("enabled", False) or metric not in ("carrier_max_gen", "carrier_min_gen", "max_load_shed"):
            continue
        gens = n.generators
        names = shedding_names(gens) if metric == "max_load_shed" else gens.index[gens["carrier"] == c.get("carrier", "")].tolist()
        try:
            value = float(c.get("value"))
        except (TypeError, ValueError):
            continue  # apply_custom_constraints reports it
        if not names:
            continue  # likewise
        label, sense = str(c.get("label") or metric), ">=" if metric == "carrier_min_gen" else "<="
        tracked[i] = Budget(
            name=label, measure="energy", generators=names, sense=sense, value=value, source="constraints",
            label=f"{label} ({sense} {value:g} MWh over the whole run)",
        )
    if tracked:
        n.meta[META_KEY] = [*(n.meta.get(META_KEY) or []), *(to_meta(b) for b in tracked.values())]
        if getattr(ctx.rolling, "enabled", False):
            ctx.notes.append("Rolling horizon: constraint " + "; ".join(b.label for b in tracked.values())
                             + " tracked over the windows; what a window leaves unused carries over.")
    return frozenset(tracked)


# ── the constraint ──────────────────────────────────────────────────────────────


def budget_factors(n: Any, budget: Budget) -> pd.Series:
    """What one MWh of each unit uses of the budget (1, or tonnes per MWh)."""
    if budget.component == "StorageUnit":  # dispatch: MWh discharged, one per unit
        return pd.Series(1.0, index=[u for u in budget.generators if u in n.storage_units.index], dtype=float)
    names = [g for g in budget.generators if g in n.generators.index]
    if budget.measure == "energy":
        return pd.Series(1.0, index=names, dtype=float)
    if budget.pollutant is not None:
        return pollutants.static_rates(n, budget.pollutant).reindex(names).fillna(0.0)
    ef = carrier_emission_factors(n)
    co2 = n.generators.loc[names, "carrier"].map(lambda c: float(ef.get(str(c), 0.0) or 0.0)).astype(float)
    eta = n.generators.loc[names, "efficiency"] if "efficiency" in n.generators.columns else pd.Series(1.0, index=names)
    return thermal_basis_factor(co2, eta).astype(float)


def _times(index: pd.Index) -> pd.DatetimeIndex:
    if isinstance(index, pd.MultiIndex):  # investment periods
        index = index.get_level_values(-1)
    return index if isinstance(index, pd.DatetimeIndex) else pd.DatetimeIndex(parse_snapshot_labels(list(map(str, index))))


def in_period(times: pd.DatetimeIndex, budget: Budget) -> np.ndarray:
    mask = np.ones(len(times), dtype=bool)
    if budget.start is not None:
        mask &= np.asarray(times >= budget.start)
    if budget.end is not None:
        mask &= np.asarray(times < budget.end)
    return mask


def weights_over_periods(n: Any, budget: Budget) -> np.ndarray:
    """Hours one MW of each snapshot counts in the budget, 0 outside it. A budget of one period counts the modelled year, one of several
    counts every year of each (``years``); :mod:`.investment_periods` has the equation."""
    own = n.snapshots.get_level_values(0)
    w = n.snapshot_weightings["generators"].to_numpy(dtype=float) * (in_period(_times(n.snapshots), budget) & own.isin(budget.investment_periods))
    return w * n.investment_period_weightings["years"].reindex(own).to_numpy(dtype=float) if len(budget.investment_periods) > 1 else w


def use_over_periods(n: Any, budget: Budget) -> dict[int, float]:
    """What a solved run over investment periods used of the budget in each of them (MWh or tCO2), counted as the budget does."""
    factors = budget_factors(n, budget)
    power = n.storage_units_t.p_dispatch if budget.component == "StorageUnit" else n.generators_t.p
    use = (power.reindex(columns=factors.index).fillna(0.0) * factors).sum(axis=1) * weights_over_periods(n, budget)
    return {int(p): float(v) for p, v in use.groupby(level=0).sum().items()}


@dataclass
class _Window:
    """The snapshots being optimised, seen from the whole run. Read once per solve: a year of daily budgets is
    thousands of rows, and re-reading the index for each of them used to take most of the model build."""

    times: pd.DatetimeIndex  # every snapshot of the run
    weights: np.ndarray  # generator weighting of every snapshot of the run, h
    inside: np.ndarray  # bool, which snapshots of the run are in this window
    first: int  # position of the window's first snapshot in the run
    share: Share  # the rows whose share of a budget the window may use

    @classmethod
    def of(cls, n: Any, window: pd.Index) -> _Window:
        inside = np.asarray(n.snapshots.isin(window))
        return cls(
            times=_times(n.snapshots),
            weights=n.snapshot_weightings["generators"].to_numpy(dtype=float),
            inside=inside,
            first=int(np.argmax(inside)),
            share=share_of(n, n.snapshots[inside]),
        )


def used_before(n: Any, budget: Budget, window: _Window, factors: pd.Series, in_period: np.ndarray, first: int | None = None) -> float:
    """What the snapshots before the window (or before the row ``first``) used of the budget (MWh or tCO2), from the dispatch committed there."""
    before = in_period.copy()
    before[window.first if first is None else first:] = False
    return _used_in(n, budget, window, factors, before)


def _used_in(n: Any, budget: Budget, window: _Window, factors: pd.Series, rows: np.ndarray) -> float:
    """What the results on ``rows`` (bool, one per snapshot of the run) use of the budget (MWh or tCO2)."""
    return use_on(n.storage_units_t.p_dispatch if budget.component == "StorageUnit" else n.generators_t.p, factors, window.weights, rows)


def used_so_far(n: Any, budget: Budget, rows: int) -> float:
    """What the first ``rows`` snapshots, which are solved, used of the budget (MWh or tCO2)."""
    window = _Window.of(n, n.snapshots[rows:])
    return used_before(n, budget, window, budget_factors(n, budget), in_period(window.times, budget))


def key_of(b: Budget) -> str:
    """The same limit in another run of the same model, whatever its value."""
    return json.dumps([b.source, b.row, b.name, b.sense, b.component, sorted(b.generators)])


def window_rhs(n: Any, budget: Budget, window: _Window, factors: pd.Series) -> tuple[float, float] | None:
    """``(right-hand side for this window, weighted hours of the period inside it)``; ``None`` when the window holds
    none of the period. See the module docstring for the rule."""
    w, share = window.weights, window.share
    full_mask = in_period(window.times, budget)
    h_window = float(w[window.inside & full_mask].sum())
    if h_window <= 0:
        return None
    part = window_share(w * full_mask, share.rows, slice(share.first, None))  # not None: the window has hours of the period
    used = used_before(n, budget, window, factors, full_mask, share.first)
    rhs = (budget.value - used) * part - _used_in(n, budget, window, factors, full_mask & share.known)
    if budget.sense == "<=" and not (factors < 0).any():
        rhs = max(rhs, 0.0)
    return rhs, h_window


def _budget_row(
    model: Any, labels: np.ndarray, factors: np.ndarray, weights: np.ndarray, sense: str, rhs: float, more: list[tuple[float, Any]] | None = None
) -> Any:
    r"""One budget as a linopy constraint whose terms are only the snapshots of its period.

    Algorithm:
        $$ \sum_{t \in T_b} \sum_{g \in G_b} w_t \, a_g \, p_{g,t} \;\{\le, \ge, =\}\; B $$
        ASCII: sum over t in the period, g in the budget of w[t] * a[g] * p[g,t]  (<=, >=, ==)  B

        p: dispatch (MW); w: snapshot weighting (h); a: 1 for MWh, or tCO2 per MWh of output; B: ``rhs`` (MWh or tCO2).

    The row is given to linopy directly: the same row written as ``(p * a * w).sum() <= rhs`` holds a zero term for
    every snapshot outside the period, and its xarray arithmetic costs more than the solver hand-over of the model.

    Args:
        model: The linopy model that owns the variables.
        labels: Variable labels of ``p``, shape (snapshots in the period, units); -1 where a unit is inactive.
        factors: ``a``, one per unit.
        weights: ``w``, one per snapshot in the period.
        sense: ``<=``, ``>=`` or ``==``.
        rhs: ``B``.
        more: ``(coefficient, variable)`` pairs added to the left side (:func:`backend.run.engine.rolling.missed`).
    """
    import linopy
    import xarray as xr

    more = more or []
    row = xr.Dataset({
        "coeffs": ("_term", np.append(np.outer(weights, factors), [c for c, _ in more])),
        "vars": ("_term", np.append(labels, [int(v.labels) for _, v in more]).astype(labels.dtype)),
        "sign": ((), "=" if sense == "==" else sense),
        "rhs": ((), rhs),
    })
    return linopy.Constraint(row, model)


def _plan_deviation(net: Any, rows: int, *, plan: chain_paths.Path, budget: Budget, unit: str, ends: pd.DatetimeIndex) -> dict[str, Any]:
    """How far one limit's plan was left: its cumulative use over the solved rows against the plan."""
    factors = budget_factors(net, budget)
    src = net.storage_units_t.p_dispatch if budget.component == "StorageUnit" else net.generators_t.p
    p = src.reindex(index=net.snapshots, columns=factors.index).fillna(0.0).to_numpy(dtype=float)
    use = p @ factors.to_numpy(dtype=float) * net.snapshot_weightings["generators"].to_numpy(dtype=float)
    used = (use * in_period(_times(net.snapshots), budget)).cumsum()
    return chain_paths.deviation(plan, pd.Series(used[:rows], index=ends[:rows]), unit)


def _on_periods(n: Any, b: Budget) -> Budget:
    """The budget with the investment periods it holds in: those it states, or all, that have snapshots in its dates."""
    own = n.snapshots.get_level_values(0)
    hit = sorted({int(p) for p in own[in_period(_times(n.snapshots), b)]})
    return replace(b, investment_periods=tuple(p for p in b.investment_periods or hit if p in hit))


def _plan_settings(ctx: mh.RunContext) -> chain_paths.Settings:
    """How a plan is followed: as the run states it, or the starting values where the chain that has these settings is not here."""
    return chain_settings.of_run(ctx.options) if chain_settings is not None else chain_paths.Settings()


def limit_plans(ctx: mh.RunContext, budgets: list[Budget]) -> dict[int, chain_paths.Path]:
    """The plan of each budget that has one, by position in ``budgets``. A plan that fits no single budget is a 400.

    Only for a rolling run: one solve over the whole period keeps the limit exactly (the chain module says so).
    """
    if not getattr(ctx.rolling, "enabled", False):
        return {}
    found: dict[int, chain_paths.Path] = {}
    for plan in chain_paths.read_paths(ctx.model, chain_paths.LIMIT, _plan_settings(ctx)):
        other = ctx.state.get(chain_paths.STATE_OTHER_LIMITS) or set()  # limits that another module keeps, with their plans
        hits = [i for i, b in enumerate(budgets) if b.name == plan.name]
        if plan.name in other and not hits:
            continue
        if len(hits) != 1:
            names = ", ".join(sorted({b.name for b in budgets} | other)) or "none"
            raise HTTPException(
                status_code=400,
                detail=f"{chain_paths.SHEET}: {len(hits)} limits are named '{plan.name}', need exactly one. Limits of this run: {names}.",
            )
        b, sns = budgets[hits[0]], ctx.network.snapshots
        ends = chain_paths.end_instants(sns)
        plan = chain_paths.check_limit(
            plan, sense=b.sense, total=b.value, unit=b.unit,
            start=sns[0] if b.start is None else max(b.start, sns[0]), end=ends[-1] if b.end is None else min(b.end, ends[-1]),
        )
        found[hits[0]] = plan
        ctx.state.setdefault(chain_paths.STATE_PLANS, {})[plan.kind, plan.name] = plan
        ctx.state.setdefault("chain_path_deviations", []).append(functools.partial(_plan_deviation, plan=plan, budget=b, unit=b.unit, ends=ends))
    return found


def _follow_plan(net: Any, budget: Budget, plan: chain_paths.Path, cap_share: float, var: str, rows: np.ndarray, factors: pd.Series,
                 weights: np.ndarray, window: _Window, name: str) -> None:
    """The rule of a budget that has a plan, in the window being built. ``rows``: the window's snapshots in the period."""
    import xarray as xr

    p = net.model[var]
    dim = next(d for d in p.dims if d != "snapshot")
    p = p.sel({dim: factors.index.tolist()}).isel(snapshot=rows)
    a = xr.DataArray(factors.to_numpy(), coords={dim: factors.index}, dims=dim)
    w = xr.DataArray(weights[rows], coords={"snapshot": p.coords["snapshot"].to_index()}, dims="snapshot")
    last = int(np.flatnonzero(window.inside)[-1])
    end = chain_paths.end_instants(window.times)[last]
    chain_paths.apply_limit_path(
        net, plan, (p * a * w).sum(), sense=budget.sense, total=budget.value, end=end, name=name,
        used=used_before(net, budget, window, factors, in_period(window.times, budget)),
        closes=not budget.goes_on and (last == len(window.times) - 1 or (budget.end is not None and end >= budget.end)),
        cap=chain_paths.price_cap(net, float(factors.abs().max()), cap_share),
    )


def _row_notes(budgets: list[Budget], *, over_periods: bool) -> list[str]:
    """Rows that state a limit again, and periods of a pathway in a run that has none."""
    notes: list[str] = []
    first: dict[tuple[Any, ...], Budget] = {}
    for b in budgets:
        of = (b.component, b.measure, tuple(sorted(b.generators)), b.sense, b.start, b.end, b.investment_periods)
        if of in first:
            notes.append(f"{SHEET}: row {(b.row or 0) + 1} limits the same as row {(first[of].row or 0) + 1} ({first[of].sense} {first[of].value:g}). Both are applied, so the tighter one counts.")
        first.setdefault(of, b)
        if b.investment_periods and not over_periods:
            periods = ", ".join(map(str, b.investment_periods))
            notes.append(f"{SHEET}: {b.label} - investment_period {periods} counts only in a run over investment periods. This run has none, so the row holds for its dates.")
    return notes


def prepare(ctx: mh.RunContext) -> Callable[[Any, Any], None] | None:
    n = ctx.network
    if n is None:
        return None
    views = scenario_view.views_of(n)
    n = views[0] if views else n
    budgets = [from_meta(d) for d in (n.meta.get(META_KEY, []) if isinstance(n.meta, dict) else [])]
    if has_rows(ctx.model):
        if refused_modes(ctx):
            guard(ctx)
        sheet = read_sheet(ctx.model, n.generators, n.storage_units)
        run_times = _times(n.snapshots) if sheet else None
        ctx.notes.extend(_row_notes(sheet, over_periods=isinstance(n.snapshots, pd.MultiIndex)))
        for b in sheet:
            if isinstance(n.snapshots, pd.MultiIndex):
                b = _on_periods(n, b)
            if not b.generators:
                ctx.notes.append(f"{SHEET}: {b.label} - no {'storage unit' if b.component == 'StorageUnit' else 'generator'} matches, not applied.")
                continue
            if not (weights_over_periods(n, b) if isinstance(n.snapshots, pd.MultiIndex) else in_period(run_times, b)).any():
                ctx.notes.append(f"{SHEET}: {b.label} - the period holds none of the modelled snapshots, not applied.")
                continue
            budgets.append(b)
        if sheet:
            ctx.notes.append(f"{SHEET}: {len(budgets)} period budget(s) applied" + (
                " per rolling window from what is left of each" if getattr(ctx.rolling, "enabled", False) else "") + ".")
    left = (n.meta or {}).get(META_LEFT) or {}
    budgets = [replace(b, value=left.get(key_of(b), b.value)) for b in budgets]
    plans = limit_plans(ctx, budgets)
    cap_share = _plan_settings(ctx).price_cap_share
    if not budgets:
        return None
    names = [f"{CONSTRAINT_PREFIX}{i}_" + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in b.name) for i, b in enumerate(budgets)]
    ctx.state[STATE_BUDGETS] = dict(zip(names, budgets, strict=True))

    def contribute(net: Any, snapshots: Any) -> None:
        for one in scenario_view.each(net, views):
            _write(one)

    def _write(net: Any) -> None:
        variables = net.model.variables
        blocks: dict[str, tuple[Any, ...]] = {}  # per variable, what every budget on it reads
        for i, b in enumerate(budgets):
            # The budget's own variable: a model without generators still has storage dispatch to limit.
            var = "StorageUnit-p_dispatch" if b.component == "StorageUnit" else "Generator-p"
            if var not in variables:
                continue
            if var not in blocks:
                p = net.model[var]
                index = p.coords["snapshot"].to_index()
                dim = next(d for d in p.dims if d != "snapshot")
                blocks[var] = (
                    p.labels.transpose("snapshot", dim).to_numpy(),
                    p.coords[dim].to_index(),
                    _times(index),
                    net.snapshot_weightings["generators"].reindex(index).to_numpy(dtype=float),
                    _Window.of(net, index),
                )
            labels, units, times, w, window = blocks[var]
            factors = budget_factors(net, b)
            columns = units.get_indexer(factors.index)
            factors, columns = factors[columns >= 0], columns[columns >= 0]
            if not len(factors):
                continue
            if isinstance(net.snapshots, pd.MultiIndex):  # LT over investment periods: one solve, so the whole budget
                counts = weights_over_periods(net, b)
                rows = np.flatnonzero(counts)
                row = _budget_row(getattr(net.model, "whole", net.model), labels[np.ix_(rows, columns)], factors.to_numpy(), counts[rows], b.sense, b.value)
                net.model.add_constraints(row, name=names[i], freeze=True)
                continue
            share = window_rhs(net, b, window, factors)
            if share is None:
                continue
            rhs, _hours = share
            rows = np.flatnonzero(in_period(times, b))
            name = names[i]
            if i in plans:
                _follow_plan(net, b, plans[i], cap_share, var, rows, factors, w, window, name)
                continue
            more = missed(net, name, b.sense, label=b.name, per_mwh=float(factors.abs().max()))
            row = _budget_row(getattr(net.model, "whole", net.model), labels[np.ix_(rows, columns)], factors.to_numpy(), w[rows], b.sense, rhs, more)
            # freeze: kept as a sparse row, so linopy's clean-up before the solve does not walk it through xarray.
            net.model.add_constraints(row, name=name, freeze=True)

    return contribute
