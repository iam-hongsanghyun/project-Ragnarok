"""Scale & regression tests for thin-client operations on a 1,000-bus network.

Pins the backend thin-client promises (X1 / X2) at realistic grid scale:
1,000 buses, 1,200 lines, 200 generators, 100 loads, and a 24-snapshot
temporal load sheet, generated deterministically with ``default_rng(42)``.

Verifies:
  * Bounded save & load times and exact row counts in the SQLite session store.
  * SQLite-paged sheet reads (``get_sheet_page``), ``distinct_values``, and
    windowed/downsampled ``get_series_window`` without loading full tables.
  * Server-side ``column_statistics`` and ``derive`` helpers
    (``duration_curve``, ``grouped_aggregate``, ``daily_profile``) matching
    exact NumPy reference values within tight latency budgets.
"""
from __future__ import annotations

import time
from typing import Any

import numpy as np
import pytest

from backend.app.session import session_store as legacy
from backend.app.session import sheet_stats
from backend.app.session import sqlite_store as sq

N_BUSES = 1_000
N_LINES = 1_200
N_GENERATORS = 200
N_LOADS = 100
N_SNAPSHOTS = 24
REGIONS = ("North", "South", "East", "West", "Central")
CARRIERS = ("wind", "solar", "gas", "coal", "nuclear")
VOLTAGE_LEVELS = (110.0, 220.0, 380.0)


def _build_large_network_model(seed: int = 42) -> dict[str, list[dict[str, Any]]]:
    """Build a deterministic 1,000-bus / 1,200-line / 200-generator workbook."""
    rng = np.random.default_rng(seed)

    bus_voltages = rng.choice(VOLTAGE_LEVELS, size=N_BUSES)
    bus_regions = rng.choice(REGIONS, size=N_BUSES)
    bus_xs = np.round(rng.uniform(-10.0, 20.0, size=N_BUSES), 4)
    bus_ys = np.round(rng.uniform(35.0, 58.0, size=N_BUSES), 4)
    buses = [
        {
            "name": f"B{i:04d}",
            "v_nom": float(bus_voltages[i]),
            "region": str(bus_regions[i]),
            "x": float(bus_xs[i]),
            "y": float(bus_ys[i]),
        }
        for i in range(N_BUSES)
    ]

    # Spanning backbone (999 lines) + 201 meshed chord lines = 1,200 lines.
    s_noms = np.round(rng.uniform(150.0, 1500.0, size=N_LINES), 2)
    reactances = np.round(rng.uniform(0.01, 0.25, size=N_LINES), 4)
    lines: list[dict[str, Any]] = []
    for i in range(N_BUSES - 1):
        lines.append({
            "name": f"L{i:04d}",
            "bus0": f"B{i:04d}",
            "bus1": f"B{i + 1:04d}",
            "s_nom": float(s_noms[i]),
            "x": float(reactances[i]),
        })
    chord_a = rng.integers(0, N_BUSES, size=N_LINES - (N_BUSES - 1))
    chord_offset = rng.integers(1, N_BUSES, size=N_LINES - (N_BUSES - 1))
    for k, (a, off) in enumerate(zip(chord_a, chord_offset), start=N_BUSES - 1):
        b = int((int(a) + int(off)) % N_BUSES)
        lines.append({
            "name": f"L{k:04d}",
            "bus0": f"B{int(a):04d}",
            "bus1": f"B{b:04d}",
            "s_nom": float(s_noms[k]),
            "x": float(reactances[k]),
        })

    gen_buses = rng.integers(0, N_BUSES, size=N_GENERATORS)
    gen_carriers = rng.choice(CARRIERS, size=N_GENERATORS)
    gen_p_noms = np.round(rng.uniform(20.0, 600.0, size=N_GENERATORS), 2)
    gen_mcs = np.round(rng.uniform(0.0, 120.0, size=N_GENERATORS), 2)
    generators = [
        {
            "name": f"G{i:03d}",
            "bus": f"B{int(gen_buses[i]):04d}",
            "carrier": str(gen_carriers[i]),
            "p_nom": float(gen_p_noms[i]),
            "marginal_cost": float(gen_mcs[i]),
        }
        for i in range(N_GENERATORS)
    ]

    load_buses = rng.choice(N_BUSES, size=N_LOADS, replace=False)
    loads = [
        {"name": f"D{i:03d}", "bus": f"B{int(load_buses[i]):04d}"}
        for i in range(N_LOADS)
    ]

    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(N_SNAPSHOTS)]
    snapshots = [{"snapshot": s} for s in snaps]

    # Diurnal shape + per-load deterministic base + jitter.
    hours = np.arange(N_SNAPSHOTS, dtype=float)
    diurnal = 0.75 + 0.25 * np.sin((hours - 6.0) * np.pi / 12.0)
    base_mw = rng.uniform(10.0, 80.0, size=N_LOADS)
    noise = rng.uniform(0.95, 1.05, size=(N_SNAPSHOTS, N_LOADS))
    load_matrix = np.round(diurnal[:, None] * base_mw[None, :] * noise, 3)

    loads_p_set: list[dict[str, Any]] = []
    for h, snap in enumerate(snaps):
        row: dict[str, Any] = {"snapshot": snap}
        for j in range(N_LOADS):
            row[f"D{j:03d}"] = float(load_matrix[h, j])
        loads_p_set.append(row)

    carriers = [{"name": c, "co2_emissions": 0.0} for c in CARRIERS]

    return {
        "snapshots": snapshots,
        "carriers": carriers,
        "buses": buses,
        "lines": lines,
        "generators": generators,
        "loads": loads,
        "loads-p_set": loads_p_set,
    }


@pytest.fixture(scope="module")
def _warm_hooks() -> None:
    """Trigger one-time lazy PyPSA schema/hook imports before timing SQLite I/O."""
    from backend.app.hook_registry.table import use

    use("network_engine.cost_basis")
    use("engine.pypsa_schema").component_sheets()


@pytest.fixture(scope="module")
def large_model() -> dict[str, list[dict[str, Any]]]:
    return _build_large_network_model(seed=42)


@pytest.fixture()
def stored_session(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    _warm_hooks: None,
    large_model: dict[str, list[dict[str, Any]]],
) -> tuple[str, dict[str, Any], float]:
    """Persist the 1,000-bus workbook in an isolated SQLite session store."""
    monkeypatch.setattr(legacy, "SESSION_DIR", tmp_path / "session")
    session_id = "scale_1000bus"
    t0 = time.perf_counter()
    meta = sq.save_model(session_id, large_model, filename="scale_1000bus.xlsx", scenario_name="base")
    save_s = time.perf_counter() - t0
    return session_id, meta, save_s


def test_sqlite_save_and_load_1000_bus_model(
    stored_session: tuple[str, dict[str, Any], float],
) -> None:
    session_id, meta, save_s = stored_session
    assert save_s < 3.0, f"SQLite save_model took {save_s:.3f}s (budget 3.0s)"

    counts = meta["componentCounts"]
    assert counts["buses"] == N_BUSES
    assert counts["lines"] == N_LINES
    assert counts["generators"] == N_GENERATORS
    assert counts["loads"] == N_LOADS
    assert meta["snapshotCount"] == N_SNAPSHOTS

    t0 = time.perf_counter()
    static_only = sq.load_full_model(session_id, static_only=True)
    static_s = time.perf_counter() - t0
    assert static_only is not None
    assert static_s < 2.0, f"load_full_model(static_only=True) took {static_s:.3f}s"
    assert len(static_only["buses"]) == N_BUSES
    assert len(static_only["lines"]) == N_LINES
    assert len(static_only["generators"]) == N_GENERATORS
    assert "loads-p_set" not in static_only

    t0 = time.perf_counter()
    full = sq.load_full_model(session_id, static_only=False)
    full_s = time.perf_counter() - t0
    assert full is not None
    assert full_s < 2.0, f"load_full_model(static_only=False) took {full_s:.3f}s"
    assert len(full["loads-p_set"]) == N_SNAPSHOTS
    assert len(full["loads-p_set"][0]) == N_LOADS + 1  # snapshot + 100 loads


def test_paged_sheet_reads_and_windowed_series(
    stored_session: tuple[str, dict[str, Any], float],
) -> None:
    session_id, _meta, _save_s = stored_session

    t0 = time.perf_counter()
    p0 = sq.get_sheet_page(session_id, "buses", offset=0, limit=50)
    p_mid = sq.get_sheet_page(session_id, "buses", offset=450, limit=100)
    p_tail = sq.get_sheet_page(session_id, "buses", offset=950, limit=100)
    l_tail = sq.get_sheet_page(session_id, "lines", offset=1100, limit=150)
    page_s = time.perf_counter() - t0

    assert page_s < 1.0, f"4 paged reads took {page_s:.3f}s (budget 1.0s)"
    assert p0 is not None and p_mid is not None and p_tail is not None and l_tail is not None

    assert p0["total"] == N_BUSES and len(p0["rows"]) == 50
    assert p0["rows"][0]["name"] == "B0000" and p0["rows"][-1]["name"] == "B0049"

    assert p_mid["total"] == N_BUSES and len(p_mid["rows"]) == 100
    assert p_mid["rows"][0]["name"] == "B0450" and p_mid["rows"][-1]["name"] == "B0549"

    assert p_tail["total"] == N_BUSES and len(p_tail["rows"]) == 50
    assert p_tail["rows"][0]["name"] == "B0950" and p_tail["rows"][-1]["name"] == "B0999"

    assert l_tail["total"] == N_LINES and len(l_tail["rows"]) == 100
    assert l_tail["rows"][0]["name"] == "L1100" and l_tail["rows"][-1]["name"] == "L1199"

    # Native SQLite SELECT DISTINCT for filter dropdowns.
    carriers = sq.distinct_values(session_id, "generators", "carrier")
    assert carriers == sorted(CARRIERS)

    # Windowed + column-pushed-down temporal read on loads-p_set.
    win = sq.get_series_window(
        session_id,
        "loads-p_set",
        start=6,
        end=18,
        columns=["D000", "D050"],
        max_points=6,
        agg="mean",
    )
    assert win is not None
    assert win["total"] == N_SNAPSHOTS
    assert win["window"] == {"start": 6, "end": 18}
    assert win["returned"] == 6
    assert win["columns"] == ["snapshot", "D000", "D050"]


def test_server_side_column_statistics_and_derive(
    stored_session: tuple[str, dict[str, Any], float],
    large_model: dict[str, list[dict[str, Any]]],
) -> None:
    session_id, _meta, _save_s = stored_session

    # Pull sheets via the same store path that /api/session/sheet/{name}/stats & /derive use.
    t0 = time.perf_counter()
    bus_rows = sq.get_sheet_page(session_id, "buses", offset=0, limit=10_000)["rows"]
    line_rows = sq.get_sheet_page(session_id, "lines", offset=0, limit=10_000)["rows"]
    gen_rows = sq.get_sheet_page(session_id, "generators", offset=0, limit=10_000)["rows"]
    load_rows = sq.get_sheet_page(session_id, "loads-p_set", offset=0, limit=10_000)["rows"]

    bus_stats = sheet_stats.column_statistics(bus_rows, ["v_nom", "region"])
    gen_stats = sheet_stats.column_statistics(gen_rows, ["p_nom", "marginal_cost", "carrier"])
    line_dur = sheet_stats.duration_curve(line_rows, "s_nom", max_points=200)
    gen_by_carrier = sheet_stats.grouped_aggregate(gen_rows, "carrier", "p_nom", agg="sum")
    buses_by_region = sheet_stats.grouped_aggregate(bus_rows, "region", "v_nom", agg="count")
    load_daily = sheet_stats.daily_profile(load_rows, "snapshot", ["D000", "D001"])
    elapsed = time.perf_counter() - t0

    assert elapsed < 2.0, f"Server-side stats + derive took {elapsed:.3f}s (budget 2.0s)"

    # Exact verification of numeric & categorical column_statistics.
    assert bus_stats["total"] == N_BUSES
    by_col = {c["name"]: c for c in bus_stats["columns"]}
    ref_v = np.array([r["v_nom"] for r in large_model["buses"]], dtype=float)
    assert by_col["v_nom"]["kind"] == "numeric"
    assert by_col["v_nom"]["count"] == N_BUSES
    assert by_col["v_nom"]["mean"] == pytest.approx(float(ref_v.mean()), rel=1e-6)
    assert by_col["v_nom"]["sum"] == pytest.approx(float(ref_v.sum()), rel=1e-6)
    assert by_col["region"]["kind"] == "categorical"
    assert by_col["region"]["distinct"] == len(REGIONS)
    assert sum(t["count"] for t in by_col["region"]["top"]) == N_BUSES

    gen_by_col = {c["name"]: c for c in gen_stats["columns"]}
    ref_p = np.array([r["p_nom"] for r in large_model["generators"]], dtype=float)
    assert gen_by_col["p_nom"]["count"] == N_GENERATORS
    assert gen_by_col["p_nom"]["min"] == pytest.approx(float(ref_p.min()), rel=1e-6)
    assert gen_by_col["p_nom"]["max"] == pytest.approx(float(ref_p.max()), rel=1e-6)
    assert gen_by_col["p_nom"]["sum"] == pytest.approx(float(ref_p.sum()), rel=1e-6)

    # Exact verification of duration_curve downsampling (1,200 -> 200 points, sorted desc).
    ref_s = sorted((float(r["s_nom"]) for r in large_model["lines"]), reverse=True)
    assert line_dur["mode"] == "duration"
    assert len(line_dur["values"]) == 200
    assert line_dur["values"] == sorted(line_dur["values"], reverse=True)
    assert line_dur["values"][0] == pytest.approx(ref_s[0], rel=1e-6)

    # Exact verification of grouped_aggregate (sum by carrier, count by region).
    assert gen_by_carrier["mode"] == "grouped"
    bars = {b["label"]: b["value"] for b in gen_by_carrier["bars"]}
    assert set(bars) == set(CARRIERS)
    assert sum(bars.values()) == pytest.approx(float(ref_p.sum()), rel=1e-6)
    bar_vals = [b["value"] for b in gen_by_carrier["bars"]]
    assert bar_vals == sorted(bar_vals, reverse=True)
    for c in CARRIERS:
        expected = sum(float(r["p_nom"]) for r in large_model["generators"] if r["carrier"] == c)
        assert bars[c] == pytest.approx(expected, rel=1e-6)

    region_counts = {b["label"]: b["value"] for b in buses_by_region["bars"]}
    assert int(sum(region_counts.values())) == N_BUSES

    # Exact verification of daily_profile on the 24-hour temporal sheet.
    assert load_daily["mode"] == "daily_profile"
    assert load_daily["hours"] == list(range(24))
    by_key = {s["key"]: s["values"] for s in load_daily["series"]}
    for col in ("D000", "D001"):
        expected = [float(r[col]) for r in large_model["loads-p_set"]]
        assert by_key[col] == pytest.approx(expected, rel=1e-6)
