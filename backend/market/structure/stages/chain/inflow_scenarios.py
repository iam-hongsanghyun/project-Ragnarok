r"""The inflow scenarios of MT (setting ``inflowScenarios``): how they are stated, and the model of each one.

Sheet ``RAGNAROK_InflowScenarios``, one row per scenario:

=============== ======================================================================================================
``name``        any text without ``:``
``probability`` a weight >= 0; they are divided by their sum. Blank in every row = all equal. 0 = the scenario is left out
``source``      ``model``: the inflow of the model. ``year``: the inflow of another calendar year of the same sheets. ``series``: columns of
                ``RAGNAROK_InflowSeries``. Blank = ``model``
``year``        for ``year``: the year from which the run window starts
``factor``      the inflow is multiplied by it (>= 0). Blank = 1
=============== ======================================================================================================

``RAGNAROK_InflowSeries`` has one row per snapshot and a column ``<scenario>:<asset>`` for each asset with an inflow of its own in a scenario, in the unit
the model has it in: MW for a storage unit, thousand m3 per hour for the inflow generator of a dam. An asset without a column keeps the model's inflow.

What counts as natural inflow: the ``inflow`` of storage units whose inflow is positive in sum (the driving of an electric-vehicle fleet is a
negative one), and the inflow generators of hydro cascades. Run-of-river plants without storage (``p_max_pu``) are not changed.

Algorithm:
    $$ i_{a,k}(t) = f_k \cdot \begin{cases} i_a(t) & \text{model} \\ i_a(t + (Y_k - Y_0)\ \text{years}) & \text{year} \\ \text{column}\ k{:}a & \text{series} \end{cases} $$
    ASCII: inflow[a,k,t] = f[k] * (inflow[a,t] | inflow[a, same day of year Y[k]] | the column "k:a")
    :math:`i`: inflow (MW or thousand m3/h), :math:`f`: factor, :math:`Y_0`: calendar year in which the run window starts. 29 February is read from
    28 February in a year that has none.

When MT is made again during ST (``mtUpdate``), the inflow up to the end of the coming window is the model's, because ST sees it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.market.structure.stages.chain import periods
from backend.market.structure.stages.chain.paths import end_instants

registry_plants = use("composites.registry_plants")
INFLOW_SERIES_SHEET = use("plants_generation.INFLOW_SERIES_SHEET")
TYPE_ID = use("plants_generation.TYPE_ID")
WATER_BUS_UNIT = use("plants_generation.WATER_BUS_UNIT")
parse_snapshot_labels = use("network_engine.parse_snapshot_labels")
run_times = use("network_engine.run_times")

SHEET = "RAGNAROK_InflowScenarios"
SERIES = "RAGNAROK_InflowSeries"
SEPARATOR = ":"
SOURCES = ("model", "year", "series")
UNIT_SERIES = "storage_units-inflow"
#: ``sameAs`` of a scenario whose inflow is the model's own.
MODEL = ""


@dataclass(frozen=True)
class Scenario:
    """One row of the sheet. ``probability`` is the share after the division by the sum."""

    name: str
    probability: float
    source: str = "model"
    factor: float = 1.0
    year: int | None = None


@dataclass(frozen=True)
class Asset:
    """Something with natural inflow. ``static``: its inflow where the series sheet has no column."""

    name: str
    sheet: str  # series sheet
    static: float
    unit: str


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Inflow scenarios: {detail}")


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def _number(raw: Any, where: str) -> float:
    try:
        value = math.nan if isinstance(raw, bool) else float(raw)
    except (TypeError, ValueError):
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise _bad(f"{where} must be a number of at least 0, got {raw!r}.")
    return value


def stated(model: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of the sheet that say something."""
    return [r for r in model.get(SHEET) or [] if isinstance(r, dict) and not all(_blank(v) for v in r.values())]


def read(model: dict[str, Any]) -> list[Scenario]:
    """The scenarios that count, with probabilities that add up to 1. A row that cannot be read is a 400."""
    rows, out, names = stated(model), [], set()
    if not rows:
        raise _bad(f"the setting inflowScenarios is on, but no scenario is stated (sheet {SHEET}). Add one, or switch it off.")
    blank = [_blank(r.get("probability")) for r in rows]
    if any(blank) and not all(blank):
        raise _bad(f"give every scenario a probability, or none of them (all equal then). Enter it in the column probability of the sheet {SHEET}.")
    for i, r in enumerate(rows, start=1):
        name = "" if _blank(r.get("name")) else str(r["name"]).strip()
        if not name or SEPARATOR in name:
            raise _bad(f"row {i}: a name without '{SEPARATOR}' is needed, got {r.get('name')!r}. Enter it in the column name of the sheet {SHEET}.")
        if name in names:
            raise _bad(f"the name '{name}' is used twice.")
        names.add(name)
        source = "model" if _blank(r.get("source")) else str(r["source"]).strip().lower()
        if source not in SOURCES:
            raise _bad(f"'{name}': source must be one of {', '.join(SOURCES)}, got {r['source']!r}.")
        year = None
        if source == "year":
            if _blank(r.get("year")):
                raise _bad(f"'{name}': source year needs the year. Enter it in the column year of the sheet {SHEET}.")
            value = _number(r["year"], f"'{name}': year")
            if value != int(value):
                raise _bad(f"'{name}': year must be a whole number, got {r['year']!r}.")
            year = int(value)
        out.append(Scenario(
            name=name, source=source, year=year, factor=1.0 if _blank(r.get("factor")) else _number(r["factor"], f"'{name}': factor"),
            probability=1.0 if blank[0] else _number(r["probability"], f"'{name}': probability"),
        ))
    total = math.fsum(s.probability for s in out)
    if total <= 0:
        raise _bad("at least one probability must be above 0.")
    unknown = sorted({c.split(SEPARATOR, 1)[0] for c in _columns(model)} - names)
    if unknown:
        raise _bad(f"{SERIES} has columns of {', '.join(map(repr, unknown))}, which {SHEET} does not state. Columns are named <scenario>{SEPARATOR}<asset>.")
    return [Scenario(s.name, s.probability / total, s.source, s.factor, s.year) for s in out if s.probability > 0]


def _columns(model: dict[str, Any]) -> list[str]:
    """The inflow columns of ``RAGNAROK_InflowSeries``."""
    return [c for c in dict.fromkeys(c for r in model.get(SERIES) or [] for c in r) if c not in ("snapshot", "period")]


def _dams(model: dict[str, Any]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """``(spec row by dam name, dams as built)`` of each cascade."""
    return [
        ({str(d.get("name")): d for d in (p.get("spec") or {}).get("dams") or [] if isinstance(d, dict)}, (p.get("hydro") or {}).get("dams") or [])
        for p in registry_plants(model) if p.get("type") == TYPE_ID
    ]


def _float(raw: Any, where: str) -> float:
    """A number of the workbook; a blank cell is 0, as in PyPSA. Anything else is a 400: read as 0 it would be a drought nobody stated."""
    if _blank(raw):
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = math.nan
    if not math.isfinite(value):
        raise _bad(f"{where} must be a number, got {raw!r}.")
    return value


def assets(model: dict[str, Any]) -> dict[str, Asset]:
    """Every storage unit, and every dam of a cascade with an inflow, by the name of its row."""
    out = {str(d["inflow"]): d for _, dams in _dams(model) for d in dams if d.get("inflow")}
    found = {
        name: Asset(name, INFLOW_SERIES_SHEET, _float(r.get("p_set"), f"generators, {name}: p_set"), f"{WATER_BUS_UNIT}/h")
        for r in model.get("generators") or [] if (name := str(r.get("name"))) in out
    }
    return found | {str(r.get("name")): Asset(str(r.get("name")), UNIT_SERIES, _float(r.get("inflow"), f"storage_units, {r.get('name')}: inflow"), "MW") for r in model.get("storage_units") or []}


def _frame(rows: list[dict[str, Any]], columns: list[str], sheet: str) -> pd.DataFrame:
    """Columns of a wide sheet, by instant; blank cells are NaN. A cell with something else than a number is a 400."""
    held = [c for c in columns if any(c in r for r in rows)]
    if not held:
        return pd.DataFrame(index=pd.DatetimeIndex([]))
    frame = pd.DataFrame({c: [r.get(c) for r in rows] for c in held}, index=parse_snapshot_labels([str(r.get("snapshot")) for r in rows]))
    out = frame.apply(pd.to_numeric, errors="coerce")
    for c in held:
        if bad := [(t, v) for t, v, x in zip(frame.index, frame[c], out[c]) if pd.isna(x) and not _blank(v)]:
            raise _bad(f"{sheet}, column '{c}': {bad[0][1]!r} at {bad[0][0]} is not a number" + (f" ({len(bad)} such cells)" if len(bad) > 1 else "") + ".")
    return out


class Inflows:
    """The inflow of every asset in the run window, in the model and in each scenario.

    Args:
        model: a workbook of one year, with all its snapshots.
        run: the snapshots of the run window.
        seen_to: before this instant every scenario has the model's inflow.
    """

    def __init__(self, model: dict[str, Any], run: pd.DatetimeIndex, seen_to: pd.Timestamp | None = None) -> None:
        self.model, self.run, self.seen_to = model, run, seen_to
        self.assets = assets(model)
        self.sheets = {
            sheet: _frame(model.get(sheet) or [], [a.name for a in self.assets.values() if a.sheet == sheet], sheet) for sheet in (UNIT_SERIES, INFLOW_SERIES_SHEET)
        }
        self.own = _frame(model.get(SERIES) or [], _columns(model), SERIES)
        self.natural = [a.name for a in self.assets.values() if a.sheet == INFLOW_SERIES_SHEET or self._sum(a) > 0]
        named = [c.split(SEPARATOR, 1)[1] for c in _columns(model)]
        gone = sorted(set(named) - self.assets.keys())
        if gone:
            raise _bad(f"{SERIES}: no storage unit or dam inflow is named {', '.join(gone)}. The model has: {', '.join(self.assets) or 'none'}.")
        self.names = list(dict.fromkeys([*self.natural, *named]))
        if not self.names:
            raise _bad("the model has no storage with natural inflow.")
        self.base = pd.DataFrame({name: self._at(self.assets[name], run) for name in self.names}, index=run)

    def _sum(self, asset: Asset) -> float:
        held = self.sheets[asset.sheet]
        return float(held[asset.name].sum()) if asset.name in held else asset.static

    def _at(self, asset: Asset, times: pd.DatetimeIndex) -> np.ndarray:
        held = self.sheets[asset.sheet]
        return held[asset.name].reindex(times).to_numpy(dtype=float) if asset.name in held else np.full(len(times), asset.static)

    def of(self, s: Scenario) -> pd.DataFrame:
        """Inflow of scenario ``s`` by asset, on the snapshots of the run window."""
        out = self.base.copy()
        if s.source == "year":
            times = self.run + pd.DateOffset(years=int(s.year or 0) - self.run[0].year)
            for name in self.natural:
                held = self.sheets[self.assets[name].sheet]
                if name in held and (missing := int((~times.isin(held.index)).sum())):
                    raise _bad(f"'{s.name}': the model has no inflow of {name} for {missing} of {len(times)} snapshots from {times[0]} on. Years in the model: "
                               f"{', '.join(map(str, sorted(set(held.index.year))))}.")
                out[name] = self._at(self.assets[name], times)
        elif s.source == "series":
            columns = {c.split(SEPARATOR, 1)[1]: c for c in _columns(self.model) if c.split(SEPARATOR, 1)[0] == s.name}
            if not columns:
                raise _bad(f"'{s.name}' has no series yet. Give it columns {', '.join(f'{s.name}{SEPARATOR}{n}' for n in self.natural or self.names)} in the sheet {SERIES}.")
            for name, column in columns.items():
                values = self.own[column].reindex(self.run).to_numpy(dtype=float)
                if missing := int(np.isnan(values).sum()):
                    raise _bad(f"{SERIES}: column '{column}' has no number for {missing} of the {len(values)} snapshots of the run.")
                out[name] = values
        out = out * s.factor
        if self.seen_to is not None:
            seen = out.index < self.seen_to
            out.loc[seen] = self.base.loc[seen]
        return out


def resolve(
    model: dict[str, Any], run: pd.DatetimeIndex, blocks: pd.DatetimeIndex, seen_to: pd.Timestamp | None = None,
) -> tuple[list[dict[str, Any]], dict[str, pd.DataFrame]]:
    """What the MT run solves: ``([{name, probability, sameAs}], {scenario: inflow on its snapshots})``.

    ``sameAs``: the scenario before it with the same inflow (:data:`MODEL` = the model's own), which is not solved twice; ``None`` = it is solved.

    Args:
        model: the workbook before MT's time steps.
        run: snapshots of the run window.
        blocks: snapshots of the MT run; each gets the mean of the hours from it to the next one.
        seen_to: see :class:`Inflows`.
    """
    inflows = Inflows(model, run, seen_to)
    seen: list[tuple[str, pd.DataFrame]] = [(MODEL, inflows.base)]
    listed, frames = [], {}
    for s in read(model):
        frame = inflows.of(s)
        same = next((name for name, other in seen if np.array_equal(other.to_numpy(), frame.to_numpy(), equal_nan=True)), None)
        listed.append({"name": s.name, "probability": s.probability, "sameAs": same})
        if same is None:
            seen.append((s.name, frame))
            frames[s.name] = frame.groupby(blocks[blocks.searchsorted(frame.index, side="right") - 1]).mean(skipna=False)
    return listed, frames


def to_rows(frames: dict[str, pd.DataFrame], labels: list[str]) -> list[dict[str, Any]]:
    """The inflow of the solved scenarios as rows of ``RAGNAROK_InflowSeries``. ``labels``: the snapshots of the MT run."""
    wide = {f"{k}{SEPARATOR}{name}": frame[name].tolist() for k, frame in frames.items() for name in frame.columns}
    return [{"snapshot": label, **{c: None if math.isnan(v[i]) else v[i] for c, v in wide.items()}} for i, label in enumerate(labels)] if wide else []


def model_of(model: dict[str, Any], name: str) -> dict[str, Any]:
    """The MT model with the inflow of scenario ``name``, read from its columns of ``RAGNAROK_InflowSeries``.

    More water than the model expects must be able to leave: the inflow generator of a dam, and a spillway and a river without a limit of their own,
    get as much more capacity as the highest inflow above them is higher.
    """
    prefix, rows = f"{name}{SEPARATOR}", model[SERIES]
    known, out = assets(model), {k: v for k, v in model.items() if k not in (SHEET, SERIES)}
    columns = {c[len(prefix):]: c for c in _columns(model) if c.startswith(prefix)}
    values = {asset: [r.get(c) for r in rows] for asset, c in columns.items()}
    instants = parse_snapshot_labels([str(r["snapshot"]) for r in rows])
    for sheet in (UNIT_SERIES, INFLOW_SERIES_SHEET):
        mine = [a for a in values if known[a].sheet == sheet]
        if not mine:
            continue
        old = out.get(sheet) or []
        held = dict(zip(parse_snapshot_labels([str(r.get("snapshot")) for r in old]), old, strict=True)) if old else {}
        out[sheet] = [{**held.get(t, {}), "snapshot": r["snapshot"], **{a: values[a][i] for a in mine}} for i, (t, r) in enumerate(zip(instants, rows, strict=True))]
    peaks = {a: max((_float(v, f"{SERIES}, {prefix}{a}") for v in values[a]), default=0.0) for a in values if known[a].sheet == INFLOW_SERIES_SHEET}
    return _room(out, peaks) if peaks else out


def _room(model: dict[str, Any], peaks: dict[str, float]) -> dict[str, Any]:
    """``peaks``: highest inflow of each inflow generator (thousand m3/h)."""
    sinks = {str((p.get("hydro") or {}).get("outflow")) for p in registry_plants(model) if p.get("type") == TYPE_ID}
    inflows = {*peaks, *sinks, *(str(d.get("inflow")) for _, dams in _dams(model) for d in dams)}
    size = {str(r.get("name")): _float(r.get("p_nom"), f"generators, {r.get('name')}: p_nom") for r in model.get("generators") or [] if str(r.get("name")) in inflows}
    larger: dict[str, float] = {}  # added capacity by row name
    rivers: set[str] = set()
    for spec, dams in _dams(model):
        more: dict[str, float] = {}

        def extra(d: dict[str, Any], dams: list[dict[str, Any]] = dams, more: dict[str, float] = more) -> float:
            """How much more water can reach dam ``d`` in an hour than the model expects."""
            if d["name"] not in more:
                own = max(0.0, peaks.get(str(d.get("inflow")), 0.0) - size.get(str(d.get("inflow")), 0.0))
                more[d["name"]] = own + sum(extra(u) for u in dams if u.get("downstream") == d["name"])
            return more[d["name"]]

        for d in dams:
            row = spec.get(str(d["name"])) or {}
            if _blank(row.get("maxSpillM3s")):
                larger[str(d["spill"])] = extra(d)
            if _blank(row.get("maxReleaseM3s")):
                larger[str(d["river"])] = extra(d)
                rivers.add(str(d["river"]))
    total = sum(max(0.0, peak - size.get(name, 0.0)) for name, peak in peaks.items())

    def link(r: dict[str, Any]) -> dict[str, Any]:
        add, where = larger.get(str(r.get("name")), 0.0), f"links, {r.get('name')}"
        if not add:
            return r
        old, least = _float(r.get("p_nom"), f"{where}: p_nom"), _float(r.get("p_min_pu"), f"{where}: p_min_pu")
        keep = {"p_min_pu": least * old / (old + add)} if str(r.get("name")) in rivers and least else {}
        return {**r, "p_nom": old + add, **keep}  # the smallest release stays the same amount of water

    def generator(r: dict[str, Any]) -> dict[str, Any]:
        name = str(r.get("name"))
        if name in peaks:
            return {**r, "p_nom": max(size[name], peaks[name])}
        return {**r, "p_nom": size[name] + total} if name in sinks and total else r

    return {**model, "links": [link(r) for r in model.get("links") or []], "generators": [generator(r) for r in model.get("generators") or []]}


# ── before the run ───────────────────────────────────────────────────────────


def _year_models(model: dict[str, Any], options: dict[str, Any]) -> list[tuple[int | None, dict[str, Any], pd.DatetimeIndex]]:
    """``(period, model, snapshots of the run)`` for each year MT solves; one with period ``None`` without a pathway."""
    found = periods.of(options)
    if not found:
        return [(None, model, run_times(model, options))]
    sheets = ("snapshots", UNIT_SERIES, INFLOW_SERIES_SHEET, SERIES)
    years = [(p.period, {**model, **{s: periods.rows_of(model.get(s) or [], p.period) for s in sheets}}) for p in found]
    return [(p, one, run_times(one, {})) for p, one in years]


def check(model: dict[str, Any], options: dict[str, Any]) -> None:
    """A 400 when a scenario cannot be made for the run window, before anything is solved."""
    for period, one, run in _year_models(model, options):
        found, inflows = read(one), Inflows(one, run)
        for s in found:
            try:
                inflows.of(s)
            except HTTPException as exc:
                raise exc if period is None else HTTPException(status_code=400, detail=f"{exc.detail} (investment period {period})") from None


def about(model: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """The scenarios as stated, what a run would refuse, and how much water each has in the run window.

    ``inflow``: ``[{name, period, unit, model, scenarios: {name: amount}}]`` in MWh or thousand m3, for each investment period (``None`` without a
    pathway). ``years``: calendar years the model has inflow for in every period, which could be a scenario of this run window.
    """
    out: dict[str, Any] = {"rows": stated(model), "sources": list(SOURCES), "used": [], "problem": None, "inflow": [], "years": [], "columns": _columns(model), "leftover": leftover(model),
                           "assets": []}
    try:
        parts = [(period, Inflows(one, run)) for period, one, run in _year_models(model, options)]
        first = parts[0][1]
        out["assets"] = [{"name": n, "unit": first.assets[n].unit} for n in first.names]

        def amount(inflows: Inflows, frame: pd.DataFrame, name: str) -> float:
            hours = np.asarray((end_instants(inflows.run) - inflows.run) / pd.Timedelta(hours=1), dtype=float)
            return float(np.nansum(frame[name].to_numpy(dtype=float) * hours))

        for year in sorted({int(y) for sheet in first.sheets.values() for y in sheet.index.year}):
            try:
                for _, inflows in parts:
                    inflows.of(Scenario("", 1.0, "year", year=year))
                out["years"].append(year)
            except HTTPException:
                continue
        out["inflow"] = [{"name": n, "period": period, "unit": "MWh" if inflows.assets[n].sheet == UNIT_SERIES else WATER_BUS_UNIT,
                           "model": amount(inflows, inflows.base, n), "scenarios": {}} for period, inflows in parts for n in inflows.names]
        if out["rows"]:
            for s in read(model):
                out["used"].append({"name": s.name, "probability": s.probability})
                for period, inflows in parts:
                    try:
                        frame = inflows.of(s)
                    except HTTPException:  # said by the check below
                        continue
                    for r in (r for r in out["inflow"] if r["period"] == period):
                        r["scenarios"][s.name] = amount(inflows, frame, r["name"])
            check(model, options)
    except HTTPException as exc:
        out["problem"] = exc.detail
    except (ValueError, TypeError):
        out["problem"] = "Inflow scenarios: the snapshots must be dates and times."
    return out


def leftover(model: dict[str, Any]) -> list[str]:
    """Scenarios that have columns in ``RAGNAROK_InflowSeries`` and no row."""
    names = {str(r.get("name")).strip() for r in stated(model)}
    return sorted({c.split(SEPARATOR, 1)[0] for c in _columns(model)} - names)


def without_series(model: dict[str, Any], names: list[str]) -> list[dict[str, Any]]:
    """``RAGNAROK_InflowSeries`` without the columns of these scenarios; empty when none is left."""
    gone = {c for c in _columns(model) if c.split(SEPARATOR, 1)[0] in names}
    return [{k: v for k, v in r.items() if k not in gone} for r in model.get(SERIES) or []] if set(_columns(model)) - gone else []


def start_series(model: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """``RAGNAROK_InflowSeries`` with columns for scenario ``name`` that hold the model's inflow, for the user to change. Columns it has stay."""
    labels = [str(r["snapshot"]) for r in model.get("snapshots") or [] if r.get("snapshot") not in (None, "")]
    if len(set(labels)) != len(labels):
        raise _bad(f"the investment periods use the same dates. Write the columns into {SERIES} with a column period.")
    inflows = Inflows(model, pd.DatetimeIndex(parse_snapshot_labels(labels)))
    held = {t: r for t, r in zip(parse_snapshot_labels([str(r.get("snapshot")) for r in model.get(SERIES) or []]), model.get(SERIES) or [], strict=True)} if model.get(SERIES) else {}
    made = to_rows({name: inflows.base[inflows.natural or inflows.names]}, labels)
    return [{**row, **held.get(t, {}), "snapshot": row["snapshot"]} for t, row in zip(inflows.run, made, strict=True)]
