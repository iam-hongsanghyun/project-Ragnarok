r"""The plants of a potential as rows of the model, the record of what was added, and taking it out again.

Algorithm:
    expansion: cost of a plant with its connection, and one copy for each year in which it can be built

    $$ K_k = c_k + r\, d_k, \qquad \sum_{y:\ y \le t < y + n} P_{k,y} \le \bar P_k \quad \forall t $$
    ASCII: K[k] = c[k] + r d[k];  sum of P[k,y] over the copies y that stand in period t <= Pmax[k], for each t

    market simulation: the limit on the total at a bus

    $$ \bar C_{b,c} = S_{b,c} + \sum_k \bar P_k $$
    ASCII: Cmax[b,c] = S[b,c] + sum of Pmax[k]

    :math:`K`: overnight cost (currency/MW); :math:`c`: cost of the plant (currency/MW); :math:`r`: connection cost (currency/MW/km); :math:`d`: mean distance (km);
    :math:`P_{k,y}`: capacity of the copy of year :math:`y` (MW); :math:`\bar P_k`: size of the plant (MW); :math:`n`: life (years); :math:`S`: what stands already (MW).

The limit over the years is held by :mod:`.hooks` from the record, because ``p_nom_max`` holds for each copy alone.
"""
from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import numpy as np

from .plan import EXISTING, EXPANSION, MARKET, Model, Plan, Result, Terms, labels_and_weights, number, text
from .potential import PotentialError

#: One row for each plant, project and limit that Siting added.
RECORD = "RAGNAROK_SitingPotential"
GENERATORS, SERIES = "generators", "generators-p_max_pu"
PROJECTS, LIMITS = "RAGNAROK_SimProjects", "RAGNAROK_SimBuildLimits"
SOURCE = "Siting potential"
#: Names a column with the snapshots can have (as :mod:`backend.pypsa.network.components` reads them).
LABELS = ("snapshot", "datetime", "name", "index", "timestep")


def rows(model: Model) -> list[dict[str, Any]]:
    """The record of the model."""
    return [r for r in model.get(RECORD) or [] if text(r.get("application"))]


def _there(model: Model) -> dict[str, set[str]]:
    return {GENERATORS: {text(r.get("name")) for r in model.get(GENERATORS) or []}, PROJECTS: {text(r.get("project")) for r in model.get(PROJECTS) or []}}


def applied(model: Model) -> list[dict[str, Any]]:
    """What was added from potentials and is still in the model, one entry for each time it was added."""
    there, out = _there(model), {}
    for r in rows(model):
        sheet, key = text(r.get("sheet")), text(r["application"])
        if sheet not in there or text(r.get("name")) not in there[sheet]:
            continue
        one = out.setdefault(key, {"application": key, "potential": text(r.get("potential")), "name": text(r.get("potential_name")), "fingerprint": text(r.get("fingerprint")),
                                   "way": text(r.get("way")), "addedAt": text(r.get("added_at")), "rows": 0, "mw": 0.0, "pieces": set()})
        one["rows"] += 1
        if (piece := text(r.get("piece"))) not in one["pieces"]:
            one["pieces"].add(piece)
            one["mw"] += number(r.get("mw"))
    return [{**one, "pieces": len(one["pieces"])} for one in out.values()]


def same(model: Model, potential: str, mark: str) -> list[dict[str, Any]]:
    """The entries of :func:`applied` that come from this potential: the same upload, or another one with the same places."""
    return [a for a in applied(model) if a["fingerprint"] == mark or (potential and a["potential"] == potential)]


def _names(out: Result, plan: Plan, model: Model) -> list[str]:
    """A name for each plant that nothing in the model has; ``siting_`` marks them in the results."""
    there = _there(model)
    taken = there[GENERATORS] | there[PROJECTS]
    years = [f"_{y}" for y in plan.entry.years] if plan.entry.way == EXPANSION and plan.entry.years else [""]
    names = []
    for p in out.pieces:
        base = "_".join(x.replace(" ", "_") for x in ("siting", p.carrier, p.bus, p.klass, str(p.number)) if x)
        name, i = base, 2
        while any(name + y in taken for y in years):
            name, i = f"{base}_{i}", i + 1
        taken |= {name + y for y in years}
        names.append(name)
    return names


def _set(row: dict[str, Any], **cells: Any) -> dict[str, Any]:
    """The row with the cells that are stated."""
    return row | {k: v for k, v in cells.items() if v is not None and v != ""}


def _round(x: float) -> float:
    """Eleven digits: hides the rounding of sums and changes nothing a user stated."""
    return float(f"{x:.11g}")


def build(out: Result, plan: Plan, model: Model, *, discount_rate: float | None, potential: str = "", name: str = "") -> dict[str, Any]:
    """The rows a result would add.

    Returns:
        ``generators`` / ``projects`` / ``limits`` rows, ``series`` (name -> availability by snapshot), ``record`` rows, ``carriers`` to add and ``notes``. Needs a result without ``missing``.
    """
    way, entry = plan.entry.way, plan.entry
    names, hourly, labels = _names(out, plan, model), out.series(), labels_and_weights(model)[0]
    known = {text(r.get("name")) for r in model.get("carriers") or []}
    made: dict[str, Any] = {"generators": [], "projects": [], "limits": [], "series": {}, "record": [], "notes": [],
                            "carriers": [{"name": c} for c in dict.fromkeys(p.carrier for p in out.pieces) if c not in known]}
    stamp = {"application": f"sa_{uuid.uuid4().hex[:10]}", "potential": potential, "potential_name": name, "fingerprint": out.fingerprint, "way": way,
             "added_at": datetime.now(UTC).isoformat(timespec="seconds")}
    totals: dict[tuple[str, str], float] = defaultdict(float)
    for k, (p, own) in enumerate(zip(out.pieces, names)):
        t, mw, km = entry.terms.get(p.carrier, Terms()), _round(p.mw), p.mean("km") or 0.0
        connection, cost, a = (entry.connectionCostPerMwKm or 0.0) * km, p.mean("cost") or 0.0, _round(p.mean("availability") or 0.0)
        moves = hourly is not None and bool(labels) and np.isfinite(hourly[:, k]).all()
        by_time = [round(float(x), 6) for x in hourly[:, k]] if moves else None
        note = {**stamp, "bus": p.bus, "carrier": p.carrier, "class": p.klass, "piece": own, "mw": mw}
        if way == MARKET:
            row = _set({"project": own, "carrier": p.carrier, "bus": p.bus, "max_mw": mw, "capex": _round(cost), "connection_cost": _round(connection), "fixed_cost": t.fixedCost,
                        "variable_cost": t.marginalCost}, actor=t.owner, lead_years=t.leadYears, life_years=t.lifetime, finance=t.finance, building_years=t.buildingYears,
                       debt_energy=t.debtEnergy, co2=t.co2, priority=t.priority, **({"availability_like": own} if moves else {"availability": a}))
            made["projects"].append(row)
            made["record"].append({**note, "sheet": PROJECTS, "name": own})
            totals[p.bus, p.carrier] += mw
            if by_time:
                made["series"][own] = by_time
            continue
        base = _set({"name": own, "bus": p.bus, "carrier": p.carrier}, marginal_cost=t.marginalCost, owner=t.owner if way == EXISTING else None, **({} if moves else {"p_max_pu": a}))
        for year in entry.years if way == EXPANSION and entry.years else [None]:
            title = own if year is None else f"{own}_{year}"
            row = base | {"name": title}
            if way == EXISTING:
                row["p_nom"] = mw
                row = _set(row | {"p_nom_extendable": False}, lifetime=t.lifetime)
            else:
                row |= {"p_nom": 0.0, "p_nom_extendable": True, "p_nom_max": mw, "overnight_cost": _round(cost + connection), "discount_rate": discount_rate}
                row = _set(row, lifetime=t.lifetime, build_year=year, fom_cost=t.fixedCost, p_nom_mod=mw if plan.cut.wholeUnits else None)
            made["generators"].append(row)
            made["record"].append({**note, "sheet": GENERATORS, "name": title, "year": year})
            if by_time:
                made["series"][title] = by_time
    for (bus, carrier), mw in totals.items():
        made["limits"].append({"kind": "total", "applies_to": carrier, "bus": bus, "mw": _round(mw), "stands": _round(out.standing.get((bus, carrier), 0.0))})
        made["record"].append({**stamp, "sheet": LIMITS, "name": f"{carrier}@{bus}", "bus": bus, "carrier": carrier, "mw": _round(mw)})
    return made


def _limit_at(model: Model, bus: str, carrier: str) -> int | None:
    """Position of the row that limits the total of a carrier at a bus in every year."""
    return next((i for i, r in enumerate(model.get(LIMITS) or []) if (text(r.get("kind")), text(r.get("applies_to")), text(r.get("bus"))) == ("total", carrier, bus)
                 and not text(r.get("from_year")) and not text(r.get("to_year"))), None)


def _own_limits(model: Model) -> dict[str, float]:
    """``carrier@bus`` -> MW that Siting added to the limit there."""
    out: dict[str, float] = defaultdict(float)
    for r in rows(model):
        if text(r.get("sheet")) == LIMITS:
            out[text(r.get("name"))] += number(r.get("mw"))
    return out


def _with_columns(model: Model, series: dict[str, list[float]]) -> list[dict[str, Any]]:
    """The sheet of availabilities with more columns. Every snapshot of the model gets a row (other plants stay blank in a new one), and rows at other times stay behind them.

    Rows match by snapshot, and by investment period where the model has them. A sheet without periods counts for each of them.
    """
    snapshots, rows_before = [r for r in model["snapshots"] if text(r.get("snapshot"))], model.get(SERIES) or []
    periods = any(text(r.get("period")) for r in snapshots)
    label = next((c for c in LABELS if any(c in r for r in rows_before[:1])), "snapshot")

    def when(r: dict[str, Any], column: str) -> str:
        return text(r.get(column)).replace("T", " ")

    def period(r: dict[str, Any]) -> str:
        return text(r.get("period")).removesuffix(".0") if periods else ""

    old = {(period(r), when(r, label)): r for r in rows_before}
    used, out = set(), []
    for i, s in enumerate(snapshots):
        at = next((k for k in ((period(s), when(s, "snapshot")), ("", when(s, "snapshot"))) if k in old), None)
        used.add(at)
        before = {k: v for k, v in old.get(at, {}).items() if k not in (label, "period")}
        out.append({"snapshot": s["snapshot"], **({"period": s["period"]} if periods else {}), **before, **{n: values[i] for n, values in series.items()}})
    return out + [{"snapshot": r.get(label), **{k: v for k, v in r.items() if k != label}} for k, r in old.items() if k not in used]


def add(model: Model, made: dict[str, Any]) -> tuple[Model, list[str]]:
    """The model with the rows of :func:`build`, and what was not done as a user could expect. The model given is not changed."""
    out, notes = dict(model), []
    for sheet, new in (("carriers", made["carriers"]), (GENERATORS, made["generators"]), (PROJECTS, made["projects"])):
        if new:
            out[sheet] = [*(model.get(sheet) or []), *new]
    if made["series"]:
        out[SERIES] = _with_columns(model, made["series"])
    record, own = list(made["record"]), _own_limits(model)
    for x in made["limits"]:
        at, name = _limit_at(out, x["bus"], x["applies_to"]), f"{x['applies_to']}@{x['bus']}"
        limits = list(out.get(LIMITS) or [])
        if at is None:
            out[LIMITS] = [*limits, {"kind": "total", "applies_to": x["applies_to"], "bus": x["bus"], "mw": _round(x["mw"] + x["stands"]), "source": SOURCE}]
        elif name in own:
            limits[at] = {**limits[at], "mw": _round(number(limits[at].get("mw")) + x["mw"])}
            out[LIMITS] = limits
        else:
            notes.append(f"{LIMITS} has its own total for {name} ({number(limits[at].get('mw')):g} MW); it stays as it is.")
            record = [r for r in record if not (r["sheet"] == LIMITS and r["name"] == name)]
    out[RECORD] = [*(model.get(RECORD) or []), *({k: v for k, v in r.items() if v not in (None, "")} for r in record)]
    return out, notes


def remove(model: Model, applications: list[str]) -> tuple[Model, dict[str, int]]:
    """The model without what was added under these applications, and how many rows went from each sheet.

    Raises:
        PotentialError: the model has no such application.
    """
    gone = [r for r in rows(model) if text(r["application"]) in applications]
    if lost := set(applications) - {text(r["application"]) for r in gone}:
        raise PotentialError(f"The model has nothing from {', '.join(sorted(lost))}.")
    out, count = dict(model), {}
    names = {s: {text(r.get("name")) for r in gone if text(r.get("sheet")) == s} for s in (GENERATORS, PROJECTS)}
    for sheet, column in ((GENERATORS, "name"), (PROJECTS, "project")):
        old = model.get(sheet) or []
        new = [r for r in old if text(r.get(column)) not in names[sheet]]
        if len(new) < len(old):
            out[sheet], count[sheet] = new, len(old) - len(new)
    every = names[GENERATORS] | names[PROJECTS]
    for sheet in [s for s in model if s.startswith(f"{GENERATORS}-")]:
        if any(every & r.keys() for r in model[sheet]):
            out[sheet] = [{k: v for k, v in r.items() if k not in every} for r in model[sheet]]
            if not any(k not in (*LABELS, "period") for r in out[sheet] for k in r):
                out[sheet] = []
    out[RECORD] = [r for r in model.get(RECORD) or [] if text(r.get("application")) not in applications]
    left = _own_limits(out)
    for r in gone:
        if text(r.get("sheet")) != LIMITS:
            continue
        at = _limit_at(out, text(r.get("bus")), text(r.get("carrier")))
        if at is None:
            continue
        limits = list(out[LIMITS])
        if text(r.get("name")) in left:
            limits[at] = {**limits[at], "mw": _round(number(limits[at].get("mw")) - number(r.get("mw")))}
        else:
            limits.pop(at)
            count[LIMITS] = count.get(LIMITS, 0) + 1
        out[LIMITS] = limits
    return out, count


def provenance(potential: str, name: str, filename: str, plan: Plan, counts: dict[str, int]) -> dict[str, Any]:
    """The row of ``RAGNAROK_Provenance`` for what was added."""
    return {"kind": "data-import", "database_id": "siting_potential", "country_iso": "", "country_name": name, "filters_json": json.dumps({"potential": potential, "file": filename}),
            "convert_options_json": json.dumps(plan.model_dump(by_alias=True), sort_keys=True), "fetch_timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            "row_counts_json": json.dumps(counts, sort_keys=True)}
