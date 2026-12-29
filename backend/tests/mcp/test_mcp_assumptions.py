"""Tests for assumptions MCP tools, Mago status in get_server_info, and disabled batch handling."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.mcp import server, unified
from backend.mcp.client import RagnarokAPIError
from backend.mcp.tools.app import server as app_server_tools
from backend.mcp.tools.model import workbook as workbook_tools


class _FakeAssumptionsClient:
    """In-memory client double for RAGNAROK_Assumptions and server_info tests."""

    def __init__(
        self,
        initial_rows: list[dict[str, Any]] | None = None,
        *,
        sheet_exists: bool = True,
        mago_cap: dict[str, Any] | None = None,
        config_error: Exception | None = None,
    ) -> None:
        self.sheet_exists = sheet_exists
        self.rows: list[dict[str, Any]] = [dict(r) for r in (initial_rows or [])]
        self.model: dict[str, list[dict[str, Any]]] = {"buses": [{"name": "z1"}]}
        if sheet_exists:
            self.model["RAGNAROK_Assumptions"] = self.rows
        self.mago_cap = mago_cap
        self.config_error = config_error
        self.calls: list[tuple[str, Any]] = []

    async def get_sheet_page(self, name: str, offset: int = 0, limit: int | None = None) -> dict[str, Any]:
        self.calls.append(("get_sheet_page", name))
        if name != "RAGNAROK_Assumptions" or not self.sheet_exists:
            raise RagnarokAPIError(404, f"Sheet {name!r} not found", method="GET", path=f"/api/session/sheet/{name}")
        end = len(self.rows) if limit is None else offset + limit
        return {"rows": [dict(r) for r in self.rows[offset:end]], "total": len(self.rows)}

    async def patch_sheet(self, name: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        self.calls.append(("patch_sheet", (name, ops)))
        if not self.sheet_exists:
            raise RagnarokAPIError(404, f"Sheet {name!r} not found", method="PATCH", path=f"/api/session/sheet/{name}")
        for op in ops:
            kind = op.get("op")
            if kind == "deleteRows":
                drop = set(op.get("rows") or [])
                self.rows = [r for i, r in enumerate(self.rows) if i not in drop]
            elif kind == "addRow":
                self.rows.append(dict(op["values"]))
        self.model["RAGNAROK_Assumptions"] = self.rows
        return {"rows": len(self.rows)}

    async def load_full_model(self, static_only: bool = False) -> dict[str, list[dict[str, Any]]]:
        self.calls.append(("load_full_model", static_only))
        return {k: [dict(r) for r in v] for k, v in self.model.items()}

    async def save_model(self, model: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        self.calls.append(("save_model", sorted(model.keys())))
        self.model = {k: [dict(r) for r in v] for k, v in model.items()}
        if "RAGNAROK_Assumptions" in self.model:
            self.sheet_exists = True
            self.rows = [dict(r) for r in self.model["RAGNAROK_Assumptions"]]
        return {"ok": True}

    async def server_info(self) -> dict[str, Any]:
        return {"ready": True, "buildId": "test-build"}

    async def get_config(self) -> dict[str, Any]:
        if self.config_error is not None:
            raise self.config_error
        caps: dict[str, Any] = {"backends": []}
        if self.mago_cap is not None:
            caps["mago"] = self.mago_cap
        return {"capabilities": caps}

    async def get_meta(self) -> dict[str, Any]:
        self.calls.append(("get_meta", None))
        return {"loaded": True, "buses": 1}

    async def run_setting_problems(self) -> list[Any]:
        return []

    async def get_app_state(self) -> dict[str, Any]:
        return {"state": {"project_ragnarok_settings": {"showExperimental": True}}}

    async def list_market_games(self) -> dict[str, Any]:
        raise RagnarokAPIError(
            501,
            "Mago backend is disabled or not installed.",
            method="GET",
            path="/api/market/games",
        )


def _install(monkeypatch: pytest.MonkeyPatch, client: _FakeAssumptionsClient, autonomy: str = "guided") -> None:
    monkeypatch.setattr(server, "_client", client)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", autonomy)


def test_get_assumptions_missing_sheet_filters_and_invalid_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _FakeAssumptionsClient(sheet_exists=False))
    empty = asyncio.run(workbook_tools.get_assumptions())
    assert empty["sheet"] == "RAGNAROK_Assumptions"
    assert empty["rows"] == []
    assert empty["filteredCount"] == 0
    assert empty["summary"] == {
        "total": 0,
        "verified": 0,
        "uncalibrated": 0,
        "placeholder": 0,
        "categories": [],
    }

    rows = [
        {"key": "wacc_soe", "value": 0.055, "unit": "fraction", "category": "Finance", "status": "verified", "source": "doc", "notes": ""},
        {"key": "pd_mult", "value": 1.2, "unit": "-", "category": "finance", "status": "uncalibrated", "source": "", "notes": "check"},
        {"key": "co2_cap", "value": 1000, "unit": "t", "category": "Policy", "status": "placeholder", "source": "", "notes": ""},
    ]
    _install(monkeypatch, _FakeAssumptionsClient(initial_rows=rows))
    by_cat = asyncio.run(workbook_tools.get_assumptions(category="FINANCE"))
    assert [r["key"] for r in by_cat["rows"]] == ["wacc_soe", "pd_mult"]
    assert by_cat["filteredCount"] == 2
    assert by_cat["summary"]["total"] == 3
    assert by_cat["summary"]["verified"] == 1
    assert by_cat["summary"]["uncalibrated"] == 1
    assert by_cat["summary"]["placeholder"] == 1
    assert by_cat["summary"]["categories"] == ["Finance", "Policy", "finance"]

    by_status = asyncio.run(workbook_tools.get_assumptions(status="verified"))
    assert [r["key"] for r in by_status["rows"]] == ["wacc_soe"]

    bad = asyncio.run(workbook_tools.get_assumptions(status="bogus"))
    assert "Invalid assumption status" in bad["error"]


def test_set_assumptions_upsert_remove_replace_preview_and_404_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    # 404 fallback creates the sheet via load_full_model + save_model.
    client = _FakeAssumptionsClient(sheet_exists=False)
    _install(monkeypatch, client)
    created = asyncio.run(
        workbook_tools.set_assumptions(
            rows=[{"key": "r_f", "value": 0.035, "unit": "fraction", "category": "Finance"}]
        )
    )
    assert created["status"] == "saved"
    assert created["count"] == 1
    assert created["rows"][0]["status"] == "uncalibrated"
    assert any(c[0] == "save_model" for c in client.calls)

    # Upsert existing + append new + remove key.
    updated = asyncio.run(
        workbook_tools.set_assumptions(
            rows=[
                {"key": "r_f", "value": 0.04, "status": "verified", "source": "treasury"},
                {"key": "temp", "value": 99, "status": "placeholder"},
            ]
        )
    )
    assert updated["count"] == 2
    assert {r["key"]: r["value"] for r in updated["rows"]} == {"r_f": 0.04, "temp": 99}

    removed = asyncio.run(workbook_tools.set_assumptions(remove_keys=["temp"]))
    assert [r["key"] for r in removed["rows"]] == ["r_f"]

    # Replace overwrites entire sheet.
    replaced = asyncio.run(
        workbook_tools.set_assumptions(
            rows=[{"key": "carbon_price", "value": 50, "unit": "USD/t", "status": "verified"}],
            replace=True,
        )
    )
    assert [r["key"] for r in replaced["rows"]] == ["carbon_price"]

    # Validation errors.
    assert "error" in asyncio.run(workbook_tools.set_assumptions(rows=[{"value": 1}]))
    assert "error" in asyncio.run(workbook_tools.set_assumptions(rows=[{"key": "x", "status": "invalid"}]))

    # Preview under manual autonomy, auto-apply through unified `call`.
    _install(monkeypatch, client, autonomy="manual")
    preview = asyncio.run(
        workbook_tools.set_assumptions(rows=[{"key": "carbon_price", "value": 80}])
    )
    assert preview["status"] == "preview"
    assert client.rows[0]["value"] == 50

    applied = asyncio.run(
        unified.dispatch_call(
            tool="set_assumptions",
            arguments={"rows": [{"key": "carbon_price", "value": 80, "status": "verified"}]},
        )
    )
    assert applied["status"] == "saved"
    assert client.rows[0]["value"] == 80


def test_get_server_info_attaches_mago_capability_and_survives_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mago = {
        "enabled": False,
        "installed": False,
        "active": False,
        "reason": "Mago is disabled (RAGNAROK_ENABLE_MAGO=0).",
    }
    _install(monkeypatch, _FakeAssumptionsClient(mago_cap=mago))
    info = asyncio.run(app_server_tools.get_server_info())
    assert info["ready"] is True
    assert info["mago"] == mago

    _install(monkeypatch, _FakeAssumptionsClient(config_error=RuntimeError("config unavailable")))
    fallback = asyncio.run(app_server_tools.get_server_info())
    assert fallback["ready"] is True
    assert "mago" not in fallback


def test_unified_batch_stops_on_mago_disabled_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _FakeAssumptionsClient())

    res = asyncio.run(
        unified.dispatch_call(
            steps=[
                {"tool": "get_world_state"},
                {"tool": "get_market_game"},
                {"tool": "get_world_state"},
            ],
            stop_on_error=True,
        )
    )
    assert res["status"] == "stopped"
    assert res["completed"] == 2
    assert res["results"][0]["status"] == "ok"
    assert res["results"][1]["status"] == "disabled"
    assert res["results"][1]["result"]["error"] == "mago_disabled"
