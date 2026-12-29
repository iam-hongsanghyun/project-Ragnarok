r"""Whether what was decided can serve the load, by region and month, after the yearly and after the monthly decisions (PASA of the market simulation).

:func:`run` is the function ``pasa`` of the clock. It puts the sheets of the year or month together as a day of dispatch does and measures them with the
regions, cuts and storage of the chain's PASA (:class:`backend.market.structure.stages.chain.adequacy_loop.System`). Nothing is optimised and nothing fails at random.

Algorithm:
    A cut is a set :math:`A` of regions. What it lacks at snapshot :math:`t`, and the shortage of the system:

    $$ V_{A,t} = \sum_{r \in A} \big((1+m)\,L_{r,t} + M\,L_{r,t}/\textstyle\sum_q L_{q,t} - G_{r,t} - S_{r,t}\big) - \sum_{a \notin A,\ b \in A} c_{ab,t}, \qquad U_t = \max\big(0,\ \max_A V_{A,t}\big) $$
    ASCII: V[A,t] = sum_{r in A} ((1+m)*L + M*L/sum(L) - G - S) - sum of c[a,b] into A;  U[t] = max(0, max_A V[A,t])

    $$ G_{r,t} = \sum_{g \in r} P_g\,\bar p_{g,t}\,(1 - o_{g,t}), \qquad u_{r,k} = \max_{t \in k} U_{r,t}, \qquad \sum_r U_{r,t} = U_t $$
    ASCII: G = sum P*pmax*(1-o);  u[r,k] = largest U[r,t] in month k;  U[r,t]: the share of region r in U[t]

    :math:`L`: load (MW), :math:`m`: ``pasa_margin`` (share of the load, 0 when not stated), :math:`M`: ``pasa_margin_mw`` and,
    with ``pasa_margin_largest``, the size of the largest generator that runs (MW, shared out over the loads by their size), :math:`P`: size of a plant that runs (MW), :math:`\bar p`: available
    share, :math:`o`: share that is out by decision or schedule, :math:`S`: what storage gives (MW), :math:`c`: what the grid carries (MW), :math:`u`: ``value``.
    With ``pasa_reserve`` = ``yes`` the operating reserve of the market is kept free as well.
"""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from typing import Any

import numpy as np
from fastapi import HTTPException

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain import pasa_network
from backend.market.structure.stages.chain.adequacy_loop import System
from backend.market.structure.stages.chain.paths import Settings
from backend.market.structure.stages.market_dispatch import settings as day_rules
from backend.market.structure.stages.market_dispatch.supply import sheets_of
from backend.market.structure.stages.market_dispatch.window import Window, of_step

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
decided_demand = use("exchange.decided_demand")
market_value = use("exchange.market_value")
limits = use("exchange.limits")
EPS_MW = use("reliability.EPS_MW")

__all__ = ["NAMES", "Rules", "places", "read", "run"]

#: Names of ``RAGNAROK_SimMarket`` that are read here.
NAMES = ("pasa_margin", "pasa_region_column", "pasa_regions", "pasa_reserve", "pasa_margin_mw", "pasa_margin_largest")
_REGION = "_pasa_region"
#: MW are written to this many digits, as the dispatch does.
_DIGITS = 6


@dataclass(frozen=True)
class Rules:
    """What the user asks of adequacy. As it stands: load alone, and every bus a region."""

    margin: float = 0.0  # share of the load
    column: str | None = None  # of ``buses``; its values are the regions
    regions: int | None = None  # that many, made from the grid
    reserve: bool = False
    margin_mw: float = 0.0
    largest: bool = False  # the largest generator that runs is a margin too


def read(tables: Tables, step: Row) -> Rules:
    """The rules that hold on the first day of the step."""
    def get(name: str) -> tuple[str, str] | None:
        value = market_value(tables, name, step, needed=False)
        return None if is_blank(value) else (str(value).strip(), f"RAGNAROK_SimMarket ({name}): value")

    margin, column, regions, reserve, margin_mw, largest = (get(name) for name in NAMES)
    if column and regions:
        raise ExchangeError("RAGNAROK_SimMarket: state pasa_region_column or pasa_regions, not both")
    number = None if regions is None else day_rules.number(*regions, **limits("pasa_regions"))
    if regions and number is not None and not number.is_integer():
        raise ExchangeError(f"{regions[1]}: {regions[0]} is not a whole number")
    if column and not any(not is_blank(b.get(column[0])) for b in tables.get("buses", [])):
        raise ExchangeError(f"{column[1]}: buses has no values in a column {column[0]}")
    for said in (reserve, largest):
        if said and said[0].lower() not in (*day_rules.YES, *day_rules.NO):
            raise ExchangeError(f"{said[1]}: {said[0]!r} is not yes or no")
    return Rules(0.0 if margin is None else day_rules.number(*margin, **limits("pasa_margin")), column[0] if column else None, None if number is None else int(number),
                 reserve is not None and reserve[0].lower() in day_rules.YES,
                 0.0 if margin_mw is None else day_rules.number(*margin_mw, **limits("pasa_margin_mw")), largest is not None and largest[0].lower() in day_rules.YES)


def run(tables: Tables, step: Row) -> list[Row]:
    """The shortage of every region in every month of ``step`` that has snapshots.

    Args:
        tables: the project's sheets of the year, the states after the decisions, and the ``decisions`` of the step with the outages decided before.
        step: the ``LT`` or ``MT`` step; its snapshots, and those after it up to ``look_to``, are looked at, simulated or not.

    Returns:
        Rows of the table ``pasa``; ``value`` 0 where load can be served.

    Raises:
        ExchangeError: a value is missing or wrong, or there are more regions than the memory of the machine can hold.
    """
    system, window = _system(tables, step)
    try:
        assert system.regions is not None
        _fits(system.regions)
        found = system.planned()
    except RuntimeError as exc:
        raise ExchangeError(_said(str(exc))) from exc
    assert found.by_region is not None and found.cut is not None
    return _rows(system.regions, np.round(found.by_region[:, 0], _DIGITS), found.cut[0], window)


def places(tables: Tables, step: Row, assets: list[str]) -> dict[str, str]:
    """The region (``item`` of the table ``pasa``) of each of ``assets`` that runs. Arguments as :func:`run`."""
    system, _ = _system(tables, step)
    assert system.regions is not None
    component = {str(a["asset"]): str(a["component"]) for a in tables.get("state_assets", [])}
    return {a: system.regions.names[system.regions.of[system.bus_of(component[a], a)]] for a in assets}


#: how the clock finds it beside :func:`run`
run.places = places  # type: ignore[attr-defined]


def _system(tables: Tables, step: Row) -> tuple[System, Window]:
    """The sheets of the step as regions, ties and what can run."""
    rules = read(tables, step)
    if not is_blank(step.get("look_to")):
        step = step | {"end": step["look_to"]}
    window = of_step(tables, step, 0.0)
    if any(d["kind"] == "monthly_demand" and d["step"] == step["step"] for d in tables.get("decisions", [])):
        plans: dict[str, dict[str, float]] = {}
        for d in tables["decisions"]:
            if d["kind"] == "monthly_demand":
                plans.setdefault(d["subject"], {})[str(step["start"] if is_blank(d.get("time")) else d["time"])[:7]] = float(d["quantity"])
        tables = tables | {"demand": decided_demand(tables, step, monthly=plans)}
    model, _, _ = sheets_of(tables, step, window)
    _prepare(model, tables, rules)
    options: dict[str, Any] = {"snapshotStart": window.first - window.taken.start, "snapshotCount": window.days}
    if rules.reserve:
        reserve = day_rules.read(tables.get("RAGNAROK_SimMarket", []), window.day[0]).reserve
        if not reserve:
            raise ExchangeError("RAGNAROK_SimMarket (pasa_reserve): the market states no reserve (reserve.<item>)")
        options["reserveConfig"] = reserve
    settings = Settings(
        pasa_reserve="on" if rules.reserve else "off", pasa_network=pasa_network.AUTO if rules.regions else pasa_network.COLUMN,
        pasa_region_column=_REGION if rules.column is None else rules.column, pasa_regions=float(rules.regions or 1))
    try:
        return System(model, options, settings, measure=False), window
    except HTTPException as exc:
        raise ExchangeError(f"PASA: {_said(str(exc.detail))}") from exc
    except RuntimeError as exc:
        raise ExchangeError(_said(str(exc))) from exc


def _prepare(model: dict[str, Any], tables: Tables, rules: Rules) -> None:
    """Leave out what does not run, start storage at the level it has, add the margin to the load, and name the regions."""
    _as_bool = use("network_engine._as_bool")

    level = {str(r["asset"]): r["mwh"] for r in tables.get("state_operation") or [] if not is_blank(r.get("mwh"))}
    for sheet in ("generators", "storage_units", "stores", "links", "lines", "transformers"):
        if sheet in model:
            model[sheet] = [{k: v for k, v in r.items() if k != "_unlisted"} for r in model[sheet] if _as_bool(r.get("active"), True)]
    for sheet, column in (("storage_units", "state_of_charge_initial"), ("stores", "e_initial")):
        for row in model.get(sheet) or []:
            if str(row.get("name")) in level:
                row[column] = level[str(row["name"])]
    more = rules.margin_mw + (max((float(g["p_nom"]) for g in model.get("generators") or [] if not is_blank(g.get("p_nom"))), default=0.0) if rules.largest else 0.0)
    if rules.margin or more:
        rows = []
        for r in model["loads-p_set"]:
            total = sum(v for k, v in r.items() if k != "snapshot")
            factor = 1 + rules.margin + (more / total if total > 0 else 0.0)
            rows.append({k: v if k == "snapshot" else v * factor for k, v in r.items()})
        model["loads-p_set"] = rows
    if rules.column is None:
        model["buses"] = [{**b, _REGION: b["name"]} for b in model.get("buses") or []]


def _rows(regions: pasa_network.Regions, short: np.ndarray, cuts: np.ndarray, window: Window) -> list[Row]:
    """``short``: ``(R, T)`` MW; ``cuts``: ``(T,)`` the binding cut as bits."""
    months = np.array([t.strftime("%Y-%m") for t in window.day])
    hours, everything = window.hours[: window.days], regions.cuts
    out: list[Row] = []
    for month in dict.fromkeys(months):
        at = np.flatnonzero(months == month)
        for r, name in enumerate(regions.names):
            mw = short[r, at]
            row: Row = {"time": str(month), "item": name, "value": float(mw.max()), "mwh": float(mw @ hours[at])}
            if row["value"] > EPS_MW:
                worst = int(at[mw.argmax()])
                row["snapshot"] = window.day_labels[worst]
                bits = int(cuts[worst])
                if bits != everything:
                    inside = {k for k in range(len(regions)) if bits >> k & 1}
                    row["limits"] = ", ".join(sorted({t.name for t in regions.ties if (p := regions.between(t)) and (p[0] in inside) != (p[1] in inside)})) or None
            else:
                row["value"] = row["mwh"] = 0.0
            out.append(row)
    return out


def _said(text: str) -> str:
    """A text of the chain's PASA with the names of this one."""
    return text.replace("pasaRegionColumn", "pasa_region_column").replace("pasaRegions", "pasa_regions")


def _fits(regions: pasa_network.Regions) -> None:
    """Stop before the list of cuts fills the memory: one more region doubles it."""
    ways = len({way for t in regions.ties if (p := regions.between(t)) for way in (p, p[::-1])})
    needed, free = 8 * (regions.cuts + 1) * (len(regions) + 3 * ways + 8), _free_memory()
    if free is not None and needed > free:
        raise ExchangeError(f"PASA: {len(regions)} regions have {regions.cuts:,} cuts, which need {needed / 1e9:,.1f} GB of memory; {free / 1e9:,.1f} GB are free. "
                            "State pasa_region_column (a column of buses) or pasa_regions (a number) in RAGNAROK_SimMarket")


def _free_memory() -> int | None:
    """Bytes of memory that are free; ``None`` when the system does not say."""
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), *((n, ctypes.c_ulonglong) for n in ("total", "free", "a", "b", "c", "d", "e"))]

        status = Status(length=ctypes.sizeof(Status))
        return int(status.free) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        return None
