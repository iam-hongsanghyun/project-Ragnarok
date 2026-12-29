"""I4 hydro inflow — target resolution, scaling, shape expansion."""
from __future__ import annotations

import pytest

from backend.tools.data.databases.openmeteo_renewable.inflow import (
    build_inflow_rows,
    resolve_hydro_targets,
)

MODEL = {
    "buses": [{"name": "b1", "x": 127.5, "y": 37.5}],
    "storage_units": [
        {"name": "dam1", "bus": "b1", "carrier": "hydro", "p_nom": 100},          # bus coords
        {"name": "ror1", "bus": "b1", "carrier": "ror", "p_nom": 50, "x": 128.0, "y": 36.0},
        {"name": "phs1", "bus": "b1", "carrier": "PHS", "p_nom": 200},            # excluded
        {"name": "batt", "bus": "b1", "carrier": "battery", "p_nom": 30},         # not hydro
        {"name": "dry", "bus": "nope", "carrier": "hydro", "p_nom": 80},          # no coords
    ],
}


def test_resolve_targets_coord_chain_and_exclusions() -> None:
    targets, skipped = resolve_hydro_targets(MODEL, ["hydro", "ror"])
    names = {t[0] for t in targets}
    assert names == {"dam1", "ror1"}           # the carriers that are given, exactly
    assert skipped == ["dry"]                  # hydro but no resolvable coords
    dam = next(t for t in targets if t[0] == "dam1")
    assert dam[1] == 100 and dam[2] == 37.5 and dam[3] == 127.5  # p_nom + bus coords


def test_inflow_scaled_to_target_cf_and_daily_expansion() -> None:
    targets, _ = resolve_hydro_targets({
        "buses": [{"name": "b", "x": 127.5, "y": 37.5}],
        "storage_units": [{"name": "dam", "bus": "b", "carrier": "hydro", "p_nom": 100}],
    }, ["hydro"])
    key = "37.5,127.5"
    discharge = {key: {"time": ["2019-01-01", "2019-01-02"], "discharge": [10.0, 30.0]}}
    rows, _snapshots, attached, notes = build_inflow_rows(targets, discharge, target_cf=0.4)
    assert attached == ["dam"] and notes == []
    assert len(rows) == 48                      # 2 days × 24 h
    # Window mean == cf × p_nom = 40 MW; day-2 (3× day-1 discharge) = 60 MW.
    vals = [r["dam"] for r in rows]
    assert sum(vals) / len(vals) == pytest.approx(40.0, rel=1e-6)
    assert vals[0] == pytest.approx(20.0, rel=1e-6)   # 40 × 10/20
    assert vals[24] == pytest.approx(60.0, rel=1e-6)  # 40 × 30/20
    assert rows[0]["snapshot"] == "2019-01-01T00:00:00"


def test_a_river_without_water_gives_no_inflow_and_a_note() -> None:
    targets = [("dam", 100.0, 37.5, 127.5)]
    discharge = {"37.5,127.5": {"time": ["2019-01-01"], "discharge": [0.0]}}
    _rows, _, attached, notes = build_inflow_rows(targets, discharge, target_cf=0.35)
    assert attached == []
    assert any("no discharge above 0" in n for n in notes)


def test_utc_offset_shifts_labels() -> None:
    targets = [("dam", 10.0, 37.5, 127.5)]
    discharge = {"37.5,127.5": {"time": ["2019-01-01"], "discharge": [5.0]}}
    rows, _, _, _ = build_inflow_rows(targets, discharge, target_cf=0.4, utc_offset=9)
    assert rows[0]["snapshot"] == "2019-01-01T09:00:00"  # KST shift


def test_an_empty_pick_is_no_carrier_and_not_a_guess() -> None:
    assert resolve_hydro_targets(MODEL, []) == ([], [])
