"""What a user states about the best mix, and what it is worked out from: the totals, the load, and the plants that stand. The calculation is :mod:`.mix`.

Counted as load: every active load at a bus whose bus carrier is one of those of the buses that get places (so the load of a hydrogen bus is no load of the power system).
Counted as standing: the generators at these buses with a carrier the user names, with their capacity (``p_nom``) and availability (``p_max_pu``); in an investment period, those that are built and
whose life has not ended. The carriers of the potential that have no stated total enter whole, and count as there whatever is chosen.
"""
from __future__ import annotations

import hashlib
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import BaseModel, Field, field_validator

from backend.app.hook_registry.table import use

from . import availability as av
from . import mix
from .cut import Slice, order
from .potential import PotentialError
from .sheets import Model, by_snapshot, labels_and_weights, number, on, period_of, text

row_exists_in = use("retirement_app.row_exists_in")

Weight = Annotated[float, Field(ge=0, allow_inf_nan=False)]
#: Month x hour of the day; a blank cell counts as 1.
Table = list[list[Weight | None]]


class Mix(BaseModel):
    """The best mix of places within a stated total. Blank fields stay blank until they are stated."""

    model_config = {"extra": "forbid"}

    on: bool = Field(False, description="Take only a stated total and choose the best places for it. Off = the whole potential enters.")
    by: Literal["", "all", "region"] = Field("", description="The totals hold for all buses together, or for each region.")
    regionColumn: str = Field("", description="Column of the buses sheet with the region (by = region, or scope = region).")
    totalMw: dict[str, Weight] = Field({}, description="by = all: carrier -> MW. A carrier without one enters whole.")
    regionMw: dict[str, dict[str, Weight]] = Field({}, description="by = region: region -> carrier -> MW; 0 = none there.")
    generationWeight: Weight | None = Field(None, description="Weight of much generation. Blank or 0 = it does not count.")
    residualWeight: Weight | None = Field(None, description="Weight of a small residual load. Blank or 0 = it does not count.")
    shape: Literal["", "squares", "peak", "above_zero"] = Field("", description="What counts of the residual load: its squares, its peak, or the part above zero.")
    scope: Literal["", "system", "region"] = Field("", description="The residual load of the whole system, or of each region on its own.")
    standingCarriers: list[str] | None = Field(None, description="Carriers of the plants in the model whose generation is taken off the load first. Empty list = none.")
    generationHours: Table | None = Field(None, description="12 months x 24 hours: how much generation counts in each. Blank = the same in every hour.")
    residualHours: Table | None = Field(None, description="12 months x 24 hours: how much the residual load counts in each. Blank = the same in every hour.")

    @field_validator("generationHours", "residualHours")
    @classmethod
    def _whole_year(cls, v: Table | None) -> Table | None:
        if v is not None and (len(v) != 12 or any(len(row) != 24 for row in v)):
            raise ValueError("A table of weights has 12 rows (months) of 24 hours.")
        return v


@dataclass
class Mixed:
    """The mix: MW of each slice, and what a user sees of it."""

    mw: np.ndarray
    facts: dict[str, Any] = field(default_factory=dict)


#: The last solutions by their input, so that adding what was just previewed does not solve again.
_SOLVED: OrderedDict[str, mix.Best] = OrderedDict()
_KEPT = 4


def _solved(case: mix.Case, generation: float, residual: float) -> mix.Best:
    mark = hashlib.blake2b(repr((case.shape, generation, residual, case.series.shape, case.rest.shape)).encode())
    for part in (case.mw, case.group, case.total, case.series, case.column, case.scope, case.rest, case.hours, case.generation_weight, case.residual_weight):
        mark.update(np.ascontiguousarray(part).tobytes())
    if (key := mark.hexdigest()) not in _SOLVED:
        _SOLVED[key] = mix.best(case, generation, residual)
        while len(_SOLVED) > _KEPT:
            _SOLVED.popitem(last=False)
    return _SOLVED[key]


def hourly_weights(table: Table | None, labels: list[Any]) -> np.ndarray | None:
    """The weight of each snapshot; ``None`` where a table is stated and the snapshots are no times."""
    if table is None:
        return np.ones(max(len(labels), 1))
    at = av.times_of(labels)
    if not len(at) or at.isna().any():
        return None
    return np.array([[1.0 if x is None else x for x in row] for row in table])[at.month - 1, at.hour]


def _regions(model: Model, column: str) -> dict[str, str]:
    rows = model.get("buses") or []
    if column and not any(column in r for r in rows):
        raise PotentialError(f"The buses have no column {column}.")
    return {text(r.get("name")): text(r.get(column)) if column else "" for r in rows}


def _named(region: str) -> str:
    return region or "(no region)"


def _totals(slices: Sequence[Slice], region: dict[str, str], plan: Mix, notes: list[str], missing: list[str]) -> dict[tuple[str, str], float]:
    """(region, carrier) -> stated MW. A carrier that no total names enters whole; a total that does not fit is listed in ``missing``."""
    there: dict[tuple[str, str], float] = {}
    for s in slices:
        at = (region[s.bus] if plan.by == "region" else "", s.carrier)
        there[at] = there.get(at, 0.0) + s.mw
    if plan.by == "region":
        stated = {(("" if r == _named("") else r), c): mw for r, own in plan.regionMw.items() for c, mw in own.items()}
    else:
        stated = {("", c): mw for c, mw in plan.totalMw.items()}
    if not stated:
        missing.append("The total capacity (MW) of the carriers" + (" in each region." if plan.by == "region" else "."))
        return {}
    named = {c for _, c in stated}
    if whole := sorted({c for _, c in there} - named):
        notes.append(f"{', '.join(whole)}: no total is stated, so the whole potential enters. Its generation counts as there whatever is chosen.")
    if blank := sorted(f"{c} in {_named(r)}" for r, c in there if c in named and (r, c) not in stated):
        missing.append(f"The total capacity (MW) of {', '.join(blank)}. 0 = none there.")
    for (r, c), mw in stated.items():
        has = there.get((r, c), 0.0)
        if mw > has * (1 + 1e-9):
            where = f" in {_named(r)}" if plan.by == "region" else ""
            missing.append(f"A total that fits: {mw:,.6g} MW of {c}{where} are {mw - has:,.6g} MW more than the {has:,.6g} MW of its potential.")
    return {at: min(mw, there[at]) for at, mw in stated.items() if at in there}


def _around(model: Model, plan: Mix, buses: set[str], scopes: dict[str, int], notes: list[str], short: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """Load and standing generation (MW), snapshots x scopes. What is needed and not there is listed in ``short``."""
    labels, _ = labels_and_weights(model)
    zero = np.zeros((len(labels), max(scopes.values()) + 1))
    load, stands = zero.copy(), zero.copy()
    if not labels:
        short.append("Snapshots in the model: without them there is no residual load, only generation can count.")
        return load, stands
    kinds = {text(r.get("name")): text(r.get("carrier")) for r in model.get("buses") or []}
    counted = {b for b, k in kinds.items() if k in {kinds.get(b) for b in buses}}
    loads = [r for r in model.get("loads") or [] if on(r) and text(r.get("bus")) in counted]
    series = by_snapshot(model, "loads-p_set", [text(r.get("name")) for r in loads])
    for r in loads:
        name = text(r.get("name"))
        load[:, scopes[text(r.get("bus"))]] += series[name].fillna(0.0).to_numpy() if name in series else number(r.get("p_set"))
    if not load.any():
        short.append("A load at the buses: without one there is no residual load, only generation can count.")
    plants = [r for r in model.get("generators") or [] if on(r) and text(r.get("bus")) in counted and number(r.get("p_nom")) > 0]
    moving = by_snapshot(model, "generators-p_max_pu", [text(r.get("name")) for r in plants])
    if plan.standingCarriers is None:
        kinds_there = sorted({text(r.get("carrier")) or "(blank)" for r in plants if text(r.get("name")) in moving})
        if kinds_there:
            short.append(f"Which plants of the model are taken off the load first, by carrier (with an hourly availability: {', '.join(kinds_there)}), or none.")
        return load, stands
    years = np.array([number(period_of(r)) for r in model["snapshots"] if text(r.get("snapshot"))])
    many, mw = years.any(), 0.0
    for r in plants:
        name = text(r.get("name"))
        if (text(r.get("carrier")) or "(blank)") not in plan.standingCarriers:
            continue
        flat = number(r.get("p_max_pu")) if text(r.get("p_max_pu")) else 1.0
        a = moving[name].fillna(flat).to_numpy() if name in moving else np.full(len(labels), flat)
        if many:
            a = a * np.isin(years, [y for y in np.unique(years) if row_exists_in(r, y)])
        stands[:, scopes[text(r.get("bus"))]] += number(r.get("p_nom")) * a
        mw += number(r.get("p_nom"))
    said = ", ".join(plan.standingCarriers) if plan.standingCarriers else ""
    notes.append(f"Residual load: the load at {len(counted)} bus(es)" + (f" less {mw:,.6g} MW of {said} that stand in the model" if said else ", nothing in the model taken off") + ", less the places of this potential."
                 + (" All investment periods count together, each with its own load and with the plants that stand in it; the places count in every one." if many else ""))
    return load, stands


def _seen(rest: np.ndarray, hours: np.ndarray) -> dict[str, float]:
    """Peak (MW), energy above zero and surplus (MWh) of a residual load."""
    return {"peakMw": float(rest.max()), "aboveZeroMwh": float(hours @ np.maximum(rest, 0.0)), "surplusMwh": float(hours @ np.maximum(-rest, 0.0))}


def choose(slices: list[Slice], hourly: np.ndarray | None, column: dict[int, int], model: Model, plan: Mix, best_class: str, notes: list[str], missing: list[str]) -> Mixed | None:
    """The MW of each slice in the best mix, or ``None`` with the reasons in ``missing``.

    Args:
        slices: What each bus gets of each place, without what stands already.
        hourly: Availability, snapshots x series; ``column`` gives the series of a place, and one without is flat.
        model: Sheets of the model.
        plan: The user's choices.
        best_class: Order of places that are worth the same, as in the cut.
        notes: Gets what the user should know.
        missing: Gets what is needed first.
    """
    if not slices:
        return None
    before = len(missing)
    a, b = plan.generationWeight or 0.0, plan.residualWeight or 0.0
    if not plan.by:
        missing.append("Whether the totals hold for all buses together or for each region.")
    if a <= 0 and b <= 0:
        missing.append("What the best mix is: a weight for generation, for the residual load, or for both.")
    if (plan.by == "region" or plan.scope == "region") and not plan.regionColumn:
        missing.append("The column of the buses with the region, for the mix.")
    if b > 0 and not plan.shape:
        missing.append("What counts of the residual load: its squares, its peak, or the part above zero.")
    if b > 0 and not plan.scope:
        missing.append("Whose residual load counts: that of the whole system, or of each region on its own.")
    region = _regions(model, plan.regionColumn)
    totals = _totals(slices, region, plan, notes, missing) if plan.by else {}
    labels, hours = labels_and_weights(model)
    hours = hours if hours.sum() > 0 else np.ones(max(len(labels), 1))
    weights = {}
    for name, table, counts in (("generation", plan.generationHours, a > 0), ("residual load", plan.residualHours, b > 0)):
        weights[name] = w = hourly_weights(table, labels)
        if counts and w is None:
            missing.append(f"Snapshots that are times: the weights of the {name} by month and hour need them.")
        elif counts and not (w * hours > 0).any():
            missing.append(f"A weight above 0 for the {name} in a month and hour that the snapshots have.")
    names = [(plan.scope == "region" and region[s.bus]) or "" for s in slices]
    here = sorted(set(names))
    own = {bus: here.index(r) if plan.scope == "region" and r in here else len(here) if plan.scope == "region" else 0 for bus, r in region.items()}
    short: list[str] = []
    said: list[str] = []
    load, stands = _around(model, plan, {s.bus for s in slices}, own | {"": len(here)}, said, short)
    if b > 0:
        missing += short
        notes += said
    if len(missing) > before:
        return None

    row = sorted(range(len(slices)), key=lambda i: order(best_class)(slices[i]))
    steps = max(len(labels), 1)
    # A series with holes belongs to a place that takes no part; its blanks must not reach the sums.
    moves = np.nan_to_num(hourly) if hourly is not None and labels else np.zeros((steps, 0))
    is_flat = [s.key not in column or not labels for s in slices]
    flat = sorted({s.availability for s, x in zip(slices, is_flat) if x})
    series = np.hstack([moves, np.tile(np.array(flat, float), (steps, 1))])
    at = np.array([moves.shape[1] + flat.index(s.availability) if x else column[s.key] for s, x in zip(slices, is_flat)])
    scope = np.array([here.index(n) for n in names])
    mw = np.array([s.mw for s in slices])
    groups = list(totals)
    group = np.array([groups.index(g) if (g := (region[s.bus] if plan.by == "region" else "", s.carrier)) in totals else -1 for s in slices])
    taken = np.where(group < 0, mw, 0.0)
    rest = (load - stands)[:, :len(here)] if labels else np.zeros((steps, len(here)))
    usable = not short and bool(plan.scope) and weights["residual load"] is not None and bool((weights["residual load"] * hours > 0).any())
    of = np.array([i for i in row if group[i] >= 0], int)
    case = mix.Case(mw, group, np.array([totals[g] for g in groups]), series, at, scope, rest, hours, _or_one(weights["generation"], steps), _or_one(weights["residual load"], steps), plan.shape if usable else "")
    there = case.residual(taken)
    part = mix.Case(mw[of], group[of], case.total, series, at[of], scope[of], there, hours, case.generation_weight, case.residual_weight, case.shape)
    got = _solved(part, a, b)
    taken[of] = got.mw
    flats = sum(taken[i] for i, x in enumerate(is_flat) if x and group[i] >= 0)
    if flats and labels and b > 0:
        notes.append(f"{flats:,.6g} MW of the mix have no hourly availability. They count as the same output in every hour, so the residual load cannot tell when they produce.")
    if got.gap > 1e-6:
        notes.append(f"The mix is not proven to be the best one: another could be better by at most {got.gap:.2g} of the objective.")
    if got.same:
        notes.append("One mix is the best for generation and for the residual load alike, so the two weights change nothing here.")
    facts: dict[str, Any] = {
        "values": got.values, "gap": got.gap, "same": got.same, "shape": case.shape, "generationMwh": float(hours @ (series @ np.bincount(at, taken, series.shape[1]))),
        "totals": [{"region": _named(r) if plan.by == "region" else "", "carrier": c, "totalMw": mw_, "potentialMw": float(mw[group == k].sum())} for k, ((r, c), mw_) in enumerate(totals.items())],
    }
    by_bus: dict[tuple[str, str], dict[str, Any]] = {}
    for s, has, takes in zip(slices, mw, taken):
        one = by_bus.setdefault((s.bus, s.carrier), {"bus": s.bus, "carrier": s.carrier, "potentialMw": 0.0, "chosenMw": 0.0})
        one["potentialMw"] += has
        one["chosenMw"] += takes
    facts["buses"] = [by_bus[k] for k in sorted(by_bus)]
    if not short:
        all_load, all_stands, chosen = load.sum(axis=1), stands.sum(axis=1), case.residual(taken)
        parts = [("", all_load - all_stands, all_load - all_stands - (rest - chosen).sum(axis=1))]
        if plan.scope == "region":
            parts += [(_named(r), rest[:, k], chosen[:, k]) for k, r in enumerate(here)]
        facts["residual"] = [{"region": r, "before": _seen(x, hours), "after": _seen(y, hours)} for r, x, y in parts]
        facts["loadMwh"], facts["standingMwh"] = float(hours @ all_load), float(hours @ all_stands)
    return Mixed(taken, facts)


def _or_one(w: np.ndarray | None, steps: int) -> np.ndarray:
    return np.ones(steps) if w is None else w
