"""Effect-level pins for run options that were previously only wired, not tested.

Every test here asserts an OBSERVABLE consequence (window length, dispatch,
generator table, constraint binding) — not just that a key parses. Closes the
gaps found in the 2026-06 input audit: snapshot windowing (incl. the
``snapshotEnd``-only fallback), downsampling weights, ``forceLp``, load
shedding (+ VOLL default), and the raw ``customDsl`` text path.
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.project_settings.config import load_system_defaults
from backend.market.policy.constraints.constraint_dsl import apply_dsl_constraints
from backend.run.engine.network import build_network
from backend.run.scenarios import run_settings

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _model(n_snaps: int = 6, load_mw: float = 100.0, committable: bool = False) -> dict[str, list[dict[str, Any]]]:
    """1 bus, flat load; cheap gas + expensive backup (both 200 MW)."""
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(n_snaps)]
    gas: dict[str, Any] = {"name": "G_gas", "bus": "b", "carrier": "gas", "p_nom": 200.0, "marginal_cost": 10.0}
    if committable:
        gas["committable"] = True
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas"}, {"name": "backup"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": load_mw}],
        "loads-p_set": [{"snapshot": s, "L": load_mw} for s in snaps],
        "generators": [
            gas,
            {"name": "G_backup", "bus": "b", "carrier": "backup", "p_nom": 200.0, "marginal_cost": 100.0},
        ],
    }


# ── Snapshot windowing ─────────────────────────────────────────────────────────


def test_window_start_count_limits_modeled_snapshots_and_energy() -> None:
    n, _ = build_network(_model(6), SCENARIO, {"snapshotStart": 1, "snapshotCount": 3})
    assert len(n.snapshots) == 3
    assert str(n.snapshots[0]).startswith("2030-01-01 01:00")
    n.optimize(solver_name="highs")
    assert float(n.generators_t.p.sum().sum()) == pytest.approx(300.0)  # 3 h × 100 MW


def test_snapshot_end_alone_falls_back_to_window() -> None:
    """A payload with snapshotEnd but no snapshotCount must NOT solve everything."""
    n, _ = build_network(_model(6), SCENARIO, {"snapshotStart": 2, "snapshotEnd": 5})
    assert len(n.snapshots) == 3  # rows 2,3,4 — not all 6
    assert str(n.snapshots[0]).startswith("2030-01-01 02:00")


def test_snapshot_count_wins_over_snapshot_end() -> None:
    n, _ = build_network(_model(6), SCENARIO, {"snapshotStart": 0, "snapshotCount": 2, "snapshotEnd": 6})
    assert len(n.snapshots) == 2


def test_resolution_is_a_visible_transform_not_a_run_option() -> None:
    """Core never strides: ``snapshotWeight`` 2 is refused; the resample transform writes the weights and the run uses them."""
    from fastapi import HTTPException

    from backend.model.time.temporal_cluster import temporal_cluster

    with pytest.raises(HTTPException):
        build_network(_model(6), SCENARIO, {"snapshotStart": 0, "snapshotCount": 6, "snapshotWeight": 2})
    reduced = temporal_cluster(_model(6), method="resample", offset="2h")["model"]
    assert all(float(r["objective"]) == 2.0 for r in reduced["snapshots"])
    n, _ = build_network(reduced, SCENARIO, {})
    assert len(n.snapshots) == 3
    assert (n.snapshot_weightings["objective"] == 2.0).all()
    n.optimize(solver_name="highs")
    # Weighted energy: 3 modeled rows × 2 h each × 100 MW = 600 MWh.
    energy = float((n.generators_t.p.sum(axis=1) * n.snapshot_weightings["objective"]).sum())
    assert energy == pytest.approx(600.0)


# ── forceLp ────────────────────────────────────────────────────────────────────


def test_force_lp_is_pypsas_linearized_unit_commitment_and_clears_nothing() -> None:
    from backend.run.engine.optimise_options import parse_optimise_options

    options = {"snapshotStart": 0, "snapshotCount": 2}
    assert parse_optimise_options(options).optimize_kwargs().get("linearized_unit_commitment") is None
    assert parse_optimise_options({**options, "forceLp": True}).optimize_kwargs()["linearized_unit_commitment"] is True

    n_lp, notes = build_network(_model(2, committable=True), SCENARIO, {**options, "forceLp": True})
    assert bool(n_lp.generators.at["G_gas", "committable"]) is True  # the model is untouched ...
    assert float(n_lp.generators.at["G_gas", "p_min_pu"]) == float(build_network(_model(2, committable=True), SCENARIO, options)[0].generators.at["G_gas", "p_min_pu"])
    assert any("linearized_unit_commitment" in x for x in notes)
    n_lp.optimize(solver_name="highs", linearized_unit_commitment=True)  # ... and PyPSA relaxes the binaries
    assert float(n_lp.generators_t.p["G_gas"].sum()) == pytest.approx(200.0)


# ── Load shedding ──────────────────────────────────────────────────────────────


def test_load_shedding_serves_excess_load_at_custom_voll() -> None:
    """Load 300 > capacity 200+200? backup covers it — so use 500 to force shed."""
    options = {
        "snapshotStart": 0,
        "snapshotCount": 2,
        "enableLoadShedding": True,
        "loadSheddingCost": 1234.0,
    }
    n, _ = build_network(_model(2, load_mw=500.0), SCENARIO, options)
    shed_name = "b load shedding"  # PyPSA's add_load_shedding naming, identified by carrier
    assert shed_name in n.generators.index
    assert n.generators.at[shed_name, "carrier"] == load_system_defaults()["load_shedding"]["carrier"]
    assert float(n.generators.at[shed_name, "marginal_cost"]) == pytest.approx(1234.0)
    n.optimize(solver_name="highs")
    shed = float(n.generators_t.p[shed_name].sum())
    assert shed == pytest.approx(200.0)  # (500 − 400) MW × 2 h


def test_load_shedding_cost_defaults_from_the_project_settings() -> None:
    default_voll = float(run_settings.by_key()["loadSheddingCost"].default)
    options = {"snapshotStart": 0, "snapshotCount": 2, "enableLoadShedding": True}
    n, _ = build_network(_model(2), SCENARIO, options)
    assert float(n.generators.at["b load shedding", "marginal_cost"]) == pytest.approx(default_voll)


def test_load_shedding_disabled_adds_no_generators() -> None:
    n, _ = build_network(_model(2), SCENARIO, {"snapshotStart": 0, "snapshotCount": 2})
    from backend.app.utils.shedding import shedding_names

    assert not shedding_names(n.generators)


# ── Raw customDsl text path ────────────────────────────────────────────────────


def test_custom_dsl_text_binds_dispatch_end_to_end() -> None:
    """The free-text DSL path (scenario.customDsl fallback) must actually bind."""
    n, _ = build_network(_model(4), SCENARIO, {"snapshotStart": 0, "snapshotCount": 4})
    notes: list[str] = []

    def ef(net, snapshots):
        apply_dsl_constraints(net, 'gen("gas") <= 150\n# comment line\n', {}, notes, snapshots)

    n.optimize(solver_name="highs", extra_functionality=ef)
    gas = float(n.generators_t.p["G_gas"].sum())
    backup = float(n.generators_t.p["G_backup"].sum())
    assert gas == pytest.approx(150.0, rel=1e-6)  # cap binds (unconstrained: 400)
    assert backup == pytest.approx(250.0, rel=1e-6)


def _vre_model(n_snaps: int = 2, load_mw: float = 100.0) -> dict[str, list[dict[str, Any]]]:
    """1 bus; cheap solar+wind tagged type='vre' + expensive firm backup."""
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(n_snaps)]
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "solar"}, {"name": "wind"}, {"name": "backup"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": load_mw}],
        "loads-p_set": [{"snapshot": s, "L": load_mw} for s in snaps],
        "generators": [
            {"name": "G_solar", "bus": "b", "carrier": "solar", "type": "vre", "p_nom": 200.0, "marginal_cost": 1.0},
            {"name": "G_wind", "bus": "b", "carrier": "wind", "type": "vre", "p_nom": 200.0, "marginal_cost": 2.0},
            {"name": "G_backup", "bus": "b", "carrier": "backup", "type": "firm", "p_nom": 200.0, "marginal_cost": 100.0},
        ],
    }


def test_dsl_column_selector_binds_dispatch_across_carriers() -> None:
    """gen(type, solar & wind)-style caps must bind the union, not one carrier."""
    n, _ = build_network(_vre_model(2), SCENARIO, {"snapshotStart": 0, "snapshotCount": 2})
    notes: list[str] = []

    def ef(net, snapshots):
        apply_dsl_constraints(net, "gen(type, vre) <= 150\n", {}, notes, snapshots)

    n.optimize(solver_name="highs", extra_functionality=ef)
    vre = float(n.generators_t.p[["G_solar", "G_wind"]].sum().sum())
    backup = float(n.generators_t.p["G_backup"].sum())
    assert vre == pytest.approx(150.0, rel=1e-6)  # unconstrained: 200 MWh
    assert backup == pytest.approx(50.0, rel=1e-6)
    assert any("added" in note for note in notes)


def test_dsl_multi_carrier_sugar_matches_column_form() -> None:
    """gen(solar & wind) == gen(carrier, solar & wind)."""
    n, _ = build_network(_vre_model(2), SCENARIO, {"snapshotStart": 0, "snapshotCount": 2})
    notes: list[str] = []

    def ef(net, snapshots):
        apply_dsl_constraints(net, "gen(solar & wind) <= 150\n", {}, notes, snapshots)

    n.optimize(solver_name="highs", extra_functionality=ef)
    assert float(n.generators_t.p[["G_solar", "G_wind"]].sum().sum()) == pytest.approx(150.0, rel=1e-6)


def test_dsl_column_selector_caps_joint_optimised_capacity() -> None:
    """cap(type, vre) <= X must bound the summed p_nom_opt of solar + wind."""
    model = _vre_model(2)
    for g in model["generators"]:
        if g["type"] == "vre":
            g.update({"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 10.0})
    n, _ = build_network(model, SCENARIO, {"snapshotStart": 0, "snapshotCount": 2})
    notes: list[str] = []

    def ef(net, snapshots):
        apply_dsl_constraints(net, "cap(type, vre) <= 60\n", {}, notes, snapshots)

    n.optimize(solver_name="highs", extra_functionality=ef)
    vre_cap = float(n.generators.loc[["G_solar", "G_wind"], "p_nom_opt"].sum())
    assert vre_cap == pytest.approx(60.0, rel=1e-6)  # unconstrained: 100 MW
    assert float(n.generators_t.p["G_backup"].sum()) == pytest.approx(80.0, rel=1e-6)


def test_dsl_unknown_column_stops_the_run_with_a_400_naming_the_line() -> None:
    """RS6: a constraint that cannot be compiled loosens the study, so the run stops
    (HTTP 400) instead of solving without it and leaving a note."""
    n, _ = build_network(_model(2), SCENARIO, {"snapshotStart": 0, "snapshotCount": 2})
    notes: list[str] = []

    def ef(net, snapshots):
        apply_dsl_constraints(net, "gen(no_such_column, x) <= 1\n", {}, notes, snapshots)

    with pytest.raises(HTTPException) as info:
        n.optimize(solver_name="highs", extra_functionality=ef)
    assert info.value.status_code == 400
    assert "DSL line 1" in info.value.detail and "no_such_column" in info.value.detail


def test_custom_dsl_bad_line_stops_the_run_and_the_good_line_alone_applies() -> None:
    """RS6: a bad line stops the run with a 400 naming the line (parse error on the
    unsupported '<'); with the bad line removed the good line caps gas at 120."""
    n, _ = build_network(_model(2), SCENARIO, {"snapshotStart": 0, "snapshotCount": 2})
    notes: list[str] = []

    def ef(text: str):
        return lambda net, snapshots: apply_dsl_constraints(net, text, {}, notes, snapshots)

    with pytest.raises(HTTPException) as info:
        n.optimize(solver_name="highs", extra_functionality=ef('gen("gas") < 150\ngen("gas") <= 120\n'))
    assert info.value.status_code == 400
    assert "DSL line 1" in info.value.detail and "parse error" in info.value.detail

    n.optimize(solver_name="highs", extra_functionality=ef('gen("gas") <= 120\n'))
    assert float(n.generators_t.p["G_gas"].sum()) == pytest.approx(120.0, rel=1e-6)
