"""Energy-balance gate — a reported run must actually supply its load.

Regression: HiGHS' interior-point path (no crossover) returned a point linopy
accepted (status='ok', condition='unknown') in which EVERY dispatch variable was
zero while load was ~95 GW. Lenient acceptance passed it through, so the run
looked successful while every KPI was zero — no dispatch, no emissions, zero
price, and extendable capacity "optimised" to 0.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pypsa
import pytest

from backend.run.engine.results import _bus_deficit, _rolling_suspect_note, _supply_gap

SNAPS = pd.date_range("2030-01-01", periods=4, freq="h")


def _network(dispatch: float) -> pypsa.Network:
    """One bus, one 100 MW load, one generator dispatching ``dispatch`` MW."""
    n = pypsa.Network()
    n.set_snapshots(SNAPS)
    n.add("Bus", "b")
    n.add("Carrier", "gas")
    n.add("Generator", "g", bus="b", carrier="gas", p_nom=200.0)
    n.add("Load", "L", bus="b", p_set=100.0)
    # Stand in for a solved network: PyPSA writes dispatch into generators_t.p.
    n.generators_t.p = pd.DataFrame({"g": [dispatch] * len(SNAPS)}, index=SNAPS)
    return n


def test_flags_load_served_by_nothing() -> None:
    # The reported failure: positive load, zero dispatch everywhere.
    gap = _supply_gap(_network(0.0))
    assert gap is not None
    count, total, _first, _last, served = gap
    assert (count, total) == (4, 4)
    assert served == 0.0


def test_healthy_solve_has_no_gap() -> None:
    assert _supply_gap(_network(100.0)) is None


def test_storage_discharge_counts_as_supply() -> None:
    """A storage-backed hour must NOT be mistaken for a failed solve — the
    reported model leaned on 24 GW of storage."""
    n = _network(0.0)
    n.add("StorageUnit", "s", bus="b", p_nom=150.0)
    n.storage_units_t.p = pd.DataFrame({"s": [100.0] * len(SNAPS)}, index=SNAPS)
    assert _supply_gap(n) is None


def test_partial_gap_reports_only_the_bad_snapshots() -> None:
    n = _network(0.0)
    n.generators_t.p = pd.DataFrame({"g": [100.0, 0.0, 0.0, 100.0]}, index=SNAPS)
    gap = _supply_gap(n)
    assert gap is not None
    count, total, first, last, _served = gap
    assert (count, total) == (2, 4)
    assert (first, last) == (SNAPS[1], SNAPS[3 - 1])


def test_zero_load_is_not_a_gap() -> None:
    n = _network(0.0)
    n.loads_t.p_set = pd.DataFrame({"L": [0.0] * len(SNAPS)}, index=SNAPS)
    assert _supply_gap(n) is None


def test_rolling_note_degrades_rather_than_raising() -> None:
    # Rolling horizon keeps reporting (solved windows stay usable) — it must
    # still describe the bad stretch.
    note = _rolling_suspect_note(_network(0.0))
    assert note is not None
    assert "of their load" in note
    assert _rolling_suspect_note(_network(100.0)) is None


@pytest.mark.parametrize("dispatch", [1e-9, 0.0])
def test_numerically_zero_dispatch_still_counts_as_a_gap(dispatch: float) -> None:
    assert _supply_gap(_network(dispatch)) is not None


# ── The gate must be a BALANCE check, not a zero-check ───────────────────────
#
# Regression (Forge-reduced 5-bus full-year model, lenient acceptance): the
# interior-point path handed back a not-actually-solved point in which the
# cheapest carrier dispatched 0.1–1% of demand in every snapshot. Because
# supply was positive everywhere, the old `supply <= 1e-6` test waved it
# through and the run reported success with nuclear at 0.5% of load.

@pytest.mark.parametrize("fraction", [0.001, 0.005, 0.01, 0.5, 0.95])
def test_materially_undersupplied_load_is_a_gap(fraction: float) -> None:
    gap = _supply_gap(_network(100.0 * fraction))
    assert gap is not None, f"{fraction:.1%} of load served must not pass the gate"
    count, total, _first, _last, served = gap
    assert (count, total) == (4, 4)
    assert served == pytest.approx(fraction, rel=1e-6)


@pytest.mark.parametrize("fraction", [0.999, 1.0, 1.1])
def test_solver_tolerance_shortfalls_still_pass(fraction: float) -> None:
    # A genuine solution sits at >= 100% minus solver tolerance; the gate must
    # leave room for that (and for supply above load — losses, charging).
    assert _supply_gap(_network(100.0 * fraction)) is None


def test_tiny_absolute_loads_are_left_to_the_solver() -> None:
    # Sub-MW loads live inside solver noise; the absolute floor keeps the gate
    # from flagging toy systems over rounding.
    n = _network(0.0)
    n.loads_t.p_set = pd.DataFrame({"L": [0.5] * len(SNAPS)}, index=SNAPS)
    assert _supply_gap(n) is None


# ── Conversion: load behind links and processes ──────────────────────────────


def _heat_pump(kind: str) -> pypsa.Network:
    """50 MW of electric load and 300 MW of heat from a heat pump that makes 3 MW of heat of 1 MW: the generator gives 150 MW for 350 MW of load."""
    n = pypsa.Network()
    n.set_snapshots(SNAPS)
    n.add("Bus", ["e", "h"])
    n.add("Generator", "g", bus="e", p_nom=500.0, marginal_cost=20.0)
    n.add("Load", ["le", "lh"], bus=["e", "h"], p_set=[50.0, 300.0])
    if kind == "link":
        n.add("Link", "hp", bus0="e", bus1="h", efficiency=3.0, p_nom=200.0)
    else:
        n.add("Process", "hp", bus0="e", bus1="h", rate0=-1.0, rate1=3.0, p_nom=200.0)
    return n


@pytest.mark.parametrize("kind", ["link", "process"])
def test_a_heat_pump_that_gives_more_than_it_takes_is_no_gap(kind: str) -> None:
    n = _heat_pump(kind)
    assert n.optimize(solver_name="highs")[1] == "optimal"
    np.testing.assert_allclose(n.generators_t.p["g"], 150.0, rtol=1e-6)
    assert _supply_gap(n) is None
    n.generators_t.p["g"] = 0.0  # the same flows without the generator: 150 of 350 MW have no source
    gap = _supply_gap(n)
    assert gap is not None and gap[:2] == (4, 4)
    np.testing.assert_allclose(gap[4], 200.0 / 350.0, rtol=1e-6)


def test_line_losses_belong_to_the_balance_of_a_bus() -> None:
    n = pypsa.Network()
    n.set_snapshots(SNAPS)
    n.add("Bus", ["a", "b"], v_nom=380.0)
    n.add("Generator", "g", bus="a", p_nom=900.0, marginal_cost=5.0)
    n.add("Load", "l", bus="b", p_set=300.0)
    n.add("Line", "L", bus0="a", bus1="b", s_nom=600.0, x=10.0, r=2.0)
    assert n.optimize(solver_name="highs", transmission_losses=2)[1] == "optimal"
    np.testing.assert_allclose(_bus_deficit(n), 0.0, atol=1e-6)
