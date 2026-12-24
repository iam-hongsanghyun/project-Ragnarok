"""Per-asset results of a run: the server-side twin of what the web UI used to compute only in the browser (WA7).

Pure functions (no I/O) so the UI and MCP read the same numbers:

* :func:`derive_asset_details` — the per-asset detail records
  (generator / bus / storage / store / branch / process / shunt detail series).

The KPI strip, the run comparison and the card analyses read their rows and numbers with the helpers here
(``results/kpis``, ``results/comparison``, ``results/analysis``).

Colours follow ``app/utils/helpers.ts`` (:func:`carrier_color`, :func:`resolved_color`): a
generator / process ``color`` is its own hex colour, else its carrier's colour from the
carriers sheet, else the palette hash. Display strings use ``en-US`` grouping.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable
from backend.run.engine.emission_charges import pollutants, thermal_basis_factor

Row = dict[str, Any]
Model = dict[str, list[Row]]
Series = dict[str, list[Row]]

_HEX = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_MIN_EFFICIENCY = 1e-6
_NON_RENEWABLE_ZERO_EF = {"nuclear"}


# ── scalar helpers (app/utils/helpers.ts) ────────────────────────────────────


def number_value(value: Any) -> float:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else 0.0
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return 0.0
        return parsed if math.isfinite(parsed) else 0.0
    return 0.0


def string_value(value: Any) -> str:
    return "" if value is None else str(value)


def fmt(n: float, digits: int = 0) -> str:
    """``n.toLocaleString(undefined, {maximumFractionDigits: digits})`` (en-US)."""
    if not math.isfinite(n):
        return "NaN" if math.isnan(n) else ("∞" if n > 0 else "-∞")
    q = Decimal(1).scaleb(-digits)
    rounded = Decimal(repr(n)).quantize(q, rounding=ROUND_HALF_UP)
    text = f"{rounded:,f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _fixed(n: float, digits: int) -> str:
    """JS ``Number.prototype.toFixed``."""
    return str(Decimal(repr(n)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _explicit_color(value: Any) -> str | None:
    raw = string_value(value).strip()
    return raw if _HEX.match(raw) else None


_PALETTE = [
    "#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f",
    "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ab",
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
    "#393b79", "#637939", "#8c6d31", "#843c39", "#7b4173",
    "#3182bd", "#31a354", "#756bb1", "#636363", "#e6550d",
]


def _i32(n: int) -> int:
    return ((n + 2**31) % 2**32) - 2**31


def _js_hash(value: str) -> int:
    """The ``hash = code + ((hash << 5) - hash)`` loop of ``helpers.ts`` (int32 shift, exact sum)."""
    units = value.encode("utf-16-le")
    h = 0
    for i in range(0, len(units), 2):
        code = units[i] | (units[i + 1] << 8)
        h = code + (_i32(_i32(h) << 5) - h)
    return h


def hash_color(value: str) -> str:
    """``hashColor`` of ``helpers.ts``."""
    return f"hsl({abs(_js_hash(value)) % 360} 65% 46%)"


def carrier_color(carrier: Any, carriers: list[Row] | None = None) -> str:
    """``carrierColor``: the carriers-sheet colour, else the palette entry the name hashes to."""
    raw = string_value(carrier).strip()
    if not raw:
        return "#94a3b8"
    key = raw.lower()
    for row in carriers or []:
        if string_value(row.get("name")).strip().lower() == key and string_value(row.get("color")).strip():
            return string_value(row.get("color")).strip()
    return _PALETTE[abs(_js_hash(key)) % len(_PALETTE)]


def resolved_color(explicit: Any, carrier: Any, carriers: list[Row] | None = None) -> str:
    """``resolvedColor``: an explicit hex colour of the row, else its carrier's colour."""
    return _explicit_color(explicit) or carrier_color(carrier, carriers)


def _index_by_name(rows: list[Row] | None) -> dict[str, Row]:
    out: dict[str, Row] = {}
    for row in rows or []:
        name = string_value(row.get("name"))
        if name:
            out[name] = row
    return out


# ── snapshot axis + input-profile lookup ───────────────────


def _iso_to_label(iso: str) -> str:
    t = iso.find("T")
    if t < 0 or len(iso) < t + 6:
        return iso
    return iso[t + 1 : t + 6]


def _pick_snapshot_rows(series: Series | None, preferred: list[str]) -> list[Row]:
    if not series:
        return []
    for key in preferred:
        rows = series.get(key)
        if rows:
            return rows
    for rows in series.values():
        if rows:
            return rows
    return []


def filter_series_by_period(series: Series, period: int | None) -> Series:
    """Keep only ``period`` rows (rows without a numeric period pass through)."""
    if period is None:
        return series
    out: Series = {}
    for sheet, rows in series.items():
        kept = []
        for row in rows or []:
            raw = row.get("period")
            if raw is None or raw == "" or number_value(raw) == period:
                kept.append(row)
        out[sheet] = kept
    return out


def snapshot_periods(series: Series | None, preferred: list[str]) -> list[int | None]:
    """Investment period of each snapshot row (None when absent / non-integer)."""
    out: list[int | None] = []
    for r in _pick_snapshot_rows(series, preferred):
        raw = r.get("period")
        if raw is None or raw == "":
            out.append(None)
            continue
        try:
            n = float(raw)
        except (TypeError, ValueError):
            out.append(None)
            continue
        out.append(int(n) if math.isfinite(n) and n.is_integer() else None)
    return out


def _series_value(rows: list[Row] | None, i: int, column: str) -> float:
    if not rows or i >= len(rows):
        return 0.0
    return number_value(rows[i].get(column))


def _static_or_input(static: dict[str, Any], sheet: str, name: str, attr: str, fallback: float) -> float:
    v = ((static.get(sheet) or {}).get(name) or {}).get(attr)
    if v is None or v == "":
        return fallback
    return number_value(v)


_STAMP_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?:Z|[+-]\d{2}(?::?\d{2})?)?)?$"
)


def normalize_stamp(raw: str) -> str:
    """Canonical ``YYYY-MM-DDTHH:MM:SS`` (space -> T, fraction/zone dropped)."""
    if len(raw) == 19 and raw[10] == "T":
        return raw
    m = _STAMP_RE.match(raw.strip().replace(" ", "T", 1))
    if not m:
        return raw
    if m.group(2) is None:
        return m.group(1)
    return f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4) or '00'}"


class InputIndex:
    """Timestamp -> row lookup for an input temporal sheet (``indexInputByTimestamp``)."""

    def __init__(self, rows: list[Row] | None, averaging: dict[str, Any] | None = None) -> None:
        self.by_stamp: dict[str, Row] = {}
        self.by_period_stamp: dict[tuple[float, str], Row] = {}
        self.columns: set[str] = set()
        self.has_period = False
        if not rows or "snapshot" not in rows[0]:
            return
        self.has_period = "period" in rows[0]
        self.columns = {k for k in rows[0] if k not in ("snapshot", "period")}
        for row in rows:
            raw = string_value(row.get("snapshot"))
            if not raw:
                continue
            stamp = normalize_stamp(raw)
            self.by_stamp[stamp] = row
            if self.has_period and row.get("period") not in (None, ""):
                try:
                    p = float(row["period"])
                except (TypeError, ValueError):
                    continue
                if math.isfinite(p):
                    self.by_period_stamp[(p, stamp)] = row
        if averaging and not self.has_period:
            target = normalize_stamp(averaging["startStamp"])
            start = next(
                (i for i, r in enumerate(rows) if normalize_stamp(string_value(r.get("snapshot"))) == target), -1
            )
            if start >= 0:
                end = min(start + int(averaging["windowRows"]), len(rows))
                block = min(int(averaging["blockSize"]), end - start)
                for j in range(block):
                    avg = dict(rows[start + j])
                    for col in self.columns:
                        total, count = 0.0, 0
                        for k in range(start + j, end, block):
                            cell = rows[k].get(col)
                            if cell is None or cell == "":
                                continue
                            n = number_value(cell)
                            if math.isfinite(n):
                                total += n
                                count += 1
                        if count > 0:
                            avg[col] = total / count
                    self.by_stamp[normalize_stamp(string_value(rows[start + j].get("snapshot")))] = avg

    def value_at(self, stamp: str, col: str, fallback: float, period: float | None = None) -> float:
        """``inputSeriesValueAtStamp``: the temporal column wins over the static scalar."""
        if col not in self.columns:
            return fallback
        key = normalize_stamp(stamp)
        if self.has_period and period is not None:
            row = self.by_period_stamp.get((float(period), key))
        else:
            row = self.by_stamp.get(key)
        cell = row.get(col) if row else None
        if cell is None or cell == "":
            return 0.0
        return number_value(cell)


def input_averaging_from_sampling(sampling: dict[str, Any] | None, start_stamp: str | None) -> dict[str, Any] | None:
    if not sampling or not sampling.get("enabled") or sampling.get("mode") != "average" or not start_stamp:
        return None
    window_rows = number_value(sampling.get("representedSnapshots"))
    block = number_value(sampling.get("blockSize"))
    if not (window_rows > 0 and block > 0):
        return None
    return {"startStamp": start_stamp, "windowRows": window_rows, "blockSize": min(block, window_rows)}


def generator_efficiency(row: Row) -> float:
    eta = number_value(row.get("efficiency"))
    return eta if eta > _MIN_EFFICIENCY else 1.0


def generator_emission_factor(row: Row, carrier_static: dict[str, Row]) -> float:
    """Thermal-basis factor, tCO2 per MWh electrical: the emissions module's one factor function
    (:func:`backend.run.engine.emission_charges.thermal_basis_factor`) on the stored row's carrier and efficiency."""
    carrier = string_value(row.get("carrier")) or "Other"
    return thermal_basis_factor(number_value((carrier_static.get(carrier) or {}).get("co2_emissions")), number_value(row.get("efficiency")))


# ── per-asset builders ───────────────────────────────────────────────────────


class _Ctx:
    def __init__(self, model: Model, outputs: dict[str, Any], currency: str, stats: dict[str, Any] | None,
                 snapshots: list[str], periods: list[int | None], averaging: dict[str, Any] | None) -> None:
        self.model = pollutants.with_equipment(model)  # abatement equipment lowers the efficiency of its run
        self.series: Series = outputs.get("series") or {}
        self.static: dict[str, Any] = outputs.get("static") or {}
        self.currency = currency
        #: ``backend.run.engine.results.run_statistics.run_statistics`` of the run (or period): the weighted totals.
        self.stats: dict[str, Any] = stats or {}
        self.snapshots = snapshots
        self.labels = [_iso_to_label(s) for s in snapshots]
        self.periods = periods
        self.averaging = averaging
        #: Names of the reserve products, by series (``r2``, ...).
        self.products: dict[str, str] = outputs.get("reserveProducts") or {}

    def period(self, i: int) -> int | None:
        return self.periods[i] if i < len(self.periods) else None


def _wants(names: set[str] | None, name: str) -> bool:
    return names is None or name in names


def _reserve_points(c: _Ctx, rows: list[Row] | None, name: str) -> list[dict[str, Any]]:
    """Operating reserve held (MW) by snapshot; empty when the asset held none."""
    if not rows or not any(name in row for row in rows):
        return []
    return [{"label": c.labels[i], "timestamp": stamp, "reserve": _series_value(rows, i, name)} for i, stamp in enumerate(c.snapshots)]


def _more_reserve(c: _Ctx, sheet: str, name: str) -> dict[str, Any]:
    """``{"moreReserve": {series: {name, points}}}`` for the further reserve products that the asset held; nothing when it held none."""
    found = {}
    for key in sorted((k for k in c.series if re.fullmatch(rf"{sheet}-r\d+", k)), key=lambda k: int(k.rsplit("r", 1)[1])):
        if points := _reserve_points(c, c.series[key], name):
            attr = key.partition("-")[2]
            found[attr] = {"name": c.products.get(attr, attr), "points": points}
    return {"moreReserve": found} if found else {}


def _build_generators(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    gen_static = _index_by_name(c.model.get("generators"))
    carrier_static = _index_by_name(c.model.get("carriers"))
    p_series = c.series.get("generators-p")
    r_series = c.series.get("generators-r")
    p_max_pu_idx = InputIndex(c.model.get("generators-p_max_pu"), c.averaging)
    totals: dict[str, Any] = c.stats.get("generators") or {}
    out: dict[str, Any] = {}
    for name, row in gen_static.items():
        if not _wants(names, name):
            continue
        carrier = string_value(row.get("carrier")) or "Other"
        p_nom_input = number_value(row.get("p_nom"))
        p_nom = _static_or_input(c.static, "generators", name, "p_nom_opt", p_nom_input)
        raw_pmax = row.get("p_max_pu")
        p_max_pu_static = 1.0 if raw_pmax is None or raw_pmax == "" else number_value(raw_pmax)
        efficiency = generator_efficiency(row)
        ef = generator_emission_factor(row, carrier_static)
        time_varying = name in p_max_pu_idx.columns
        output_s, emis_s, avail_s, curt_s = [], [], [], []
        for i, stamp in enumerate(c.snapshots):
            o = _series_value(p_series, i, name)
            pos = max(o, 0.0)
            ratio = p_max_pu_idx.value_at(stamp, name, p_max_pu_static, c.period(i))
            avail = max(ratio * p_nom, pos)
            em = pos * ef
            label = c.labels[i]
            output_s.append({"label": label, "timestamp": stamp, "output": o})
            emis_s.append({"label": label, "timestamp": stamp, "emissions": em})
            avail_s.append({"label": label, "timestamp": stamp, "available": avail})
            if time_varying:
                curt_s.append({"label": label, "timestamp": stamp, "curtailment": max(avail - pos, 0.0)})
        # The totals are PyPSA's (n.statistics.supply / opex / curtailment, the carbon module's term and
        # primary_energy emissions), weighted by the run's own snapshot weightings; none is re-summed here.
        summary: list[dict[str, Any]] = []
        total = totals.get(name)
        if total is not None:
            hours = number_value(c.stats.get("modeledHours"))
            mc_text = f"statistics.opex + carbon term ({fmt(number_value(total.get('carbonCost')))} {c.currency} carbon)"
            if number_value(total.get("pollutantCost")):
                mc_text += f" + other pollutants and their equipment ({fmt(number_value(total.get('pollutantCost')))} {c.currency})"
            summary = [
                {"label": "Energy", "value": f"{fmt(number_value(total.get('energyMwh')))} MWh",
                 "detail": f"n.statistics.supply over {fmt(hours, 1)} modelled hours"},
                {"label": "Operating cost", "value": f"{fmt(number_value(total.get('operatingCost')))} {c.currency}",
                 "detail": mc_text},
                {"label": "Emissions", "value": f"{fmt(number_value(total.get('emissionsTco2')))} tCO2e",
                 "detail": f"primary_energy basis, {_fixed(ef, 2)} t/MWh thermal-basis factor (eta {_fixed(efficiency, 2)})"},
            ]
            if time_varying:
                summary.append({"label": "Curtailment", "value": f"{fmt(number_value(total.get('curtailmentMwh')))} MWh",
                                "detail": "n.statistics.curtailment"})
        detail: dict[str, Any] = {
            "name": name, "carrier": carrier, "bus": string_value(row.get("bus")),
            "summary": summary,
            "outputSeries": output_s, "emissionsSeries": emis_s,
            "availableSeries": avail_s, "curtailmentSeries": curt_s,
            "reserveSeries": _reserve_points(c, r_series, name), **_more_reserve(c, "generators", name),
        }
        if total is not None:
            detail["totals"] = {k: number_value(v) for k, v in total.items()}
        detail["color"] = resolved_color(row.get("color"), carrier, c.model.get("carriers"))
        out[name] = detail
    return out


def _build_buses(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    bus_static = _index_by_name(c.model.get("buses"))
    gen_static = _index_by_name(c.model.get("generators"))
    load_static = _index_by_name(c.model.get("loads"))
    carrier_static = _index_by_name(c.model.get("carriers"))
    p_series = c.series.get("generators-p")
    price_series = c.series.get("buses-marginal_price")
    vmag_series = c.series.get("buses-v_mag_pu")
    vang_series = c.series.get("buses-v_ang")
    load_idx = InputIndex(c.model.get("loads-p_set"), c.averaging)
    totals: dict[str, Any] = c.stats.get("buses") or {}
    hours = number_value(c.stats.get("modeledHours"))
    gen_by_bus: dict[str, list[str]] = {}
    load_by_bus: dict[str, list[str]] = {}
    for row in gen_static.values():
        b = string_value(row.get("bus"))
        if b:
            gen_by_bus.setdefault(b, []).append(string_value(row.get("name")))
    for row in load_static.values():
        b = string_value(row.get("bus"))
        if b:
            load_by_bus.setdefault(b, []).append(string_value(row.get("name")))
    out: dict[str, Any] = {}
    for name in bus_static:
        if not _wants(names, name):
            continue
        gens, loads = gen_by_bus.get(name, []), load_by_bus.get(name, [])
        net: list[dict[str, Any]] = []
        has_v = has_a = False
        for i, stamp in enumerate(c.snapshots):
            load_t = sum(
                load_idx.value_at(stamp, ln, number_value((load_static.get(ln) or {}).get("p_set")), c.period(i))
                for ln in loads
            )
            gen_t = em_t = 0.0
            for gn in gens:
                pos = max(_series_value(p_series, i, gn), 0.0)
                gen_t += pos
                g = gen_static.get(gn)
                em_t += pos * (generator_emission_factor(g, carrier_static) if g else 0.0)
            smp = _series_value(price_series, i, name) if price_series else 0.0
            vmag = _series_value(vmag_series, i, name) if vmag_series else 0.0
            vang = _series_value(vang_series, i, name) if vang_series else 0.0
            if vmag_series and vmag != 0:
                has_v = True
            if vang_series and vang != 0:
                has_a = True
            net.append({
                "label": c.labels[i], "timestamp": stamp, "load": load_t, "generation": gen_t,
                "smp": smp, "emissions": em_t, "v_mag_pu": vmag, "v_ang": vang,
            })
        # Weighted totals are PyPSA's (see run_statistics): mean power = energy / modelled hours, price =
        # n.statistics.prices(weighting="load"), carrier mix = n.statistics.supply.
        total = totals.get(name)
        summary: list[dict[str, Any]] = []
        price_avg = number_value((total or {}).get("averagePrice"))
        if total is not None:
            load_avg = number_value(total.get("loadMwh")) / hours if hours > 0 else 0.0
            gen_avg = number_value(total.get("generationMwh")) / hours if hours > 0 else 0.0
            summary = [
                {"label": "Average load", "value": f"{fmt(load_avg)} MW", "detail": f"{len(loads)} load(s) attached"},
                {"label": "Average generation", "value": f"{fmt(gen_avg)} MW", "detail": f"{len(gens)} generator(s) attached"},
                {"label": "Average SMP", "value": f"{fmt(price_avg)} {c.currency}/MWh", "detail": "Load-weighted bus marginal price"},
            ]
        carrier_mix = {k: number_value(v) for k, v in ((total or {}).get("carrierMwh") or {}).items()}
        out[name] = {
            "name": name,
            "averageSmp": price_avg,
            "summary": summary,
            "netSeries": net,
            "hasVoltageMagnitude": bool(vmag_series) and has_v,
            "hasVoltageAngle": bool(vang_series) and has_a,
            "carrierMix": [
                {"label": k, "value": v, "color": carrier_color(k, c.model.get("carriers"))}
                for k, v in sorted(((k, v) for k, v in carrier_mix.items() if v > 0), key=lambda kv: -kv[1])
            ],
        }
    return out


def _build_storage_units(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    static_in = _index_by_name(c.model.get("storage_units"))
    p_series = c.series.get("storage_units-p")
    soc_series = c.series.get("storage_units-state_of_charge")
    r_series = c.series.get("storage_units-r")
    out: dict[str, Any] = {}
    for name, row in static_in.items():
        if not _wants(names, name):
            continue
        p_nom_input = number_value(row.get("p_nom"))
        p_nom = _static_or_input(c.static, "storage_units", name, "p_nom_opt", p_nom_input)
        max_hours = number_value(row.get("max_hours"))
        dispatch, charge, discharge, state = [], [], [], []
        peak_state = 0.0
        for i, stamp in enumerate(c.snapshots):
            p = _series_value(p_series, i, name)
            soc = _series_value(soc_series, i, name)
            peak_state = max(peak_state, soc)
            label = c.labels[i]
            dispatch.append({"label": label, "timestamp": stamp, "dispatch": p})
            charge.append({"label": label, "timestamp": stamp, "charge": abs(min(p, 0.0))})
            discharge.append({"label": label, "timestamp": stamp, "discharge": max(p, 0.0)})
            state.append({"label": label, "timestamp": stamp, "state": soc})
        out[name] = {
            "name": name, "bus": string_value(row.get("bus")),
            "summary": [
                {"label": "Power rating", "value": f"{fmt(p_nom)} MW",
                 "detail": "Solved p_nom_opt" if p_nom != p_nom_input else "Storage unit dispatch limit"},
                {"label": "Energy capacity", "value": f"{fmt(p_nom * max_hours)} MWh",
                 "detail": f"{_fixed(max_hours, 1)} h max_hours"},
                {"label": "Peak state", "value": f"{fmt(peak_state)} MWh", "detail": "Maximum state of charge"},
            ],
            "dispatchSeries": dispatch, "chargeSeries": charge,
            "dischargeSeries": discharge, "stateSeries": state,
            "reserveSeries": _reserve_points(c, r_series, name), **_more_reserve(c, "storage_units", name),
        }
    return out


def _build_stores(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    static_in = _index_by_name(c.model.get("stores"))
    e_series = c.series.get("stores-e")
    p_series = c.series.get("stores-p")
    out: dict[str, Any] = {}
    for name, row in static_in.items():
        if not _wants(names, name):
            continue
        e_nom_input = number_value(row.get("e_nom"))
        e_nom = _static_or_input(c.static, "stores", name, "e_nom_opt", e_nom_input)
        energy_s, power_s = [], []
        peak_e = peak_p = 0.0
        for i, stamp in enumerate(c.snapshots):
            e = _series_value(e_series, i, name)
            p = _series_value(p_series, i, name)
            peak_e = max(peak_e, e)
            peak_p = max(peak_p, abs(p))
            energy_s.append({"label": c.labels[i], "timestamp": stamp, "energy": e})
            power_s.append({"label": c.labels[i], "timestamp": stamp, "power": p})
        out[name] = {
            "name": name, "bus": string_value(row.get("bus")),
            "summary": [
                {"label": "Energy rating", "value": f"{fmt(e_nom)} MWh",
                 "detail": "Solved e_nom_opt" if e_nom != e_nom_input else "Store nominal energy"},
                {"label": "Peak energy", "value": f"{fmt(peak_e)} MWh", "detail": "Maximum stored energy"},
                {"label": "Peak power", "value": f"{fmt(peak_p)} MW", "detail": "Maximum absolute store power"},
            ],
            "energySeries": energy_s, "powerSeries": power_s,
        }
    return out


def _build_branch_group(
    c: _Ctx, names: set[str] | None, component: str, capacity_attr: str, unit: str, sheet: str,
) -> dict[str, Any]:
    p0_series = c.series.get(f"{sheet}-p0")
    p1_series = c.series.get(f"{sheet}-p1")
    out: dict[str, Any] = {}
    if not p0_series and not p1_series:
        return out
    for row in c.model.get(sheet) or []:
        name = string_value(row.get("name"))
        if not name or not _wants(names, name):
            continue
        input_cap = number_value(row.get(capacity_attr))
        capacity = max(_static_or_input(c.static, sheet, name, f"{capacity_attr}_opt", input_cap), 1.0)
        flow_s, loading_s, losses_s = [], [], []
        peak_flow = peak_loading = 0.0
        for i, stamp in enumerate(c.snapshots):
            p0 = _series_value(p0_series, i, name)
            p1 = _series_value(p1_series, i, name)
            flow = max(abs(p0), abs(p1))
            loading = flow / capacity * 100
            peak_flow = max(peak_flow, flow)
            peak_loading = max(peak_loading, loading)
            flow_s.append({"label": c.labels[i], "timestamp": stamp, "p0": p0, "p1": p1})
            loading_s.append({"label": c.labels[i], "timestamp": stamp, "loading": loading})
            losses_s.append({"label": c.labels[i], "timestamp": stamp, "losses": abs(p0 + p1)})
        out[name] = {
            "name": name, "component": component,
            "bus0": string_value(row.get("bus0")), "bus1": string_value(row.get("bus1")),
            "summary": [
                {"label": "Thermal rating" if component in ("line", "transformer") else "Transfer rating",
                 "value": f"{fmt(capacity)} {unit}", "detail": f"Static {component} rating"},
                {"label": "Peak flow", "value": f"{fmt(peak_flow)} MW", "detail": "Maximum terminal flow"},
                {"label": "Peak loading", "value": f"{fmt(peak_loading)}%", "detail": "Maximum utilization"},
            ],
            "flowSeries": flow_s, "loadingSeries": loading_s, "lossesSeries": losses_s,
        }
    return out


def _build_branches(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    return {
        **_build_branch_group(c, names, "line", "s_nom", "MVA", "lines"),
        **_build_branch_group(c, names, "link", "p_nom", "MW", "links"),
        **_build_branch_group(c, names, "transformer", "s_nom", "MVA", "transformers"),
    }


def _build_processes(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    static_in = _index_by_name(c.model.get("processes"))
    p0_series = c.series.get("processes-p0")
    p1_series = c.series.get("processes-p1")
    out: dict[str, Any] = {}
    for name, row in static_in.items():
        if not _wants(names, name):
            continue
        p_nom_input = number_value(row.get("p_nom"))
        p_nom = _static_or_input(c.static, "processes", name, "p_nom_opt", p_nom_input)
        total = (c.stats.get("processes") or {}).get(name)
        p0_o, p1_o, thr_o = [], [], []
        ratio_num = ratio_den = 0.0
        for i, stamp in enumerate(c.snapshots):
            p0 = _series_value(p0_series, i, name)
            p1 = _series_value(p1_series, i, name)
            throughput = abs(p0)
            if abs(p0) > 1e-9:
                ratio_num += abs(p1) / abs(p0) * throughput
                ratio_den += throughput
            p0_o.append({"label": c.labels[i], "timestamp": stamp, "p0": p0})
            p1_o.append({"label": c.labels[i], "timestamp": stamp, "p1": p1})
            thr_o.append({"label": c.labels[i], "timestamp": stamp, "throughput": throughput})
        eff = ratio_num / ratio_den if ratio_den > 0 else 0.0
        detail: dict[str, Any] = {
            "name": name, "carrier": string_value(row.get("carrier")) or "Other",
            "bus0": string_value(row.get("bus0")), "bus1": string_value(row.get("bus1")),
            "summary": [
                {"label": "Power rating", "value": f"{fmt(p_nom)} MW",
                 "detail": "Solved p_nom_opt" if p_nom != p_nom_input else "Input p_nom"},
                *([
                    {"label": "Throughput", "value": f"{fmt(number_value(total.get('throughputMwh')))} MWh",
                     "detail": "n.statistics.withdrawal at bus0"},
                    {"label": "Operating cost", "value": f"{fmt(number_value(total.get('operatingCost')))} {c.currency}",
                     "detail": "n.statistics.opex"},
                ] if total is not None else []),
                {"label": "Realised efficiency", "value": _fixed(eff, 3) if eff > 0 else "—",
                 "detail": "Throughput-weighted |p1|/|p0|"},
            ],
            "p0Series": p0_o, "p1Series": p1_o, "throughputSeries": thr_o,
        }
        detail["color"] = resolved_color(row.get("color"), detail["carrier"], c.model.get("carriers"))
        out[name] = detail
    return out


def _build_shunts(c: _Ctx, names: set[str] | None) -> dict[str, Any]:
    static_in = _index_by_name(c.model.get("shunt_impedances"))
    p_series = c.series.get("shunt_impedances-p")
    q_series = c.series.get("shunt_impedances-q")
    out: dict[str, Any] = {}
    for name, row in static_in.items():
        if not _wants(names, name):
            continue
        g, b = number_value(row.get("g")), number_value(row.get("b"))
        p_o, q_o = [], []
        peak_p = peak_q = 0.0
        for i, stamp in enumerate(c.snapshots):
            p = _series_value(p_series, i, name)
            q = _series_value(q_series, i, name)
            peak_p = max(peak_p, abs(p))
            peak_q = max(peak_q, abs(q))
            p_o.append({"label": c.labels[i], "timestamp": stamp, "p": p})
            q_o.append({"label": c.labels[i], "timestamp": stamp, "q": q})
        out[name] = {
            "name": name, "bus": string_value(row.get("bus")),
            "summary": [
                {"label": "Conductance (g)", "value": f"{_fixed(g, 3)} S",
                 "detail": "No real-power coupling" if g == 0 else "Real shunt admittance"},
                {"label": "Susceptance (b)", "value": f"{_fixed(b, 3)} S",
                 "detail": "Capacitive (voltage support)" if b > 0 else "Inductive" if b < 0 else "No reactive coupling"},
                {"label": "Peak |P|", "value": f"{fmt(peak_p)} MW", "detail": "Maximum active power absorbed"},
                {"label": "Peak |Q|", "value": f"{fmt(peak_q)} MVar", "detail": "Maximum reactive power exchanged"},
            ],
            "pSeries": p_o, "qSeries": q_o,
        }
    return out


ASSET_KINDS: dict[str, Callable[[_Ctx, set[str] | None], dict[str, Any]]] = {
    "generators": _build_generators,
    "buses": _build_buses,
    "storageUnits": _build_storage_units,
    "stores": _build_stores,
    "branches": _build_branches,
    "processes": _build_processes,
    "shuntImpedances": _build_shunts,
}

_PREFERRED = ["generators-p", "buses-marginal_price", "storage_units-p", "stores-p", "processes-p0", "shunt_impedances-p"]


def derive_asset_details(
    model: Model,
    outputs: dict[str, Any] | None,
    currency: str = "$",
    stats: dict[str, Any] | None = None,
    sampling: dict[str, Any] | None = None,
    *,
    kinds: list[str] | None = None,
    names: set[str] | None = None,
    period: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Per-asset detail records, keyed ``kind -> name -> detail`` (as ``RunResults.assetDetails``).

    The per-snapshot series come from the stored outputs. The weighted totals (energy, operating cost,
    emissions, curtailment, mean load / price, carrier mix) come from ``stats``, the
    :func:`backend.run.engine.results.run_statistics.run_statistics` of the run (or of ``period``): PyPSA's
    ``n.statistics`` under the run's own snapshot weightings. Without ``stats`` the summaries carry only
    what the series alone state (ratings, peaks); no total is guessed from a uniform weight.

    ``kinds`` / ``names`` narrow the work to what the caller needs; ``period``
    keeps one investment period of a pathway run.
    """
    empty: dict[str, dict[str, Any]] = {k: {} for k in ASSET_KINDS}
    if not outputs or not outputs.get("series"):
        return empty
    if period is not None:
        outputs = {**outputs, "series": filter_series_by_period(outputs["series"], period)}
    snapshots = [string_value(r.get("snapshot")) for r in _pick_snapshot_rows(outputs["series"], _PREFERRED)]
    ctx = _Ctx(
        model, outputs, currency, stats, snapshots,
        snapshot_periods(outputs["series"], _PREFERRED),
        input_averaging_from_sampling(sampling, snapshots[0] if snapshots else None),
    )
    wanted = kinds if kinds else list(ASSET_KINDS)
    return {k: (ASSET_KINDS[k](ctx, names) if k in wanted else {}) for k in ASSET_KINDS}
