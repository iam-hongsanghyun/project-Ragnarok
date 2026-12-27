"""Mathematical conservation and property-based invariant tests for Ragnarok.

Generates deterministic randomized power-system models with ``numpy.random.default_rng``
across five model classes and verifies six exact physical and economic invariants on
every solved network and its Ragnarok result payload:

1. Hourly and total energy conservation (including nodal flow balance and
   per-carrier conversion balance for multi-carrier Links).
2. Cost-breakdown additivity against the PyPSA objective and ``runMeta.totalCost``.
3. Primary-energy CO2 emissions and carbon-cost exactness.
4. Storage state-of-charge bounds and cyclic passivity.
5. Economic monotonicity under higher carbon price, tighter CO2 cap, and higher
   transmission capacity.
6. Dual and marginal-price sanity (CO2 shadow price when binding vs. slack, and
   non-negative marginal prices under positive marginal costs).
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest

from backend.app.hook_registry import module_hooks
from backend.run.engine.emission_charges.accounting import primary_energy_emissions
from backend.run.engine.emission_charges.breakdown import build_emissions_breakdown
from backend.run.engine.emission_charges.price import config_from_run
from backend.run.engine.emission_charges.term import carbon_cost_by_generator, plan_of
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.energy_balance import build_energy_balance

ENERGY_ATOL = 1e-3
ENERGY_RTOL = 1e-4
COST_RTOL = 1e-3
COST_ATOL = 1e-2
EXACT_COST_RTOL = 1e-6
CARBON_RTOL = 1e-4
CARBON_ATOL = 1e-2
STORAGE_TOL = 1e-4
PRICE_TOL = 1e-4
DUAL_TOL = 1e-4

BASE_START = "2030-06-01T00:00:00"
HOURS_PER_RUN = 12


def _make_snapshots(
    count: int = HOURS_PER_RUN,
    rng: np.random.Generator | None = None,
    vary_weights: bool = False,
) -> tuple[list[dict[str, Any]], list[str], np.ndarray]:
    """Build snapshot sheet rows, ISO timestamps, and weighting array."""
    stamps = [f"2030-06-01T{h:02d}:00:00" for h in range(count)]
    if vary_weights and rng is not None:
        weights = rng.choice(np.array([1.0, 2.0]), size=count)
    else:
        weights = np.ones(count, dtype=float)
    rows = [
        {"snapshot": s, "objective": float(w), "generators": float(w), "stores": float(w)}
        for s, w in zip(stamps, weights, strict=True)
    ]
    return rows, stamps, weights


def _solar_profile(count: int, rng: np.random.Generator) -> np.ndarray:
    """Smooth diurnal solar availability factor in [0, 1]."""
    hours = np.arange(count, dtype=float)
    base = np.maximum(0.0, np.sin(np.pi * (hours % 24 - 2.0) / 10.0))
    noise = rng.uniform(0.75, 1.0, size=count)
    return np.clip(base * noise, 0.0, 1.0)


def _wind_profile(count: int, rng: np.random.Generator) -> np.ndarray:
    """Variable wind availability factor in [0.05, 0.95]."""
    phase = rng.uniform(0.0, 2.0 * np.pi)
    hours = np.arange(count, dtype=float)
    wave = 0.45 + 0.25 * np.sin(2.0 * np.pi * hours / 12.0 + phase)
    jitter = rng.uniform(-0.15, 0.15, size=count)
    return np.clip(wave + jitter, 0.05, 0.95)


def _solve_with_network(
    model: dict[str, list[dict[str, Any]]],
    scenario: dict[str, Any],
    options: dict[str, Any],
) -> tuple[dict[str, Any], pypsa.Network]:
    """Run ``run_pypsa`` and capture the solved PyPSA network via an isolated hook."""
    captured: list[pypsa.Network] = []

    def _probe(ctx: Any) -> dict[str, float]:
        captured.append(ctx.network)
        return {"objectiveValue": float(ctx.network.objective)}

    with module_hooks.isolated(empty=False):
        module_hooks.register(
            "study",
            "invariant-network-probe",
            _probe,
            module="test",
            order=1,
            payload_keys=("objectiveValue",),
        )
        result = run_pypsa(deepcopy(model), dict(scenario), dict(options))

    assert len(captured) == 1, f"Expected 1 captured network, got {len(captured)}"
    return result, captured[0]


# ---------------------------------------------------------------------------
# Deterministic randomized model generators (5 model classes)
# ---------------------------------------------------------------------------


def build_copperplate_multifuel(
    seed: int,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Class 1: Copperplate multi-fuel dispatch (coal, gas, oil, solar, wind)."""
    rng = np.random.default_rng(seed)
    snaps, stamps, _ = _make_snapshots(HOURS_PER_RUN, rng, vary_weights=True)

    load = rng.uniform(180.0, 320.0, size=HOURS_PER_RUN)
    solar_pu = _solar_profile(HOURS_PER_RUN, rng)
    wind_pu = _wind_profile(HOURS_PER_RUN, rng)

    model: dict[str, list[dict[str, Any]]] = {
        "snapshots": snaps,
        "buses": [{"name": "grid", "carrier": "AC", "v_nom": 380.0}],
        "carriers": [
            {"name": "AC", "co2_emissions": 0.0},
            {"name": "coal", "co2_emissions": float(rng.uniform(0.30, 0.36))},
            {"name": "gas", "co2_emissions": float(rng.uniform(0.18, 0.22))},
            {"name": "oil", "co2_emissions": float(rng.uniform(0.24, 0.28))},
            {"name": "solar", "co2_emissions": 0.0},
            {"name": "wind", "co2_emissions": 0.0},
        ],
        "generators": [
            {
                "name": "coal_u1",
                "bus": "grid",
                "carrier": "coal",
                "p_nom": float(rng.uniform(120.0, 170.0)),
                "marginal_cost": float(rng.uniform(25.0, 38.0)),
                "efficiency": float(rng.uniform(0.36, 0.44)),
            },
            {
                "name": "gas_u1",
                "bus": "grid",
                "carrier": "gas",
                "p_nom": float(rng.uniform(140.0, 200.0)),
                "marginal_cost": float(rng.uniform(45.0, 62.0)),
                "efficiency": float(rng.uniform(0.48, 0.58)),
            },
            {
                "name": "oil_u1",
                "bus": "grid",
                "carrier": "oil",
                "p_nom": float(rng.uniform(200.0, 260.0)),
                "marginal_cost": float(rng.uniform(95.0, 130.0)),
                "efficiency": float(rng.uniform(0.28, 0.36)),
            },
            {
                "name": "solar_u1",
                "bus": "grid",
                "carrier": "solar",
                "p_nom": float(rng.uniform(60.0, 120.0)),
                "marginal_cost": float(rng.uniform(1.0, 3.0)),
                "efficiency": 1.0,
            },
            {
                "name": "wind_u1",
                "bus": "grid",
                "carrier": "wind",
                "p_nom": float(rng.uniform(60.0, 120.0)),
                "marginal_cost": float(rng.uniform(1.0, 3.0)),
                "efficiency": 1.0,
            },
        ],
        "generators-p_max_pu": [
            {"snapshot": s, "solar_u1": float(solar_pu[i]), "wind_u1": float(wind_pu[i])}
            for i, s in enumerate(stamps)
        ],
        "loads": [{"name": "demand", "bus": "grid"}],
        "loads-p_set": [{"snapshot": s, "demand": float(load[i])} for i, s in enumerate(stamps)],
    }
    scenario = {"discountRate": 0.0, "carbonPrice": 0.0}
    options = {"enableLoadShedding": True, "loadSheddingCost": 5000.0}
    return model, scenario, options


def build_meshed_3bus(
    seed: int,
    line_scale: float = 1.0,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Class 2: 3-bus meshed AC network with non-zero reactances and finite s_nom."""
    rng = np.random.default_rng(seed)
    snaps, stamps, _ = _make_snapshots(HOURS_PER_RUN, rng, vary_weights=False)

    load_b0 = rng.uniform(50.0, 90.0, size=HOURS_PER_RUN)
    load_b1 = rng.uniform(110.0, 160.0, size=HOURS_PER_RUN)
    load_b2 = rng.uniform(90.0, 140.0, size=HOURS_PER_RUN)
    solar_pu = _solar_profile(HOURS_PER_RUN, rng)
    wind_pu = _wind_profile(HOURS_PER_RUN, rng)

    base_s01 = float(rng.uniform(55.0, 80.0))
    base_s12 = float(rng.uniform(50.0, 75.0))
    base_s20 = float(rng.uniform(55.0, 80.0))

    model: dict[str, list[dict[str, Any]]] = {
        "snapshots": snaps,
        "buses": [
            {"name": "bus_0", "carrier": "AC", "v_nom": 380.0},
            {"name": "bus_1", "carrier": "AC", "v_nom": 380.0},
            {"name": "bus_2", "carrier": "AC", "v_nom": 380.0},
        ],
        "carriers": [
            {"name": "AC", "co2_emissions": 0.0},
            {"name": "coal", "co2_emissions": float(rng.uniform(0.30, 0.35))},
            {"name": "gas", "co2_emissions": float(rng.uniform(0.18, 0.22))},
            {"name": "oil", "co2_emissions": float(rng.uniform(0.24, 0.28))},
            {"name": "solar", "co2_emissions": 0.0},
            {"name": "wind", "co2_emissions": 0.0},
        ],
        "lines": [
            {
                "name": "line_01",
                "bus0": "bus_0",
                "bus1": "bus_1",
                "x": float(rng.uniform(0.06, 0.14)),
                "r": 0.0,
                "s_nom": base_s01 * line_scale,
            },
            {
                "name": "line_12",
                "bus0": "bus_1",
                "bus1": "bus_2",
                "x": float(rng.uniform(0.08, 0.18)),
                "r": 0.0,
                "s_nom": base_s12 * line_scale,
            },
            {
                "name": "line_20",
                "bus0": "bus_2",
                "bus1": "bus_0",
                "x": float(rng.uniform(0.07, 0.16)),
                "r": 0.0,
                "s_nom": base_s20 * line_scale,
            },
        ],
        "generators": [
            {
                "name": "coal_b0",
                "bus": "bus_0",
                "carrier": "coal",
                "p_nom": 260.0,
                "marginal_cost": float(rng.uniform(20.0, 28.0)),
                "efficiency": float(rng.uniform(0.38, 0.44)),
            },
            {
                "name": "wind_b0",
                "bus": "bus_0",
                "carrier": "wind",
                "p_nom": 100.0,
                "marginal_cost": float(rng.uniform(1.0, 2.5)),
                "efficiency": 1.0,
            },
            {
                "name": "gas_b1",
                "bus": "bus_1",
                "carrier": "gas",
                "p_nom": 220.0,
                "marginal_cost": float(rng.uniform(55.0, 72.0)),
                "efficiency": float(rng.uniform(0.50, 0.58)),
            },
            {
                "name": "oil_b1",
                "bus": "bus_1",
                "carrier": "oil",
                "p_nom": 120.0,
                "marginal_cost": float(rng.uniform(110.0, 140.0)),
                "efficiency": float(rng.uniform(0.30, 0.36)),
            },
            {
                "name": "solar_b2",
                "bus": "bus_2",
                "carrier": "solar",
                "p_nom": 90.0,
                "marginal_cost": float(rng.uniform(1.0, 2.5)),
                "efficiency": 1.0,
            },
            {
                "name": "gas_b2",
                "bus": "bus_2",
                "carrier": "gas",
                "p_nom": 220.0,
                "marginal_cost": float(rng.uniform(48.0, 62.0)),
                "efficiency": float(rng.uniform(0.48, 0.56)),
            },
        ],
        "generators-p_max_pu": [
            {"snapshot": s, "wind_b0": float(wind_pu[i]), "solar_b2": float(solar_pu[i])}
            for i, s in enumerate(stamps)
        ],
        "loads": [
            {"name": "load_0", "bus": "bus_0"},
            {"name": "load_1", "bus": "bus_1"},
            {"name": "load_2", "bus": "bus_2"},
        ],
        "loads-p_set": [
            {
                "snapshot": s,
                "load_0": float(load_b0[i]),
                "load_1": float(load_b1[i]),
                "load_2": float(load_b2[i]),
            }
            for i, s in enumerate(stamps)
        ],
    }
    scenario = {"discountRate": 0.0, "carbonPrice": 0.0}
    options = {"enableLoadShedding": False}
    return model, scenario, options


def build_cyclic_storage_vre(
    seed: int,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Class 3: Cyclic StorageUnit assets coupled with variable renewables."""
    rng = np.random.default_rng(seed)
    snaps, stamps, _ = _make_snapshots(HOURS_PER_RUN, rng, vary_weights=False)

    hours = np.arange(HOURS_PER_RUN, dtype=float)
    # Evening-peaking load encourages midday solar charging and evening discharge.
    load = 180.0 + 70.0 * np.sin(2.0 * np.pi * (hours - 7.0) / 12.0) + rng.uniform(-10.0, 10.0, size=HOURS_PER_RUN)
    solar_pu = _solar_profile(HOURS_PER_RUN, rng)
    wind_pu = _wind_profile(HOURS_PER_RUN, rng)

    model: dict[str, list[dict[str, Any]]] = {
        "snapshots": snaps,
        "buses": [{"name": "grid", "carrier": "AC", "v_nom": 380.0}],
        "carriers": [
            {"name": "AC", "co2_emissions": 0.0},
            {"name": "gas", "co2_emissions": float(rng.uniform(0.18, 0.22))},
            {"name": "coal", "co2_emissions": float(rng.uniform(0.30, 0.36))},
            {"name": "solar", "co2_emissions": 0.0},
            {"name": "wind", "co2_emissions": 0.0},
            {"name": "battery", "co2_emissions": 0.0},
            {"name": "hydro_ps", "co2_emissions": 0.0},
        ],
        "generators": [
            {
                "name": "solar_vre",
                "bus": "grid",
                "carrier": "solar",
                "p_nom": float(rng.uniform(220.0, 320.0)),
                "marginal_cost": float(rng.uniform(0.5, 1.5)),
                "efficiency": 1.0,
            },
            {
                "name": "wind_vre",
                "bus": "grid",
                "carrier": "wind",
                "p_nom": float(rng.uniform(100.0, 160.0)),
                "marginal_cost": float(rng.uniform(0.8, 2.0)),
                "efficiency": 1.0,
            },
            {
                "name": "coal_base",
                "bus": "grid",
                "carrier": "coal",
                "p_nom": 120.0,
                "marginal_cost": float(rng.uniform(35.0, 48.0)),
                "efficiency": float(rng.uniform(0.36, 0.44)),
            },
            {
                "name": "gas_peak",
                "bus": "grid",
                "carrier": "gas",
                "p_nom": 320.0,
                "marginal_cost": float(rng.uniform(65.0, 90.0)),
                "efficiency": float(rng.uniform(0.48, 0.58)),
            },
        ],
        "generators-p_max_pu": [
            {"snapshot": s, "solar_vre": float(solar_pu[i]), "wind_vre": float(wind_pu[i])}
            for i, s in enumerate(stamps)
        ],
        "storage_units": [
            {
                "name": "bess",
                "bus": "grid",
                "carrier": "battery",
                "p_nom": float(rng.uniform(60.0, 110.0)),
                "max_hours": float(rng.uniform(2.5, 5.0)),
                "efficiency_store": float(rng.uniform(0.88, 0.96)),
                "efficiency_dispatch": float(rng.uniform(0.88, 0.96)),
                "standing_loss": float(rng.uniform(0.0, 0.005)),
                "cyclic_state_of_charge": True,
                "marginal_cost": float(rng.uniform(0.2, 1.0)),
            },
            {
                "name": "phs",
                "bus": "grid",
                "carrier": "hydro_ps",
                "p_nom": float(rng.uniform(40.0, 80.0)),
                "max_hours": float(rng.uniform(3.0, 6.0)),
                "efficiency_store": float(rng.uniform(0.78, 0.88)),
                "efficiency_dispatch": float(rng.uniform(0.78, 0.88)),
                "standing_loss": float(rng.uniform(0.0, 0.002)),
                "cyclic_state_of_charge": True,
                "marginal_cost": float(rng.uniform(0.3, 1.2)),
            },
        ],
        "loads": [{"name": "demand", "bus": "grid"}],
        "loads-p_set": [{"snapshot": s, "demand": float(load[i])} for i, s in enumerate(stamps)],
    }
    scenario = {"discountRate": 0.0, "carbonPrice": 0.0}
    options = {"enableLoadShedding": False}
    return model, scenario, options


def build_carbon_priced_capped(
    seed: int,
    carbon_price: float | None = None,
    co2_cap: float | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Class 4: Carbon-priced and CO2-capped multi-fuel dispatch."""
    rng = np.random.default_rng(seed)
    snaps, stamps, _ = _make_snapshots(HOURS_PER_RUN, rng, vary_weights=False)

    load = rng.uniform(190.0, 290.0, size=HOURS_PER_RUN)
    solar_pu = _solar_profile(HOURS_PER_RUN, rng)
    wind_pu = _wind_profile(HOURS_PER_RUN, rng)

    chosen_price = float(rng.uniform(70.0, 140.0)) if carbon_price is None else float(carbon_price)
    # Seed parity alternates between a tight cap and a slack cap when not overridden.
    chosen_cap = (1100.0 if seed % 2 == 1 else 50_000.0) if co2_cap is None else float(co2_cap)

    model: dict[str, list[dict[str, Any]]] = {
        "snapshots": snaps,
        "buses": [{"name": "grid", "carrier": "AC", "v_nom": 380.0}],
        "carriers": [
            {"name": "AC", "co2_emissions": 0.0},
            {"name": "coal", "co2_emissions": float(rng.uniform(0.32, 0.36))},
            {"name": "gas", "co2_emissions": float(rng.uniform(0.18, 0.21))},
            {"name": "oil", "co2_emissions": float(rng.uniform(0.24, 0.28))},
            {"name": "solar", "co2_emissions": 0.0},
            {"name": "wind", "co2_emissions": 0.0},
        ],
        "generators": [
            {
                "name": "coal_u1",
                "bus": "grid",
                "carrier": "coal",
                "p_nom": 260.0,
                "marginal_cost": float(rng.uniform(22.0, 30.0)),
                "efficiency": float(rng.uniform(0.36, 0.42)),
            },
            {
                "name": "gas_u1",
                "bus": "grid",
                "carrier": "gas",
                "p_nom": 320.0,
                "marginal_cost": float(rng.uniform(44.0, 56.0)),
                "efficiency": float(rng.uniform(0.50, 0.58)),
            },
            {
                "name": "oil_u1",
                "bus": "grid",
                "carrier": "oil",
                "p_nom": 200.0,
                "marginal_cost": float(rng.uniform(95.0, 125.0)),
                "efficiency": float(rng.uniform(0.28, 0.35)),
            },
            {
                "name": "solar_u1",
                "bus": "grid",
                "carrier": "solar",
                "p_nom": 80.0,
                "marginal_cost": float(rng.uniform(1.0, 2.5)),
                "efficiency": 1.0,
            },
            {
                "name": "wind_u1",
                "bus": "grid",
                "carrier": "wind",
                "p_nom": 70.0,
                "marginal_cost": float(rng.uniform(1.0, 2.5)),
                "efficiency": 1.0,
            },
        ],
        "generators-p_max_pu": [
            {"snapshot": s, "solar_u1": float(solar_pu[i]), "wind_u1": float(wind_pu[i])}
            for i, s in enumerate(stamps)
        ],
        "loads": [{"name": "demand", "bus": "grid"}],
        "loads-p_set": [{"snapshot": s, "demand": float(load[i])} for i, s in enumerate(stamps)],
        "global_constraints": [
            {
                "name": "co2_cap",
                "type": "primary_energy",
                "carrier_attribute": "co2_emissions",
                "sense": "<=",
                "constant": chosen_cap,
            }
        ],
    }
    scenario = {"discountRate": 0.0, "carbonPrice": chosen_price}
    options = {"enableLoadShedding": False}
    return model, scenario, options


def build_expansion_multicarrier_link(
    seed: int,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], dict[str, Any]]:
    """Class 5: Extendable capacity expansion plus electricity-to-hydrogen Link."""
    rng = np.random.default_rng(seed)
    snaps, stamps, _ = _make_snapshots(HOURS_PER_RUN, rng, vary_weights=False)

    elec_load = rng.uniform(120.0, 200.0, size=HOURS_PER_RUN)
    h2_load = rng.uniform(35.0, 75.0, size=HOURS_PER_RUN)
    solar_pu = _solar_profile(HOURS_PER_RUN, rng)
    wind_pu = _wind_profile(HOURS_PER_RUN, rng)

    # Mix zero-carbon and carbon-priced runs across seeds.
    carbon_price = 0.0 if (seed % 3 == 0) else float(rng.uniform(55.0, 95.0))

    model: dict[str, list[dict[str, Any]]] = {
        "snapshots": snaps,
        "buses": [
            {"name": "elec", "carrier": "electricity", "v_nom": 380.0},
            {"name": "h2", "carrier": "hydrogen"},
        ],
        "carriers": [
            {"name": "electricity", "co2_emissions": 0.0},
            {"name": "hydrogen", "co2_emissions": 0.0},
            {"name": "coal", "co2_emissions": float(rng.uniform(0.30, 0.35))},
            {"name": "gas", "co2_emissions": float(rng.uniform(0.18, 0.22))},
            {"name": "solar", "co2_emissions": 0.0},
            {"name": "wind", "co2_emissions": 0.0},
            {"name": "electrolysis", "co2_emissions": 0.0},
        ],
        "generators": [
            {
                "name": "coal_existing",
                "bus": "elec",
                "carrier": "coal",
                "p_nom": 100.0,
                "marginal_cost": float(rng.uniform(28.0, 38.0)),
                "efficiency": float(rng.uniform(0.36, 0.43)),
            },
            {
                "name": "gas_existing",
                "bus": "elec",
                "carrier": "gas",
                "p_nom": 80.0,
                "marginal_cost": float(rng.uniform(48.0, 62.0)),
                "efficiency": float(rng.uniform(0.48, 0.56)),
            },
            {
                "name": "gas_ext",
                "bus": "elec",
                "carrier": "gas",
                "p_nom": 0.0,
                "p_nom_extendable": True,
                "marginal_cost": float(rng.uniform(50.0, 65.0)),
                "efficiency": float(rng.uniform(0.50, 0.60)),
                "capital_cost": float(rng.uniform(1200.0, 2200.0)),
                "fom_cost": float(rng.uniform(50.0, 120.0)),
                "lifetime": 25,
                "build_year": 2030,
                "discount_rate": 0.05,
            },
            {
                "name": "solar_ext",
                "bus": "elec",
                "carrier": "solar",
                "p_nom": 0.0,
                "p_nom_extendable": True,
                "marginal_cost": float(rng.uniform(1.0, 2.5)),
                "efficiency": 1.0,
                "capital_cost": float(rng.uniform(800.0, 1400.0)),
                "fom_cost": float(rng.uniform(20.0, 60.0)),
                "lifetime": 25,
                "build_year": 2030,
                "discount_rate": 0.05,
            },
            {
                "name": "wind_ext",
                "bus": "elec",
                "carrier": "wind",
                "p_nom": 0.0,
                "p_nom_extendable": True,
                "marginal_cost": float(rng.uniform(1.0, 2.5)),
                "efficiency": 1.0,
                "capital_cost": float(rng.uniform(900.0, 1600.0)),
                "fom_cost": float(rng.uniform(25.0, 70.0)),
                "lifetime": 25,
                "build_year": 2030,
                "discount_rate": 0.05,
            },
        ],
        "generators-p_max_pu": [
            {"snapshot": s, "solar_ext": float(solar_pu[i]), "wind_ext": float(wind_pu[i])}
            for i, s in enumerate(stamps)
        ],
        "links": [
            {
                "name": "electrolyzer",
                "bus0": "elec",
                "bus1": "h2",
                "carrier": "electrolysis",
                "efficiency": float(rng.uniform(0.62, 0.78)),
                "p_nom": 0.0,
                "p_nom_extendable": True,
                "capital_cost": float(rng.uniform(600.0, 1200.0)),
                "fom_cost": float(rng.uniform(15.0, 50.0)),
                "marginal_cost": float(rng.uniform(0.5, 2.0)),
                "lifetime": 20,
                "build_year": 2030,
                "discount_rate": 0.05,
            }
        ],
        "loads": [
            {"name": "elec_demand", "bus": "elec"},
            {"name": "h2_demand", "bus": "h2"},
        ],
        "loads-p_set": [
            {
                "snapshot": s,
                "elec_demand": float(elec_load[i]),
                "h2_demand": float(h2_load[i]),
            }
            for i, s in enumerate(stamps)
        ],
    }
    scenario = {"discountRate": 0.05, "carbonPrice": carbon_price}
    options = {"enableLoadShedding": False}
    return model, scenario, options


# ---------------------------------------------------------------------------
# Invariant assertion helpers
# ---------------------------------------------------------------------------


def _assert_energy_conservation(n: pypsa.Network) -> None:
    """Invariant 1: hourly and total energy conservation (nodal + per-carrier)."""
    snaps = n.snapshots
    w = n.snapshot_weightings["generators"].reindex(snaps).to_numpy(dtype=float)

    # Per-bus hourly conservation across every component connected to each bus.
    for bus in n.buses.index:
        supply = np.zeros(len(snaps), dtype=float)
        demand = np.zeros(len(snaps), dtype=float)

        gens = n.generators.index[n.generators["bus"] == bus]
        if len(gens) and not n.generators_t.p.empty:
            supply += n.generators_t.p.reindex(columns=gens, fill_value=0.0).to_numpy(dtype=float).sum(axis=1)

        loads = n.loads.index[n.loads["bus"] == bus]
        if len(loads) and not n.loads_t.p_set.empty:
            demand += n.loads_t.p_set.reindex(columns=loads, fill_value=0.0).to_numpy(dtype=float).sum(axis=1)

        if not n.storage_units.empty:
            sus = n.storage_units.index[n.storage_units["bus"] == bus]
            if len(sus):
                if not n.storage_units_t.p_dispatch.empty:
                    supply += (
                        n.storage_units_t.p_dispatch.reindex(columns=sus, fill_value=0.0)
                        .to_numpy(dtype=float)
                        .sum(axis=1)
                    )
                if not n.storage_units_t.p_store.empty:
                    demand += (
                        n.storage_units_t.p_store.reindex(columns=sus, fill_value=0.0)
                        .to_numpy(dtype=float)
                        .sum(axis=1)
                    )

        if not n.lines.empty and not n.lines_t.p0.empty:
            for line in n.lines.index:
                p0 = n.lines_t.p0[line].to_numpy(dtype=float)
                p1 = n.lines_t.p1[line].to_numpy(dtype=float)
                if n.lines.at[line, "bus0"] == bus:
                    demand += p0
                if n.lines.at[line, "bus1"] == bus:
                    demand += p1

        if not n.links.empty and not n.links_t.p0.empty:
            for link in n.links.index:
                p0 = n.links_t.p0[link].to_numpy(dtype=float)
                p1 = n.links_t.p1[link].to_numpy(dtype=float)
                if n.links.at[link, "bus0"] == bus:
                    demand += p0
                if n.links.at[link, "bus1"] == bus:
                    demand += p1

        np.testing.assert_allclose(
            supply,
            demand,
            rtol=ENERGY_RTOL,
            atol=ENERGY_ATOL,
            err_msg=f"Hourly energy imbalance at bus '{bus}'",
        )
        np.testing.assert_allclose(
            float((supply * w).sum()),
            float((demand * w).sum()),
            rtol=ENERGY_RTOL,
            atol=ENERGY_ATOL,
            err_msg=f"Total weighted energy imbalance at bus '{bus}'",
        )

    # Single-carrier total balance: gen + storage_discharge + load_shedding == load + storage_charge.
    if n.links.empty:
        total_gen = float((n.generators_t.p.sum(axis=1).to_numpy(dtype=float) * w).sum())
        total_load = float((n.loads_t.p_set.sum(axis=1).to_numpy(dtype=float) * w).sum())
        total_discharge = (
            float((n.storage_units_t.p_dispatch.sum(axis=1).to_numpy(dtype=float) * w).sum())
            if not n.storage_units.empty and not n.storage_units_t.p_dispatch.empty
            else 0.0
        )
        total_charge = (
            float((n.storage_units_t.p_store.sum(axis=1).to_numpy(dtype=float) * w).sum())
            if not n.storage_units.empty and not n.storage_units_t.p_store.empty
            else 0.0
        )
        np.testing.assert_allclose(
            total_gen + total_discharge,
            total_load + total_charge,
            rtol=ENERGY_RTOL,
            atol=ENERGY_ATOL,
            err_msg="System-wide weighted energy imbalance",
        )
    else:
        # Multi-carrier Link conversion check via both PyPSA p0/p1 and Ragnarok's build_energy_balance.
        for link in n.links.index:
            eta = float(n.links.at[link, "efficiency"])
            p0 = n.links_t.p0[link].to_numpy(dtype=float)
            p1 = n.links_t.p1[link].to_numpy(dtype=float)
            np.testing.assert_allclose(
                -p1,
                eta * p0,
                rtol=ENERGY_RTOL,
                atol=ENERGY_ATOL,
                err_msg=f"Link '{link}' conversion ratio mismatch",
            )
        eb = build_energy_balance(n)
        assert eb is not None, "Expected per-carrier energy balance on multi-carrier Link network"
        for entry in eb["carriers"]:
            np.testing.assert_allclose(
                entry["supplyMWh"],
                entry["demandMWh"],
                rtol=ENERGY_RTOL,
                atol=ENERGY_ATOL,
                err_msg=f"Per-carrier imbalance for carrier '{entry['carrier']}'",
            )


def _assert_cost_breakdown_additivity(result: dict[str, Any], n: pypsa.Network) -> None:
    """Invariant 2: sum(costBreakdown) and runMeta.totalCost match PyPSA objective."""
    objective = float(n.objective)
    total_cost = float(result["runMeta"]["totalCost"])
    breakdown_sum = float(sum(row["value"] for row in result["costBreakdown"]))

    np.testing.assert_allclose(
        total_cost,
        objective,
        rtol=EXACT_COST_RTOL,
        atol=COST_ATOL,
        err_msg="runMeta.totalCost deviates from PyPSA objective",
    )
    np.testing.assert_allclose(
        breakdown_sum,
        objective,
        rtol=COST_RTOL,
        atol=COST_ATOL,
        err_msg="sum(costBreakdown) deviates from PyPSA objective",
    )


def _assert_emissions_and_carbon_cost(
    result: dict[str, Any],
    n: pypsa.Network,
    scenario: dict[str, Any],
    options: dict[str, Any],
) -> None:
    """Invariant 3: primary-energy CO2 exactness and carbon-cost line exactness."""
    co2_factors = n.carriers["co2_emissions"].to_dict()
    w = n.snapshot_weightings["generators"].reindex(n.snapshots).to_numpy(dtype=float)

    expected_tco2 = 0.0
    for gen in n.generators.index:
        carrier = str(n.generators.at[gen, "carrier"])
        ef = float(co2_factors.get(carrier, 0.0))
        if ef == 0.0 or gen not in n.generators_t.p.columns:
            continue
        eta = float(n.generators.at[gen, "efficiency"]) if "efficiency" in n.generators.columns else 1.0
        if not np.isfinite(eta) or eta <= 0.0:
            eta = 1.0
        p = n.generators_t.p[gen].to_numpy(dtype=float)
        expected_tco2 += float((p * w * ef / eta).sum())

    breakdown = build_emissions_breakdown(n, co2_factors)
    pe = primary_energy_emissions(n, co2_factors)

    np.testing.assert_allclose(
        breakdown["totalTco2"],
        expected_tco2,
        rtol=CARBON_RTOL,
        atol=CARBON_ATOL,
        err_msg="emissionsBreakdown.totalTco2 deviates from manual primary-energy sum",
    )
    np.testing.assert_allclose(
        pe.total,
        expected_tco2,
        rtol=CARBON_RTOL,
        atol=CARBON_ATOL,
        err_msg="primary_energy_emissions.total deviates from manual sum",
    )

    carbon_price = float(scenario.get("carbonPrice", 0.0))
    expected_carbon_cost = carbon_price * expected_tco2
    cfg = plan_of(n) or config_from_run(scenario, options)
    exact_carbon_cost = float(carbon_cost_by_generator(n, cfg).sum())
    np.testing.assert_allclose(
        exact_carbon_cost,
        expected_carbon_cost,
        rtol=CARBON_RTOL,
        atol=CARBON_ATOL,
        err_msg="Exact carbon objective term deviates from carbonPrice * totalTco2",
    )

    carbon_rows = [r for r in result["costBreakdown"] if r["label"] == "Carbon cost"]
    assert len(carbon_rows) == 1, f"Expected single 'Carbon cost' row, got {carbon_rows}"
    np.testing.assert_allclose(
        float(carbon_rows[0]["value"]),
        expected_carbon_cost,
        rtol=CARBON_RTOL,
        atol=CARBON_ATOL,
        err_msg="costBreakdown['Carbon cost'] deviates from carbonPrice * totalTco2",
    )


def _assert_storage_bounds_and_passivity(n: pypsa.Network) -> None:
    """Invariant 4: storage SoC within [0, e_nom] and cyclic passivity."""
    if n.storage_units.empty:
        return

    w = n.snapshot_weightings["stores"].reindex(n.snapshots).to_numpy(dtype=float)
    for su in n.storage_units.index:
        p_nom_col = "p_nom_opt" if bool(n.storage_units.at[su, "p_nom_extendable"]) else "p_nom"
        e_nom = float(n.storage_units.at[su, p_nom_col]) * float(n.storage_units.at[su, "max_hours"])
        soc = n.storage_units_t.state_of_charge[su].to_numpy(dtype=float)
        p_store = n.storage_units_t.p_store[su].to_numpy(dtype=float)
        p_dispatch = n.storage_units_t.p_dispatch[su].to_numpy(dtype=float)
        eta_store = float(n.storage_units.at[su, "efficiency_store"])
        eta_dispatch = float(n.storage_units.at[su, "efficiency_dispatch"])

        assert np.all(soc >= -STORAGE_TOL), f"Storage '{su}' SoC went negative: min={soc.min()}"
        assert np.all(soc <= e_nom + STORAGE_TOL), (
            f"Storage '{su}' SoC exceeded e_nom={e_nom}: max={soc.max()}"
        )
        assert np.all(p_store >= -STORAGE_TOL), f"Storage '{su}' negative p_store: {p_store.min()}"
        assert np.all(p_dispatch >= -STORAGE_TOL), f"Storage '{su}' negative p_dispatch: {p_dispatch.min()}"

        if bool(n.storage_units.at[su, "cyclic_state_of_charge"]):
            energy_in = float((w * p_store * eta_store).sum())
            energy_out = float((w * p_dispatch / eta_dispatch).sum())
            assert energy_in >= energy_out - STORAGE_TOL, (
                f"Cyclic storage '{su}' created net energy: in={energy_in:.6f}, out={energy_out:.6f}"
            )


def _assert_price_sanity(result: dict[str, Any], n: pypsa.Network) -> None:
    """Invariant 6 (prices): non-negative LMPs and system prices under positive costs."""
    mp = n.buses_t.marginal_price.to_numpy(dtype=float)
    assert np.all(np.isfinite(mp)), "Non-finite nodal marginal price encountered"
    assert np.all(mp >= -PRICE_TOL), f"Negative nodal marginal price under positive costs: min={mp.min()}"

    sys_prices = [float(pt["value"]) for pt in result["systemPriceSeries"] if pt["value"] is not None]
    assert sys_prices, "Expected non-empty systemPriceSeries"
    assert all(p >= -1e-2 for p in sys_prices), f"Negative systemPriceSeries entry: min={min(sys_prices)}"


# ---------------------------------------------------------------------------
# Parametrized multi-seed invariant suite (5 classes x 2 seeds = 10 solves)
# ---------------------------------------------------------------------------

MODEL_CASES = [
    ("copperplate_multifuel", 101, build_copperplate_multifuel),
    ("copperplate_multifuel", 102, build_copperplate_multifuel),
    ("meshed_3bus", 201, build_meshed_3bus),
    ("meshed_3bus", 202, build_meshed_3bus),
    ("cyclic_storage_vre", 301, build_cyclic_storage_vre),
    ("cyclic_storage_vre", 302, build_cyclic_storage_vre),
    ("carbon_priced_capped", 401, build_carbon_priced_capped),
    ("carbon_priced_capped", 402, build_carbon_priced_capped),
    ("expansion_multicarrier_link", 501, build_expansion_multicarrier_link),
    ("expansion_multicarrier_link", 504, build_expansion_multicarrier_link),
]


@pytest.mark.parametrize(
    ("model_class", "seed", "builder"),
    MODEL_CASES,
    ids=[f"{cls}-seed{seed}" for cls, seed, _ in MODEL_CASES],
)
def test_conservation_and_accounting_invariants(
    model_class: str,
    seed: int,
    builder: Any,
) -> None:
    """Verify invariants 1, 2, 3, 4, and 6 across all five randomized model classes."""
    model, scenario, options = builder(seed)
    result, n = _solve_with_network(model, scenario, options)

    _assert_energy_conservation(n)
    _assert_cost_breakdown_additivity(result, n)
    _assert_emissions_and_carbon_cost(result, n, scenario, options)
    _assert_storage_bounds_and_passivity(n)
    _assert_price_sanity(result, n)

    if model_class == "carbon_priced_capped":
        co2_shadow = result["co2Shadow"]
        assert co2_shadow["found"] is True
        cap_val = float(model["global_constraints"][0]["constant"])
        actual_co2 = primary_energy_emissions(n, n.carriers["co2_emissions"].to_dict()).total
        if actual_co2 >= cap_val - 1e-2:
            assert co2_shadow["status"] == "binding"
            assert co2_shadow["shadow_price"] >= 0.0
        else:
            assert co2_shadow["status"] == "slack"
            assert co2_shadow["shadow_price"] == pytest.approx(0.0, abs=DUAL_TOL)


# ---------------------------------------------------------------------------
# Invariants 5 & 6: Economic monotonicity and CO2 shadow price dual sanity
# ---------------------------------------------------------------------------


def test_monotonicity_carbon_price_reduces_emissions() -> None:
    """Higher carbon price yields non-increasing (and strictly lower) CO2 emissions."""
    model, _, options = build_carbon_priced_capped(601, carbon_price=0.0, co2_cap=1e6)
    totals: list[float] = []
    for price in (0.0, 50.0, 150.0):
        _, n = _solve_with_network(model, {"discountRate": 0.0, "carbonPrice": price}, options)
        totals.append(primary_energy_emissions(n, n.carriers["co2_emissions"].to_dict()).total)

    assert totals[0] >= totals[1] - 1e-4, f"Emissions rose from p=0 ({totals[0]}) to p=50 ({totals[1]})"
    assert totals[1] >= totals[2] - 1e-4, f"Emissions rose from p=50 ({totals[1]}) to p=150 ({totals[2]})"
    assert totals[0] > totals[2] + 1.0, f"Expected strict abatement between p=0 and p=150, got {totals}"


def test_monotonicity_higher_transmission_capacity_lowers_cost() -> None:
    """Higher transmission line ratings yield non-increasing total system cost."""
    costs: list[float] = []
    for scale in (0.4, 1.0, 5.0):
        model, scenario, options = build_meshed_3bus(801, line_scale=scale)
        res, _ = _solve_with_network(model, scenario, options)
        costs.append(float(res["runMeta"]["totalCost"]))

    assert costs[0] >= costs[1] - COST_ATOL, f"Cost rose as lines widened 0.4->1.0: {costs}"
    assert costs[1] >= costs[2] - COST_ATOL, f"Cost rose as lines widened 1.0->5.0: {costs}"
    assert costs[0] > costs[2] + 1.0, f"Expected congestion relief between 0.4x and 5.0x ratings: {costs}"


def test_co2_cap_monotonicity_and_shadow_price_dual() -> None:
    """Tighter CO2 cap raises cost; binding shadow price matches -d(cost)/d(cap); slack yields ~0."""
    model_open, scenario, options = build_carbon_priced_capped(901, carbon_price=0.0, co2_cap=1e6)
    res_open, n_open = _solve_with_network(model_open, scenario, options)
    assert res_open["co2Shadow"]["found"] is True
    assert res_open["co2Shadow"]["status"] == "slack"
    assert res_open["co2Shadow"]["shadow_price"] == pytest.approx(0.0, abs=DUAL_TOL)

    base_co2 = primary_energy_emissions(n_open, n_open.carriers["co2_emissions"].to_dict()).total
    cap = base_co2 * 0.80
    eps = 1.0  # tCO2 finite-difference step

    model_cap = deepcopy(model_open)
    model_cap["global_constraints"][0]["constant"] = cap
    res_cap, n_cap = _solve_with_network(model_cap, scenario, options)

    model_eps = deepcopy(model_open)
    model_eps["global_constraints"][0]["constant"] = cap + eps
    res_eps, _ = _solve_with_network(model_eps, scenario, options)

    # Monotonicity: tighter cap yields higher total system cost.
    cost_open = float(res_open["runMeta"]["totalCost"])
    cost_cap = float(res_cap["runMeta"]["totalCost"])
    assert cost_cap >= cost_open - COST_ATOL
    assert cost_cap > cost_open + 1.0, f"Expected tight cap to increase cost: open={cost_open}, tight={cost_cap}"

    # Dual sanity: binding cap has strictly positive shadow price matching finite difference.
    shadow = res_cap["co2Shadow"]
    assert shadow["found"] is True
    assert shadow["status"] == "binding"
    assert shadow["shadow_price"] > 0.0

    actual_co2 = primary_energy_emissions(n_cap, n_cap.carriers["co2_emissions"].to_dict()).total
    assert actual_co2 == pytest.approx(cap, rel=1e-6, abs=1e-3)
    fd_shadow = -(float(res_eps["runMeta"]["totalCost"]) - cost_cap) / eps
    assert fd_shadow > 0.0
    np.testing.assert_allclose(
        shadow["shadow_price"],
        fd_shadow,
        rtol=1e-3,
        atol=1e-2,
        err_msg="Reported CO2 shadow price disagrees with finite-difference marginal cost",
    )

    mu_series = pd.to_numeric(n_cap.global_constraints["mu"], errors="coerce")
    assert np.isfinite(float(mu_series.loc["co2_cap"]))
