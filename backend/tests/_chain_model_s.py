"""Model S of docs/optimisation-chain.md §5.1: 3 buses, 60 days hourly, thermal units, wind, solar, a reservoir with inflow, a battery, a CO2 cap.

One full solve takes seconds. It gives the reference cost ``C*`` every step of the chain is compared with. Every size and number is a field
of :class:`SizeS`; a test that needs another system states only what differs: ``model_s(SizeS(co2_cap=None))``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Plant:
    """A generator. ``co2``: t per MWh of fuel; ``capital``: currency per MW for the whole run; ``unit_mw``: size of one unit that fails (MW)."""

    bus: str
    p_nom: float  # MW
    marginal: float = 0.0  # currency/MWh
    efficiency: float = 1.0
    co2: float = 0.0
    capital: float = 0.0
    unit_mw: float | None = None
    outage_rate: float = 0.0  # share of time
    repair_hours: float = 24.0
    maintenance_hours: float = 0.0


@dataclass(frozen=True)
class SizeS:
    """Every number of model S. Powers in MW, energies in MWh, emissions in tCO2."""

    days: int = 60
    start: str = "2030-01-01"
    seed: int = 7  # of the wind series
    load_mw: dict[str, float] = field(default_factory=lambda: {"n": 300.0, "m": 200.0, "s": 250.0})  # mean load per bus
    season_swing: float = 0.25  # share of the mean, one wave over the run
    season_shift_days: float = 20.0
    daily_swing: float = 0.2
    daily_shift_hours: float = 9.0
    wind_mean: float = 0.35
    wind_day_spread: float = 0.25
    wind_hour_spread: float = 0.05
    solar_top: float = 0.7
    inflow_mw: tuple[float, float] = (70.0, 20.0)  # first and second half
    plants: dict[str, Plant] = field(default_factory=lambda: {
        "coal": Plant("n", 400.0, 25.0, 0.4, 0.34, unit_mw=100.0, outage_rate=0.06, maintenance_hours=240.0),
        "gas": Plant("s", 500.0, 60.0, 0.55, 0.2, capital=7_500.0, unit_mw=50.0, outage_rate=0.05, maintenance_hours=168.0),
        "oil": Plant("m", 600.0, 180.0, 0.35, 0.27, unit_mw=50.0, outage_rate=0.08, maintenance_hours=120.0),
        "wind": Plant("m", 300.0, capital=13_000.0),
        "solar": Plant("s", 250.0),
    })
    line_mw: float = 300.0
    reservoir_mw: float = 150.0
    reservoir_hours: float = 400.0
    reservoir_start_mwh: float = 20_000.0
    battery_mw: float = 80.0
    battery_hours: float = 4.0
    battery_efficiency: float = 0.95  # each way
    battery_capital: float = 5_000.0
    co2_cap: float | None = 350_000.0
    free: tuple[str, ...] = ()  # assets whose capacity is chosen, from 0: "gas", "wind", "bat"
    outages: bool = False  # state the outage rates, repair times and unit sizes
    maintenance: bool = False  # every plant with maintenance_hours states one planned outage

    @property
    def hours(self) -> int:
        return self.days * 24

    @property
    def options(self) -> dict[str, Any]:
        """The run window: the whole model."""
        return {"snapshotStart": 0, "snapshotCount": self.hours, "snapshotWeight": 1.0}


def model_s(size: SizeS = SizeS()) -> dict[str, Any]:
    """The workbook of model S."""
    rng = np.random.default_rng(size.seed)
    t = pd.date_range(size.start, periods=size.hours, freq="h")
    h, day, labels = t.hour.to_numpy(), np.arange(len(t)) / 24.0, [s.isoformat() for s in t]
    season = 1.0 + size.season_swing * np.sin(2 * np.pi * (day - size.season_shift_days) / size.days)
    shape = season * (1 + size.daily_swing * np.sin(2 * np.pi * (h - size.daily_shift_hours) / 24))
    noise = size.wind_day_spread * np.repeat(rng.standard_normal(size.days), 24) + size.wind_hour_spread * rng.standard_normal(len(t))
    sun = {
        "wind": np.clip(size.wind_mean + noise, 0, 1),
        "solar": np.clip(np.sin(np.pi * (h - 6) / 12), 0, 1) * size.solar_top,
    }
    inflow = np.where(day < size.days / 2, *size.inflow_mw)

    generators = []
    for name, p in size.plants.items():
        row: dict[str, Any] = {"name": name, "bus": p.bus, "carrier": name, "p_nom": p.p_nom, "marginal_cost": p.marginal, "efficiency": p.efficiency}
        if name in size.free:
            row |= {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": p.capital}
        if size.outages and p.outage_rate:
            row |= {"forced_outage_rate": p.outage_rate, "mean_time_to_repair": p.repair_hours, "outage_unit_mw": p.unit_mw}
        if size.maintenance and p.maintenance_hours:
            row |= {"maintainable": True, "maintenance_duration": p.maintenance_hours}
        generators.append(row)
    battery: dict[str, Any] = {
        "name": "bat", "bus": "s", "carrier": "bat", "p_nom": size.battery_mw, "max_hours": size.battery_hours,
        "efficiency_store": size.battery_efficiency, "efficiency_dispatch": size.battery_efficiency, "cyclic_state_of_charge": False,
    }
    if "bat" in size.free:
        battery |= {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": size.battery_capital}
    buses = list(size.load_mw)
    model: dict[str, Any] = {
        "buses": [{"name": b} for b in buses],
        "snapshots": [{"snapshot": s} for s in labels],
        "carriers": [{"name": c, "co2_emissions": p.co2} for c, p in size.plants.items()] + [{"name": c, "co2_emissions": 0.0} for c in ("water", "bat")],
        "loads": [{"name": f"L{b}", "bus": b, "p_set": 0.0} for b in buses],
        "loads-p_set": [{"snapshot": s, **{f"L{b}": float(mw * shape[i]) for b, mw in size.load_mw.items()}} for i, s in enumerate(labels)],
        "generators": generators,
        "generators-p_max_pu": [{"snapshot": s, **{k: float(v[i]) for k, v in sun.items()}} for i, s in enumerate(labels)],
        "lines": [{"name": f"{a}{b}", "bus0": a, "bus1": b, "s_nom": size.line_mw, "x": 0.1, "r": 0.01} for a, b in ("nm", "ms", "ns")],
        "storage_units": [
            {"name": "res", "bus": "n", "carrier": "water", "p_nom": size.reservoir_mw, "max_hours": size.reservoir_hours, "p_min_pu": 0.0,
             "state_of_charge_initial": size.reservoir_start_mwh, "cyclic_state_of_charge": False},
            battery,
        ],
        "storage_units-inflow": [{"snapshot": s, "res": float(inflow[i])} for i, s in enumerate(labels)],
    }
    if size.co2_cap is not None:
        model["global_constraints"] = [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": size.co2_cap}]
    return model
