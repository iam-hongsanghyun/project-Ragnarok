"""MCP piecewise tools against the REAL FastAPI app (in-process ASGI transport).

No fake client: ``RagnarokClient`` is wired to ``backend.app.main.app`` so the
set / get / clear tools exercise the real session store, the ``-pw`` sheet
classification and the curve check endpoint.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.app import main
from backend.app.session import session_store
from backend.mcp import server
from backend.mcp.client import Config, RagnarokClient
from backend.mcp.tools.model import piecewise as tp

SHEET = "generators-marginal_cost-pw"


@pytest.fixture()
def wired(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RagnarokClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "auto")
    client = RagnarokClient(
        Config(api_base="http://test", session_id="default", timeout=60.0),
        transport=httpx.ASGITransport(app=main.app),
    )
    monkeypatch.setattr(server, "_client", client)
    return client


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_tools_are_registered() -> None:
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert {"describe_piecewise", "get_piecewise_curve", "set_piecewise_curve",
            "clear_piecewise_curve", "check_piecewise_options"} <= names


def test_set_get_clear_round_trip(wired: RagnarokClient) -> None:
    async def go() -> None:
        await wired.add_row("generators", {"name": "g1"})
        ref = await tp.describe_piecewise()
        assert ref["optionKey"] == "options.piecewiseOptions"
        assert any(c["sheet"] == SHEET for c in ref["curves"])

        res = await tp.set_piecewise_curve(
            "Generator", "g1", "marginal_cost", [{"x": 0, "y": 0}, {"x": 0.5, "y": 10}, {"x": 1, "y": 40}], confirm=True
        )
        assert res["status"] == "set" and res["shape"] == "convex" and res["isMip"] is False
        got = await tp.get_piecewise_curve("generators", name="g1")
        assert got["count"] == 1
        curve = got["curves"][0]
        assert curve["sheet"] == SHEET and curve["shape"] == "convex"
        assert curve["breakpoints"] == [{"x": 0.0, "y": 0.0}, {"x": 0.5, "y": 10.0}, {"x": 1.0, "y": 40.0}]

        # replacing keeps ONE curve, now non-convex (-> MIP)
        res2 = await tp.set_piecewise_curve(
            "Generator", "g1", "marginal_cost", [[0, 0], [0.5, 40], [1, 10]], confirm=True
        )
        assert res2["isMip"] is True
        got2 = await tp.get_piecewise_curve("Generator", name="g1", attribute="marginal_cost")
        assert [b["y"] for b in got2["curves"][0]["breakpoints"]] == [0.0, 40.0, 10.0]

        cleared = await tp.clear_piecewise_curve("Generator", "g1", "marginal_cost", confirm=True)
        assert cleared["status"] == "cleared"
        assert (await tp.get_piecewise_curve("Generator", name="g1"))["count"] == 0
        assert (await tp.clear_piecewise_curve("Generator", "g1", "marginal_cost", confirm=True))["status"] == "nothing to clear"

    run(go())


def test_invalid_input_is_reported_not_written(wired: RagnarokClient) -> None:
    async def go() -> None:
        await wired.add_row("generators", {"name": "g1"})
        zz = await tp.set_piecewise_curve("Generator", "zz", "marginal_cost", [[0, 0], [1, 1]], confirm=True)
        assert "no row 'zz'" in zz["error"]
        assert "error" in await tp.set_piecewise_curve("Bus", "b", "marginal_cost", [[0, 0], [1, 1]], confirm=True)
        assert "error" in await tp.set_piecewise_curve("Generator", "g1", "p_nom", [[0, 0], [1, 1]], confirm=True)
        dup = await tp.set_piecewise_curve("Generator", "g1", "marginal_cost", [[0, 0], [0, 5], [1, 9]], confirm=True)
        assert "duplicate" in dup["error"]
        one = await tp.set_piecewise_curve("Generator", "g1", "marginal_cost", [[0, 0]], confirm=True)
        assert "at least 2" in one["error"]
        assert (await tp.get_piecewise_curve("Generator"))["count"] == 0

    run(go())


def test_run_option_key_is_validated_and_normalised(wired: RagnarokClient) -> None:
    async def go() -> None:
        out = await tp.check_piecewise_options(
            [{"component": "Generator", "attribute": "marginal_cost", "method": "sos2", "name": ["g1"]}]
        )
        assert out == {
            "piecewiseOptions": [
                {"component": "Generator", "attribute": "marginal_cost", "sign": ">=", "method": "sos2", "name": ["g1"]}
            ]
        }
        from backend.mcp.client import RagnarokAPIError

        with pytest.raises(RagnarokAPIError):  # 400 from the backend surfaces as RagnarokAPIError
            await tp.check_piecewise_options([{"component": "Generator", "attribute": "bogus"}])

    run(go())


def test_quadratic_fit_matches_the_line_it_came_from() -> None:
    """MC = 20 + 0.1 p gives c1 = 20 and c2 = 0.05; a falling cost gives its mean and no quadratic part."""
    from backend.model.editor.piecewise.quadratic import fit_quadratic_cost

    fitted = fit_quadratic_cost([(0.0, 20.0), (50.0, 25.0), (100.0, 30.0)])
    assert fitted["marginal_cost"] == pytest.approx(20.0, rel=1e-12)
    assert fitted["marginal_cost_quadratic"] == pytest.approx(0.05, rel=1e-12)
    assert fitted["r2"] == pytest.approx(1.0) and fitted["warning"] is None
    falling = fit_quadratic_cost([(0.0, 30.0), (100.0, 20.0)])
    assert falling["marginal_cost"] == 25.0 and falling["marginal_cost_quadratic"] == 0.0 and "convex" in falling["warning"]


def test_set_piecewise_curve_can_write_a_quadratic_cost(wired: RagnarokClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def go() -> None:
        await wired.save_model({"buses": [{"name": "b"}], "generators": [{"name": "g1", "bus": "b", "marginal_cost": 1.0}, {"name": "g2", "bus": "b"}]}, "m")
        points = [{"x": 0, "y": 20}, {"x": 100, "y": 30}]
        monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
        preview = await tp.set_piecewise_curve("Generator", "g1", "marginal_cost", points, fit="quadratic")
        assert preview["status"] == "preview"
        assert (await wired.get_sheet_page("generators"))["rows"][0]["marginal_cost"] == 1.0
        done = await tp.set_piecewise_curve("Generator", "g1", "marginal_cost", points, fit="quadratic", confirm=True)
        assert done["status"] == "set"
        rows = (await wired.get_sheet_page("generators"))["rows"]
        assert rows[0]["marginal_cost"] == pytest.approx(20.0) and rows[0]["marginal_cost_quadratic"] == pytest.approx(0.05)
        assert rows[1].get("marginal_cost_quadratic") in (None, "")
        assert "error" in await tp.set_piecewise_curve("Generator", "g1", "marginal_cost", points, fit="cubic", confirm=True)

    run(go())
