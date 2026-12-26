r"""Limits over more than a day (emissions, fuel, energy of a plant) in a simulated day that has a plan for them.

A day knows neither the year nor what the rest of it needs. An optimised MT does, and its plan (``RAGNAROK_ChainPaths``, kind ``yearly_limits``) says how much
of a limit should be used by when, and what a unit of it is worth. The day follows the plan by the rule of a rolling run
(:func:`backend.market.structure.stages.chain.paths.apply_limit_path`); this file only turns plan, limit and use so far into those of the day.

A limit whose period lies within one day needs no plan: the day holds it as it is stated. Any other limit without a plan is not held by a day, and the notes say so. A period that is optimised as a whole (:mod:`backend.market.structure.stages.market_optimise.st`) gives such a
limit the part that belongs to its hours, as a rolling run does.

Algorithm:
    With the plan :math:`\hat A`, the limit :math:`B` over its period, the use so far :math:`U` and the day :math:`[s, e)` that stands for :math:`W` days,
    the day gets a limit and a plan of its own, both counted from its start:

    $$ B^{day} = \frac{B - U}{W}, \qquad \hat A^{day}(t) = \min\Big(\hat A(t) - \hat A(s) + \frac{\hat A(s) - U}{W},\ B^{day}\Big), \qquad U' = U + W \sum_{t \in [s,e)} w_t \sum_g a_g p_{g,t} $$
    ASCII: Bday = (B - U)/W;  Aday(t) = min(A(t) - A(s) + (A(s) - U)/W, Bday) (the min for <= only);  U' = U + W * sum_t w*a*p

    With :math:`W = 1` this is the rule of a rolling run: what an earlier day used too much is taken from this one. :math:`A, B, U`: use of the limit
    (MWh, tCO2 or t), :math:`w`: length of a row (h), :math:`a`: use per MWh, :math:`p`: output (MW), :math:`W`: ``weight`` of the step (days).

    **Chosen days.** Where a run solves only some days :math:`r` and each stands for :math:`W_r` (``RUN_DAYS``), use and calendar do not run alike: after one week that stands
    for a year all of the year is used, and the calendar is still in January. Then the days share what they represent of the limit, in the proportions of the plan:

    $$ T = B\,\frac{24 \sum_{r \in Y} W_r}{H_Y}, \qquad c = \frac{T - U}{\sum_{r \ge s} W_r\,\Delta\hat A_r}, \qquad \hat A^{day}(t) = c\,\big(\hat A(t) - \hat A(s)\big), \qquad B^{day} = \frac{T - U}{W} $$
    ASCII: T = B * 24*sum(W_r)/H_Y;  c = (T - U) / sum over days left of W_r * dA_r;  Aday(t) = c*(A(t) - A(s));  Bday = (T - U)/W

    :math:`Y`: the period of the limit, :math:`H_Y`: its hours, :math:`\Delta\hat A_r`: what the plan uses on day :math:`r`, for a day outside the plan :math:`24 B / H_Y`. So the days
    use :math:`T` together, which is :math:`B` when they stand for the whole period. A limit from above ends with the last chosen day: what is only looked at after it takes nothing from it.
    What must be used at least is used within the day itself, because a day that puts it off to its look-ahead would do so every day.

The price of a binding limit is the plan's. Under ``zonal`` it is part of the price of a bus, because that is a dual. Under ``uniform`` the price is the
cost or offer of a unit, so a limit changes which unit sets it and adds nothing to it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.app.exchange import Row, Tables
from backend.market.policy.limits import period_budgets as budgets
from backend.market.structure.stages.chain import paths

from .settings import number
from .window import Window

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
ANNUAL = use("annual_budgets.META_KEY")
ANNUAL_SHEET = use("annual_budgets.SHEET")
annual_to_run = use("limits.annual_to_run")
use_on = use("limits.use_on")
window_share = use("limits.window_share")
emission_limits = use("emissions.limits")
pollutants = use("emission_charges.pollutants")

#: ``asset`` of the rows of ``state_operation`` that count a limit: this and its name. No plant is called so.
PREFIX = "limit: "
_E_SUMS = ("e_sum_max", "e_sum_min")
_JUMP = pd.Timedelta(microseconds=1)
_DAY = pd.Timedelta(days=1)
#: Table of a run that solves chosen days only: every ``day`` of the run and its ``weight`` (days it stands for).
RUN_DAYS = "run_days"


@dataclass(frozen=True)
class Limit:
    """A limit that a day holds, with what the next day must know."""

    name: str  # as the sheet has it, also where a second period of the same limit has a name of its own
    factors: pd.Series  # use per MWh by unit
    variable: str  # of the problem
    used: float  # before the day
    weight: float  # days the day stands for
    start: pd.Timestamp  # of its period
    until: pd.Timestamp


def _limit_rows(rows: list[Row] | None) -> list[Row]:
    return [r for r in rows or [] if str(r.get("kind")) == paths.LIMIT]


def planned(tables: Tables) -> list[str]:
    """Names of the limits that have a plan."""
    return list(dict.fromkeys(str(r["name"]) for r in _limit_rows(tables.get(paths.SHEET))))


def used(tables: Tables, name: str, at: pd.Timestamp) -> float:
    """What the days before ``at`` used of a limit; 0 when the row is of a period that is over."""
    for i, r in enumerate(tables.get("state_operation") or [], start=1):
        if str(r["asset"]) == PREFIX + name and not is_blank(r.get("used")):
            return number(r["used"], f"state_operation, row {i} ({r['asset']}): used") if is_blank(r.get("until")) or pd.Timestamp(str(r["until"])) > at else 0.0
    return 0.0


def add_sheets(tables: Tables, model: dict[str, Any], names: list[str] | None) -> list[str]:
    """Put the sheet rows of the limits ``names`` (``None``: of all) into the model. Returns the limits that stay out."""
    out: list[str] = []

    def wanted(name: str) -> bool:
        if names is None or name in names:
            return True
        out.append(name)
        return False

    if own := [r for r in tables.get("global_constraints") or [] if not is_blank(r.get("name")) and wanted(str(r["name"]))]:
        model["global_constraints"] = own
    if tables.get(budgets.SHEET):  # a row without a name is called by its place, so the others stay as empty rows
        model[budgets.SHEET] = [r if not any(not is_blank(v) for v in r.values()) or wanted(str(r.get("name") or "").strip() or f"row{i}") else {} for i, r in enumerate(tables[budgets.SHEET], start=1)]
    if yearly := [r for r in tables.get(ANNUAL_SHEET) or [] if not is_blank(r.get("name")) and
                  wanted(str(r["name"]) if r["component"] == "global_constraints" else f"{r['name']}-{r['attribute']}")]:
        model[ANNUAL_SHEET] = yearly
    stated = {str(r.get("name")): r for r in tables.get("generators") or []}
    for i, r in enumerate(model.get("generators") or []):
        own_row = stated.get(str(r["name"]), {})
        if held := {c: own_row[c] for c in _E_SUMS if not is_blank(own_row.get(c)) and np.isfinite(float(own_row[c])) and wanted(f"{r['name']}-{c}")}:
            model["generators"][i] = {**r, **held}
    return list(dict.fromkeys(out))


def of_network(n: Any, model: dict[str, Any]) -> list[budgets.Budget]:
    """Every limit of a built network that a rolling run would follow, as the module of the period budgets reads them."""
    kept = [budgets.from_meta(d) for d in n.meta.get(budgets.META_KEY) or []]
    return [b for b in [*kept, *budgets.read_sheet(model, n.generators, n.storage_units)] if b.generators]


def periods(b: budgets.Budget, begins: pd.Timestamp, end: pd.Timestamp) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """The periods of a limit that ``[begins, end)`` touches. A limit that states none is one of every calendar year,
    and one without an end begins anew with every year after its first."""
    if b.start is not None or b.end is not None:
        at = begins if b.start is None else max(begins, b.start)
        first = pd.Timestamp(year=begins.year, month=1, day=1) if b.start is None else b.start
        if b.end is None:
            first = max(first, pd.Timestamp(year=at.year, month=1, day=1))
        last = pd.Timestamp(year=at.year + 1, month=1, day=1) if b.end is None else b.end
        return [(first, last)] if first < end and last > begins else []
    last_year = (end - _JUMP).year
    return [(pd.Timestamp(year=y, month=1, day=1), pd.Timestamp(year=y + 1, month=1, day=1)) for y in range(begins.year, last_year + 1)]


def dates(tables: Tables) -> dict[str, tuple[pd.Timestamp | None, pd.Timestamp | None]]:
    """Start and end of every row of the period budgets, by the name of its limit; ``None`` where it states none."""
    try:
        return {b.name: (b.start, b.end) for b in budgets.read_sheet({budgets.SHEET: tables.get(budgets.SHEET) or []})}
    except HTTPException as exc:
        raise ExchangeError(str(exc.detail)) from exc


def in_a_day(start: pd.Timestamp | None, end: pd.Timestamp | None) -> bool:
    """Whether a period lies within one calendar day, so that the day can hold its limit without a plan."""
    return start is not None and end is not None and end <= start.normalize() + _DAY


def of_the_step(tables: Tables, window: Window) -> tuple[list[str], set[str]]:
    """Names of the limits of a single day that the step solves whole, and of all dated limits that have nothing to do with it."""
    begins, end = window.day[0], window.times[-1] + pd.Timedelta(hours=float(window.hours[-1]))
    found = dates(tables)
    apart = {name for name, (a, b) in found.items() if (b is not None and b <= begins) or (a is not None and a >= end)}
    return [name for name, (a, b) in found.items() if in_a_day(a, b) and begins <= a and b <= end], apart


def hours(window: Window, start: pd.Timestamp, end: pd.Timestamp) -> float:
    """Hours of the project's snapshots that begin in ``[start, end)``."""
    times = window.all_times
    return float(window.all_hours[np.asarray((times >= start) & (times < end))].sum())


def whole(b: budgets.Budget, n: Any, window: Window, start: pd.Timestamp, end: pd.Timestamp) -> float:
    """The limit over its whole period. A yearly amount counts for the hours the project has in the period, over 8760, as in any run."""
    annual = next((t["annual"] for t in n.meta.get(ANNUAL) or [] if b.name in (t["name"], f"{t['name']}-{t['attribute']}")), None)
    if annual is None and b.source == emission_limits.SOURCE:
        plan = next(p for p in pollutants.plan_of(n)["pollutants"] if p["name"] == b.pollutant)
        annual = pollutants.in_force(plan["limits"], start.year)
    return b.value if annual is None else annual_to_run(float(annual), hours(window, start, end))


def called(name: str, i: int, start: pd.Timestamp) -> str:
    """The name of a limit in its ``i``-th period within one solve: names must differ."""
    return name if i == 0 else f"{name} ({start:%Y-%m-%d})"


@dataclass(frozen=True)
class Part:
    """What a stretch of time may use of a limit in one of its periods."""

    budget: budgets.Budget  # with the period and the amount
    name: str  # as the sheet has it
    used: float  # before the stretch


@dataclass(frozen=True)
class Chosen:
    """What the chosen days of a run may use of a limit in one of its periods."""

    total: float  # of the limit, for what the days of the run in the period stand for
    per_unit: float  # use a day may have for each unit the plan has on it


def chosen(tables: Tables, amount: float, before: float, start: pd.Timestamp, until: pd.Timestamp, now: pd.Timestamp, plan: paths.Path | None) -> Chosen | None:
    """How chosen days share a limit (see the module), or ``None`` where every day is solved. Without a plan a day has 1 unit an hour."""
    days = [(at, float(r["weight"])) for r in tables.get(RUN_DAYS) or [] if start <= (at := pd.Timestamp(str(r["day"]))) < until]
    if not days:
        return None
    hour = pd.Timedelta(hours=1)
    rate = amount * hour / (until - start)
    total = rate * 24 * sum(w for _, w in days)

    def planned_use(day: pd.Timestamp) -> float:
        if plan is None:
            return 24.0
        inside = plan.times[0] <= day.as_unit("ns").value and (day + _DAY).as_unit("ns").value <= plan.times[-1]
        return plan.value(day + _DAY) - plan.value(day) if inside else rate * 24

    ahead = sum(w * planned_use(day) for day, w in days if day + _DAY > now)
    return Chosen(total, (total - before) / ahead if abs(ahead) > 1e-9 else 0.0)


def share(b: budgets.Budget, n: Any, tables: Tables, window: Window, begins: pd.Timestamp, end: pd.Timestamp, weight: float = 1.0) -> list[Part]:
    r"""The part of a limit that belongs to ``[begins, end)``, for each of its periods in it.

    Algorithm:
        $$ B' = (B - U)\,\frac{H(\text{period} \cap [begins, end))}{H(\text{period from } begins)} $$
        ASCII: B' = (B - U) * hours of the period in the stretch / hours of the period that are left

        :math:`B`: the limit over its period, :math:`U`: used before (MWh or t), :math:`H`: hours of the project's snapshots. A stretch that reaches the end of the period
        may use all that is left. Chosen days share it by the hours of all of them (see the module); ``weight``: days that a day of the stretch stands for.
    """
    out = []
    for i, (start, until) in enumerate(periods(b, begins, end)):
        lo, hi = max(start, begins), min(until, end)
        times = window.all_times
        now, left = np.asarray((times >= lo) & (times < hi)), np.asarray((times >= lo) & (times < until))
        if window_share(window.all_hours, now, left) is None:
            continue
        before = used(tables, b.name, begins) if start <= begins else 0.0
        amount = window_share(window.all_hours, now, left, whole(b, n, window, start, until) - before)
        if picked := chosen(tables, whole(b, n, window, start, until), before, start, until, lo, None):
            amount = weight * min(picked.per_unit * hours(window, lo, hi), (picked.total - before) / weight)  # ``follow`` divides by the weight
        out.append(Part(replace(b, name=called(b.name, i, start), start=start, end=until, value=max(amount, 0.0) if b.sense == "<=" else amount), b.name, before))
    return out


def _limit(b: budgets.Budget, name: str, n: Any, before: float, weight: float) -> Limit:
    return Limit(name, budgets.budget_factors(n, b), "StorageUnit-p_dispatch" if b.component == "StorageUnit" else "Generator-p", before, weight, b.start, b.end)


def follow(n: Any, model: dict[str, Any], tables: Tables, step: Row, window: Window, notes: list[str], *, period: bool = False) -> list[Limit]:
    """Give the network of a day the share of every planned limit, and the model the plan of the day. ``model`` and ``n.meta`` are changed.

    ``period``: the step is optimised as a whole; a limit without a plan gets the part that belongs to its hours.
    """
    rows, begins = _limit_rows(tables.get(paths.SHEET)), window.day[0]
    known = of_network(n, model)
    if not rows and not known:
        return []
    names, apart = of_the_step(tables, window)
    of_day = [b for b in known if b.name in names]
    known = [b for b in known if b.name not in names]
    plans = {p.name: p for p in paths.read_paths({paths.SHEET: rows}, paths.LIMIT) if p.name not in names and p.name not in apart}
    weight = 1.0 if is_blank(step.get("weight")) else number(step["weight"], "step: weight", least=0)
    if weight <= 0:
        raise ExchangeError("step: weight must be above 0 where the step holds a limit over a longer time")
    last = paths.end_instants(window.all_times[window.taken])[-1]  # of the network: a row more than is solved
    solved = window.all_times[window.end] if window.end < len(window.all_times) else last
    rows_to = window.all_times[: window.end]  # after a gap between the days of a project there is nothing to plan
    reach = min(solved, paths.end_instants(rows_to)[-1]) if len(rows_to) > 1 else solved
    out, kept, day_rows = [], of_day, []
    day_end = window.day[-1].normalize() + _DAY
    more_days = [at for r in tables.get(RUN_DAYS) or [] if (at := pd.Timestamp(str(r["day"]))) >= day_end]

    def for_day(b: budgets.Budget) -> budgets.Budget:
        """The limit as one of several chosen days holds it: from above to the end of its look-ahead, but on the last day and from below to the end of the day."""
        if not tables.get(RUN_DAYS) or (b.sense == "<=" and any(at < b.end for at in more_days)):
            return b
        return replace(b, end=min(b.end, day_end), goes_on=b.sense != "<=")

    silent = [b for b in known if b.name not in plans and b.name not in apart]
    if silent and period:
        for b in silent:
            whole_day = tables.get(RUN_DAYS) and b.sense != "<="
            for part in share(b, n, tables, window, begins, min(solved, day_end) if whole_day else solved, weight):
                b_now = for_day(part.budget)  # only over the rows that are solved: a rolling run divides by the hours of the network
                kept.append(replace(b_now, value=b_now.value / weight, start=max(b_now.start, begins), end=min(b_now.end, solved)))
                out.append(_limit(part.budget, b.name, n, part.used, weight))
        notes.append(f"No plan in {paths.SHEET} for {', '.join(b.name for b in silent)}: the step may use the part of what is left that belongs to its hours.")
    elif silent:
        notes.append(f"A day does not hold these limits, because they have no plan in {paths.SHEET}: {', '.join(b.name for b in silent)}.")
    for name, plan in plans.items():
        found = [b for b in known if b.name == name]
        if len(found) != 1:
            raise ExchangeError(f"{paths.SHEET}: {len(found)} limits are named {name!r}, need exactly one. Limits of the project: {', '.join(b.name for b in known) or 'none'}")
        b = found[0]
        if plan.unit and plan.unit != b.unit.lower():
            raise ExchangeError(f"{paths.SHEET}: the plan of {name} is in {plan.unit}, and the limit in {b.unit}")
        ends = pd.Timestamp(int(plan.times[-1]))
        shared = {k: v for k, v in next(r for r in rows if str(r["name"]) == name).items() if k in ("method", "band")}
        for i, (start, until) in enumerate(periods(b, begins, last)):
            if start >= solved:
                continue
            if ends < min(until, reach):
                raise ExchangeError(f"{paths.SHEET}: the plan of {name} ends at {ends}, and the step looks at the time to {min(until, reach)}. "
                                    "MT must look as far ahead as the last step that follows its plan")
            before = used(tables, name, begins) if start <= begins else 0.0
            amount = whole(b, n, window, start, until)
            picked = chosen(tables, amount, before, start, until, max(begins, start), plan)
            left = ((amount if picked is None else picked.total) - before) / weight
            now = max(begins, start)
            base = plan.value(start) if plan.times[0] < start.as_unit("ns").value else 0.0  # the plan counts on over the periods
            due, pace = ((plan.value(now) - base - before) / weight, 1.0) if picked is None else (0.0, picked.per_unit)
            if picked and b.sense == "<=":
                pace = max(pace, 0.0)

            def fit(value: float, left: float = left, least: bool = b.sense != "<=") -> float:
                return value if least else min(value, left)

            held = for_day(replace(b, start=start, end=until))
            reach = min(held.end, last)
            points = [(now, 0.0), (now + _JUMP, fit(due)), *((t, fit(due + pace * (plan.value(t) - plan.value(now)))) for t in map(pd.Timestamp, plan.times.tolist()) if now + _JUMP < t < reach)]
            points.append((reach, fit(due + pace * (plan.value(reach) - plan.value(now)))))
            own = called(name, i, start)
            day_rows += [{**shared, "kind": paths.LIMIT, "name": own, "time": t.isoformat(), "value": v, "unit": b.unit, "price": plan.price(t)} for t, v in points]
            if b.sense == "<=" and left < 0:
                notes.append(f"{name}: {-left * weight:g} {b.unit} more than the limit were used before this step.")
            part = replace(b, name=own, value=max(left, 0.0) if b.sense == "<=" else left, start=start, end=until)
            kept.append(replace(part, end=held.end, goes_on=held.goes_on))
            out.append(_limit(part, name, n, before, weight))
    n.meta[budgets.META_KEY] = [budgets.to_meta(b) for b in kept]
    model.pop(budgets.SHEET, None)
    if day_rows:
        model[paths.SHEET] = [*[r for r in model.get(paths.SHEET) or [] if str(r.get("kind")) != paths.LIMIT], *day_rows]
    return out


def state(kept: list[Limit], tables: Tables, dispatch: dict[str, pd.DataFrame], window: Window) -> list[Row]:
    """The rows of ``state_operation`` after the step, one per limit, for the period its last row is in. ``dispatch``: solved values by variable.

    A limit the step did not hold keeps its row while its period lasts.
    """
    k, times, length = window.days, window.day, window.hours[: window.days]
    rows: dict[str, Row] = {}
    for x in kept:
        if x.start > times[-1]:
            continue  # only the look-ahead saw it
        inside = np.asarray((times >= x.start) & (times < x.until))
        amount = use_on(dispatch[x.variable].iloc[:k], x.factors, length, inside) if x.variable in dispatch else 0.0
        rows[PREFIX + x.name] = {"asset": PREFIX + x.name, "used": round(x.used + x.weight * amount, 6), "until": f"{x.until:%Y-%m-%dT%H:%M:%S}"}
    old = [dict(r) for r in tables.get("state_operation") or [] if str(r["asset"]).startswith(PREFIX) and str(r["asset"]) not in rows
           and (is_blank(r.get("until")) or pd.Timestamp(str(r["until"])) > times[0])]
    return [*old, *rows.values()]
