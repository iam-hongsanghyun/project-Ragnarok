"""KPI strip of a run (the server twin of ``KpiStripCard.tsx``).

Algorithm (KPI strip):
    $$\\text{LF} = \\frac{\\bar P}{P_{peak}},\\quad
      \\bar P = \\frac{\\sum_t w_t P_t}{\\sum_t w_t},\\quad
      \\text{RES} = 100\\,\\frac{\\sum_{c\\in R} E_c}{\\sum_c E_c}$$
    ASCII: LF = avg_load / peak_load; avg_load = sum(w_t * P_t) / sum(w_t);
    RES% = 100 * renewable_MWh / total_dispatch_MWh.
    P_t = load on the electricity buses at snapshot t (MW), served or not; w_t = hours of the snapshot (h);
    P_peak = max P_t (MW); E_c = dispatch of carrier c (MWh).
    A result without its load series has avg_load = total_dispatch_MWh / modelled hours and the peak of its summary (whole MW).
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable

from backend.app.hook_registry.table import use
from backend.app.utils.renewables import carrier_renewable_class
from ..assets.details import fmt, Model, number_value, Row, string_value

_is_electricity = use("results_engine.is_electricity")


def _storage_carriers(model: Model) -> set[str]:
    out: set[str] = set()
    for sheet in ("storage_units", "stores"):
        for row in model.get(sheet) or []:
            c = string_value(row.get("carrier"))
            if c:
                out.add(c)
    return out


def _converted_carriers(model: Model) -> set[str]:
    """Carriers of Link / Process rows: electricity they put on a bus is converted fuel (a CCGT, a
    co-fired turbine, a fuel cell), not renewable generation, so the KPI share counts it as non-renewable."""
    out: set[str] = set()
    for sheet in ("links", "processes"):
        for row in model.get(sheet) or []:
            c = string_value(row.get("carrier"))
            if c:
                out.add(c)
    return out


def is_renewable_carrier(carrier: str, carrier_row: Row | None, storage_carriers: set[str]) -> bool:
    """True only when the carrier row explicitly sets ``renewable`` to true (never guessed from CO2 or name)."""
    cls = carrier_renewable_class(carrier_row)
    if cls is not None:
        return cls
    if carrier in storage_carriers:
        return False
    return False


def _summary_value(result: dict[str, Any], *labels: str) -> str | None:
    for label in labels:
        for item in result.get("summary") or []:
            if item.get("label") == label:
                return string_value(item.get("value"))
    return None


def compute_kpis(
    result: dict[str, Any],
    carriers: list[Row],
    storage_carriers: set[str] | None,
    currency_symbol: str,
    system_load_per_snapshot: Callable[[], list[float]] | None = None,
    converted_carriers: set[str] | None = None,
    electricity_load: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """The nine headline metrics of the KPI strip for one run.

    ``renewableSharePct`` = 100 x renewable electricity / all electricity supplied to the electricity
    buses (``carrierMix``). Renewable classification comes strictly from each carrier's explicit
    ``renewable`` attribute (``true`` / ``false``); carriers without it are reported under
    ``Not classified`` (``notClassifiedSharePct``, ``notClassifiedCarriers``) and never guessed
    from ``co2_emissions`` or carrier name.

    ``electricity_load`` = (peak MW, mean MW) of the load (:func:`electricity_load_mw`); without it both come from the
    summary and the dispatch.

    ``carriers`` are the model's ``carriers`` rows (for ``renewable``);
    ``system_load_per_snapshot`` is a lazy fallback used only when the summary
    has no ``Peak demand`` (or ``snapshotCount * snapshotWeight`` is 0).
    Numeric fields are ``None`` where the TS shows an em dash (or ``Not classified``).
    """
    carrier_mix = result.get("carrierMix") or []
    run_meta = result.get("runMeta") or {}
    total_dispatch = sum(number_value(m.get("value")) for m in carrier_mix)

    prices = [
        float(p["value"]) for p in result.get("systemPriceSeries") or []
        if isinstance(p.get("value"), (int, float)) and math.isfinite(p["value"])
    ]
    # Load-weighted run average (n.statistics.prices(weighting="load")); a run stored before
    # ``runMeta.averageSystemPrice`` existed falls back to the unweighted series mean.
    stored_avg = (result.get("runMeta") or {}).get("averageSystemPrice")
    if isinstance(stored_avg, (int, float)) and not isinstance(stored_avg, bool) and math.isfinite(stored_avg):
        avg_price = float(stored_avg)
    else:
        avg_price = sum(prices) / len(prices) if prices else 0.0
    min_price = min(prices) if prices else None
    max_price = max(prices) if prices else None

    emissions = _summary_value(result, "System emissions")

    total_cost = _summary_value(result, "Total cost", "System cost")
    cost_parts = [
        float(c["value"]) for c in result.get("costBreakdown") or []
        if isinstance(c.get("value"), (int, float)) and math.isfinite(c["value"])
    ]
    cost_total_value = sum(cost_parts) if cost_parts else None
    if total_cost is None and cost_total_value is not None:
        total_cost = f"{currency_symbol}{fmt(cost_total_value)}"

    peak_text = _summary_value(result, "Peak demand")
    peak_from_summary = math.nan
    if peak_text is not None:
        cleaned = re.sub(r"[^\d.\-]", "", peak_text)
        try:
            peak_from_summary = float(cleaned)
        except ValueError:
            peak_from_summary = math.nan

    system_load: list[float] | None = None

    def load() -> list[float]:
        nonlocal system_load
        if system_load is None:
            system_load = system_load_per_snapshot() if system_load_per_snapshot else []
        return system_load

    peak_load: float | None
    if math.isfinite(peak_from_summary):
        peak_load = peak_from_summary
    else:
        peak_load = max(load()) if load() else None

    # Modelled hours = the sum of PyPSA's snapshot weightings (``runMeta.modeledHours``); a run stored before
    # the field existed falls back to count x the run's uniform hours-per-snapshot.
    stored_hours = number_value(run_meta.get("modeledHours"))
    modeled_hours = stored_hours if stored_hours > 0 else number_value(run_meta.get("snapshotCount")) * number_value(run_meta.get("snapshotWeight"))
    if modeled_hours > 0:
        avg_load: float | None = total_dispatch / modeled_hours
    elif load():
        avg_load = sum(load()) / len(load())
    else:
        avg_load = None
    if electricity_load is not None:
        peak_load, avg_load = electricity_load
    load_factor = avg_load / peak_load if peak_load and avg_load else None

    by_name = {string_value(c.get("name")): c for c in carriers}
    storage = (storage_carriers or set()) | (converted_carriers or set())
    renewable_mwh = 0.0
    not_classified_mwh = 0.0
    not_classified_carriers: list[str] = []
    classified_any = False
    for m in carrier_mix:
        label = string_value(m.get("label"))
        val = number_value(m.get("value"))
        cls = carrier_renewable_class(by_name.get(label))
        if cls is True:
            renewable_mwh += val
            classified_any = True
        elif cls is False:
            classified_any = True
        elif label in storage:
            classified_any = True
        else:
            not_classified_mwh += val
            if label and val != 0:
                not_classified_carriers.append(label)
    not_classified_share = not_classified_mwh / total_dispatch * 100 if total_dispatch > 0 else 0.0
    if total_dispatch <= 0:
        renewable_share: float | None = 0.0
    elif not classified_any and not_classified_mwh > 0:
        renewable_share = None
    else:
        renewable_share = renewable_mwh / total_dispatch * 100

    return {
        "totalCost": total_cost,
        "dispatchMwh": total_dispatch,
        "avgPrice": avg_price,
        "minPrice": min_price,
        "maxPrice": max_price,
        "peakLoadMw": peak_load,
        "loadFactor": load_factor,
        "renewableSharePct": renewable_share,
        "notClassifiedSharePct": not_classified_share,
        "notClassifiedCarriers": sorted(set(not_classified_carriers)),
        "emissions": emissions,
        "snapshotCount": run_meta.get("snapshotCount"),
        "snapshotWeightHours": run_meta.get("snapshotWeight"),
        "currencySymbol": currency_symbol,
    }


def electricity_load_mw(rows: list[tuple[Row, float]], model: Model) -> tuple[float, float] | None:
    """(peak MW, mean MW) of the load on the electricity buses; of every bus when the model has none of them.

    Args:
        rows: ``(row of the output sheet loads-p, hours it stands for)`` of the snapshots.
        model: the static sheets of the run (``buses``, ``loads``).
    """
    hours = sum(h for _, h in rows)
    if not hours > 0:
        return None
    other = {string_value(b.get("name")) for b in model.get("buses") or [] if not _is_electricity(b.get("carrier"))}
    if len(other) == len(model.get("buses") or []):
        other = set()
    skip = {string_value(r.get("name")) for r in model.get("loads") or [] if string_value(r.get("bus")) in other} | {"snapshot", "period"}
    mw = [sum(number_value(v) for k, v in row.items() if k not in skip) for row, _ in rows]
    return max(mw), sum(p * h for p, (_, h) in zip(mw, rows, strict=True)) / hours


def system_load_series(asset_buses: dict[str, Any]) -> list[float]:
    """Positive system load per snapshot, summed over the buses' ``netSeries``."""
    details = list(asset_buses.values())
    n = len(details[0]["netSeries"]) if details else 0
    out = []
    for i in range(n):
        s = sum((d["netSeries"][i]["load"] if i < len(d["netSeries"]) else 0.0) for d in details)
        if s > 0:
            out.append(s)
    return out
