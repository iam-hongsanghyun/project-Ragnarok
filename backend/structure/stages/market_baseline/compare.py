r"""The three ways side by side, year by year, from what their runs did. Every way goes through the same clock, dispatch and ledger; only the decisions differ.

Algorithm:
    $$ S_y = \sum_{g,t} n_t h_t\,q_{g,t}\,c_{g,t} + \sum_{g,t} n_t U_{g,t} + \sum_{g \in old} F_g P_{g,y} + \sum_{p} A_{p,v}\,b_{p,v} + \sum_\ell A_\ell\,e_\ell + V\sum_{b,t} n_t h_t u_{b,t} $$
    $$ \Delta^{foresight}_y = S^{yearly}_y - S^{whole}_y, \qquad \Delta^{actors}_y = S^{actors}_y - S^{yearly}_y $$
    ASCII: S = sum n*h*q*c + sum n*U + sum F*P (old plants) + sum A*b (new plants) + sum A*e (wider lines) + V * sum n*h*u;  foresight = S[yearly] - S[whole];
    actors = S[actors] - S[yearly]

    q: output (MW), h: hours of a row (h), n: days its day stands for (-), c: running cost without any charge of a policy (currency/MWh), U: start and no-load cost (currency),
    F: fom_cost, else retirement_fixed_cost (currency/MW/yr), A: yearly cost (currency/MW/yr) of a project or line, v: year of its decision, b, e: MW, u: load not served (MW), V: its value (currency/MWh).

Payments between actors, taxes, supports and carbon payments are transfers: they change who pays, not what the system costs, so S holds none of them. A new plant
costs the same per MW in every way (cheapest builder, no policy); that an actor pays more for its money shows in its needed price and in what gets built.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.exchange.lookups import Cells
from backend.app.hook_registry.table import use as from_table

from ..market_clock.settings import STAGES
from .assets import PLANTS, opening
from .costs import Cost, fixed_cost, line_cost, lines, project_cost
from .hours import lengths
from .inputs import (
    DEMANDS,
    SITES,
    Settings,
    hours_in_year,
    settings_of,
    shortage_value,
    year_of_series,
)
from .results import Results
from .system import unit_values
from .ways import EXPECTED, OWNER, WAYS

discount_factors = from_table("discounting.discount_factors")
ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
rows_of = from_table("exchange.rows_of")
is_expansion = from_table("build_limits.is_expansion")
line_of = from_table("build_limits.line_of")
LINES = from_table("project_finance.LINES")
PROJECTS = from_table("project_finance.PROJECTS")

#: One number a year: key -> (unit, what it is).
MEASURES = {
    "system_cost": ("currency", "Running, fixed and building cost of the whole system and the value of load not served; no transfers"),
    "running_cost": ("currency", "Fuel and variable cost of every MWh, without carbon payments or other charges of a policy"),
    "commitment_cost": ("currency", "Start and no-load cost"),
    "old_plants_cost": ("currency", "Fixed cost of the plants that were there"),
    "new_plants_cost": ("currency", "Yearly cost of the plants built from projects"),
    "lines_cost": ("currency", "Yearly cost of the lines that were widened"),
    "shortage_cost": ("currency", "Load not served at its stated value"),
    "shortage_mwh": ("MWh", "Load not served"),
    "emissions_t": ("t", "Emissions of all output"),
    "curtailment_mwh": ("MWh", "Output that the carriers of curtailed_carriers could have given and did not"),
    "price": ("currency/MWh", "Market price, weighted by the use at each hour and place"),
    "price_plain": ("currency/MWh", "Market price, the plain mean over the hours and places"),
    "consumer_payments": ("currency", "What the owners of the sites paid less what they received"),
    "demand_mwh": ("MWh", "Use of all sites"),
    "lines_mw": ("MW", "Capacity added to lines"),
}
_PRICES = ("price", "price_plain")
#: What ``system_cost`` adds up where ``system_cost_parts`` does not say it.
SYSTEM_COST = ("running_cost", "commitment_cost", "old_plants_cost", "new_plants_cost", "lines_cost", "shortage_cost")
MEANING = {
    "foresight": ("yearly", "whole", "What it costs not to know the future: the same optimiser and costs, once with only what is known in each year and once with all years"),
    "actors": ("actors", "yearly", "What the cost of money, institutions and separate interests add: the same knowledge, once decided by one planner and once by the actors"),
}
ORDER = ("The effects are switched on in this order: first the missing foresight, then the actors. They act on each other, so in another order each would have another "
         "share. Only their sum, actors less whole, does not depend on the order.")


def _add(into: dict[str, float], key: str, value: float) -> None:
    into[key] = into.get(key, 0.0) + float(value)


def _of_months(run: Results, year: int, settings: Settings, assets: list[Row], span: dict[str, float], notes: list[str]) -> tuple[dict[str, float], dict[str, float], dict[str, str]]:
    """The sums over the hours of a year, generation by carrier, and the carrier of each plant. Each row counts its hours times the days its day stands for."""
    cost, rate, carriers = unit_values(run.sheets, settings, year, assets)
    at = {t: i for i, t in enumerate(cost.index)}
    column = {a: j for j, a in enumerate(cost.columns)}
    unit, emit = cost.to_numpy(), rate.to_numpy()
    storage = {str(r["name"]) for sheet in ("storage_units", "stores") for r in run.sheets.get(sheet) or []}
    curtailed = {c.strip() for c in settings.word("curtailed_carriers").split(",")} if settings.has("curtailed_carriers") else None
    reductions = {str(r["demand"]) for r in run.sheets.get(DEMANDS) or []}
    bus = {str(s["site"]): str(s["bus"]) for s in run.sheets.get(SITES) or []}
    value = shortage_value(run.sheets, year)
    sums, made = {k: 0.0 for k in ("running_cost", "commitment_cost", "shortage_mwh", "shortage_cost", "emissions_t", "demand_mwh", "_pay", "_price", "_price_h")}, {}
    if curtailed is not None:
        sums["curtailment_mwh"] = 0.0
    for frames in run.months(year):
        for name, f in frames.items():
            if len(f) and (gone := set(f["snapshot"]) - set(at)):
                raise ExchangeError(f"{name}: {min(gone)} is not in the snapshots of {year}")
        d = frames["dispatch"]
        if len(d):
            hours = d["snapshot"].map(span).to_numpy(float) * d["days"].to_numpy(float)
            row, mw, names = d["snapshot"].map(at).to_numpy(), d["mw"].to_numpy(float), d["asset"].astype(str)
            sold = names.isin(reductions).to_numpy()
            if lost := set(names[~sold]) - set(column) - {n for n in names if n in storage}:
                raise ExchangeError(f"dispatch: {min(lost)} is no plant of the run")
            known = names.isin(list(column)).to_numpy() & ~sold
            col = names.map(column).to_numpy()
            c = np.zeros(len(d))
            c[known] = unit[row[known], col[known].astype(int)]
            if sold.any():  # a sold reduction is worth what its offer said
                stated = pd.to_numeric(d["cost"], errors="coerce").to_numpy(float) if "cost" in d else np.full(len(d), np.nan)
                if np.isnan(stated[sold]).any():
                    raise ExchangeError(f"dispatch: cost is blank for the sold reduction {names[sold].iloc[0]}")
                c[sold] = stated[sold]
            up = np.maximum(mw, 0)  # charging a store has no running cost of its own
            _add(sums, "running_cost", (hours * up * c).sum())
            e = np.zeros(len(d))
            e[known] = emit[row[known], col[known].astype(int)]
            _add(sums, "emissions_t", (hours * up * e).sum())
            if "commitment_cost" in d:
                _add(sums, "commitment_cost", (pd.to_numeric(d["commitment_cost"], errors="coerce").fillna(0) * d["days"]).sum())
            kind = names.map(carriers)
            plant = known & ~names.isin(storage).to_numpy()
            for carrier, mwh in pd.Series(hours * mw)[plant].groupby(kind[plant].to_numpy()).sum().items():
                _add(made, str(carrier), mwh)
            if curtailed is not None:
                left = np.maximum(d["available_mw"].to_numpy(float) - mw, 0) * hours
                _add(sums, "curtailment_mwh", left[kind.isin(curtailed).to_numpy() & known].sum())
        s = frames["shortage"]
        if len(s) and (load := s[s["what"] == "load"]).size:
            mwh = load["actual"].to_numpy(float) * load["snapshot"].map(span).to_numpy(float) * load["days"].to_numpy(float)
            _add(sums, "shortage_mwh", mwh.sum())
            if mwh.sum() > 0 and value is None:
                raise ExchangeError("RAGNAROK_SimMarket: no row with name 'shortage_value', and load was not served")
            _add(sums, "shortage_cost", mwh.sum() * (value or 0.0))
        _prices(frames, span, bus, sums)
    pay, plain = sums.pop("_pay"), sums.pop("_price")
    hours = sums.pop("_price_h")
    if sums["demand_mwh"] > 0 and hours > 0:
        sums |= {"price": pay / sums["demand_mwh"], "price_plain": plain / hours}
    else:
        notes.append(f"{run.name}, {year}: no use or no price")
    return sums, made, carriers


def _prices(frames: dict[str, pd.DataFrame], span: dict[str, float], bus: dict[str, str], sums: dict[str, float]) -> None:
    p, use = frames["prices"], frames["demand"]
    if not len(p) or not len(use):
        return
    p = p[p["name"].isin(["smp", "zone"])]
    hours = p["snapshot"].map(span).to_numpy(float) * p["days"].to_numpy(float)
    _add(sums, "_price", (p["value"].to_numpy(float) * hours).sum())
    _add(sums, "_price_h", hours.sum())
    mwh = use["mw"].to_numpy(float) * use["snapshot"].map(span).to_numpy(float) * use["days"].to_numpy(float)
    _add(sums, "demand_mwh", mwh.sum())
    zonal = (p["name"] == "zone").any()
    key = list(zip(use["snapshot"], use["site"].astype(str).map(bus))) if zonal else list(use["snapshot"])
    value = dict(zip(zip(p["snapshot"], p["place"].astype(str)) if zonal else p["snapshot"], p["value"].astype(float)))
    if gone := [k for k in key if k not in value]:
        raise ExchangeError(f"prices: no price for {gone[0]}")
    _add(sums, "_pay", (mwh * np.array([value[k] for k in key])).sum())


def _standing(run: Results, year: int, assets: list[Row], carriers: dict[str, str], out: dict[str, float], notes: list[str]) -> dict[str, float]:
    """Yearly cost of what stands, and MW by carrier."""
    capacity: dict[str, float] = {}
    projects = {str(p.row["project"]): p for p in rows_of(run.sheets, PROJECTS)}
    sheets = {(s, str(r.get("name"))) for s in PLANTS for r in run.sheets.get(s) or []}
    wide, blank = lines(run.sheets), []
    for a in assets:
        if a["status"] != "running" or a["component"] not in PLANTS or str(a["asset"]) not in carriers:
            continue
        mw, name = float(a["mw"]), str(a["asset"])
        project = projects.get(str(a.get("project") or "")) or (projects.get(name) if (a["component"], name) not in sheets else None)
        if project is not None:
            _add(capacity, str(project.row["carrier"]), mw)
            online = int(a["online_year"]) if not is_blank(a.get("online_year")) else year
            decided = int(a["decided_year"]) if not is_blank(a.get("decided_year")) else online - project.whole("lead_years")
            cost = _new_cost(run, project, decided)
            _add(out, "new_plants_cost", mw * cost.in_year(year - online))
            continue
        _add(capacity, carriers[name], mw)
        fixed = fixed_cost(run.sheets, str(a["component"]), name)
        if fixed is None:
            blank.append(name)
        else:
            _add(out, "old_plants_cost", mw * fixed)
    if blank:
        notes.append(f"fom_cost is blank for {', '.join(sorted(blank)[:3])}{' and others' if len(blank) > 3 else ''}, so no fixed cost is counted; it hides what closing them saves")
    for name, spec in wide.items():
        added = _added(run, name, assets)
        _add(out, "lines_mw", added)
        _add(out, "lines_cost", added * line_cost(spec, run.sheets, "", year) if added else 0.0)
    return capacity


def _new_cost(run: Results, project: Cells, decided: int) -> Cost:
    found = project_cost(run.sheets, project, decided, "")
    if found is None:
        raise project.stop(f"{project.row['project']} was built, but it can earn nothing, so its yearly cost is not known")
    return found


def _added(run: Results, name: str, assets: list[Row]) -> float:
    """MW in service on top of what the line had when the run began."""
    sheet, stated = line_of(run.sheets, name, LINES)
    now = next((float(a["mw"]) for a in assets if a["asset"] == name and a["component"] == sheet and not is_expansion(a)), None)
    if now is None:
        return 0.0
    first = next((float(a["mw"]) for a in opening(run.sheets) if a["asset"] == name and a["component"] == sheet and not is_expansion(a)), stated)
    return max(now - first, 0.0)


def figures(run: Results, year: int, settings: Settings) -> tuple[dict[str, Any], list[str]]:
    """Every measure of one run in one year. Hours that were not simulated are filled up by scaling, which the notes say."""
    rows = {k: v for k, v in settings.rows.items() if k != "series_year"}  # the days used the clock's setting
    if run.series_year is not None:
        rows["series_year"] = Cells("settings of the run", 1, {"name": "series_year", "value": run.series_year})
    settings = Settings(rows)
    series = year_of_series(run.sheets, settings, year)
    span = dict(zip((str(r["snapshot"]) for r in series["snapshots"]), lengths(series)))
    notes: list[str] = []
    assets = run.assets(year)
    days = run.days(year)
    covered = sum(h * days.get(t[:10], 0.0) for t, h in span.items())
    if covered <= 0:
        raise ExchangeError(f"{run.name}: no day of {year} was simulated")
    scale = hours_in_year(year) / covered
    sums, made, carriers = _of_months(run, year, settings, assets, span, notes)
    if abs(scale - 1) > 1e-6:
        notes.append(f"{run.name}, {year}: the simulated days stand for {covered:g} h; sums over hours are scaled to the {hours_in_year(year):g} h of the year")
        sums = {k: v if k in _PRICES else v * scale for k, v in sums.items()}
        made = {k: v * scale for k, v in made.items()}
    out: dict[str, float] = {"old_plants_cost": 0.0, "new_plants_cost": 0.0, "lines_cost": 0.0, "lines_mw": 0.0, **sums}
    capacity = _standing(run, year, assets, carriers, out, notes)
    paid, owners = run.ledger(year), {str(s["actor"]) for s in run.sheets.get(SITES) or []}
    if len(paid):
        amount = paid["amount"].to_numpy(float) * np.where(paid["daily"], scale, 1.0)
        out["consumer_payments"] = float(amount[paid["payer"].isin(owners).to_numpy()].sum() - amount[paid["receiver"].isin(owners).to_numpy()].sum())
    parts = settings.names("system_cost_parts") or list(SYSTEM_COST)
    for k in parts:
        if k == "system_cost" or MEASURES.get(k, ("",))[0] != "currency":
            raise ExchangeError(f"RAGNAROK_SimBaseline: system_cost_parts names {k!r}; it can hold {', '.join(m for m, (u, _) in MEASURES.items() if u == 'currency' and m != 'system_cost')}")
        if k not in out:
            raise ExchangeError(f"RAGNAROK_SimBaseline: system_cost_parts names {k}, which {run.name} has no figure of in {year}")
    if set(parts) != set(SYSTEM_COST):
        notes.append(f"{run.name}: system_cost is the sum of {', '.join(parts)}, as system_cost_parts states")
    out["system_cost"] = sum(out[k] for k in parts)
    return {**{k: float(out[k]) for k in MEASURES if k in out}, "capacity_mw": capacity, "generation_mwh": made}, notes


def expected_against(run: Results, year: int, happened: dict[str, Any]) -> dict[str, Any] | None:
    """What the investment solve expected of a year against what the days did: the error of its hours, of its foresight, and of what it leaves out."""
    rows = [r for r in run.memory() if r["actor"] == OWNER and r["decision"] == EXPECTED and str(r.get("item")) == str(year)]
    if not rows:
        return None
    e = json.loads(rows[-1]["value"])
    pairs = {k: (e[k], happened[k]) for k in ("running_cost", "shortage_mwh", "emissions_t")}
    pairs["generation_mwh"] = (sum(e["generation_mwh"].values()), sum(happened["generation_mwh"].values()))
    return {k: {"expected": a, "happened": b, "difference": b - a} for k, (a, b) in pairs.items()} | {
        "peak_mw": e["peak_mw"], "peak_solved_mw": e["peak_solved_mw"], "notes": e["notes"]}


def _less(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: a[k] - b[k] for k in MEASURES if k in a and k in b}
    for k in ("capacity_mw", "generation_mwh"):
        out[k] = {c: a[k].get(c, 0.0) - b[k].get(c, 0.0) for c in sorted({*a[k], *b[k]})}
    return out


def total(years: dict[int, dict[str, Any]], rate: float | None) -> dict[str, float]:
    """The sum over the years; prices are left to the years. ``rate``: worth of a later year, else every year counts the same."""
    first, out = min(years), defaultdict(float)
    for y, f in years.items():
        for k in MEASURES:
            if k in f and k not in (*_PRICES, "lines_mw"):
                out[k] += f[k] * (1.0 if rate is None else float(discount_factors(rate, y - first)))
    return dict(out)


def compare(runs: dict[str, Results]) -> dict[str, Any]:
    """The runs side by side.

    Args:
        runs: way (``whole``, ``yearly``, ``actors``) -> its run; two or three of them.

    Returns:
        ``ways`` (years and totals of each), ``differences`` (``foresight``, ``actors``, each with what it means), ``measures`` and ``notes``.
    """
    if unknown := sorted(set(runs) - set(WAYS)):
        raise ExchangeError(f"compare: {unknown[0]!r} is no way; there are {', '.join(WAYS)}")
    if len(runs) < 2:
        raise ExchangeError("compare: name the runs of at least two ways")
    ran = {way: tuple(getattr(r, "stages", STAGES)) for way, r in runs.items()}
    if without := [f"{runs[w].name} ({', '.join(s)})" for w, s in ran.items() if "ST" not in s]:
        raise ExchangeError(f"compare: the comparison is of what the days cost and were paid, so it needs runs with ST. Without ST: {'; '.join(without)}")
    for way, run in runs.items():
        did = getattr(run, "way", way)
        if did != way:
            raise ExchangeError(f"compare: {run.name} is given as {way} ({WAYS[way]}), and its decisions are those of {did} ({WAYS[did]}). Any runs can stand side by side with the comparison of runs")
    years = sorted(set.intersection(*(set(r.years()) for r in runs.values())))
    if not years:
        raise ExchangeError("compare: the runs have no finished year in common")
    notes, ways = [ORDER], {}
    notes += [f"{runs[w].name}: LT did not run, so nobody decided to build or to retire in it" for w, s in ran.items() if "LT" not in s]
    if len(set(ran.values())) > 1:
        notes.append("The runs do not have the same stages, so part of a difference comes from that: " + "; ".join(f"{w} {', '.join(s)}" for w, s in ran.items()))
    for way in (w for w in WAYS if w in runs):
        run = runs[way]
        settings = settings_of(run.sheets)
        by_year, checks = {}, {}
        if way != "actors":
            stated = settings.whole("series_year", 1) if settings.has("series_year") else None
            if stated != run.series_year:
                notes.append(f"{run.name}: the days used the series of {run.series_year or 'each year'}, the investment solve those of {stated or 'each year'}")
        for y in years:
            by_year[y], more = figures(run, y, settings)
            notes += more
            if check := expected_against(run, y, by_year[y]):
                checks[y] = check
        if left := [y for y in run.years() if y not in years]:
            notes.append(f"{run.name}: {', '.join(map(str, left))} left out, because another run has not finished them")
        rate = settings.number("discount_rate", 0) if settings.has("discount_rate") else None
        ways[way] = {"run": run.name, "meaning": WAYS[way], "policy": run.policy, "years": by_year, "total": total(by_year, None),
                     "discounted": None if rate is None else {"rate": rate, **total(by_year, rate)}, "expected": checks}
    notes += _same_ground(runs, ways, years)
    differences = {}
    for name, (one, other, meaning) in MEANING.items():
        if one in ways and other in ways:
            a, b = ways[one], ways[other]
            differences[name] = {
                "of": one, "less": other, "meaning": meaning, "years": {y: _less(a["years"][y], b["years"][y]) for y in years},
                "total": {k: a["total"][k] - b["total"][k] for k in a["total"] if k in b["total"]},
                "discounted": None if a["discounted"] is None or b["discounted"] is None else {
                    k: a["discounted"][k] - b["discounted"][k] for k in a["discounted"] if k != "rate" and k in b["discounted"]}}
    if "yearly" not in runs:
        notes.append("Without the yearly way the difference of actors and whole cannot be split into its two parts")
        differences["both"] = {"of": "actors", "less": "whole", "meaning": "Missing foresight and the actors together",
                               "years": {y: _less(ways["actors"]["years"][y], ways["whole"]["years"][y]) for y in years},
                               "total": {k: v - ways["whole"]["total"][k] for k, v in ways["actors"]["total"].items() if k in ways["whole"]["total"]}, "discounted": None}
    return {"years": years, "ways": ways, "differences": differences, "measures": {k: {"unit": u, "meaning": m} for k, (u, m) in MEASURES.items()},
            "notes": list(dict.fromkeys(notes))}


def _same_ground(runs: dict[str, Results], ways: dict[str, Any], years: list[int]) -> list[str]:
    """What else differs between the runs than who decides."""
    notes, names = [], list(ways)
    for y in years:
        use = {w: ways[w]["years"][y].get("demand_mwh", 0.0) for w in names}
        if max(use.values()) - min(use.values()) > 1e-6 * max(1.0, *use.values()):
            notes.append(f"{y}: the ways do not serve the same use ({', '.join(f'{w} {v:.6g} MWh' for w, v in use.items())}), so part of a difference is demand. "
                         "State demand = run to give all ways the hourly use of one run")
    if len({ways[w]["policy"] for w in names}) > 1:
        notes.append("The runs do not have the same policy: " + ", ".join(f"{w} {ways[w]['policy'] or 'none'}" for w in names))
    but = ("RAGNAROK_SimBaseline", "RAGNAROK_SimBaselinePeriods", "RAGNAROK_Sim_demand", "RAGNAROK_Sim_decisions", "RAGNAROK_SimRules", "RAGNAROK_SimRuleValues")
    return notes + other_sheets({w: runs[w].sheets for w in names}, but)


def other_sheets(sheets: dict[str, Tables], but: tuple[str, ...] = ()) -> list[str]:
    """Which sheets differ from those of the first run."""
    (one, first), *others = sheets.items()
    notes = []
    for name, other in others:
        odd = sorted(k for k in {*first, *other} if k not in but and (first.get(k) or []) != (other.get(k) or []))
        if odd:
            notes.append(f"{one} and {name} do not start from the same sheets: {', '.join(odd[:5])}{' and others' if len(odd) > 5 else ''}")
    return notes
