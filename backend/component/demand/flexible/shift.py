"""Demand response — shiftable load (M2): the old settings, read into the common flexible-demand format.

:func:`shift_resources` and :func:`elastic_resources` turn ``demandResponseConfig`` into :class:`.flex.FlexResource` records, and
the builders of :mod:`.flex_network` make the components, as for any resource of the format (``docs/flexible-demand.md`` section 5).

Distinct from load shedding (which *drops* demand at a penalty), demand response
here *moves* demand in time while conserving total energy: consumption fills
cheap hours and empties expensive ones. Each shiftable load is rewired into the
standard PyPSA demand-shifting pattern:

    parent_bus ──Link(η=1)──▶ dr_bus ──▶ Load L
                                dr_bus ──▶ Store (e_cyclic)

The Link carries the actual grid draw (bounded so it can pre-consume above the
load's peak); the cyclic Store buffers the timing difference between grid draw
and the load's nominal profile, so total drawn energy over the horizon equals
total demanded energy. The Store's energy capacity (power × duration) bounds how
much can be shifted at once. Nothing is curtailed and no new energy is created.

Feasibility: the Link alone can always meet the load (``p_nom ≥ peak``), so the
trivial "Link = load, Store idle" solution exists — demand response never makes a
model infeasible, it only ever lowers cost.
"""
from __future__ import annotations

import math
from typing import Any

import pypsa

from backend.app.hook_registry.table import use

from .flex import REDUCE, SHIFT, FlexResource
from .flex_network import (
    ELASTIC_CARRIER,
    LOAD_BUS,
    LOAD_LINK,
    LOAD_STORE,
    UNSERVED,
    add_load_bus,
    add_shift_store,
    add_unserved,
    names_built,
)

input_of = use("required_inputs.input_of")
weighted_sum = use("utils.weighted_sum")
number_of = use("utils.number")


def _load_peak(network: pypsa.Network, load: str) -> float:
    """Peak demand (MW) of a load, from its time series or static ``p_set``."""
    try:
        if load in network.loads_t.p_set.columns:
            v = float(network.loads_t.p_set[load].abs().max())
            if v > 0:
                return v
    except Exception:  # noqa: BLE001
        pass
    try:
        return abs(float(network.loads.at[load, "p_set"]))
    except Exception:  # noqa: BLE001
        return 0.0


def _chosen(network: pypsa.Network, loads: list[str] | None, notes: list[str]) -> dict[str, float]:
    """The chosen loads (empty = all) with demand on a known bus, and their peak in MW. Names that are not in the model are noted."""
    wanted = set(loads or [])
    if gone := sorted(wanted - set(map(str, network.loads.index))):
        notes.append(f"Demand response: the settings name load(s) that are not in the model, so nothing is done for them: {', '.join(gone)}.")
    out: dict[str, float] = {}
    for load in map(str, network.loads.index):
        if (wanted and load not in wanted) or str(network.loads.at[load, "bus"]) not in network.buses.index:
            continue
        peak = _load_peak(network, load)
        if peak > 0:
            out[load] = peak
    return out


def shift_resources(peaks: dict[str, float], shift_fraction: float, max_shift_hours: float) -> list[FlexResource]:
    """One ``shift`` record per load: draw up to peak plus buffer power, buffer = share of the peak x hours."""
    out = []
    for load, peak in peaks.items():
        shift_power = shift_fraction * peak
        out.append(FlexResource(name=load, kind=SHIFT, load=load, p_min_mw=0.0, p_max_mw=peak + shift_power, energy_mwh=shift_power * max_shift_hours))
    return out


def elastic_resources(peaks: dict[str, float], fraction: float, wtp_max: float, tiers: int) -> list[FlexResource]:
    """``tiers`` ``reduce`` records per load, equal blocks of ``fraction`` of the peak, each at the middle of its step of the demand curve."""
    return [
        FlexResource(name=f"{load}_{k}", kind=REDUCE, load=load, p_min_mw=0.0, p_max_mw=fraction * peak / tiers, cost=wtp_max * (1.0 - (k + 0.5) / tiers))
        for load, peak in peaks.items() for k in range(tiers)
    ]


def _needed(value: Any, key: str, switch: str) -> float:
    if value in (None, ""):
        raise input_of("demandResponseConfig", key).error(why=f"{switch} is on")
    given = input_of("demandResponseConfig", key)
    number = number_of(value, default=math.nan)
    low, high, whole = _RANGES[key]
    if not low <= number <= high or (whole and number != int(number)):
        bounds = f"{low:g} or more" if high == math.inf else f"from {low:g} to {high:g}"
        raise ValueError(f"Demand response: {given.what[0].lower()}{given.what[1:]} (demandResponseConfig.{key}) must be a {'whole ' if whole else ''}number {bounds}, got {value!r}.")
    return number


#: Least and greatest value of each number, and whether it is a whole one.
_RANGES = {"shiftFraction": (0.0, 1.0, False), "maxShiftHours": (0.0, math.inf, False), "elasticFraction": (0.0, 1.0, False),
           "elasticTiers": (1.0, math.inf, True), "wtpMax": (0.0, math.inf, False)}


def refuse_incomplete(shift: dict[str, Any], elastic: dict[str, Any]) -> None:
    """Refuse settings that are on and lack a number, before anything is built. ``ValueError`` names every one and where to enter it."""
    asked = [(shift, name, key, "shiftable demand") for name, key in (("shift_fraction", "shiftFraction"), ("max_shift_hours", "maxShiftHours"))]
    asked += [(elastic, name, key, "price-elastic demand") for name, key in (("fraction", "elasticFraction"), ("tiers", "elasticTiers"), ("wtp_max", "wtpMax"))]
    faults = []
    for values, name, key, switch in asked:
        if values["enabled"]:
            try:
                _needed(values[name], key, switch)
            except ValueError as exc:
                faults.append(str(exc))
    if faults:
        raise ValueError(" ".join(faults))


def apply_demand_response(
    network: pypsa.Network,
    notes: list[str],
    *,
    enabled: bool = False,
    loads: list[str] | None = None,
    shift_fraction: float | None = None,
    max_shift_hours: float | None = None,
) -> None:
    """Rewire selected loads into the shiftable (DR bus + Link + Store) pattern.

    Args:
        loads: load names to make shiftable; empty/``None`` = all loads.
        shift_fraction: buffer power as a fraction of each load's peak (0–1).
        max_shift_hours: buffer duration; Store ``e_nom`` = power × hours.

    Raises:
        ValueError: it is enabled without one of the two numbers.
    """
    if not enabled:
        return
    shift_fraction = _needed(shift_fraction, "shiftFraction", "shiftable demand")
    max_shift_hours = _needed(max_shift_hours, "maxShiftHours", "shiftable demand")
    if shift_fraction <= 0 or max_shift_hours <= 0:
        notes.append("Demand response enabled but shift fraction/hours are zero — no loads shifted.")
        return
    count = 0
    for r in shift_resources(_chosen(network, loads, notes), shift_fraction, max_shift_hours):
        if LOAD_BUS + r.load in network.buses.index:
            continue
        add_load_bus(network, r.load, float(r.p_max_mw or 0.0))
        add_shift_store(network, r.load, float(r.energy_mwh or 0.0))
        count += 1

    if count:
        notes.append(
            f"Demand response: {count} load(s) made shiftable "
            f"(buffer {shift_fraction * 100:.0f}% of peak × {max_shift_hours:.0f} h)."
        )
    else:
        notes.append("Demand response enabled but no eligible loads found.")


_ELASTIC_PREFIX = UNSERVED


def apply_price_elastic(
    network: pypsa.Network,
    notes: list[str],
    *,
    enabled: bool = False,
    loads: list[str] | None = None,
    fraction: float | None = None,
    wtp_max: float | None = None,
    tiers: int | None = None,
) -> None:
    """Make a slice of demand price-elastic via a stepped willingness-to-pay curve.

    Unlike shedding (one very-high VOLL tier), this splits an ``fraction`` slice of
    each load into ``tiers`` blocks whose willingness-to-pay ramps DOWN from
    ``wtp_max`` toward 0 — a linear demand curve. Each block is a shedding-style
    generator priced at its WTP, so it "serves" (i.e. the demand goes unmet) only
    when the LMP exceeds that block's value. Named with the ``load_shedding_``
    prefix so it's excluded from energy/emissions/mix like other shedding.

    The blocks sit on the load's current bus, not behind a link as in the format, so with little demand
    they can take off more than the load uses. Kept, because it is what these settings have always solved.

    Raises:
        ValueError: it is enabled without ``fraction``, ``wtp_max`` or ``tiers``.
    """
    if not enabled:
        return
    fraction = _needed(fraction, "elasticFraction", "price-elastic demand")
    tiers = int(_needed(tiers, "elasticTiers", "price-elastic demand"))
    wtp_max = _needed(wtp_max, "wtpMax", "price-elastic demand")
    if fraction <= 0 or wtp_max <= 0:
        notes.append("Price-elastic demand enabled but fraction/WTP are zero — no elastic blocks added.")
        return
    peaks = _chosen(network, loads, notes)
    for r in elastic_resources(peaks, fraction, wtp_max, tiers):
        if UNSERVED + r.name not in network.generators.index:
            add_unserved(network, r.name, str(network.loads.at[r.load, "bus"]), float(r.p_max_mw or 0.0), float(r.cost or 0.0), ELASTIC_CARRIER)

    if count := len(peaks):
        notes.append(
            f"Price-elastic demand: {count} load(s) with {tiers}-tier WTP curve "
            f"({fraction * 100:.0f}% of peak, WTP ≤ {wtp_max:.0f})."
        )
    else:
        notes.append("Price-elastic demand enabled but no eligible loads found.")


def build_price_elastic(network: pypsa.Network) -> dict[str, Any] | None:
    """Post-solve elastic-demand outcome, or ``None`` if none configured/reduced.

    Reports demand voluntarily reduced (elastic blocks that cleared because the
    LMP beat their WTP) per load and system-wide, plus the volume-weighted average
    WTP of the reduced demand.
    """
    if not getattr(network, "is_solved", False):
        return None
    own = names_built(network)  # resources of the common format report in ``flexDemand``
    elastic = [str(g) for g in network.generators.index if str(g).startswith(_ELASTIC_PREFIX) and str(g) not in own]
    if not elastic:
        return None
    w = network.snapshot_weightings["objective"].reindex(network.snapshots).fillna(1.0)
    gp = network.generators_t.p

    per_load: dict[str, dict[str, float]] = {}
    total_reduced = 0.0
    for g in elastic:
        if g not in gp.columns:
            continue
        energy = float(weighted_sum(gp[g].clip(lower=0.0), w))
        if energy <= 1e-9:
            continue
        load = g[len(_ELASTIC_PREFIX):].rsplit("_", 1)[0]
        wtp = float(network.generators.at[g, "marginal_cost"])
        bucket = per_load.setdefault(load, {"reducedMWh": 0.0, "wtpValue": 0.0})
        bucket["reducedMWh"] += energy
        bucket["wtpValue"] += energy * wtp
        total_reduced += energy

    if total_reduced <= 1e-9:
        return None
    loads_out = [
        {
            "name": name,
            "reducedMWh": round(v["reducedMWh"], 1),
            "avgWtp": round(v["wtpValue"] / v["reducedMWh"], 2) if v["reducedMWh"] > 0 else 0.0,
        }
        for name, v in per_load.items()
    ]
    loads_out.sort(key=lambda r: r["reducedMWh"], reverse=True)
    return {"loads": loads_out, "totalReducedMWh": round(total_reduced, 1)}


def build_demand_response(network: pypsa.Network) -> dict[str, Any] | None:
    """Post-solve DR outcome per shiftable load, or ``None`` if none were shifted.

    Returns ``{"loads": [{name, shiftedMWh, peakBeforeMW, peakAfterMW,
    peakReductionPct}], "totalShiftedMWh"}``. ``shiftedMWh`` is the energy
    released from the buffer (Store discharge); the peaks compare the load's
    nominal profile against the actual grid draw on the DR Link.
    """
    if not getattr(network, "is_solved", False):
        return None
    own = names_built(network)  # resources of the common format report in ``flexDemand``
    dr_links = [str(link) for link in network.links.index if str(link).startswith(LOAD_LINK) and str(link) not in own]
    if not dr_links:
        return None
    w = network.snapshot_weightings["objective"].reindex(network.snapshots).fillna(1.0)
    store_p = network.stores_t.p if len(network.stores.index) else None
    link_p0 = network.links_t.p0

    loads_out: list[dict[str, Any]] = []
    total_shifted = 0.0
    for link in dr_links:
        name = link[len(LOAD_LINK):]
        store = LOAD_STORE + name
        shifted = 0.0
        if store_p is not None and store in store_p.columns:
            # Positive store p = discharge (energy released back to the load).
            shifted = float(weighted_sum(store_p[store].clip(lower=0.0), w))
        demand = network.loads_t.p_set[name] if name in network.loads_t.p_set.columns else None
        peak_before = float(demand.max()) if demand is not None and len(demand) else 0.0
        peak_after = float(link_p0[link].max()) if link in link_p0.columns else peak_before
        reduction = (1.0 - peak_after / peak_before) * 100.0 if peak_before > 0 else 0.0
        loads_out.append({
            "name": name,
            "shiftedMWh": round(shifted, 1),
            "peakBeforeMW": round(peak_before, 1),
            "peakAfterMW": round(peak_after, 1),
            "peakReductionPct": round(reduction, 1),
        })
        total_shifted += shifted

    loads_out.sort(key=lambda r: r["shiftedMWh"], reverse=True)
    return {"loads": loads_out, "totalShiftedMWh": round(total_shifted, 1)}
