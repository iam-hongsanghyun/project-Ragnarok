"""Automated SQLite project.db (format v2) integrity, round-trip, forbidden-key, and Flow-assumptions tests."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from backend.app.project_settings import app_state
from backend.app.session import session_store as ss
from backend.app.session import sqlite_store as sq
from backend.paths import BACKEND_DIR
from backend.run.flow import engine as flow_engine
from backend.run.flow import schema as flow_schema
from backend.run.flow import store as flow_store

EXAMPLES_DIR = BACKEND_DIR / "data" / "examples"
EXPECTED_PREFIX = {"pypsa": "pypsa_", "ragnarok": "config_", "other": "other_"}
FORBIDDEN_SAMPLE = {
    "ragnarok:secret:eia": "sk-secret-value",
    "ragnarok:fe-plugins:trusted": '{"evil": true}',
    "ragnarok:config:bundle": '{"cached": true}',
    "ragnarok:build-id": "dev-build-123",
    "ragnarok:training:m1": '{"done": true}',
    "ragnarok:tour:intro": '{"step": 3}',
}


def _union_columns(rows: list[dict[str, Any]]) -> list[str]:
    cols: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if isinstance(row, dict):
            for key in row:
                if key not in seen:
                    seen.add(key)
                    cols.append(key)
    return cols


def _assert_db_v2_integrity(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert {"_project", "_sheets", "_app_state"} <= tables, f"{db_path}: missing v2 core tables ({tables})"
        assert "_kv" not in tables, f"{db_path}: still v1 (_kv present)"

        fv_row = conn.execute("SELECT v FROM _project WHERE k = 'format_version'").fetchone()
        assert fv_row is not None and json.loads(fv_row[0]) == 2, f"{db_path}: format_version != 2"

        catalog = conn.execute(
            "SELECT position, name, tbl, section, kind, row_count, columns FROM _sheets ORDER BY position"
        ).fetchall()
        catalog_tables: set[str] = set()
        for _pos, name, tbl, section, _kind, row_count, cols_json in catalog:
            catalog_tables.add(tbl)
            prefix = EXPECTED_PREFIX.get(section)
            assert prefix and tbl.startswith(prefix), f"{db_path}: {name} has tbl={tbl!r} for section={section!r}"
            assert tbl in tables, f"{db_path}: catalog table {tbl!r} missing for sheet {name!r}"

            actual_count = conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
            assert actual_count == row_count, f"{db_path}: row_count mismatch on {name}: {row_count} != {actual_count}"

            stored_cols = json.loads(cols_json)
            rows = [json.loads(r[0]) for r in conn.execute(f'SELECT d FROM "{tbl}" ORDER BY __row').fetchall()]
            if rows:
                assert stored_cols == _union_columns(rows), (
                    f"{db_path}: columns mismatch on {name}: {stored_cols} != {_union_columns(rows)}"
                )

        orphans = sorted(tables - {"_project", "_sheets", "_app_state"} - catalog_tables)
        assert not orphans, f"{db_path}: orphan tables found: {orphans}"

        app_keys = [str(r[0]) for r in conn.execute("SELECT key FROM _app_state").fetchall()]
        leaked = [k for k in app_keys if app_state.is_forbidden_key(k)]
        assert not leaked, f"{db_path}: forbidden _app_state keys found: {leaked}"
    finally:
        conn.close()


def _example_dbs() -> list[Path]:
    return sorted(EXAMPLES_DIR.glob("*/project.db"))


@pytest.mark.parametrize("db_path", _example_dbs(), ids=lambda p: p.parent.name)
def test_example_project_db_v2_integrity(db_path: Path) -> None:
    """Every bundled starter project.db strictly satisfies format v2 integrity invariants."""
    _assert_db_v2_integrity(db_path)


def test_examples_directory_is_non_empty() -> None:
    assert len(_example_dbs()) >= 1


def test_forbidden_app_state_keys_rejected_everywhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Forbidden keys can never enter _app_state via set_app_state, save_model, build_file, or import_file."""
    monkeypatch.setattr(ss, "SESSION_DIR", tmp_path / "session")
    base_model = {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
        "buses": [{"name": "b0", "v_nom": 380.0}],
        "carriers": [{"name": "gas"}],
        "generators": [{"name": "g0", "bus": "b0", "carrier": "gas", "p_nom": 100.0}],
        "loads": [{"name": "l0", "bus": "b0"}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 5}],
    }
    allowed = {"project_ragnarok_settings": '{"currencyCode": "USD"}', "ui:panel": "flow"}
    mixed = {**allowed, **FORBIDDEN_SAMPLE}

    # 1) save_model with RAGNAROK_AppState sheet
    sq.save_model("s_save", {**base_model, app_state.SHEET: app_state.to_rows(mixed)}, filename="save.db")
    assert sq.get_app_state("s_save") == allowed

    # 2) set_app_state (replace=True and replace=False)
    sq.save_model("s_set", base_model, filename="set.db")
    assert sq.set_app_state("s_set", mixed, replace=True) == allowed
    assert sq.set_app_state("s_set", {**FORBIDDEN_SAMPLE, "ui:extra": "ok"}, replace=False) == {
        **allowed,
        "ui:extra": "ok",
    }
    assert sq.get_app_state("s_set") == {**allowed, "ui:extra": "ok"}

    # 3) build_file
    built_path = tmp_path / "built.db"
    sq.build_file(base_model, built_path, app_state=mixed, filename="built.db")
    _assert_db_v2_integrity(built_path)
    conn = sqlite3.connect(str(built_path))
    try:
        rows = dict(conn.execute("SELECT key, value FROM _app_state").fetchall())
    finally:
        conn.close()
    assert rows == allowed

    # 4) import_file on a maliciously crafted project.db containing forbidden rows
    crafted_path = tmp_path / "crafted.db"
    sq.build_file(base_model, crafted_path, app_state=allowed, filename="crafted.db")
    conn = sqlite3.connect(str(crafted_path))
    try:
        conn.executemany(
            "INSERT OR REPLACE INTO _app_state(key, value) VALUES(?, ?)",
            list(FORBIDDEN_SAMPLE.items()),
        )
        conn.commit()
    finally:
        conn.close()

    sq.import_file("s_imp", crafted_path, filename="crafted.db")
    assert sq.get_app_state("s_imp") == allowed
    _assert_db_v2_integrity(sq._db_path("s_imp"))


def test_sparse_columns_preserved_on_patch_and_append(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """patch_sheet, get_sheet_page, and append_rows must record union columns (not just row 0)."""
    monkeypatch.setattr(ss, "SESSION_DIR", tmp_path / "session")
    model = {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
        "buses": [{"name": "b0", "v_nom": 380.0}],
        "carriers": [{"name": "gas"}],
        "generators": [{"name": "g0", "bus": "b0", "carrier": "gas", "p_nom": 100.0}],
        "loads": [{"name": "l0", "bus": "b0"}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 5}],
    }
    sq.save_model("sparse", model, filename="sparse.db")
    patched = sq.patch_sheet(
        "sparse",
        "RAGNAROK_Assumptions",
        [
            {"op": "addRow", "values": {"key": "k1", "value": 10}},
            {"op": "addRow", "values": {"key": "k2", "value": 20, "unit": "EUR/t", "source": "IEA", "notes": "ref"}},
        ],
    )
    assert patched is not None
    assert patched["columns"] == ["key", "value", "unit", "source", "notes"]
    page = sq.get_sheet_page("sparse", "RAGNAROK_Assumptions")
    assert page is not None and page["columns"] == ["key", "value", "unit", "source", "notes"]

    sq.append_rows("sparse", "RAGNAROK_Assumptions", [{"key": "k3", "value": 30, "category": "policy"}])
    _assert_db_v2_integrity(sq._db_path("sparse"))


def test_full_roundtrip_and_flow_assumption_cache_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Full lossless project.db round-trip across PyPSA + RAGNAROK_* sheets + _app_state + Flow + assumptions."""
    monkeypatch.setattr(ss, "SESSION_DIR", tmp_path / "session")

    model = {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}, {"snapshot": "2030-01-01T01:00:00"}],
        "buses": [{"name": "zone", "v_nom": 380.0, "carrier": "AC"}],
        "carriers": [{"name": "AC"}, {"name": "solar", "co2_emissions": 0.0}, {"name": "gas", "co2_emissions": 0.2}],
        "generators": [
            {"name": "pv", "bus": "zone", "carrier": "solar", "p_nom": 100.0, "discount_rate": 0.06},
            {"name": "ccgt", "bus": "zone", "carrier": "gas", "p_nom": 150.0, "marginal_cost": 65.0},
        ],
        "loads": [{"name": "demand", "bus": "zone"}],
        "loads-p_set": [
            {"snapshot": "2030-01-01T00:00:00", "demand": 80.0},
            {"snapshot": "2030-01-01T01:00:00", "demand": 90.0},
        ],
        "RAGNAROK_Assumptions": [
            {
                "key": "wacc_solar",
                "value": 0.05,
                "unit": "fraction",
                "category": "finance",
                "status": "verified",
                "source": "Market survey 2026",
                "notes": "Base PV investor WACC",
            },
            {
                "key": "carbon_price_base",
                "value": 75.0,
                "unit": "EUR/tCO2",
                "category": "policy",
                "status": "uncalibrated",
                "source": "Draft",
                "notes": "Placeholder until policy release",
            },
            {
                "key": "social_wacc",
                "value": 0.035,
                "unit": "fraction",
                "category": "finance",
                "status": "placeholder",
                "source": "Treasury",
                "notes": "",
            },
        ],
        "RAGNAROK_SimFinance": [
            {"actor": "util_a", "debt_share": 0.7, "interest_rate": 0.045, "tax_rate": 0.22},
        ],
        "RAGNAROK_SimPolicies": [
            {"set": "base", "instrument": "carbon_tax", "value": 75.0, "active": True},
        ],
        "RAGNAROK_LogTree": [
            {"point": 1, "part": "generators", "parent": 0, "branch": "main", "kind": "applied", "text": "init"},
        ],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 5}],
    }

    flow = {
        "version": flow_schema.FLOW_VERSION,
        "id": "flow-roundtrip",
        "name": "Round-trip Study",
        "description": "Tests lossless persistence and assumption binding.",
        "groups": [
            {"id": "grp-base", "name": "Base", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-edit", "name": "WACC", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-pol", "name": "Policy", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-solve", "name": "Solve", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
            {"id": "grp-eval", "name": "Eval", "kind": "group", "collapsed": False, "parentLoopId": None, "loop": None},
        ],
        "nodes": [
            {"id": "n-base", "groupId": "grp-base", "parentId": None, "order": 0, "name": "Base", "kind": "base", "params": {}, "sideFeeds": [], "cache": {}},
            {
                "id": "n-edit",
                "groupId": "grp-edit",
                "parentId": "n-base",
                "order": 0,
                "name": "Solar WACC",
                "kind": "edit",
                "params": {
                    "adjustments": [
                        {"sheet": "generators", "column": "discount_rate", "carrier": "solar", "op": "set", "value": 0.06, "assumptionKey": "wacc_solar"}
                    ]
                },
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-pol",
                "groupId": "grp-pol",
                "parentId": "n-edit",
                "order": 0,
                "name": "Carbon policy",
                "kind": "policy",
                "params": {
                    "carbonPrice": "${assumption:carbon_price_base}",
                    "customDsl": "emissions <= @assumption:carbon_price_base",
                },
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-solve",
                "groupId": "grp-solve",
                "parentId": "n-pol",
                "order": 0,
                "name": "Solve case",
                "kind": "solve",
                "params": {"dryRun": True},
                "sideFeeds": [],
                "cache": {},
            },
            {
                "id": "n-eval",
                "groupId": "grp-eval",
                "parentId": "n-solve",
                "order": 0,
                "name": "Evaluate",
                "kind": "evaluate",
                "params": {
                    "sourceNodeIds": ["n-solve"],
                    "assumptionBindings": {"socialWacc": "social_wacc"},
                    "checks": [{"kind": "optimal"}],
                },
                "sideFeeds": [],
                "cache": {},
            },
        ],
    }

    module_state = {
        "project_ragnarok_settings": json.dumps({"currencyCode": "EUR", "currencySymbol": "€"}),
        "ragnarok:session:controls": json.dumps({"carbonPrice": 75.0}),
        "ragnarok:flow:definition": json.dumps(flow),
        "ui:flow:viewMode": "all",
    }

    # Save session, export project.db, verify v2 integrity.
    sq.save_model("orig", model, filename="study.db", scenario_name="base")
    sq.set_app_state("orig", module_state, replace=True)
    exported = tmp_path / "study_export.db"
    sq.export_file("orig", exported)
    _assert_db_v2_integrity(exported)

    orig_model = sq.load_full_model("orig")
    orig_state = sq.get_app_state("orig")

    # Full session wipe -> import project.db into fresh session.
    sq.clear("orig")
    assert sq.has_model("orig") is False
    sq.import_file("reopened", exported, filename="study.db")
    _assert_db_v2_integrity(sq._db_path("reopened"))

    reopened_model = sq.load_full_model("reopened")
    reopened_state = sq.get_app_state("reopened")
    assert reopened_model == orig_model
    assert reopened_state == orig_state

    # Run Flow (dryRun=True) before editing assumption.
    f1 = flow_store.load_flow("reopened")
    run1 = flow_engine.execute_flow("reopened", f1, dry_run=True)
    flow_store.save_flow("reopened", run1["flow"])

    solve_step1 = next(s for s in run1["plan"]["steps"] if s["nodeId"] == "n-solve")
    solve_node1 = next(n for n in run1["flow"]["nodes"] if n["id"] == "n-solve")
    eval_out1 = run1["evaluations"][0]
    assert solve_step1["resolvedAssumptions"] == {"wacc_solar": 0.05, "carbon_price_base": 75.0}
    assert solve_node1["cache"]["default"]["summary"]["scenario"]["carbonPrice"] == pytest.approx(75.0)
    assert solve_node1["cache"]["default"]["summary"]["adjustments"][0]["value"] == pytest.approx(0.05)
    assert eval_out1["socialWacc"] == pytest.approx(0.035)

    # Confirm cache hits when nothing changes.
    plan_cached = flow_engine.plan_flow(
        flow_store.load_flow("reopened"),
        assumptions=flow_engine.load_session_assumptions("reopened"),
        session_id="reopened",
    )
    assert next(s for s in plan_cached["steps"] if s["nodeId"] == "n-solve")["status"] == "cached"

    # Edit ONE assumption (carbon_price_base: 75.0 -> 140.0) and verify cache invalidation & updated output.
    sq.patch_sheet(
        "reopened",
        "RAGNAROK_Assumptions",
        [{"op": "set", "row": 1, "column": "value", "value": 140.0}],
    )
    updated_assumptions = flow_engine.load_session_assumptions("reopened")
    plan_stale = flow_engine.plan_flow(flow_store.load_flow("reopened"), assumptions=updated_assumptions, session_id="reopened")
    solve_step2 = next(s for s in plan_stale["steps"] if s["nodeId"] == "n-solve")
    assert solve_step2["status"] == "stale"
    assert solve_step2["inputHash"] != solve_step1["inputHash"]
    assert solve_step2["resolvedAssumptions"]["carbon_price_base"] == pytest.approx(140.0)

    run2 = flow_engine.execute_flow("reopened", flow_store.load_flow("reopened"), dry_run=True)
    solve_node2 = next(n for n in run2["flow"]["nodes"] if n["id"] == "n-solve")
    assert solve_node2["cache"]["default"]["summary"]["scenario"]["carbonPrice"] == pytest.approx(140.0)


def test_flow_backward_compatible_without_assumptions_sheet() -> None:
    """Flows with no RAGNAROK_Assumptions sheet omit 'assumptions' from effective payload and still run."""
    flow = flow_schema.default_flow()
    resolved = flow_engine.resolve_branch(flow, "n-solve-ref")
    assert "assumptions" not in resolved
    assert resolved["inputHash"]
