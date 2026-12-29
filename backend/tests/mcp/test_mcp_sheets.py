"""MCP tools on the sheets of the working model, through the real client and the real API on a temporary session store."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app.main import app
from backend.app.session import session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.app import composites as plants_tools
from backend.mcp.tools.app import session as session_tools
from backend.mcp.tools.model import (
    piecewise as piecewise_tools,
)
from backend.mcp.tools.model import (
    sheets as sheets_tools,
)
from backend.mcp.tools.model import (
    temporal as temporal_tools,
)
from backend.mcp.tools.model import (
    workbook as workbook_tools,
)
from backend.mcp.tools.network import reduction as reduction_tools

SNAPS = [f"2030-01-01T{h:02d}:00:00" for h in range(4)]
MODEL: dict[str, list[dict[str, Any]]] = {
    "buses": [{"name": "b", "x": 1.0, "y": 1.0}, {"name": "c", "x": 2.0, "y": 1.0}],
    "carriers": [{"name": "gas"}, {"name": "wind"}],
    "snapshots": [{"snapshot": s} for s in SNAPS],
    "generators": [
        {"name": "g1", "bus": "b", "carrier": "gas", "p_nom": 50.126, "marginal_cost": 5.255, "note": "old"},
        {"name": "g2", "bus": "c", "carrier": "wind", "p_nom": 20.0, "marginal_cost": "", "note": "x"},
    ],
    "loads": [{"name": "L1", "bus": "b", "p_set": 10.0}, {"name": "L2", "bus": "c", "p_set": 5.0}],
    "loads-p_set": [{"snapshot": s, "L1": 1.0, "L2": 2.0} for s in SNAPS],
}


@pytest.fixture(autouse=True)
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RagnarokClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "guided")
    c = RagnarokClient(Config(api_base="http://testserver", session_id="default", timeout=30.0), transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr(server, "_client", c)
    run(c.save_model(MODEL))
    return c


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def rows(sheet: str) -> list[dict[str, Any]]:
    return run(session_tools.read_sheet(sheet))["rows"]


def test_edit_columns_previews_then_writes_static_and_series() -> None:
    change = {"add": {"owner": "A"}, "rename": {"note": "remark"}, "delete": ["marginal_cost"]}
    assert run(sheets_tools.edit_columns("generators", **change))["status"] == "preview"
    assert "note" in rows("generators")[0]
    assert run(sheets_tools.edit_columns("generators", **change, confirm=True))["status"] == "applied"
    assert rows("generators")[0] == {"name": "g1", "bus": "b", "carrier": "gas", "p_nom": 50.126, "remark": "old", "owner": "A"}
    run(sheets_tools.edit_columns("loads-p_set", delete=["L2"], confirm=True))
    assert rows("loads-p_set")[0] == {"snapshot": SNAPS[0], "L1": 1.0}
    assert len(rows("loads")) == 2  # the other sheets stay


def test_edit_columns_refuses_the_row_names_and_unknown_columns() -> None:
    assert "names the rows" in run(sheets_tools.edit_columns("generators", delete=["name"], confirm=True))["error"]
    assert "no column" in run(sheets_tools.edit_columns("generators", delete=["nope"], confirm=True))["error"]
    assert "twice" in run(sheets_tools.edit_columns("generators", add={"bus": 1}, confirm=True))["error"]


def test_clear_sheet_keeps_the_others() -> None:
    assert run(sheets_tools.clear_sheet("loads-p_set"))["wouldSend"]["rows"] == 4
    assert run(sheets_tools.clear_sheet("loads-p_set", confirm=True))["status"] == "cleared"
    assert rows("loads-p_set") == [] and len(rows("loads")) == 2


@pytest.mark.parametrize(("op", "expected"), [("round", 50.13), ("ceil", 50.13), ("floor", 50.12)])
def test_round_values(op: str, expected: float) -> None:
    preview = run(sheets_tools.round_values("generators", decimals=2, op=op, columns=["p_nom"]))
    assert preview["wouldSend"]["changed"] == 1
    run(sheets_tools.round_values("generators", decimals=2, op=op, columns=["p_nom"], confirm=True))
    assert [r["p_nom"] for r in rows("generators")] == [expected, 20.0]


def test_round_values_takes_the_numeric_columns_by_default() -> None:
    out = run(sheets_tools.round_values("generators", decimals=0, confirm=True))
    assert out["columns"] == ["p_nom", "marginal_cost"]
    assert rows("generators")[1]["marginal_cost"] == ""


def test_import_series_file_merges_by_time_and_reports_what_does_not_fit(tmp_path: Path) -> None:
    src = tmp_path / "load.csv"
    src.write_text("time,L1,other\n01/01/2030 00:00,7,1\n01/01/2030 01:00,8,1\n02/01/2030 00:00,9,1\n", encoding="utf-8")
    preview = run(sheets_tools.import_series_file("loads-p_set", str(src), date_order="dmy"))["wouldSend"]
    assert preview["rowsMatched"] == 2 and preview["rowsNotSnapshots"] == 1 and preview["snapshotsNotCovered"] == 2
    assert preview["notComponents"] == ["other"]
    run(sheets_tools.import_series_file("loads-p_set", str(src), date_order="dmy", confirm=True))
    assert [(r["L1"], r["L2"]) for r in rows("loads-p_set")] == [(7.0, 2.0), (8.0, 2.0), (1.0, 2.0), (1.0, 2.0)]


def test_import_series_file_reads_dates_in_the_projects_format(tmp_path: Path) -> None:
    from backend.mcp.tools.run.run_settings import set_run_settings

    model = {**MODEL, "snapshots": [{"snapshot": "2030-04-03T00:00:00"}, {"snapshot": "2030-04-13T00:00:00"}], "loads-p_set": []}
    run(server.get_client().save_model(model))
    src = tmp_path / "load.csv"
    src.write_text("time,L1\n03/04/2030,7\n", encoding="utf-8")
    assert "can be day-month-year or month-day-year" in run(sheets_tools.import_series_file("loads-p_set", str(src)))["error"]
    run(set_run_settings({"dateFormat": "dmy"}, confirm=True))
    assert run(sheets_tools.import_series_file("loads-p_set", str(src)))["wouldSend"]["rowsMatched"] == 1
    run(set_run_settings({"dateFormat": "auto"}, confirm=True))
    src.write_text("time,L1\n03/04/2030,7\n13/04/2030,8\n", encoding="utf-8")
    assert run(sheets_tools.import_series_file("loads-p_set", str(src)))["wouldSend"]["rowsMatched"] == 2


def test_import_series_file_replace(tmp_path: Path) -> None:
    src = tmp_path / "load.csv"
    src.write_text("snapshot;L2\n2030-01-01 01:00;4\n2030-01-01 00:00;3\n", encoding="utf-8")
    run(sheets_tools.import_series_file("loads-p_set", str(src), replace=True, confirm=True))
    assert rows("loads-p_set") == [{"snapshot": SNAPS[0], "L2": 3.0}, {"snapshot": SNAPS[1], "L2": 4.0}]


def test_seed_series_sheet() -> None:
    run(sheets_tools.seed_series_sheet("generators-p_max_pu", value=0.5, components=["g2"], confirm=True))
    assert rows("generators-p_max_pu") == [{"snapshot": s, "g2": 0.5} for s in SNAPS]
    assert "already has 4 rows" in run(sheets_tools.seed_series_sheet("loads-p_set", confirm=True))["error"]
    assert "not a time-series sheet" in run(sheets_tools.seed_series_sheet("nothing-p_set", confirm=True))["error"]


def test_get_sheet_page_filters_rows_and_columns() -> None:
    page = run(session_tools.get_sheet_page("generators", where={"carrier": ["wind"]}, columns=["p_nom"]))
    assert page["rows"] == [{"name": "g2", "p_nom": 20.0}]
    assert page["rowNumbers"] == [1] and page["total"] == 1


def test_list_standard_types() -> None:
    out = run(workbook_tools.list_standard_types("transformer", contains="380"))
    assert out["types"] and all("380" in t["name"] for t in out["types"])


def test_set_snapshots_from_a_range_with_weights() -> None:
    assert "error" in run(temporal_tools.set_snapshots(start="2030-01-01", confirm=True))
    out = run(temporal_tools.set_snapshots(start="2030-01-01 00:00", step_hours=6, count=4, weight_hours=6, confirm=True))
    assert out["last"] == "2030-01-01T18:00:00"
    assert rows("snapshots")[1] == {"snapshot": "2030-01-01T06:00:00", "objective": 6, "stores": 6, "generators": 6}


def test_transform_preview_shows_the_result_and_writes_nothing() -> None:
    out = run(reduction_tools.slice_model(start=0, end=2))
    assert out["status"] == "preview" and "model" not in out["result"]
    assert out["result"]["after"]["snapshots"] == 2
    assert len(rows("snapshots")) == 4


def test_add_plant_shows_derived_values_and_the_project_rate(client: RagnarokClient) -> None:
    run(client.set_run_settings({"discountRate": 0.08}))
    spec = {"plantId": "u1", "bus": "b", "pNom": 40, "committable": True, "minLoadEfficiency": 0.45, "efficiency": 0.55, "gasPrice": 30, "params": {"ccgt.min_load": 0.4, "ccgt.start_up_cost": 0}}
    out = run(plants_tools.add_plant("ccgt", spec))["wouldSend"]
    assert out["spec"]["discountRate"] == 0.08
    assert out["derived"]["partLoad"]["etaMin"] == 0.45


def test_piecewise_curve_on_several_components() -> None:
    curve = [[0, 0], [0.5, 10], [1, 20]]
    out = run(piecewise_tools.set_piecewise_curve("Generator", names=["g1", "g2"], attribute="marginal_cost", breakpoints=curve, confirm=True))
    assert out["names"] == ["g1", "g2"]
    assert {r["name"] for r in rows("generators-marginal_cost-pw")} == {"g1", "g2"}
    run(piecewise_tools.clear_piecewise_curve("Generator", names=["g1", "g2"], attribute="marginal_cost", confirm=True))
    assert rows("generators-marginal_cost-pw") == []
