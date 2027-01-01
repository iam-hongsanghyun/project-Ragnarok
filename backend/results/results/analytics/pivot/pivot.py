"""Pivot table of a stored run: one or more attributes of a component, grouped, filtered and aggregated.

The server twin of the screen's pivot card (``results/results/analytics/logic/pivot.ts``): the same configuration
gives the same numbers. Both sides run the golden cases of ``backend/tests/fixtures/pivot_parity.json``.

A value attribute is one of three kinds, read from the PyPSA schema:

* ``series`` - a per-snapshot output (``p``), read from the stored output sheet ``<list>-<attribute>``;
* ``static`` - a solved value per component (``p_nom_opt``);
* ``input``  - a number of the model row (``p_nom``), or any other column of it.

Algorithm (a ``sum`` over time integrates, so MW becomes MWh):
    $$ V_{g,b} = \\sum_{t \\in b} w_t \\sum_{c \\in g} v_{c,t} $$
    ASCII: V[g,b] = sum over t in b of w_t * sum over c in g of v[c,t]
    with g the group, b the time bucket, c the component, v the value (e.g. MW) and w_t the hours snapshot t
    stands for (``runMeta.snapshotWeights``). ``mean`` / ``max`` / ``min`` / ``count`` use no weights.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from backend.app.hook_registry.table import use

from ..assets.details import Row, carrier_color, hash_color, number_value
from ..assets.metric_options import _order_by_carrier_rows
from ..assets.time_window import TIMEFRAMES, bucket_positions, rows_with_hours, total

AGGREGATES = ("sum", "mean", "max", "min", "count")
#: What a chart type of the card returns: rows over time, rows by hour of day, a share per group, a table of categories, points, ranked values.
CHART_TYPES = ("line", "area", "bar", "daily-profile", "donut", "grouped-bar", "hbar", "scatter", "duration")
FILTER_OPS = ("in", "not in", ">", ">=", "<", "<=", "=", "!=")

_COMPARE: dict[str, Callable[[float, float], bool]] = {
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, "=": lambda a, b: a == b, "!=": lambda a, b: a != b,
}
# Row keys of a series sheet that are the time / identity index, never a component.
_INDEX_KEYS = {"snapshot", "name", "datetime", "timestep", "index", "label", "period", "total"}
_SINGLE = "__v"


@dataclass(frozen=True)
class PivotSpec:
    """One pivot, in the terms of the screen's card."""

    sheet: str
    values: list[str]
    group_by: list[str] = field(default_factory=list)
    filters: list[dict[str, Any]] = field(default_factory=list)
    aggregate: str = "sum"
    chart_type: str = "line"
    timeframe: str = "hourly"
    scatter_y: str | None = None
    start: int = 0
    end: int | None = None  # last snapshot, inclusive; None = the last one


def _text(value: Any) -> str:
    """``String(value)`` of the browser: ``5`` for 5.0 and ``true`` for True, so group names agree."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
        if value == int(value) and abs(value) < 1e21:
            return str(int(value))
        if 1e-6 <= abs(value) < 1e21:
            return format(Decimal(repr(value)), "f")
        mantissa, exponent = repr(value).split("e")
        return f"{mantissa}e{int(exponent):+d}"
    return str(value)


def _reduce(values: list[float], aggregate: str) -> float:
    if aggregate == "count":
        return float(len(values))
    if not values:
        return 0.0
    if aggregate == "sum":
        return total(values)
    if aggregate == "mean":
        return total(values) / len(values)
    return max(values) if aggregate == "max" else min(values)


def _reduce_time(values: list[float], aggregate: str, hours: list[float]) -> float:
    return total([v * h for v, h in zip(values, hours)]) if aggregate == "sum" else _reduce(values, aggregate)


def _energy(unit: str, integrates: bool) -> str:
    return "MWh" if integrates and unit == "MW" else unit


class Pivot:
    """The tables of one :class:`PivotSpec` over a stored run.

    Args:
        spec: what to show.
        component: the component's entry of the PyPSA schema (``list_name``, ``attributes``, ...).
        model: static sheets of the run's model.
        outputs: ``outputs`` of the stored result (``series`` and ``static``).
        weights: hours per snapshot, aligned to the unfiltered series rows (``runMeta.snapshotWeights``).
        fallback_hours: hours per snapshot where ``weights`` does not fit the sheet (``runMeta.snapshotWeight``).
        period: investment period of a pathway run; ``None`` = rows of every period.

    Raises:
        ValueError: an attribute, field or filter the component does not have, naming the valid ones.
        LookupError: the run stores no series for a per-snapshot attribute.
    """

    def __init__(
        self, spec: PivotSpec, component: dict[str, Any], model: dict[str, list[Row]], outputs: dict[str, Any],
        weights: list[float] | None, fallback_hours: float, period: int | None = None,
    ) -> None:
        self.spec, self.component, self.outputs = spec, component, outputs
        self.carriers = model.get("carriers") or []
        self.attributes = {a["attribute"]: a for a in component.get("attributes") or []}
        self.rows: dict[str, Row] = {_text(r.get("name")): r for r in model.get(spec.sheet) or [] if _text(r.get("name"))}
        self.added: dict[str, Row] = (outputs.get("added") or {}).get(component.get("list_name")) or {}
        self.columns = {key for row in self.rows.values() for key in row}
        self.weights, self.fallback_hours, self.period = weights, fallback_hours, period
        self._check()

    # ── what is asked ────────────────────────────────────────────────────────

    def _check(self) -> None:
        spec, known = self.spec, set(self.attributes) | self.columns
        for what, given, valid in (("aggregate", spec.aggregate, AGGREGATES), ("chartType", spec.chart_type, CHART_TYPES),
                                   ("timeframe", spec.timeframe, TIMEFRAMES)):
            if given not in valid:
                raise ValueError(f"Unknown {what} {given!r}. Options: {', '.join(valid)}.")
        if not spec.values:
            raise ValueError("Give at least one value attribute (valueAttribute or valueAttributes).")
        if spec.chart_type == "scatter" and not spec.scatter_y:
            raise ValueError("A scatter needs scatterYAttribute, the attribute of the vertical axis.")
        if spec.end is not None and spec.end < spec.start:
            raise ValueError(f"endIndex {spec.end} is before startIndex {spec.start}.")
        fields = [f.get("field") for f in spec.filters if f.get("scope") == "component" and f.get("field")]
        for name in [*spec.values, *([spec.scatter_y] if spec.scatter_y else []), *spec.group_by, *fields]:
            if name not in known:
                raise ValueError(f"{spec.sheet} has no attribute {name!r}. It has: {', '.join(sorted(known))}.")
        for f in spec.filters:
            if f.get("scope") not in ("component", "value") or f.get("op") not in FILTER_OPS:
                raise ValueError(f"Filter {f}: scope is component or value, op is one of {', '.join(FILTER_OPS)}.")
            words = f["op"] in ("in", "not in")
            if (not f.get("field") if f["scope"] == "component" else words) or (not f.get("values") if words else f.get("value") is None):
                raise ValueError(f"Filter {f} would keep everything. A component filter needs a field; in and not in need values and filter components only; a comparison needs a value.")
            if words and f["scope"] == "component":
                held = {_text(row.get(f["field"])) for row in (*self.rows.values(), *self.added.values())}
                if unknown := [v for v in f["values"] if v not in held]:
                    raise ValueError(f"No row of {spec.sheet} has {f['field']} = {', '.join(unknown)}. Values: {', '.join(sorted(held - {''}))}.")
        if spec.chart_type in ("duration", "daily-profile") and self.kind(spec.values[0]) != "series":
            raise ValueError(f"{spec.chart_type} needs a per-snapshot output; {spec.values[0]!r} has one value per component.")

    def kind(self, attribute: str) -> str:
        """``series``, ``static`` or ``input`` (see the module docstring)."""
        if attribute in (self.component.get("output_attributes") or []):
            return "series" if attribute in (self.component.get("temporal_attributes") or []) else "static"
        return "input"

    def unit(self, attribute: str) -> str:
        return (self.attributes.get(attribute) or {}).get("unit") or ""

    # ── what is read ─────────────────────────────────────────────────────────

    def _series(self, attribute: str) -> tuple[list[Row], list[float]]:
        """``(rows, hours of each row)`` of an output sheet, cut to the period and the window."""
        sheet = f"{self.component['list_name']}-{attribute}"
        stored = (self.outputs.get("series") or {}).get(sheet) or []
        kept = rows_with_hours(stored, self.weights, self.fallback_hours, self.period)
        if not kept:
            raise LookupError(f"This run stores no {sheet} output.")
        window = kept[self.spec.start: None if self.spec.end is None else self.spec.end + 1]
        if not window:
            raise ValueError(f"startIndex {self.spec.start} is past the last snapshot ({len(kept) - 1}).")
        if self.spec.end is not None and self.spec.end >= len(kept):
            raise ValueError(f"endIndex {self.spec.end} is past the last snapshot ({len(kept) - 1}).")
        return [row for row, _ in window], [h for _, h in window]

    def _static(self, attribute: str) -> dict[str, float]:
        """One value per component that passes the component filters."""
        if self.kind(attribute) == "static":
            solved = (self.outputs.get("static") or {}).get(self.component["list_name"]) or {}
            return {n: number_value((solved.get(n) or {}).get(attribute)) for n, row in self.rows.items() if self._keeps(row)}
        return {n: number_value(row.get(attribute)) for n, row in self.rows.items() if self._keeps(row)}

    def _keeps(self, row: Row) -> bool:
        """The component filters."""
        for f in self.spec.filters:
            if f["scope"] != "component" or not f.get("field"):
                continue
            if f["op"] in ("in", "not in"):
                if f.get("values") and (_text(row.get(f["field"])) in f["values"]) != (f["op"] == "in"):
                    return False
            elif f.get("value") is not None and not _COMPARE[f["op"]](number_value(row.get(f["field"])), float(f["value"])):
                return False
        return True

    def _keeps_value(self, value: float) -> bool:
        """The per-snapshot thresholds."""
        return all(_COMPARE[f["op"]](value, float(f["value"])) for f in self.spec.filters
                   if f["scope"] == "value" and f.get("value") is not None and f["op"] not in ("in", "not in"))

    def _group(self, row: Row, name: str, fields: list[str]) -> str:
        return " · ".join(_text(row.get(f)) or "Unknown" for f in fields) if fields else name

    def _columns(self, rows: list[Row], key: Callable[[Row, str], Any]) -> dict[str, Any]:
        """``{component: key(model row, component)}`` of every column of ``rows`` the filters keep, in column order."""
        out: dict[str, Any] = {}
        for row in rows:
            for column in row:
                if column not in out and column not in _INDEX_KEYS:
                    static = self.rows.get(column) or self.added.get(column) or {}
                    out[column] = key(static, column) if self._keeps(static) else None
        return {c: k for c, k in out.items() if k is not None}

    # ── presentation ─────────────────────────────────────────────────────────

    def _color(self, key: str, fields: list[str]) -> str:
        return carrier_color(key, self.carriers) if fields == ["carrier"] else hash_color(key)

    def _order(self, keys: list[str], fields: list[str]) -> list[str]:
        return _order_by_carrier_rows(self.carriers, keys) if fields == ["carrier"] else keys

    def _legend(self, keys: list[str], fields: list[str]) -> list[Row]:
        return [{"key": k, "label": k, "color": self._color(k, fields)} for k in keys]

    # ── tables ───────────────────────────────────────────────────────────────

    def over_time(self, attribute: str, timeframe: str) -> dict[str, Any]:
        """``{rows, series, unit}``: a row per time bucket, a column per group (``buildPivotSeries``)."""
        spec, unit = self.spec, self.unit(attribute)
        if self.kind(attribute) != "series":
            groups: dict[str, list[float]] = {}
            for name, value in self._static(attribute).items():
                groups.setdefault(self._group(self.rows[name], name, spec.group_by), []).append(value)
            keys = self._order(list(groups), spec.group_by)
            return {"rows": [{"label": "Total", **{k: _reduce(groups[k], spec.aggregate) for k in keys}}],
                    "series": self._legend(keys, spec.group_by), "unit": unit}
        source, hours = self._series(attribute)
        group_of = self._columns(source, lambda row, name: self._group(row, name, spec.group_by))
        per_row: list[dict[str, float]] = []
        seen: dict[str, None] = {}
        for srow in source:
            members: dict[str, list[float]] = {}
            for column in srow:
                if column in group_of:
                    value = number_value(srow[column])
                    if self._keeps_value(value):
                        members.setdefault(group_of[column], []).append(value)
            per_row.append({k: _reduce(v, spec.aggregate) for k, v in members.items()})
            seen.update(dict.fromkeys(members))
        keys = self._order(list(seen), spec.group_by)
        stamps = [_text(next((r[c] for c in ("snapshot", "name", "datetime") if r.get(c) is not None), None)) for r in source]
        if timeframe == "hourly":
            rows = [{"label": s, "timestamp": s, **r} for s, r in zip(stamps, per_row)]
        else:
            rows = [{"label": label, "timestamp": stamps[at[-1]],
                     **{k: _reduce_time([per_row[i].get(k, 0.0) for i in at], spec.aggregate, [hours[i] for i in at]) for k in keys}}
                    for label, at in bucket_positions(stamps, timeframe)]
        return {"rows": rows, "series": self._legend(keys, spec.group_by),
                "unit": _energy(unit, timeframe != "hourly" and spec.aggregate == "sum")}

    def over_time_multi(self) -> dict[str, Any]:
        """Several attributes in one table, columns named ``attribute::group`` (``buildPivotSeriesMulti``)."""
        if len(self.spec.values) == 1:
            return self.over_time(self.spec.values[0], self.spec.timeframe)
        merged: dict[str, Row] = {}
        series: list[Row] = []
        units: list[str] = []
        for attribute in self.spec.values:
            one = self.over_time(attribute, self.spec.timeframe)
            units.append(one["unit"])
            series += [{"key": f"{attribute}::{s['key']}", "label": f"{attribute} · {s['label']}", "color": s["color"]} for s in one["series"]]
            for row in one["rows"]:
                target = merged.setdefault(row.get("timestamp") or row["label"], {k: row[k] for k in ("label", "timestamp") if k in row})
                target.update({f"{attribute}::{s['key']}": row[s["key"]] for s in one["series"] if s["key"] in row})
        return {"rows": list(merged.values()), "series": series, "unit": units[0] if len(set(units)) == 1 else ""}

    def daily_profile(self) -> dict[str, Any]:
        """Mean by hour of day, 24 rows (``buildPivotDailyProfile``)."""
        hourly = self.over_time(self.spec.values[0], "hourly")
        by_hour: dict[int, list[Row]] = {h: [] for h in range(24)}
        for row in hourly["rows"]:
            hour = _hour(row["timestamp"])
            if hour in by_hour:
                by_hour[hour].append(row)
        rows = [{"label": f"{h}:00", **{s["key"]: _reduce([r.get(s["key"], 0.0) for r in found], "mean") for s in hourly["series"]}}
                for h, found in by_hour.items()]
        return {**hourly, "rows": rows}

    def duration(self) -> dict[str, Any]:
        """Each group's per-snapshot values, largest first (``buildPivotDurationCurve``)."""
        hourly = self.over_time(self.spec.values[0], "hourly")
        return {"series": [{**s, "values": sorted((r.get(s["key"], 0.0) for r in hourly["rows"]), reverse=True)} for s in hourly["series"]],
                "unit": hourly["unit"]}

    def _pooled(self, attribute: str, key: Callable[[Row, str], Any]) -> tuple[dict[Any, list[float]], str]:
        """Every value of the window under its key, a ``sum`` already times its hours; and the unit of the total."""
        integrates = self.kind(attribute) == "series" and self.spec.aggregate == "sum"
        pools: dict[Any, list[float]] = {}
        if self.kind(attribute) == "series":
            source, hours = self._series(attribute)
            key_of = self._columns(source, key)
            for srow, h in zip(source, hours):
                for column in srow:
                    if column in key_of:
                        value = number_value(srow[column])
                        if self._keeps_value(value):
                            pools.setdefault(key_of[column], []).append(value * h if integrates else value)
        else:
            for name, value in self._static(attribute).items():
                pools.setdefault(key(self.rows[name], name), []).append(value)
        return pools, _energy(self.unit(attribute), integrates)

    def shares(self) -> dict[str, Any]:
        """One total per group, largest first, zeros left out (``buildPivotMix``)."""
        fields = self.spec.group_by
        pools, unit = self._pooled(self.spec.values[0], lambda row, name: self._group(row, name, fields))
        items = [{"label": k, "value": _reduce(v, self.spec.aggregate), "color": self._color(k, fields)} for k, v in pools.items()]
        return {"items": sorted((i for i in items if abs(i["value"]) > 0), key=lambda i: -i["value"]), "unit": unit}

    def categories(self, attribute: str) -> dict[str, Any]:
        """The first dimension as categories, the others as series (``buildPivotCategory``)."""
        first, rest = self.spec.group_by[:1], self.spec.group_by[1:]
        pools, unit = self._pooled(attribute, lambda row, name: (self._group(row, name, first), self._group(row, _SINGLE, rest)))
        labels = self._order(list(dict.fromkeys(cat for cat, _ in pools)), first)
        # Series in the order the categories list them, as the browser walks them.
        keys = list(dict.fromkeys(ser for cat in dict.fromkeys(c for c, _ in pools) for c, ser in pools if c == cat))
        cell = {k: _reduce(v, self.spec.aggregate) for k, v in pools.items()}
        if keys == [_SINGLE]:
            labels = [c for c in labels if abs(cell[(c, _SINGLE)]) > 0]
            return {"labels": labels, "unit": unit, "barColors": [self._color(c, first) for c in labels],
                    "series": [{"key": _SINGLE, "label": unit or attribute, "color": "#0f766e", "values": [cell[(c, _SINGLE)] for c in labels]}]}
        return {"labels": labels, "unit": unit,
                "series": [{**s, "values": [cell.get((c, s["key"]), 0.0) for c in labels]} for s in self._legend(self._order(keys, rest), rest)]}

    def categories_multi(self) -> dict[str, Any]:
        """One series per attribute over the categories (``buildPivotCategoryMulti``)."""
        if len(self.spec.values) == 1:
            return self.categories(self.spec.values[0])
        passes = [(a, self.categories(a)) for a in self.spec.values]
        labels = list(dict.fromkeys(c for _, p in passes for c in p["labels"]))
        series = []
        for attribute, one in passes:
            totals = {c: total([s["values"][i] for s in one["series"]]) for i, c in enumerate(one["labels"])}
            series.append({"key": attribute, "label": attribute, "color": hash_color(attribute), "values": [totals.get(c, 0.0) for c in labels]})
        units = {p["unit"] for _, p in passes}
        return {"labels": labels, "series": series, "unit": units.pop() if len(units) == 1 else ""}

    def _per_component(self, attribute: str) -> dict[str, float]:
        if self.kind(attribute) != "series":
            return self._static(attribute)
        source, hours = self._series(attribute)
        columns = self._columns(source, lambda _row, name: name)
        return {c: _reduce_time([number_value(r[c]) for r in source if c in r], self.spec.aggregate, hours) for c in columns}

    def points(self) -> dict[str, Any]:
        """One point per group: the first attribute against ``scatter_y`` (``buildPivotScatter``)."""
        x_attr, y_attr, fields = self.spec.values[0], str(self.spec.scatter_y), self.spec.group_by
        xs, ys = self._per_component(x_attr), self._per_component(y_attr)
        sums: dict[str, list[float]] = {}
        for name, row in self.rows.items():
            if self._keeps(row) and name in xs and name in ys:
                at = sums.setdefault(self._group(row, name, fields), [0.0, 0.0])
                at[0] += xs[name]
                at[1] += ys[name]
        return {"points": [{"x": x, "y": y, "label": k, "color": self._color(k, fields)} for k, (x, y) in sums.items()],
                "xUnit": self.unit(x_attr), "yUnit": self.unit(y_attr)}

    def table(self) -> dict[str, Any]:
        """The table of the spec's chart type."""
        by_type: dict[str, Callable[[], dict[str, Any]]] = {
            "daily-profile": self.daily_profile, "duration": self.duration, "donut": self.shares, "scatter": self.points,
            "grouped-bar": self.categories_multi, "hbar": self.categories_multi,
        }
        return by_type.get(self.spec.chart_type, self.over_time_multi)()


def of_run(spec: PivotSpec, bundle: dict[str, Any], period: int | None = None) -> dict[str, Any]:
    """The pivot table of a stored run ``bundle`` (``run_store.get_run``)."""
    load_bundle = use("project_settings.load_bundle")

    components = {c["sheet_name"]: c for c in load_bundle().schema["components"].values()}
    if spec.sheet not in components:
        raise ValueError(f"Unknown component {spec.sheet!r}. Options: {', '.join(sorted(components))}.")
    result = bundle.get("result") or {}
    meta, pathway = result.get("runMeta") or {}, result.get("pathway") or {}
    if period is not None and period not in [int(p) for p in pathway.get("periods") or []]:
        raise ValueError(f"Period {period} is not an investment period of this run ({pathway.get('periods') or 'single-period'}).")
    return Pivot(spec, components[spec.sheet], bundle.get("model") or {}, result.get("outputs") or {},
                 meta.get("snapshotWeights"), number_value(meta.get("snapshotWeight")) or 1.0, period).table()


def _hour(stamp: str) -> int | None:
    """Hour of the first ``H:MM`` in ``stamp``."""
    head, colon, tail = stamp.partition(":")
    digits = head[-2:] if head[-2:].isdigit() else head[-1:]
    return int(digits) if colon and digits.isdigit() and tail[:2].isdigit() and len(tail) >= 2 else None
