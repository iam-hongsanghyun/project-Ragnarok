"""Read and edit the plans of ``RAGNAROK_ChainPaths`` in a workbook (no I/O): what the Chain tab and the MCP tools work on."""
from __future__ import annotations

import math
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.run.engine import plan_paths as paths
from backend.structure.stages.chain import water_cuts

mh = use("hook_registry.module_hooks")
pollutants = use("emission_charges.pollutants")
registry_plants = use("composites.registry_plants")
parse_snapshot_labels = use("network_engine.parse_snapshot_labels")
contracts = None
with mh.part_may_be_absent():
    contracts = use("fuel.contracts")
emission_limits = None
with mh.part_may_be_absent():
    emission_limits = use("emissions.limits")

KINDS = (paths.LIMIT, paths.STORAGE)
DEFAULT = "default"  # method / band value that clears the plan's own one


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def _rows(model: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in model.get(paths.SHEET) or [] if isinstance(r, dict)]


def _is(row: dict[str, Any], kind: str, name: str, period: int | None) -> bool:
    return key(row) == (kind, name) and paths.period_of(row) == period


def key(row: dict[str, Any]) -> tuple[str, str]:
    """``(kind, name)`` of a row of the sheet."""
    return str(row.get("kind") or "").strip().lower(), str(row.get("name") or "").strip()


def _stated(rows: list[dict[str, Any]], column: str) -> Any:
    return next((r[column] for r in rows if not _blank(r.get(column))), None)


def summary(
    model: dict[str, Any], settings: paths.Settings, *, kind: str | None = None, name: str | None = None, rows: bool = False,
) -> list[dict[str, Any]]:
    """One entry per plan; ``period`` is ``None`` for a run of one year. ``ownMethod`` / ``ownBand`` are ``None`` where the module setting applies."""
    out = []
    for period, p in [(y, p) for y in paths.periods_in(model) for p in paths.read_paths(model, kind, settings, y)]:
        if name is not None and p.name != name:
            continue
        own = [r for r in _rows(model) if _is(r, p.kind, p.name, period)]
        times = parse_snapshot_labels([str(r["time"]) for r in own])
        own = [own[i] for i in times.argsort()]
        band = _stated(own, "band")
        entry = {
            "kind": p.kind, "name": p.name, "period": period, "method": p.method, "band": p.band if p.method == "target" else None,
            "ownMethod": None if _stated(own, "method") is None else p.method, "ownBand": None if band is None else float(band),
            "unit": _stated(own, "unit") or "", "points": len(own), "firstTime": own[0]["time"], "lastTime": own[-1]["time"],
            "lastValue": float(p.values[-1]), "minPrice": float(p.prices.min()), "maxPrice": float(p.prices.max()),
        }
        if rows:
            entry["rows"] = [{"time": r["time"], "value": r.get("value"), "price": r.get("price")} for r in own]
        out.append(entry)
    return out


def candidates(model: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Limits and storages of the workbook a plan can name. A custom constraint of the scenario is named by its label."""
    limits: list[dict[str, Any]] = []
    for r in model.get("global_constraints") or []:
        if r.get("type") in ("primary_energy", "operational_limit"):
            unit = "tCO2" if r["type"] == "primary_energy" and str(r.get("carrier_attribute") or "co2_emissions") == "co2_emissions" else "MWh"
            limits.append({"name": str(r.get("name")), "unit": unit, "total": r.get("constant"), "source": "global_constraints"})
    for r in model.get("generators") or []:
        for column in ("e_sum_max", "e_sum_min"):
            try:
                total = float(r.get(column))
            except (TypeError, ValueError):
                continue
            if math.isfinite(total):
                limits.append({"name": f"{r.get('name')}-{column}", "unit": "MWh", "total": total, "source": "generators"})
    for i, r in enumerate(model.get("RAGNAROK_PeriodBudgets") or []):
        if any(not _blank(v) for v in r.values()):
            unit = "tCO2" if str(r.get("measure") or "").strip().lower() == "emissions" else "MWh"
            limits.append({"name": str(r.get("name") or "").strip() or f"row{i + 1}", "unit": unit, "total": r.get("value"), "source": "RAGNAROK_PeriodBudgets"})
    limits += [{"name": name, "unit": f"t {pollutant}", "total": total, "source": pollutants.SHEET} for name, pollutant, total in _pollutant_limits(model)]
    if contracts is not None:
        limits += [{"name": name, "unit": "MWh_fuel", "total": total, "source": contracts.SHEET} for name, total in contracts.plan_limits(model, _years(model))]
    water = {d.get("reservoir") for p in registry_plants(model) for d in (p.get("hydro") or {}).get("dams") or []}
    storages = [{"name": str(r.get("name")), "unit": paths.WATER_UNIT if s == "stores" and r.get("name") in water else "MWh", "source": s} for s in ("storage_units", "stores") for r in model.get(s) or []]
    return {paths.LIMIT: limits, paths.STORAGE: storages}


def _years(model: dict[str, Any]) -> list[int | None]:
    """Calendar years of the snapshots; ``[None]`` when they are not dates."""
    try:
        times = parse_snapshot_labels([str(r.get("snapshot")) for r in model.get("snapshots") or []])
    except ValueError:
        return [None]
    return sorted({t.year for t in times if hasattr(t, "year")}) or [None]


def _pollutant_limits(model: dict[str, Any]) -> list[tuple[str, str, float]]:
    """``(name of the limit in a run, pollutant, t per year)``, for the years of the snapshots."""
    if emission_limits is None:
        return []
    try:
        rules = pollutants.read_rules({pollutants.SHEET: model.get(pollutants.SHEET)})
    except ValueError:  # the run names the wrong row
        return []
    years = _years(model) if rules else []
    found = [(emission_limits.budget_name(p.name, y), p.name, pollutants.in_force(p.limits, y or 0)) for p in (rules.pollutants if rules else ()) for y in years]
    return [(name, pollutant, total) for name, pollutant, total in found if total is not None]


def _year(period: int | None) -> str:
    return "" if period is None else f", period {period}"


def edit(
    model: dict[str, Any], settings: paths.Settings, *, kind: str, name: str, rows: list[dict[str, Any]] | None = None,
    method: str | None = None, band: float | str | None = None, unit: str | None = None, price: float | None = None,
    period: int | None = None,
) -> list[dict[str, Any]]:
    """The sheet with one plan written. ``None`` leaves a part as it is; ``"default"`` clears the plan's own method or band.

    ``period`` says which plan of this name: that of an investment period, or ``None`` for the one of a run of one year.
    ``rows`` (``{time, value, price}``) replace the plan's points; ``price`` writes one price into every point.
    The result is read back, so an edit that a run would refuse as unreadable is a 400 here.
    """
    kind, name = kind.strip().lower(), name.strip()
    if kind not in KINDS or not name:
        raise HTTPException(status_code=400, detail=f"A plan needs kind ({' or '.join(KINDS)}) and name.")
    old = _rows(model)
    own = [r for r in old if _is(r, kind, name, period)]
    if rows is not None and not rows:
        raise HTTPException(status_code=400, detail="rows is empty. Delete the plan instead.")
    if not own and not rows:
        raise HTTPException(status_code=400, detail=f"There is no plan '{name}' ({kind}{_year(period)}) yet. Give its rows: [{{time, value, price}}].")
    shared = {c: _stated(own, c) for c in ("unit", "method", "band")}
    for column, value in (("method", method), ("band", band), ("unit", unit)):
        if value is not None:
            shared[column] = None if str(value).strip().lower() in (DEFAULT, "") else value
    new = [
        {"kind": kind, "name": name, "time": r.get("time"), "value": r.get("value"), "price": r.get("price") if price is None else price,
         **{k: v for k, v in shared.items() if v is not None}, **({} if period is None else {"period": period})}
        for r in (own if rows is None else rows)
    ]
    paths.read_paths({paths.SHEET: new}, settings=settings, period=period)
    return [r for r in old if not _is(r, kind, name, period)] + new


def apply_rows(
    model: dict[str, Any], settings: paths.Settings, rows: list[dict[str, Any]], names: list[str] | None = None, period: int | None = None,
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """``(sheet, plans written)``: the plans in ``rows`` (made by an MT run), all or those in ``names``. A plan already in the
    sheet gets the new points and keeps its own method and band; other plans stay. A storage plan made with SDDP that states no method of its own gets the
    method ``cuts``, and loses it when the new plan was made without. ``period``: the investment period of that run."""
    made: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        made.setdefault((r["kind"], r["name"]), []).append(r)
    unknown = sorted(set(names or []) - {name for _, name in made})
    if unknown:
        raise HTTPException(status_code=400, detail=f"This run made no plan for {', '.join(unknown)}. It has: {', '.join(n for _, n in made) or 'none'}.")
    written = [key for key in made if names is None or key[1] in names]
    sheet = _rows(model)
    for kind, name in written:
        points = made[kind, name]
        own, new = _stated([r for r in sheet if _is(r, kind, name, period)], "method"), points[0].get("method")
        sheet = edit({paths.SHEET: sheet}, settings, kind=kind, name=name, rows=points, unit=points[0]["unit"], period=period,
                     method=new or DEFAULT if own in (None, paths.CUTS) else None)
    return sheet, written


def apply_cuts(
    model: dict[str, Any], sheet: list[dict[str, Any]], cuts: list[dict[str, Any]] | None, rows: list[dict[str, Any]], written: list[tuple[str, str]],
    period: int | None = None,
) -> list[dict[str, Any]]:
    """The sheet ``RAGNAROK_WaterCuts`` that goes with the plans ``sheet`` after :func:`apply_rows`.

    Args:
        model: the workbook before.
        sheet: the plans after.
        cuts: the cuts of the MT run; ``None`` when it was made without SDDP.
        rows: every plan of that run.
        written: the plans that were taken over; storages that were not count in the cuts with their level in ``rows``.
        period: the investment period.
    """
    old = [r for r in model.get(water_cuts.SHEET) or [] if isinstance(r, dict)]
    names = [name for kind, name in written if kind == paths.STORAGE]
    if not cuts or not names:
        following = any(r.get("method") == paths.CUTS and paths.period_of(r) == period for r in sheet)
        return old if following else [r for r in old if paths.period_of(r) != period]
    stamp = {} if period is None else {"period": period}
    return [r for r in old if paths.period_of(r) != period] + [{**r, **stamp} for r in water_cuts.only(cuts, rows, names)]


def remove(model: dict[str, Any], *, kind: str, name: str, period: int | None = None) -> list[dict[str, Any]]:
    """The sheet without one plan (404 when there is none)."""
    old = _rows(model)
    out = [r for r in old if not _is(r, kind.strip().lower(), name.strip(), period)]
    if len(out) == len(old):
        raise HTTPException(status_code=404, detail=f"There is no plan '{name}' ({kind}{_year(period)}).")
    return out
