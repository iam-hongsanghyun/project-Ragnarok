"""Q1 — PyPSA 1.4 reference-parity suite.

The strongest "faithful frontend" guarantee: prove Ragnarok *reproduces* PyPSA,
not just round-trips its files. For each curated network we

  1. build it natively with PyPSA and solve with ``n.optimize()`` (the reference),
  2. serialize it to Ragnarok's workbook model (``network_to_model``),
  3. rebuild it through Ragnarok (``build_network``) and solve identically,

then assert the **objective**, **optimal capacities**, **dispatch**, and
(where applicable) **duals / nodal prices** match within tolerance. A divergence
means Ragnarok's serialize/build path changed the problem — exactly what this
pins down. One case is also driven through the full ``run_pypsa`` results path
to confirm the reported optimal capacities equal the native ones.

Cases cover single-period dispatch, capacity expansion, storage arbitrage,
unit commitment with ramp limits, multi-investment pathways with storage,
3-port Process sector coupling with a CO2 GlobalConstraint, SCLOPF (N-1),
and piecewise-linear marginal cost curves.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest

from backend.run.engine.network import build_network
from backend.run.engine.network.serialize import network_to_model
from backend.run.engine.results import run_pypsa

RTOL = 1e-4
SCENARIO = {"carbonPrice": 0.0, "discountRate": 0.0}
OPTIONS = {"enableLoadShedding": False, "currencySymbol": "$"}


# ── Curated reference networks (native PyPSA) ────────────────────────────────

def _dispatch_network() -> pypsa.Network:
    """Two generators, a 6-hour varying load — pure economic dispatch."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=6, freq="h"))
    n.add("Bus", "b")
    n.add("Carrier", "wind")
    n.add("Carrier", "gas")
    n.add("Load", "L", bus="b", p_set=[80, 140, 200, 120, 90, 160])
    n.add("Generator", "wind", bus="b", carrier="wind", p_nom=100,
          marginal_cost=0, p_max_pu=[0.5, 0.3, 0.6, 0.4, 0.7, 0.2])
    n.add("Generator", "gas", bus="b", carrier="gas", p_nom=300, marginal_cost=60)
    return n


def _capacity_expansion_network() -> pypsa.Network:
    """Greenfield: the optimiser sizes extendable wind + gas to meet load."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=8, freq="h"))
    n.add("Bus", "b")
    n.add("Carrier", "wind")
    n.add("Carrier", "gas")
    n.add("Load", "L", bus="b", p_set=[100, 120, 150, 200, 180, 140, 110, 90])
    n.add("Generator", "wind", bus="b", carrier="wind", p_nom_extendable=True,
          capital_cost=90, marginal_cost=0, lifetime=1,
          p_max_pu=[0.6, 0.5, 0.4, 0.3, 0.5, 0.7, 0.8, 0.6])
    n.add("Generator", "gas", bus="b", carrier="gas", p_nom_extendable=True,
          capital_cost=40, marginal_cost=70, lifetime=1)
    return n


def _storage_network() -> pypsa.Network:
    """A battery arbitrages a cheap/expensive price split against a peaker."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=6, freq="h"))
    n.add("Bus", "b")
    n.add("Carrier", "gas")
    n.add("Load", "L", bus="b", p_set=[40, 40, 120, 120, 60, 60])
    n.add("Generator", "cheap", bus="b", carrier="gas", p_nom=80, marginal_cost=20)
    n.add("Generator", "peak", bus="b", carrier="gas", p_nom=100, marginal_cost=200)
    n.add("StorageUnit", "batt", bus="b", p_nom=30, max_hours=4,
          efficiency_store=0.95, efficiency_dispatch=0.95, cyclic_state_of_charge=True)
    return n


def _unit_commitment_ramp_network() -> pypsa.Network:
    """Committable thermal unit with min up/down times, start-up cost, and ramps."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=6, freq="h"))
    n.add("Bus", "b")
    n.add("Carrier", ["coal", "gas"])
    n.add("Load", "L", bus="b", p_set=[50, 130, 180, 140, 60, 40])
    n.add(
        "Generator",
        "coal",
        bus="b",
        carrier="coal",
        p_nom=120,
        marginal_cost=25,
        committable=True,
        p_min_pu=0.35,
        min_up_time=2,
        min_down_time=2,
        start_up_cost=350,
        ramp_limit_up=0.45,
        ramp_limit_down=0.45,
        up_time_before=0,
        down_time_before=2,
    )
    n.add("Generator", "gas", bus="b", carrier="gas", p_nom=220, marginal_cost=80)
    return n


def _multi_investment_storage_network() -> tuple[pypsa.Network, dict[str, Any]]:
    """Two investment periods with extendable solar, gas, and StorageUnit."""
    periods = [2030, 2040]
    ts = pd.date_range("2030-01-01", periods=4, freq="h")
    n = pypsa.Network()
    n.set_snapshots(pd.MultiIndex.from_product([periods, ts], names=["period", "timestep"]))
    n.investment_periods = periods
    n.investment_period_weightings.loc[periods, "objective"] = [1.0, 1.0]
    n.investment_period_weightings.loc[periods, "years"] = [5.0, 5.0]
    n.add("Bus", "b")
    n.add("Carrier", ["solar", "gas", "battery"])
    n.add("Load", "L", bus="b", p_set=[60, 140, 160, 80, 80, 180, 200, 100])
    n.add(
        "Generator",
        "pv",
        bus="b",
        carrier="solar",
        p_nom_extendable=True,
        capital_cost=30,
        marginal_cost=0,
        build_year=2030,
        lifetime=30,
        p_max_pu=[0.0, 0.9, 0.8, 0.0] * 2,
    )
    n.add(
        "Generator",
        "gas",
        bus="b",
        carrier="gas",
        p_nom=250,
        marginal_cost=70,
        build_year=2030,
        lifetime=30,
    )
    n.add(
        "StorageUnit",
        "batt",
        bus="b",
        carrier="battery",
        p_nom_extendable=True,
        capital_cost=15,
        max_hours=2,
        efficiency_store=0.9,
        efficiency_dispatch=0.9,
        cyclic_state_of_charge_per_period=True,
        build_year=2030,
        lifetime=20,
    )
    options = {
        **OPTIONS,
        "pathwayConfig": {
            "enabled": True,
            "snapshotMappingMode": "explicit_period_column",
            "periods": [
                {"period": p, "objectiveWeight": 1.0, "yearsWeight": 5.0}
                for p in periods
            ],
        },
    }
    return n, options


def _process_sector_coupling_co2_network() -> pypsa.Network:
    """3-port Process (gas -> elec + heat) coupled with a binding CO2 GlobalConstraint."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=6, freq="h"))
    n.add("Carrier", "gas", co2_emissions=0.2)
    n.add("Carrier", ["solar", "elec", "heat", "chp"], co2_emissions=0.0)
    n.add("Bus", "gas_bus", carrier="gas")
    n.add("Bus", "elec", carrier="elec")
    n.add("Bus", "heat", carrier="heat")
    n.add("Load", "L_elec", bus="elec", p_set=[80, 100, 120, 110, 90, 70])
    n.add("Load", "L_heat", bus="heat", p_set=[30, 40, 50, 45, 35, 25])
    n.add("Generator", "gas_supply", bus="gas_bus", carrier="gas", p_nom=500, marginal_cost=25, efficiency=1.0)
    n.add(
        "Generator",
        "pv",
        bus="elec",
        carrier="solar",
        p_nom=120,
        marginal_cost=0,
        p_max_pu=[0.2, 0.7, 0.9, 0.8, 0.4, 0.1],
    )
    n.add("Generator", "clean_peak", bus="elec", carrier="solar", p_nom=300, marginal_cost=120)
    n.add("Link", "boiler", bus0="elec", bus1="heat", efficiency=0.95, p_nom=150, marginal_cost=1)
    n.add(
        "Process",
        "chp",
        bus0="gas_bus",
        bus1="elec",
        bus2="heat",
        carrier="chp",
        rate0=-1.0,
        rate1=0.45,
        rate2=0.40,
        p_nom=300,
        marginal_cost=2.0,
    )
    n.add(
        "GlobalConstraint",
        "co2_cap",
        type="primary_energy",
        carrier_attribute="co2_emissions",
        sense="<=",
        constant=45.0,
    )
    return n


def _sclopf_triangle_network() -> pypsa.Network:
    """3-bus meshed triangle where N-1 line contingency constraints bind."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=4, freq="h"))
    n.add("Carrier", ["AC", "gas"])
    n.add("Bus", ["A", "B", "C"], v_nom=380.0, carrier="AC")
    n.add("Line", "L1", bus0="A", bus1="B", x=0.1, s_nom=100.0, carrier="AC")
    n.add("Line", "L2", bus0="B", bus1="C", x=0.1, s_nom=100.0, carrier="AC")
    n.add("Line", "L3", bus0="A", bus1="C", x=0.1, s_nom=100.0, carrier="AC")
    n.add("Generator", "gA", bus="A", carrier="gas", p_nom=300.0, marginal_cost=20.0)
    n.add("Generator", "gB", bus="B", carrier="gas", p_nom=300.0, marginal_cost=45.0)
    n.add("Generator", "gC", bus="C", carrier="gas", p_nom=300.0, marginal_cost=90.0)
    n.add("Load", "LC", bus="C", p_set=[110.0, 130.0, 150.0, 120.0])
    return n


def _piecewise_marginal_cost_network() -> pypsa.Network:
    """Convex 2-segment piecewise marginal_cost curve bracketed by a mid-merit unit."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=6, freq="h"))
    n.add("Bus", "b")
    n.add("Carrier", "gas")
    n.add("Load", "L", bus="b", p_set=[40, 70, 110, 160, 90, 50])
    n.add(
        "Generator",
        "g_pw",
        bus="b",
        carrier="gas",
        p_nom=100,
        marginal_cost={0.0: 0.0, 0.5: 15.0, 1.0: 55.0},
    )
    n.add("Generator", "g_mid", bus="b", carrier="gas", p_nom=80, marginal_cost=35.0)
    return n


CASES = [
    ("dispatch", _dispatch_network),
    ("capacity_expansion", _capacity_expansion_network),
    ("storage", _storage_network),
]


def _solve(n: pypsa.Network, **kwargs: Any) -> None:
    """Solve with HiGHS and explicit ``include_objective_constant=False``."""
    status, cond = n.optimize(solver_name="highs", include_objective_constant=False, **kwargs)
    assert (status, cond) == ("ok", "optimal")


@pytest.mark.parametrize("name,factory", CASES, ids=[c[0] for c in CASES])
def test_build_solve_parity_with_native_pypsa(name: str, factory) -> None:
    native = factory()
    model = network_to_model(native)
    rag, _notes = build_network(model, SCENARIO, OPTIONS)

    _solve(native)
    _solve(rag)

    # Objective — the single most important parity signal.
    assert rag.objective == pytest.approx(native.objective, rel=RTOL), (
        f"{name}: objective {rag.objective} vs native {native.objective}")

    # Optimal capacities (extendable assets).
    for g in native.generators.index:
        assert float(rag.generators.at[g, "p_nom_opt"]) == pytest.approx(
            float(native.generators.at[g, "p_nom_opt"]), rel=RTOL, abs=1e-4), f"{name}: p_nom_opt[{g}]"

    # Total generation by generator (dispatch), robust to snapshot ordering.
    for g in native.generators.index:
        assert float(rag.generators_t.p[g].sum()) == pytest.approx(
            float(native.generators_t.p[g].sum()), rel=RTOL, abs=1e-3), f"{name}: energy[{g}]"

    # Nodal prices (mean over the horizon) — equal at a non-degenerate optimum.
    rag_price = float(rag.buses_t.marginal_price["b"].mean())
    nat_price = float(native.buses_t.marginal_price["b"].mean())
    assert rag_price == pytest.approx(nat_price, rel=1e-3, abs=1e-2), f"{name}: mean price"


def test_parity_unit_commitment_and_ramps() -> None:
    """UC (committable, min up/down, start-up cost) + ramp limits match native PyPSA."""
    native = _unit_commitment_ramp_network()
    model = network_to_model(native)
    rag, _notes = build_network(model, SCENARIO, OPTIONS)

    _solve(native)
    _solve(rag)

    assert rag.objective == pytest.approx(native.objective, rel=RTOL)
    for g in native.generators.index:
        np.testing.assert_allclose(
            rag.generators_t.p[g].to_numpy(dtype=float),
            native.generators_t.p[g].to_numpy(dtype=float),
            rtol=RTOL,
            atol=1e-4,
        )
    # Commitment status trajectory matches (MIP — no LP duals to compare).
    np.testing.assert_allclose(
        rag.generators_t.status["coal"].to_numpy(dtype=float),
        native.generators_t.status["coal"].to_numpy(dtype=float),
        atol=1e-4,
    )
    # Confirm UC actually started up (non-trivial test case).
    assert float(native.generators_t.start_up["coal"].sum()) >= 1.0


def test_parity_multi_investment_pathway_with_storage() -> None:
    """2-period multi-investment pathway + extendable StorageUnit matches native PyPSA."""
    native, options = _multi_investment_storage_network()
    model = network_to_model(native)
    rag, _notes = build_network(model, SCENARIO, options)

    _solve(native, multi_investment_periods=True)
    _solve(rag, multi_investment_periods=True)

    assert rag.objective == pytest.approx(native.objective, rel=RTOL)
    for g in native.generators.index:
        assert float(rag.generators.at[g, "p_nom_opt"]) == pytest.approx(
            float(native.generators.at[g, "p_nom_opt"]), rel=RTOL, abs=1e-4
        )
        assert float(rag.generators_t.p[g].sum()) == pytest.approx(
            float(native.generators_t.p[g].sum()), rel=RTOL, abs=1e-3
        )
    assert float(rag.storage_units.at["batt", "p_nom_opt"]) == pytest.approx(
        float(native.storage_units.at["batt", "p_nom_opt"]), rel=RTOL, abs=1e-4
    )
    assert float(rag.storage_units_t.p_dispatch["batt"].sum()) == pytest.approx(
        float(native.storage_units_t.p_dispatch["batt"].sum()), rel=RTOL, abs=1e-3
    )
    np.testing.assert_allclose(
        rag.buses_t.marginal_price["b"].to_numpy(dtype=float),
        native.buses_t.marginal_price["b"].to_numpy(dtype=float),
        rtol=1e-3,
        atol=1e-2,
    )


def test_parity_process_sector_coupling_and_co2_global_constraint() -> None:
    """3-port Process (gas -> elec + heat) + binding CO2 GlobalConstraint matches native."""
    native = _process_sector_coupling_co2_network()
    model = network_to_model(native)
    rag, _notes = build_network(model, SCENARIO, OPTIONS)

    _solve(native)
    _solve(rag)

    assert rag.objective == pytest.approx(native.objective, rel=RTOL)
    for g in native.generators.index:
        assert float(rag.generators_t.p[g].sum()) == pytest.approx(
            float(native.generators_t.p[g].sum()), rel=RTOL, abs=1e-3
        )
    for port in ("p0", "p1", "p2"):
        np.testing.assert_allclose(
            rag.c["processes"].dynamic[port]["chp"].to_numpy(dtype=float),
            native.c["processes"].dynamic[port]["chp"].to_numpy(dtype=float),
            rtol=RTOL,
            atol=1e-4,
        )
    # Binding CO2 cap shadow price (dual) and nodal prices on all three carrier buses.
    nat_mu = float(native.global_constraints.at["co2_cap", "mu"])
    rag_mu = float(rag.global_constraints.at["co2_cap", "mu"])
    assert abs(nat_mu) > 1e-3, "CO2 cap must be binding in this reference case"
    assert rag_mu == pytest.approx(nat_mu, rel=1e-3, abs=1e-2)
    for bus in ("gas_bus", "elec", "heat"):
        np.testing.assert_allclose(
            rag.buses_t.marginal_price[bus].to_numpy(dtype=float),
            native.buses_t.marginal_price[bus].to_numpy(dtype=float),
            rtol=1e-3,
            atol=1e-2,
        )


def test_parity_sclopf_three_bus_triangle() -> None:
    """Security-constrained LOPF (N-1 line contingencies) matches native PyPSA."""
    native = _sclopf_triangle_network()
    model = network_to_model(native)
    rag, _notes = build_network(model, SCENARIO, OPTIONS)

    with pypsa.option_context("params.optimize.include_objective_constant", False):
        nat_status, nat_cond = native.optimize.optimize_security_constrained(solver_name="highs")
        rag_status, rag_cond = rag.optimize.optimize_security_constrained(solver_name="highs")
    assert (nat_status, nat_cond) == ("ok", "optimal")
    assert (rag_status, rag_cond) == ("ok", "optimal")

    assert rag.objective == pytest.approx(native.objective, rel=RTOL)
    for g in native.generators.index:
        np.testing.assert_allclose(
            rag.generators_t.p[g].to_numpy(dtype=float),
            native.generators_t.p[g].to_numpy(dtype=float),
            rtol=RTOL,
            atol=1e-4,
        )
    for line in native.lines.index:
        np.testing.assert_allclose(
            rag.lines_t.p0[line].to_numpy(dtype=float),
            native.lines_t.p0[line].to_numpy(dtype=float),
            rtol=RTOL,
            atol=1e-4,
        )
    for bus in ("A", "B", "C"):
        np.testing.assert_allclose(
            rag.buses_t.marginal_price[bus].to_numpy(dtype=float),
            native.buses_t.marginal_price[bus].to_numpy(dtype=float),
            rtol=1e-3,
            atol=1e-2,
        )
    # Confirm N-1 actually re-dispatched away from the cheapest generator gA.
    assert float(native.generators_t.p["gB"].sum() + native.generators_t.p["gC"].sum()) > 1.0


def test_parity_piecewise_linear_marginal_cost() -> None:
    """Convex 2-segment piecewise marginal_cost round-trips and matches native PyPSA."""
    native = _piecewise_marginal_cost_network()
    model = network_to_model(native)
    assert "generators-marginal_cost-pw" in model
    rag, _notes = build_network(model, SCENARIO, OPTIONS)

    _solve(native)
    _solve(rag)

    assert rag.objective == pytest.approx(native.objective, rel=RTOL)
    for g in native.generators.index:
        np.testing.assert_allclose(
            rag.generators_t.p[g].to_numpy(dtype=float),
            native.generators_t.p[g].to_numpy(dtype=float),
            rtol=RTOL,
            atol=1e-4,
        )
    np.testing.assert_allclose(
        rag.generators_t.marginal_cost_piecewise_opt["g_pw"].to_numpy(dtype=float),
        native.generators_t.marginal_cost_piecewise_opt["g_pw"].to_numpy(dtype=float),
        rtol=RTOL,
        atol=1e-4,
    )
    np.testing.assert_allclose(
        rag.buses_t.marginal_price["b"].to_numpy(dtype=float),
        native.buses_t.marginal_price["b"].to_numpy(dtype=float),
        rtol=1e-3,
        atol=1e-2,
    )
    # Both segments exercised: max dispatch on g_pw exceeds the 50 MW breakpoint.
    assert float(native.generators_t.p["g_pw"].max()) > 55.0


def test_run_pypsa_reports_native_optimal_capacities() -> None:
    """The full build → solve → results path reports the native optimum."""
    native = _capacity_expansion_network()
    model = network_to_model(native)
    _solve(native)

    res = run_pypsa(model, SCENARIO, OPTIONS)
    by_name = {r["name"]: r for r in res["expansionResults"]}
    for g in native.generators.index:
        assert g in by_name, f"missing expansion result for {g}"
        assert float(by_name[g]["p_nom_opt_mw"]) == pytest.approx(
            float(native.generators.at[g, "p_nom_opt"]), rel=1e-3, abs=1e-3)
