"""EV fleet outcome read from a solved network (fleets are ``StorageUnit`` rows ``ev_<f>`` with carrier ``EV``).

Algorithm (fleet f; energies weighted by the ``generators`` weights w_t, money by the ``objective`` weights o_t):
    $$ C = \\sum_t w_t\\, p^{store}_t, \\quad V = \\sum_t w_t\\, p^{dispatch}_t, \\quad D = -\\sum_t w_t\\, \\mathrm{inflow}_t $$
    $$ \\text{cost} = \\sum_t o_t \\lambda_t p^{store}_t, \\quad \\text{revenue} = \\sum_t o_t \\lambda_t p^{dispatch}_t,
       \\quad \\text{cycles} = \\sum_t w_t\\, p^{dispatch}_t / (\\eta_d E) $$
    ASCII: charged = sum(w * p_store); v2g = sum(w * p_dispatch); driving = -sum(w * inflow);
           cost = sum(o * price * p_store); revenue = sum(o * price * p_dispatch); cycles = v2g / eta_d / E.

Symbols: p^store, p^dispatch the unit's charge and discharge at the grid bus [MW]; inflow the driving drain (negative)
[MW]; lambda_t the grid bus's marginal price [currency/MWh]; eta_d discharge efficiency [-]; E the fleet battery =
p_nom x max_hours [MWh]; C, V, D in MWh.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from .fleet import CARRIER, PREFIX

weighted_sum = use("utils.weighted_sum")

_EPS = 1e-9


def network_fleets(network: pypsa.Network) -> list[str]:
    """Fleets a built network carries (storage units ``ev_<f>`` with carrier ``EV``)."""
    su = network.storage_units
    return [str(n)[len(PREFIX):] for n in su.index if str(n).startswith(PREFIX) and str(su.at[n, "carrier"]) == CARRIER]


def _column(frame: pd.DataFrame, name: str, index: pd.Index) -> pd.Series:
    return frame[name] if name in frame.columns else pd.Series(0.0, index=index)


def build_ev_fleets(network: pypsa.Network) -> dict[str, Any] | None:
    """Per-fleet charging, V2G and driving energy, peaks, energy cost and V2G revenue; ``None`` without fleets.

    Returns:
        ``{"fleets": [{name, bus, batteryMWh, chargedMWh, v2gMWh, drivingMWh, peakChargeMW, peakV2gMW,
        chargingCost, v2gRevenue, degradationCost, v2gCycles, avgChargePrice, avgV2gPrice}], "totalChargedMWh",
        "totalV2gMWh", "totalDrivingMWh"}``. Energies at the grid bus (driving at the battery), money in the
        model's currency.
    """
    if not getattr(network, "is_solved", False):
        return None
    fleets = network_fleets(network)
    if not fleets:
        return None
    snapshots = network.snapshots
    w = network.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0)
    o = network.snapshot_weightings["objective"].reindex(snapshots).fillna(1.0)
    prices = network.buses_t.marginal_price
    su, sut = network.storage_units, network.storage_units_t

    out: list[dict[str, Any]] = []
    for name in fleets:
        unit = PREFIX + name
        bus = str(su.at[unit, "bus"])
        price = _column(prices, bus, snapshots).fillna(0.0)
        store = _column(sut.p_store, unit, snapshots).clip(lower=0.0)
        dispatch = _column(sut.p_dispatch, unit, snapshots).clip(lower=0.0)
        inflow = _column(sut.inflow, unit, snapshots)
        e_nom = float(su.at[unit, "p_nom_opt"] if "p_nom_opt" in su.columns else su.at[unit, "p_nom"]) * float(su.at[unit, "max_hours"])
        eta_d = float(su.at[unit, "efficiency_dispatch"])
        charged, delivered = float(weighted_sum(store, w)), float(weighted_sum(dispatch, w))
        cost, revenue = float(weighted_sum(store * price, o)), float(weighted_sum(dispatch * price, o))
        paid, sold = float(weighted_sum(store, o)), float(weighted_sum(dispatch, o))
        out.append({
            "name": name,
            "bus": bus,
            "batteryMWh": round(e_nom, 3),
            "chargedMWh": round(charged, 3),
            "v2gMWh": round(delivered, 3),
            "drivingMWh": round(float(weighted_sum(-inflow.clip(upper=0.0), w)), 3),
            "peakChargeMW": round(float(store.max()), 3),
            "peakV2gMW": round(float(dispatch.max()), 3),
            "chargingCost": round(cost, 2),
            "v2gRevenue": round(revenue, 2),
            "degradationCost": round(sold * float(su.at[unit, "marginal_cost"]), 2),
            "v2gCycles": round(delivered / eta_d / e_nom, 3) if e_nom > _EPS and eta_d > _EPS else 0.0,
            "avgChargePrice": round(cost / paid, 2) if paid > _EPS else None,
            "avgV2gPrice": round(revenue / sold, 2) if sold > _EPS else None,
        })
    out.sort(key=lambda r: r["chargedMWh"], reverse=True)
    return {
        "fleets": out,
        "totalChargedMWh": round(sum(r["chargedMWh"] for r in out), 3),
        "totalV2gMWh": round(sum(r["v2gMWh"] for r in out), 3),
        "totalDrivingMWh": round(sum(r["drivingMWh"] for r in out), 3),
    }
