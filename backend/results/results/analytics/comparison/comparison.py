"""Cross-run comparison: the data of the comparison matrix, one entry per run."""
from __future__ import annotations

import math
import re
from typing import Any

from backend.app.hook_registry.table import use

from ..assets.details import Row, fmt, number_value, string_value

is_shedding = use("utils.is_shedding")


def _installed_mw(solved: dict[str, Any] | None, input_row: Row) -> tuple[float, bool]:
    opt = (solved or {}).get("p_nom_opt")
    if opt is not None and opt != "":
        try:
            if math.isfinite(float(opt)):
                return number_value(opt), True
        except (TypeError, ValueError):
            pass
    return number_value(input_row.get("p_nom")), False


def installed_capacity(model_static: dict[str, Any] | None, outputs_static: dict[str, Any] | None) -> dict[str, Any]:
    """Installed capacity by carrier from the run's input topology + solved ``p_nom_opt``."""
    root = model_static or {}
    solved = (outputs_static or {})
    solved_gen = solved.get("generators") or {}
    solved_stor = solved.get("storage_units") or {}
    by_carrier: dict[str, float] = {}
    gen_cap = 0.0
    gen_solved = True
    for r in root.get("generators") or []:
        name = string_value(r.get("name"))
        if not name or is_shedding(name):
            continue
        mw, ok = _installed_mw(solved_gen.get(name), r)
        gen_solved = gen_solved and ok
        gen_cap += mw
        carrier = string_value(r.get("carrier")) or "Other"
        by_carrier[carrier] = by_carrier.get(carrier, 0.0) + mw
    stor_cap = 0.0
    stor_solved = True
    for r in root.get("storage_units") or []:
        name = string_value(r.get("name"))
        if not name:
            continue
        mw, ok = _installed_mw(solved_stor.get(name), r)
        stor_solved = stor_solved and ok
        stor_cap += mw
    mix = [
        {"label": k, "value": v}
        for k, v in sorted(((k, v) for k, v in by_carrier.items() if v > 0), key=lambda kv: -kv[1])
    ]
    return {"mix": mix, "genCapMw": gen_cap, "storCapMw": stor_cap, "genSolved": gen_solved, "storSolved": stor_solved}


def split_capacity_summary(base: list[dict[str, Any]], info: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Replace the single Installed capacity / Reserve position KPIs by the generator + storage split."""
    if not info:
        return base

    def mw(n: float) -> str:
        return f"{fmt(n)} MW"

    peak = 0.0
    for s in base:
        if re.fullmatch(r"peak demand", string_value(s.get("label")).strip(), re.I):
            peak = number_value(re.sub(r"[^\d.\-]", "", string_value(s.get("value")))) or 0.0
            break
    out: list[dict[str, Any]] = []
    for item in base:
        label = string_value(item.get("label")).strip()
        if re.fullmatch(r"installed capacity", label, re.I):
            out.append({"label": "Generator capacity", "value": mw(info["genCapMw"]),
                        "detail": "installed (solved p_nom_opt)" if info["genSolved"]
                        else "installed (input p_nom — solved capacity unavailable)"})
            out.append({"label": "Storage capacity", "value": mw(info["storCapMw"]),
                        "detail": "installed (solved p_nom_opt)" if info["storSolved"]
                        else "installed (input p_nom — solved capacity unavailable)"})
        elif re.fullmatch(r"reserve position", label, re.I):
            out.append({"label": "Generator reserve", "value": mw(info["genCapMw"] - peak),
                        "detail": "generator capacity vs peak demand"})
            out.append({"label": "Storage reserve", "value": mw(info["storCapMw"] - peak),
                        "detail": "storage capacity vs peak demand"})
        else:
            out.append(item)
    return out


COMPARISON_TOPICS = ("kpi", "generation-mix", "installed-capacity", "cost", "emissions", "capacity", "generation-time", "statistics")
#: Points of each dispatch series when the request states none. 0 in the request = every snapshot.
DEFAULT_TS_POINTS = 600


def run_comparison_entry(name: str, analytics: dict[str, Any], topics: list[str], max_points: int = DEFAULT_TS_POINTS) -> dict[str, Any]:
    """One scenario column of the comparison matrix, from a run's analytics bundle.

    The ``statistics`` topic is not filled here: it needs the rebuilt networks of
    every run in one ``NetworkCollection`` and is attached by the router
    (:func:`backend.results.results.analytics.comparison.collection.collection_statistics`, P39).
    """
    result = analytics.get("result") or {}
    info = installed_capacity(analytics.get("modelStatic"), (result.get("outputs") or {}).get("static"))
    entry: dict[str, Any] = {"name": name, "label": analytics.get("label") or name}
    if "kpi" in topics:
        entry["summary"] = split_capacity_summary(result.get("summary") or [], info)
    if "generation-mix" in topics:
        entry["carrierMix"] = [{"label": m.get("label"), "value": m.get("value")} for m in result.get("carrierMix") or []]
    if "installed-capacity" in topics:
        entry["capacityMix"] = info["mix"]
        entry["generatorCapacityMw"] = info["genCapMw"]
        entry["storageCapacityMw"] = info["storCapMw"]
    if "cost" in topics:
        entry["costBreakdown"] = [{"label": c.get("label"), "value": c.get("value")} for c in result.get("costBreakdown") or []]
    if "emissions" in topics:
        entry["emissionsByCarrier"] = [
            {"label": c.get("carrier"), "value": c.get("emissions_tco2")}
            for c in (result.get("emissionsBreakdown") or {}).get("byCarrier") or []
        ]
    if "capacity" in topics:
        entry["expansion"] = [
            {"name": a.get("name"), "carrier": a.get("carrier"), "installedMw": a.get("p_nom_mw"),
             "optimisedMw": a.get("p_nom_opt_mw")}
            for a in result.get("expansionResults") or []
        ]
    if "generation-time" in topics:
        series = result.get("dispatchSeries") or []
        stride = max(1, math.ceil(len(series) / max_points)) if max_points > 0 else 1
        entry["dispatchSeries"] = series[::stride]
        entry["dispatchStride"] = stride
    return entry
