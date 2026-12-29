r"""Follow a plan in a rolling run: yearly limits and storage levels as a path plus a price.

A window of a rolling run cannot see the rest of the year. The sheet ``RAGNAROK_ChainPaths`` tells it: for a limit, how
much of it the plan has used by each instant; for a storage, the level the plan holds; and what one unit is worth.

================ =====================================================================================================
``kind``         ``yearly_limits`` or ``storage_level``
``name``         the limit (period-budget name, global constraint, ``<generator>-e_sum_max`` ...) or the storage unit / store
``time``         an instant. The plan is linear between rows
``value``        cumulative use since the start of the limit's period (MWh or tCO2), or the stored energy (MWh)
``unit``         optional check: ``MWh`` or ``tCO2``; ``1000 m3`` for a reservoir of a hydro cascade
``price``        what one unit is worth, >= 0 (currency per MWh or tCO2; an ``==`` limit may have a negative price, which
                 means that using more has worth)
``method``       ``target``, ``hard`` or ``price``; one per name. Blank = the module setting. ``cuts`` (storages only): the future cost of
                 water in ``RAGNAROK_WaterCuts`` guides the storage (:mod:`.water_cuts`), and the plan only says what MT expected
``band``         the price band of ``target`` (per unit); one per name. Blank = the module setting
``period``       the investment period the plan belongs to (a year). Blank = a plan for a run of one year. The same name may
                 have one plan per period
================ =====================================================================================================

Algorithm:
    For a ``<=`` limit with total :math:`B`, plan :math:`\hat A`, price :math:`\lambda` and band :math:`\delta`, in a
    window that ends at :math:`e` with cumulative use :math:`u`:

    $$ \min\ \dots + \lambda(1-\delta)\,(u - \hat A(e)) + 2\delta\lambda\,o, \qquad o \ge u - \hat A(e),\quad o \ge 0,\quad u \le B $$

    ASCII: objective += lam*(1-d)*(u - A(e)) + 2*d*lam*o;  o >= u - A(e);  o >= 0;  u <= B

    So a unit above the plan costs ``lam*(1+d)`` and a unit below it earns ``lam*(1-d)``. ``price`` is ``d = 0``;
    ``hard`` is ``u <= A(e)`` with no price. ``u <= B`` always holds. A window that sees the end of the period has no
    later use to save for, so only ``u <= B`` is left in it. A storage level and a ``>=`` limit are the mirror image: a
    unit below the plan costs ``lam*(1+d)``, one above it earns ``lam*(1-d)``, and nothing at the end.

    The prices guide the solve and are not costs: reported costs are computed from the dispatch.
    They are capped so that following a plan is never worth shedding load (:func:`price_cap`).

The method, the band, the price floor and the cap are the user's settings (:class:`Settings`), not constants.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use as from_table

# What the engine itself needs of a plan lives there, and is used from here as before.
from backend.run.engine.rolling import Path

parse_snapshot_labels = from_table("network_engine.parse_snapshot_labels")
CUTS = from_table("engine.CUTS")
META_STORAGE = from_table("engine.META_STORAGE")
SHEET = from_table("engine.PLAN_SHEET")
PRICE_CAP_SHARE = from_table("engine.PRICE_CAP_SHARE")
PRICE_FLOOR = from_table("engine.PRICE_FLOOR")
STATE_BEFORE_WINDOW = from_table("engine.STATE_BEFORE_WINDOW")
STORAGE = from_table("engine.STORAGE")
WATER_UNIT = from_table("engine.WATER_UNIT")
_RTOL = from_table("engine.PLAN_RTOL")
apply_storage_path = from_table("engine.apply_storage_path")
_bad = from_table("engine.bad_plan")
end_instants = from_table("engine.end_instants")
energy_of_water = from_table("engine.energy_of_water")
_ns = from_table("engine.instant_ns")
operating_cost_range = from_table("engine.operating_cost_range")
_prices = from_table("engine.prices_beside_plan")
storage_component = from_table("engine.storage_component")
storage_unit = from_table("engine.storage_unit")
_two_slopes = from_table("engine.two_slopes")
window_end = from_table("engine.window_end")

LIMIT = "yearly_limits"
METHODS = ("target", "hard", "price")
#: ``RunContext.state`` keys of a module that keeps limits of its own: the names a plan may state besides the period budgets, and functions
#: ``(stage) -> (plan rows, what gets no plan and why)`` that the MT run calls after its solve.
STATE_OTHER_LIMITS = "chain_other_limits"
STATE_PLAN_MAKERS = "chain_plan_makers"


@dataclass(frozen=True)
class Settings:
    """The module's settings; a field's default is only the starting value a new project shows.

    ``method`` / ``band`` apply to a path that does not state its own. ``price_floor``: cost of leaving a plan whose price
    is 0 under ``target`` (currency per unit). ``price_cap_share``: highest price, as a share of what avoids load shedding; ``price_cap``: the
    highest price as stated (currency per MWh of power), in its place.

    For the plans made by an MT run: ``step_hours`` its time step (h), ``commitment`` (``off`` or ``relaxed``), and
    ``min_storage_hours``, the smallest storage that gets a level plan (h at full power).

    For the capacities chosen by an LT run: ``lt_step_hours`` and ``lt_commitment``, as for MT.

    For comparing MT and ST: ``gap_warn_pct`` (cost) and ``plan_warn_pct`` (distance to a plan) are where a warning starts (%).

    For placing maintenance: ``zero_run_hours``, the shortest run of zeros in ``p_max_pu`` that is an outage (h); ``place_method``
    (``rule`` or ``exact``) and ``place_seconds``, the longest time one exact solve may take (s).

    For PASA: ``pasa_reserve`` (``off`` or ``on``), whether the operating reserve is kept free when it measures and places.

    ``pasa_network`` (``off``, ``column`` or ``auto``), whether it counts the transmission limits between regions: the values of
    ``pasa_region_column`` of the sheet buses, or ``pasa_regions`` regions made from the network.

    For forced outages: ``outages`` (``off``, ``average`` or ``samples``), ``outage_samples`` ST runs with outages drawn from
    ``outage_seed``, ``outage_pick``, which samples those are (``first``, or chosen by PASA's ranking: ``middle`` or ``groups``),
    ``default_outage_rate`` (share of time) and ``default_repair_hours`` (h) of a unit that states none, and
    ``large_unit_warn_pct``, the size of one unit that gets a warning (% of peak load).

    For the LT and PASA loop: ``adequacy_loop`` (``off`` or ``on``), ``lole_target`` (h per year), ``lole_samples`` and ``lole_seed`` of the
    outages PASA draws, ``max_rounds``, how often LT may be solved again, and ``tolerance_mw`` (MW) and ``tolerance_pct`` (% of peak
    load), the missing firm capacity below which the loop ends. ``credit_steps``: halvings of the search for one capacity credit.

    For making the plan again during a rolling run: ``mt_update`` (``off``, ``every``, ``deviation`` or ``both``), ``mt_update_windows``, after how
    many windows, ``mt_update_pct``, the distance to a plan (% of its largest value), and ``mt_update_out_pct``, the difference between the
    capacity that is out and what the plan assumed (% of peak load).

    For the value of water: ``inflow_scenarios`` (``off``, ``on`` or ``sddp``), whether MT is solved for each inflow scenario of the project and plans their mean,
    or values water with SDDP over them, and ``cascade_plans`` (``off`` or ``on``), whether the reservoirs of a hydro cascade get a plan too.

    For SDDP (:mod:`.sddp`): ``sddp_stage_hours``, length of a stage (h); ``sddp_window_ends`` (``off`` or ``on``), whether a stage also ends where a window of ST
    ends; ``sddp_persistence``, chance that the inflow outcome of a stage goes on in the next; ``sddp_samples`` paths per iteration, at most ``sddp_iterations``,
    until the bound has risen by at most ``sddp_tolerance_pct`` % in ``sddp_stable`` iterations and ``sddp_simulations`` simulated paths agree with it at the
    confidence ``sddp_confidence_pct`` (%); ``sddp_seed``; ``sddp_penalty``, price of leaving a state in multiples of the highest cost.

    ``unused_limit`` (``hours`` or ``use``): how a plan spreads what MT leaves unused of a limit. ``negative_water_values`` (``zero`` or ``keep``).
    ``pasa_power_factor``: MW per MVA of a line between regions. ``outage_rank_by`` and ``outage_shown``: how samples are ranked, and which one is shown.
    ``reliability_measure`` (``lole`` or ``eue``) and ``eue_target`` (MWh per year). ``split_limits`` (``use`` or ``years``).

    For a pathway: ``carry_limits`` and ``carry_storage`` (``off`` or ``on``), what one investment period hands to the next.
    """

    method: str = "target"
    band: float = 0.25
    price_floor: float = PRICE_FLOOR
    price_cap_share: float = PRICE_CAP_SHARE
    price_cap: float | None = None
    mt_update: str = "off"
    mt_update_windows: float = 4.0
    mt_update_pct: float = 5.0
    mt_update_out_pct: float = 5.0
    step_hours: float = 3.0
    commitment: str = "off"
    min_storage_hours: float = 48.0
    unused_limit: str = "hours"
    negative_water_values: str = "zero"
    lt_step_hours: float = 4.0
    lt_commitment: str = "off"
    gap_warn_pct: float = 2.0
    plan_warn_pct: float = 2.0
    zero_run_hours: float = 24.0
    place_method: str = "rule"
    place_seconds: float = 60.0
    pasa_reserve: str = "off"
    pasa_network: str = "off"
    pasa_region_column: str = ""
    pasa_regions: float = 5.0
    pasa_power_factor: float = 1.0
    outages: str = "off"
    outage_samples: float = 10.0
    outage_pick: str = "first"
    outage_rank_by: str = "unserved"
    outage_shown: str = "mean"
    outage_seed: float = 42.0
    default_outage_rate: float = 0.05
    default_repair_hours: float = 48.0
    large_unit_warn_pct: float = 10.0
    adequacy_loop: str = "off"
    reliability_measure: str = "lole"
    eue_target: float | None = None
    lole_target: float = 3.0
    lole_samples: float = 200.0
    lole_seed: float = 42.0
    max_rounds: float = 4.0
    tolerance_mw: float = 1.0
    tolerance_pct: float = 0.1
    credit_steps: float = 10.0
    inflow_scenarios: str = "off"
    cascade_plans: str = "off"
    sddp_stage_hours: float = 168.0
    sddp_window_ends: str = "on"
    sddp_persistence: float = 0.0
    sddp_samples: float = 4.0
    sddp_iterations: float = 100.0
    sddp_tolerance_pct: float = 1.0
    sddp_stable: float = 5.0
    sddp_simulations: float = 200.0
    sddp_confidence_pct: float = 95.0
    sddp_seed: float = 42.0
    sddp_penalty: float = 10.0
    split_limits: str = "use"
    carry_limits: str = "off"
    carry_storage: str = "off"


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def _number(raw: Any, where: str) -> float:
    try:
        out = float(raw)
    except (TypeError, ValueError):
        out = math.nan
    if not math.isfinite(out):
        raise _bad(f"{where} {raw!r} is not a number.")
    return out


def period_of(row: dict[str, Any], where: str = "period") -> int | None:
    """The investment period a row belongs to; ``None`` = none stated."""
    if _blank(row.get("period")):
        return None
    year = _number(row["period"], where)
    if year != int(year):
        raise _bad(f"{where} {row['period']!r} is not a whole number.")
    return int(year)


def _filled(model: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [r for r in (model or {}).get(SHEET) or [] if isinstance(r, dict) and not all(_blank(v) for v in r.values())]


def periods_in(model: dict[str, Any] | None) -> list[int | None]:
    """The investment periods that have a plan, in order; ``None`` first, for plans that state none."""
    return sorted({period_of(r) for r in _filled(model)}, key=lambda p: (p is not None, p or 0))


def rows_of_period(model: dict[str, Any] | None, period: int) -> list[dict[str, Any]]:
    """The rows of one investment period as plans of a run of one year: without the column."""
    return [{k: v for k, v in r.items() if k != "period"} for r in _filled(model) if period_of(r) == period]


def read_paths(
    model: dict[str, Any] | None, kind: str | None = None, settings: Settings | None = None, period: int | None = None,
) -> list[Path]:
    """The plans of one investment period, by default those that state none, optionally of one ``kind``. A row that cannot be read is a 400:
    a plan must not be half applied."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for i, row in enumerate((model or {}).get(SHEET) or []):
        if not isinstance(row, dict) or all(_blank(v) for v in row.values()):
            continue
        row_kind = str(row.get("kind") or "").strip().lower()
        if row_kind not in (LIMIT, STORAGE):
            raise _bad(f"row {i + 1}: kind must be {LIMIT} or {STORAGE}, got {row.get('kind')!r}.")
        if _blank(row.get("name")) or _blank(row.get("time")):
            raise _bad(f"row {i + 1}: name and time are required.")
        if period_of(row, f"row {i + 1}: period") != period:
            continue
        groups.setdefault((row_kind, str(row["name"]).strip()), []).append(row)
    return [_path(k, name, rows, settings or Settings()) for (k, name), rows in groups.items() if kind in (None, k)]


def _path(kind: str, name: str, rows: list[dict[str, Any]], settings: Settings) -> Path:
    where = f"{kind} '{name}'"

    def single(column: str, default: Any) -> Any:
        stated = {str(r[column]).strip().lower() for r in rows if not _blank(r.get(column))}
        if len(stated) > 1:
            raise _bad(f"{where}: {column} must be the same in every row, got {', '.join(sorted(stated))}.")
        return stated.pop() if stated else default

    method = single("method", settings.method)
    known = (*METHODS, CUTS) if kind == STORAGE else METHODS
    if method not in known:
        raise _bad(f"{where}: method must be one of {', '.join(known)}, got {method!r}.")
    band = _number(single("band", settings.band), f"{where}: band")
    if band < 0.0:
        raise _bad(f"{where}: band must be 0 or more: below 0 it would pay for leaving the plan on both sides, which has no solution.")
    try:
        times = [_ns(t) for t in parse_snapshot_labels([str(r["time"]) for r in rows])]
    except (ValueError, TypeError):
        raise _bad(f"{where}: a time is not a date/time.") from None
    if len(set(times)) != len(times):
        raise _bad(f"{where}: a time appears twice.")
    values = [_number(r.get("value"), f"{where}: value") for r in rows]
    if method != "hard" and any(_blank(r.get("price")) for r in rows):
        raise _bad(f"{where}: method {method} needs a price in every row. Use method hard for a plan without prices.")
    prices = [0.0 if _blank(r.get("price")) else _number(r["price"], f"{where}: price") for r in rows]
    order = np.argsort(times)
    return Path(
        kind=kind, name=name, method=method, floor=settings.price_floor, band=0.0 if method == "price" else band, unit=single("unit", ""),
        times=np.asarray(times, dtype=np.int64)[order], values=np.asarray(values)[order], prices=np.asarray(prices)[order],
    )


# ── checks ───────────────────────────────────────────────────────────────────


def check_covers(path: Path, end: pd.Timestamp) -> None:
    """The plan must reach the end of what it plans; a shorter one would silently hold its last value."""
    if path.times[-1] < _ns(end):
        raise _bad(f"{path.kind} '{path.name}': the last row is {pd.Timestamp(int(path.times[-1]))}, before the end {end}.")


def check_limit(path: Path, *, sense: str, total: float, start: pd.Timestamp, end: pd.Timestamp, unit: str) -> Path:
    """``path`` fitted to its limit: use starts at 0 at ``start``, reaches ``end``, and stays within a ``<=`` total."""
    where = f"{LIMIT} '{path.name}'"
    if path.unit and path.unit != unit.lower():
        raise _bad(f"{where}: unit {path.unit!r} does not fit this limit, which is in {unit}.")
    if sense != "==" and (path.prices < 0).any():
        raise _bad(f"{where}: price must be >= 0.")
    check_covers(path, end)
    tol = _RTOL * max(1.0, abs(total))
    if sense == "<=" and path.values.max() > total + tol:
        raise _bad(f"{where}: the plan uses {path.values.max():g} {unit}, above the limit of {total:g}.")
    if path.times[0] > _ns(start):  # nothing is used before the period starts
        return replace(
            path, times=np.insert(path.times, 0, _ns(start)), values=np.insert(path.values, 0, 0.0),
            prices=np.insert(path.prices, 0, path.prices[0]),
        )
    if abs(path.value(start)) > tol:
        raise _bad(
            f"{where}: the plan has already used {path.value(start):g} {unit} at {start}, where this run (or the limit's "
            "period) starts. Give a plan that starts at 0 there."
        )
    return path


# ── the rule ─────────────────────────────────────────────────────────────────


#: Key of ``n.meta``: the setting ``priceCap``. Whoever holds a limit gets it with the network.
META_PRICE_CAP = "ragnarok_chain_price_cap"


def state_price_cap(n: Any, settings: Settings) -> None:
    """Keep the stated highest price with the network, where :func:`price_cap` reads it."""
    if settings.price_cap is not None:
        n.meta[META_PRICE_CAP] = settings.price_cap


def price_cap(n: Any, use_per_mwh: float = 1.0, share: float = Settings.price_cap_share) -> float:
    r"""Highest price of a limit that is never worth shedding load.

    $$ \bar\lambda = s\,\frac{VOLL - c_{max}}{a} $$
    ASCII: cap = s * (VOLL - dearest operating cost) / a, with s the cap share (setting) and a the limit's use per MWh
    (1 or tCO2/MWh). Infinite without load shedding.

    With the setting ``priceCap`` (:math:`\hat\lambda`, currency per MWh of power; kept with the network by :func:`state_price_cap`):

    $$ \bar\lambda = \hat\lambda / a $$
    ASCII: cap = stated price / a
    """
    stated = (getattr(n, "meta", None) or {}).get(META_PRICE_CAP)
    if stated is not None and use_per_mwh > 0:
        return float(stated) / use_per_mwh
    dearest, voll = operating_cost_range(n)
    if voll is None or use_per_mwh <= 0:
        return math.inf
    return share * max(0.0, voll - dearest) / use_per_mwh


def apply_limit_path(
    n: Any, path: Path, use: Any, *, sense: str, total: float, used: float, end: pd.Timestamp, closes: bool, cap: float, name: str,
) -> None:
    """Add the rule of one limit to the window being built.

    Args:
        n: the network; ``n.model`` is the window's model.
        path: the plan.
        use: linopy expression of the window's use of the limit (MWh or tCO2).
        sense: ``<=``, ``>=`` or ``==``.
        total: the limit over its period.
        used: use already committed before the window.
        end: the instant the window ends.
        closes: the window sees the end of the period (or of the run).
        cap: highest price (:func:`price_cap`).
        name: constraint name.
    """
    m, left, planned = n.model, total - used, path.value(end) - used
    if closes:
        if sense == "<=":
            m.add_constraints(use <= max(min(left, planned) if path.method == "hard" else left, 0.0), name=name)
        elif sense == ">=":
            m.add_constraints(use >= left, name=name)
        else:
            m.add_constraints(use == left, name=name)
        return
    if path.method == "hard":
        if sense == "<=":
            m.add_constraints(use <= max(min(left, planned), 0.0), name=name)
        elif sense == ">=":
            m.add_constraints(use >= planned, name=name)
        else:
            m.add_constraints(use == planned, name=name)
        return
    if sense != ">=":
        m.add_constraints(use <= max(left, 0.0), name=name)
    price = path.price(end)
    if sense == ">=" or price < 0:  # using more is what has worth
        bad, good = _prices(path, abs(price), math.inf)
        _two_slopes(n, use, planned, -bad, -good, f"{name}-path")
    else:
        bad, good = _prices(path, price, cap)
        _two_slopes(n, use, planned, good, bad, f"{name}-path")


#: ``RunContext.state`` key: the plans a rolling run follows, ``(kind, name) -> Path``.
STATE_PLANS = "chain_plans"
#: ``RunContext.state`` key: the cuts of :mod:`.water_cuts` it follows, when a storage has the method ``cuts``.
STATE_CUTS = "chain_cuts"
#: ``RunContext.state`` key: what a module's limits have used so far. Name -> function ``(first snapshot that is not counted) -> plain data``.
#: A new MT over the rest of the run gets it back from :func:`handed_over`, under the same name.
STATE_HAND_OVER = "chain_hand_over"
#: ``RunContext.state`` key of a module that follows plans of its own limits: name of the limit -> function ``(row) -> use before it``.
STATE_USE = "chain_use_so_far"


def handed_over(options: dict[str, Any] | None, name: str) -> Any | None:
    """What the rolling run left for the module ``name``; ``None`` in a run that starts from nothing."""
    stage = (options or {}).get("chainStage")
    state = stage.get("state") if isinstance(stage, dict) else None
    return ((state or {}).get("modules") or {}).get(name)

#: Result key: how far a rolling run left each of its plans (a list of :func:`deviation`).
FOLLOW_KEY = "chainFollow"


def deviation(path: Path, actual: pd.Series, unit: str) -> dict[str, Any]:
    """How far a solved run left the plan. ``actual``: cumulative use or level, indexed by the instant it holds at.

    ``above`` / ``below``: largest distance on each side (``unit``); ``largest``: the largest value of the plan.
    """
    diff = actual - np.interp(pd.DatetimeIndex(actual.index).as_unit("ns").asi8, path.times, path.values)
    return {
        "kind": path.kind, "name": path.name, "method": path.method, "band": path.band if path.method == "target" else None, "unit": unit,
        "end": float(actual.iloc[-1]), "plannedEnd": path.value(actual.index[-1]), "largest": float(np.abs(path.values).max()),
        "above": max(0.0, float(diff.max())), "aboveTime": str(diff.idxmax()),
        "below": max(0.0, -float(diff.min())), "belowTime": str(diff.idxmin()),
    }


def deviation_note(d: dict[str, Any]) -> str:
    """A :func:`deviation` as a run note."""
    what = "limit" if d["kind"] == LIMIT else "storage"
    return (
        f"Plan for {what} '{d['name']}' ({d['method']}): ends at {d['end']:,.6g} {d['unit']}, planned {d['plannedEnd']:,.6g}; "
        f"most above the plan {d['above']:,.6g} ({d['aboveTime']}), most below {d['below']:,.6g} ({d['belowTime']})."
    )
