"""Chart metrics of a per-asset focus: rows, series and colours (the server twin of ``useMetricOptions``)."""
from __future__ import annotations

import re
from typing import Any

from .details import carrier_color, hash_color, Model, number_value, Row, string_value

FOCUS_KINDS: dict[str, str] = {
    "generator": "generators", "bus": "buses", "storageUnit": "storageUnits", "store": "stores",
    "branch": "branches", "process": "processes", "shuntImpedance": "shuntImpedances",
}
GROUP_BYS = ("carrier", "asset")

# Output sheets each focus reads (``OUTPUT_SHEETS_FOR_FOCUS`` in features/run/store/api.ts).
FOCUS_SHEETS: dict[str, list[str]] = {
    "generator": ["generators-p", "generators-r"],
    "bus": ["generators-p", "buses-marginal_price", "buses-v_mag_pu", "buses-v_ang"],
    "storageUnit": ["storage_units-p", "storage_units-state_of_charge", "storage_units-r"],
    "store": ["stores-e", "stores-p"],
    "branch": ["lines-p0", "lines-p1", "links-p0", "links-p1", "transformers-p0", "transformers-p1"],
    "process": ["processes-p0", "processes-p1"],
    "shuntImpedance": ["shunt_impedances-p", "shunt_impedances-q"],
}


def reads(focus: str, sheet: str) -> bool:
    """Whether the charts of ``focus`` use the output series ``sheet``; ``-r2``, ``-r3``, ... are further reserve products."""
    return sheet in FOCUS_SHEETS[focus] or re.sub(r"-r\d+$", "-r", sheet) in FOCUS_SHEETS[focus]


_GEN_FIELDS = [
    ("output", "Output", "MW", "mean", "outputSeries"),
    ("available", "Available output", "MW", "mean", "availableSeries"),
    ("curtailment", "Curtailment", "MW", "mean", "curtailmentSeries"),
    ("emissions", "Emissions", "tCO2e", "sum", "emissionsSeries"),
]
_BUS_GEN_KEYS = {
    "output": ("gen_output_by_bus", "Generator output"),
    "available": ("gen_available_by_bus", "Generator available"),
    "curtailment": ("gen_curtailment_by_bus", "Generator curtailment"),
    "emissions": ("gen_emissions_by_bus", "Generator emissions"),
}


def _opt(key: str, label: str, unit: str, rows: list[Row], series: list[Row], reducer: str, donut: bool = False) -> Row:
    return {"key": key, "label": label, "unit": unit, "rows": rows, "series": series, "reducer": reducer, "allowDonut": donut}


def _col_rows(points: list[Row], *fields: str) -> list[Row]:
    return [{"label": p["label"], "timestamp": p["timestamp"], **{f: p.get(f) for f in fields}} for p in points]


def _reserve_option(detail: Row) -> list[Row]:
    """Operating reserve held, one metric per product; none for a product that the asset held nothing of."""
    held = [("reserve", "Reserve held", detail.get("reserveSeries"))]
    held += [(f"reserve_{attr}", f"Reserve held, {p['name']}", p["points"]) for attr, p in (detail.get("moreReserve") or {}).items()]
    return [_opt(key, label, "MW", _col_rows(points, "reserve"), [{"key": "reserve", "label": "Reserve MW", "color": "#7c3aed"}], "mean")
            for key, label, points in held if points]


def _single_asset_options(details: dict[str, dict[str, Any]], focus: str, key: str, currency: str, carriers: list[Row]) -> list[Row]:
    d = details.get(FOCUS_KINDS[focus], {}).get(key)
    if not d:
        return []
    if focus == "generator":
        c = d.get("color") or carrier_color(d.get("carrier") or "Other", carriers)
        return [
            _opt("output", "Output", "MW", _col_rows(d["outputSeries"], "output"), [{"key": "output", "label": "Output MW", "color": c}], "mean"),
            _opt("available", "Available output", "MW", _col_rows(d["availableSeries"], "available"), [{"key": "available", "label": "Available MW", "color": "#0f766e"}], "mean"),
            _opt("curtailment", "Curtailment", "MW", _col_rows(d["curtailmentSeries"], "curtailment"), [{"key": "curtailment", "label": "Curtailment MW", "color": "#f59e0b"}], "mean"),
            _opt("emissions", "Emissions", "tCO2e", _col_rows(d["emissionsSeries"], "emissions"), [{"key": "emissions", "label": "Emissions tCO2e", "color": "#16a34a"}], "sum"),
            *_reserve_option(d),
        ]
    if focus == "bus":
        net = d["netSeries"]
        out = [
            _opt("load", "Load", "MW", _col_rows(net, "load"), [{"key": "load", "label": "Load MW", "color": "#f97316"}], "mean"),
            _opt("generation", "Generation", "MW", _col_rows(net, "generation"), [{"key": "generation", "label": "Generation MW", "color": "#0f766e"}], "mean"),
            _opt("smp", "SMP", f"{currency}/MWh", _col_rows(net, "smp"), [{"key": "smp", "label": f"SMP {currency}/MWh", "color": "#111827"}], "mean"),
            _opt("emissions", "Emissions", "tCO2e", _col_rows(net, "emissions"), [{"key": "emissions", "label": "Emissions tCO2e", "color": "#16a34a"}], "sum"),
        ]
        if d.get("hasVoltageMagnitude"):
            out.append(_opt("v_mag_pu", "Voltage magnitude", "p.u.", _col_rows(net, "v_mag_pu"), [{"key": "v_mag_pu", "label": "Voltage p.u.", "color": "#7c3aed"}], "mean"))
        if d.get("hasVoltageAngle"):
            out.append(_opt("v_ang", "Voltage angle", "deg/rad", _col_rows(net, "v_ang"), [{"key": "v_ang", "label": "Voltage angle", "color": "#8b5cf6"}], "mean"))
        return out
    if focus == "storageUnit":
        discharge = d["dischargeSeries"]
        power_rows = [
            {"label": p["label"], "timestamp": p["timestamp"], "charge": p["charge"],
             "discharge": (discharge[i]["discharge"] if i < len(discharge) else 0)}
            for i, p in enumerate(d["chargeSeries"])
        ]
        return [
            _opt("dispatch", "Dispatch", "MW", _col_rows(d["dispatchSeries"], "dispatch"), [{"key": "dispatch", "label": "Dispatch MW", "color": "#0f766e"}], "mean"),
            _opt("storage_power", "Storage power", "MW", power_rows,
                 [{"key": "charge", "label": "Charge MW", "color": "#0ea5e9"}, {"key": "discharge", "label": "Discharge MW", "color": "#f97316"}], "mean", True),
            _opt("state", "State of charge", "MWh", _col_rows(d["stateSeries"], "state"), [{"key": "state", "label": "State MWh", "color": "#14b8a6"}], "mean"),
            *_reserve_option(d),
        ]
    if focus == "store":
        return [
            _opt("energy", "Energy", "MWh", _col_rows(d["energySeries"], "energy"), [{"key": "energy", "label": "Energy MWh", "color": "#7c3aed"}], "mean"),
            _opt("power", "Power", "MW", _col_rows(d["powerSeries"], "power"), [{"key": "power", "label": "Power MW", "color": "#6d28d9"}], "mean"),
        ]
    if focus == "branch":
        return [
            _opt("terminal_flows", "Terminal flows", "MW", _col_rows(d["flowSeries"], "p0", "p1"),
                 [{"key": "p0", "label": "P0 MW", "color": "#0f766e"}, {"key": "p1", "label": "P1 MW", "color": "#0b5d56"}], "mean", True),
            _opt("loading", "Loading", "%", _col_rows(d["loadingSeries"], "loading"), [{"key": "loading", "label": "Loading %", "color": "#ea580c"}], "mean"),
            _opt("losses", "Losses", "MW", _col_rows(d["lossesSeries"], "losses"), [{"key": "losses", "label": "Losses MW", "color": "#dc2626"}], "mean"),
        ]
    if focus == "process":
        c = d.get("color") or carrier_color(d.get("carrier") or "Other", carriers)
        p1 = d["p1Series"]
        flow_rows = [
            {"label": p["label"], "timestamp": p["timestamp"], "p0": p["p0"], "p1": (p1[i]["p1"] if i < len(p1) else 0)}
            for i, p in enumerate(d["p0Series"])
        ]
        return [
            _opt("throughput", "Throughput", "MW", _col_rows(d["throughputSeries"], "throughput"), [{"key": "throughput", "label": "Throughput MW", "color": c}], "mean"),
            _opt("terminal_flows", "Terminal flows", "MW", flow_rows,
                 [{"key": "p0", "label": "P0 MW", "color": "#0f766e"}, {"key": "p1", "label": "P1 MW", "color": "#0b5d56"}], "mean", True),
        ]
    if focus == "shuntImpedance":
        return [
            _opt("active_power", "Active power", "MW", _col_rows(d["pSeries"], "p"), [{"key": "p", "label": "P MW", "color": "#0ea5e9"}], "mean"),
            _opt("reactive_power", "Reactive power", "MVar", _col_rows(d["qSeries"], "q"), [{"key": "q", "label": "Q MVar", "color": "#7c3aed"}], "mean"),
        ]
    return []


def _order_by_carrier_rows(carriers: list[Row], keys: list[str]) -> list[str]:
    ordered = [n for n in (string_value(r.get("name")).strip() for r in carriers) if n and n in keys]
    return ordered + [k for k in keys if k not in ordered]


def _generator_group_rows(
    details: dict[str, Row], gen_names: list[str], field: str, series_attr: str, group_by: str, carriers: list[Row],
) -> tuple[list[Row], list[Row]]:
    """Sum generator ``field`` per timestamp, keyed by carrier or by generator (``buildMultiGenMetric``)."""
    by_ts: dict[str, Row] = {}
    for name in gen_names:
        gen = details.get(name)
        if not gen:
            continue
        series_key = (gen.get("carrier") or "Unknown") if group_by == "carrier" else name
        for pt in gen[series_attr]:
            ts = string_value(pt.get("timestamp") if pt.get("timestamp") is not None else pt.get("label"))
            entry = by_ts.setdefault(ts, {"label": string_value(pt.get("label")), "timestamp": ts, "vals": {}})
            entry["vals"][series_key] = entry["vals"].get(series_key, 0) + number_value(pt.get(field))
    raw_keys: list[str] = []
    for entry in by_ts.values():
        for k in entry["vals"]:
            if k not in raw_keys:
                raw_keys.append(k)
    keys = _order_by_carrier_rows(carriers, raw_keys) if group_by == "carrier" else raw_keys
    rows = [
        {"label": e["label"], "timestamp": e["timestamp"], **e["vals"]}
        for e in sorted(by_ts.values(), key=lambda e: e["timestamp"])
    ]
    series = [
        {"key": k, "label": k,
         "color": carrier_color(k, carriers) if group_by == "carrier" else ((details.get(k) or {}).get("color") or hash_color(k))}
        for k in keys
    ]
    return rows, series


def _multi_asset_options(details: dict[str, dict[str, Any]], keys: list[str], focus: str, currency: str, carriers: list[Row]) -> list[Row]:
    """Merge the single-asset options of ``keys`` by metric, one column per asset (``buildMultiAssetOptions``)."""
    by_metric: dict[str, Row] = {}
    for asset in keys:
        for opt in _single_asset_options(details, focus, asset, currency, carriers):
            merged = by_metric.setdefault(opt["key"], {**_opt(opt["key"], opt["label"], opt["unit"], [], [], opt["reducer"]), "_rows": {}})
            row_map: dict[str, Row] = merged["_rows"]
            single = len(opt["series"]) == 1
            for s in opt["series"]:
                sk = asset if single else f"{asset}__{s['key']}"
                sl = asset if single else f"{asset} {s['label']}"
                if not any(x["key"] == sk for x in merged["series"]):
                    merged["series"].append({"key": sk, "label": sl, "color": hash_color(f"{focus}:{asset}:{s['key']}")})
                for row in opt["rows"]:
                    rid = f"{row.get('timestamp') or ''}|{row['label']}"
                    target = row_map.setdefault(rid, {"label": row["label"], "timestamp": row.get("timestamp")})
                    target[sk] = row.get(s["key"])
    out = []
    for m in by_metric.values():
        m["rows"] = list(m.pop("_rows").values())
        out.append(m)
    return out


def build_metric_options(
    details: dict[str, dict[str, Any]],
    model: Model,
    focus: str,
    keys: list[str],
    group_by: str = "carrier",
    currency: str = "$",
    bus_filter: list[str] | None = None,
    carrier_filter: list[str] | None = None,
) -> list[Row]:
    """Chart metrics of a non-system focus (``useMetricOptions``): ``[]`` = every asset of the kind.

    One key gives that asset's own metrics; several (or none) merge them, generators
    grouped by carrier or asset, a bus adding the output / availability / curtailment /
    emissions of the generators attached to it. ``details`` is :func:`derive_asset_details`'s
    output; ``bus_filter`` / ``carrier_filter`` narrow generators (buses narrow storage / stores).
    """
    carriers = model.get("carriers") or []
    kind = FOCUS_KINDS[focus]
    if len(keys) == 1:
        return _single_asset_options(details, focus, keys[0], currency, carriers)
    resolved = keys or list(details.get(kind, {}))
    buses, carrier_set = set(bus_filter or []), set(carrier_filter or [])
    gens = details.get("generators", {})
    if focus == "generator":
        names = [n for n in resolved if n in gens
                 and (not buses or gens[n]["bus"] in buses) and (not carrier_set or gens[n]["carrier"] in carrier_set)]
        out = []
        for field, label, unit, reducer, attr in _GEN_FIELDS:
            rows, series = _generator_group_rows(gens, names, field, attr, group_by, carriers)
            out.append(_opt(field, label, unit, rows, series, reducer, group_by == "carrier"))
        if holders := [n for n in names if gens[n].get("reserveSeries")]:
            rows, series = _generator_group_rows(gens, holders, "reserve", "reserveSeries", group_by, carriers)
            out.append(_opt("reserve", "Reserve held", "MW", rows, series, "mean", group_by == "carrier"))
        more = {attr: p["name"] for n in names for attr, p in (gens[n].get("moreReserve") or {}).items()}
        for attr, title in sorted(more.items(), key=lambda kv: int(kv[0][1:])):
            held = {n: {**gens[n], "held": gens[n]["moreReserve"][attr]["points"]} for n in names if attr in (gens[n].get("moreReserve") or {})}
            rows, series = _generator_group_rows(held, list(held), "reserve", "held", group_by, carriers)
            out.append(_opt(f"reserve_{attr}", f"Reserve held, {title}", "MW", rows, series, "mean", group_by == "carrier"))
        return out
    if focus in ("storageUnit", "store"):
        group = details.get(kind, {})
        names = [n for n in resolved if (group.get(n) or {}).get("bus", "") in buses] if buses else resolved
        return _multi_asset_options(details, names, focus, currency, carriers)
    if focus == "bus":
        base = _multi_asset_options(details, resolved, focus, currency, carriers)
        attached = [g["name"] for g in gens.values() if g["bus"] in set(resolved)]
        extra = []
        for field, _label, unit, reducer, attr in _GEN_FIELDS:
            key, label = _BUS_GEN_KEYS[field]
            rows, series = _generator_group_rows(gens, attached, field, attr, group_by, carriers)
            extra.append(_opt(key, label, unit, rows, series, reducer, group_by == "carrier"))
        return base + extra
    return _multi_asset_options(details, resolved, focus, currency, carriers)
