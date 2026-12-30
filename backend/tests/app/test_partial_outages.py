r"""Partial outages: a third state of a unit, partly out. The chain of states, PASA, the studies and ST, against cases worked by hand.

Two units, load 100 MW. ``a``: 100 MW, out 10 % of the time, partly out 20 % with half of its capacity. ``c``: 60 MW, out 20 %.
Power over the six states of the pair: a up 160 or 100, a partly out 110 (0.16) or 50 (0.04), a out 60 (0.08) or 0 (0.02).
Short: 0.04 * 50 + 0.08 * 40 + 0.02 * 100 = 7.2 MW on average, in 14 % of the time.

ASCII: LOLE = 8760 * 0.14 = 1226.4 h; EUE = 8760 * 7.2 = 63072 MWh per year
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.outages import samples as outages
from backend.app.outages import units as chain_outages
from backend.app.outages.outage_rates import PartialOutages
from backend.app.session import model_store
from backend.market.structure.stages.chain import adequacy_loop, ranking, report, settings
from backend.results.analysis.reliability.convergence import run_convergence_sampling
from backend.results.results.history import run_store
from backend.run.engine.results import run_pypsa
from backend.tests.app.test_chain_outages import ON, _system
from backend.tests.app.test_outage_rates import OPTIONS, SCENARIO, _studies
from backend.tests.app.test_outage_rates import _model as _small
from backend.tests.market.structure.test_chain_adequacy import _settings
from backend.tests.market.structure.test_chain_adequacy import _two as _two_units
from backend.tests.market.structure.test_chain_run import _work, store  # noqa: F401 - store is a fixture

client = TestClient(app)
Unit = outages.Unit
HOURS = pd.date_range("2030-01-01", periods=1000, freq="h")
WINDOW = {"snapshotStart": 0, "snapshotCount": len(HOURS)}
PARTIAL = {"partial_outage_rate": 0.2, "partial_outage_capacity_pu": 0.5}
LOLE, EUE = 8760 * 0.14, 8760 * 7.2


def _two() -> dict[str, Any]:
    return _two_units(snapshots=[{"snapshot": t.isoformat()} for t in HOURS])


def _names(rates: np.ndarray) -> list[str]:
    """A name for each unit: its random stream comes from it."""
    return [f"g{i}" for i in range(len(rates))]


def _pair(**columns: Any) -> dict[str, Any]:
    model = _two()
    model["generators"][0] |= {"p_nom": 100.0, "forced_outage_rate": 0.1, **(columns or PARTIAL)}
    return model


def _eue(system: adequacy_loop.System) -> float:
    return float(np.clip(system.load - system.available, 0, None).mean() * 8760)


# ── the chain of states ──────────────────────────────────────────────────────


def test_the_chances_keep_the_stated_shares_of_time() -> None:
    """The shares are the fixed point of the step. At 30 h a step is longer than the repair and the four chances are scaled down."""
    hours = 6.0
    f, q = 0.3, 0.5
    repair, fail, partial_repair, partial_fail = (float(c[0, 0]) for c in outages.state_chances(
        np.array([f]), np.array([20.0]), np.array([q]), np.array([5.0]), np.array([hours])))
    step = np.array([[1 - fail - partial_fail, fail, partial_fail], [repair, 1 - repair, 0], [partial_repair, 0, 1 - partial_repair]])
    assert (step >= -1e-12).all()
    shares = np.array([1 - f - q, f, q])
    np.testing.assert_allclose(shares @ step, shares, rtol=0, atol=1e-12)


def test_the_events_are_the_shares_that_pasa_ranks() -> None:
    """The sheet that ST obeys and the ranking come from one draw."""
    times = pd.date_range("2030-01-01", periods=2000, freq="h")
    unit = Unit("generators", "b", 0.1, 24.0, 3, 0.2, 0.6, 10.0)
    share = np.zeros(2000)
    for r in outages.draw([unit], times, seed=7, sample=3):
        share[(times >= r["start"]) & (times < r["end"])] += r["share_out"]
    np.testing.assert_allclose(outages.shares_out([unit], times, seed=7, sample=3)["generators", "b"], share, rtol=0, atol=1e-12)


# ── without the data ─────────────────────────────────────────────────────────


def test_without_a_partial_rate_every_number_is_the_one_of_before() -> None:
    """Numbers taken from the code before partial outages existed (commit 3908ef21), and for PASA again when it came to draw as the chain does (2026-12-24)."""
    off = {"partial_outage_rate": "", "partial_outage_capacity_pu": None}
    model = _two()
    model["generators"][0] |= off
    system = adequacy_loop.System(model, WINDOW, _settings())
    np.testing.assert_allclose([*system.lole(), _eue(system)], [2458.691, 15.868157490942934, 109143.46800000001], rtol=1e-12)
    unserved, *_ = ranking.measure(model, WINDOW, _settings(), 4)
    np.testing.assert_allclose(unserved, [118785.6, 90403.2, 110200.8, 94432.8], rtol=1e-12)


# ── LOLE and EUE ─────────────────────────────────────────────────────────────


def test_lole_and_eue_over_every_state() -> None:
    a, c, ones = ("generators", "a"), ("generators", "c"), np.ones(1000)
    states = [(56, 0, 0), (14, 0, 1), (16, 0.5, 0), (4, 0.5, 1), (8, 1, 0), (2, 1, 1)]  # per cent of the time, share of a and of c that is out
    drawn = [{a: x * ones, c: y * ones} for times, x, y in states for _ in range(times)]
    system = adequacy_loop.System(_pair(), WINDOW, _settings(), drawn)
    assert system.lole()[0] == pytest.approx(LOLE, abs=0.01) and _eue(system) == pytest.approx(EUE, rel=1e-9)


def test_the_studies_reach_the_hand_values() -> None:
    """a and b of 100 MW, load 80 MW: short when neither is up. P = 0.3 * 0.2 = 0.06; by 30 MW with b out and a partly out (0.04), else 80 MW (0.02)."""
    model = _small(forced_outage_rate={"a": 0.1, "b": 0.2}, **{k: {"a": v} for k, v in PARTIAL.items()})
    res = _studies(model)
    for found in (res["outageMc"]["loleDistribution"]["mean"], res["elcc"]["baselineLoleHrs"], res["convergenceSampling"]["estimate"]):
        assert found == pytest.approx(8760 * 0.06, rel=0.07)
    assert res["outageMc"]["eueDistribution"]["mean"] == pytest.approx(8760 * (0.04 * 30 + 0.02 * 80), rel=0.07)
    assert next(s["value"] for s in res["outageMc"]["summary"] if s["label"] == "Units with partial outages") == "1"


def test_the_risk_uplift_leaves_room_for_the_partial_state() -> None:
    """0.4 out, 0.2 partly out, uplift 0.5: out at most 0.95 - 0.2. The load of 80 MW needs the whole unit, up 5 % of the time."""
    model = _small(forced_outage_rate={"a": 0.4}, **{k: {"a": v} for k, v in PARTIAL.items()})
    model["generators"] = model["generators"][:1]
    cfg = {"enabled": True, "nMembers": 4000, "seed": 1, "mttrHours": 4.0, "forRateUplift": {"a": 0.5}, "maxTotalOutageRate": 0.95}
    model["generators"].append({"name": "sure", "bus": "b", "carrier": "gas", "p_nom": 20.0, "forced_outage_rate": 0.0, "marginal_cost": 5.0})
    res = run_pypsa(model, SCENARIO, {**OPTIONS, "outageMcConfig": cfg})  # partly out leaves 50 + 20 MW: short too
    assert res["outageMc"]["loleDistribution"]["mean"] == pytest.approx(8760 * 0.95, rel=0.01)


def test_planned_and_partial_outages_together() -> None:
    """100 MW, half of the time partly out (50 MW), in maintenance for the first half of the window. Load 80 MW: short 0.5 + 0.5 * 0.5 of the time."""
    hours, planned = np.ones(100), np.arange(100)[None, :] >= 50
    partial = PartialOutages(np.array([0.5]), np.array([0.5]), np.array([5.0]))
    found = run_convergence_sampling(["a"], np.array([0.0]), np.array([5.0]), hours, np.full(100, 80.0), np.array([100.0]), np.ones((100, 1)), np.zeros(100),
                                     target_metric="lole", tolerance=1e-9, batch_size=1000, max_members=2000, seed=1, modeled_hours=100.0, planned_mask=planned,
                                     partial=partial)
    assert found["estimate"] == pytest.approx(8760 * 0.75, rel=0.02)


# ── ST ───────────────────────────────────────────────────────────────────────


def test_a_chain_runs_st_with_the_partial_outages(store: Path) -> None:  # noqa: F811
    model = _system()
    for g in model["generators"]:
        g["forced_outage_rate"] = 0.0
        if g["name"] == "D":
            g |= {"partial_outage_rate": 0.3, "partial_outage_capacity_pu": 0.4, "partial_outage_repair_hours": 10}
    signal, outcome = _work(store, model, chainSettings=ON)
    assert signal == "ok", outcome
    seen, stored = report.compare(outcome["runName"], settings.to_settings({})), run_store.get_run(outcome["runName"])
    events = [r for r in stored["model"][outages.SHEET] if r["sample"] == seen["outages"]["shown"]]
    assert events and {(r["name"], round(r["share_out"], 9)) for r in events} == {("D", 0.6)}
    power = {str(r["snapshot"])[:19].replace(" ", "T"): float(r["D"]) for r in stored["result"]["outputs"]["series"]["generators-p"]}
    partly = {t for t in power for e in events if e["start"] <= t < e["end"]}
    assert max(power[t] for t in partly) == pytest.approx(40, abs=1e-4) and max(power[t] for t in set(power) - partly) == pytest.approx(100, abs=1e-4)
    # MT sees the mean loss, 0.3 * 0.6.
    mt = run_store.get_run(seen["mt"]["run"])
    assert max(float(r["D"]) for r in mt["result"]["outputs"]["series"]["generators-p"]) == pytest.approx(82, abs=1e-4)
    assert seen["outages"]["units"] == [{"component": "generators", "name": "D", "rate": 0.0, "repairHours": None, "units": 1,
                                         "partialRate": 0.3, "partialCapacity": 0.4, "partialRepairHours": 10}]


# ── data that cannot be used ─────────────────────────────────────────────────

BAD = [
    ({"partial_outage_rate": "often"}, "partial_outage_rate = 'often' is not a number"),
    ({"partial_outage_rate": 1.0, "partial_outage_capacity_pu": 0.5}, "0 <= rate < 1"),
    ({"partial_outage_rate": -0.1, "partial_outage_capacity_pu": 0.5}, "0 <= rate < 1"),
    ({"partial_outage_rate": 0.1}, "needs partial_outage_capacity_pu"),
    ({"partial_outage_rate": 0.1, "partial_outage_capacity_pu": 1.0}, "above 0 and below 1"),
    ({"partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0}, "above 0 and below 1"),
    ({"partial_outage_capacity_pu": 0.5}, "partial_outage_rate is blank"),
    ({"partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0.5, "partial_outage_repair_hours": 0}, "hours > 0"),
    ({"partial_outage_rate": 0.9, "partial_outage_capacity_pu": 0.5}, "add up to 1 of the time"),
]


def test_bad_data_stops_the_run_with_the_reason() -> None:
    for columns, text in BAD:
        model = _small(forced_outage_rate={"a": 0.1})
        model["generators"][0] |= columns
        with pytest.raises(HTTPException) as stopped:
            run_pypsa(model, SCENARIO, OPTIONS)
        assert stopped.value.status_code == 400 and "generators a" in stopped.value.detail and text in stopped.value.detail


def test_the_rate_a_study_gives_counts_too() -> None:
    model = _small(partial_outage_rate={"a": 0.6}, partial_outage_capacity_pu={"a": 0.5})
    cfg = {"enabled": True, "nMembers": 10, "forcedOutageRate": 0.5, "mttrHours": 48}
    run_pypsa(model, SCENARIO, OPTIONS)
    with pytest.raises(HTTPException, match=r"add up to 1.1 of the time"):
        run_pypsa(model, SCENARIO, {**OPTIONS, "outageMcConfig": cfg})


def test_a_link_with_only_a_partial_rate_is_never_out_in_full() -> None:
    model = {"generators": [], "links": [{"name": "dc", "p_nom": 10.0, **PARTIAL}, {"name": "other", "p_nom": 10.0}]}
    with pytest.raises(HTTPException, match="partial_outage_repair_hours and mean_time_to_repair are blank"):
        chain_outages.units(model)
    model["links"][0]["partial_outage_repair_hours"] = 9.0
    assert [u for u in chain_outages.units(model) if u.fails] == [Unit("links", "dc", 0.0, 1.0, 1, 0.2, 0.5, 9.0)]


# ── screen and MCP ───────────────────────────────────────────────────────────


@pytest.fixture
def session(store: Path) -> None:  # noqa: F811
    model_store.save_model("default", _small(forced_outage_rate={"a": 0.1}), filename="case.xlsx", scenario_name="")


def test_the_list_is_read_and_replaced_through_mcp(session: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.tools.app import outages as outage_tools

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    monkeypatch.setattr(server, "_client", Direct())
    row = {"component": "generators", "name": "a", "partial_outage_rate": 0.2, "partial_outage_capacity_pu": 0.5, "partial_outage_repair_hours": None}

    async def go() -> None:
        assert await outage_tools.get_partial_outages() == {"rows": [], "problem": None}
        await outage_tools.set_partial_outages([{**row, "partial_outage_rate": "0.2"}], confirm=True)  # the screen sends text
        assert await outage_tools.get_partial_outages() == {"rows": [row], "problem": None}
        saved = {g["name"]: g for g in model_store.load_full_model("default")["generators"]}
        assert saved["a"]["partial_outage_rate"] == 0.2 and saved["a"]["forced_outage_rate"] == 0.1 and not saved["b"].get("partial_outage_rate")
        await outage_tools.set_partial_outages([{**row, "name": "b"}], confirm=True)
        assert [r["name"] for r in (await outage_tools.get_partial_outages())["rows"]] == ["b"]
        await outage_tools.set_partial_outages([], confirm=True)
        assert (await outage_tools.get_partial_outages())["rows"] == []

    asyncio.run(go())


def test_a_list_that_cannot_be_used_is_refused_and_not_written(session: None) -> None:
    good = {"component": "generators", "name": "a", **PARTIAL}
    for rows, text in (([{**good, "name": "zz"}], "no generators zz"), ([good, good], "named twice"), ([{**good, "partial_outage_rate": 0.95}], "add up to"),
                       ([{**good, "left": 1}], "unknown column left"), ([{"component": "generators", "name": "a"}], "states nothing")):
        res = client.post("/api/chain/partial-outages", json={"rows": rows})
        assert res.status_code == 400 and text in res.json()["detail"], res.text
    assert client.post("/api/chain/partial-outages", json={"rows": [good], "apply": False}).json()["applied"] is False
    assert client.get("/api/chain/partial-outages").json()["rows"] == []
    # Written by hand in the grid: the screen says what a run would refuse.
    model = _small(partial_outage_rate={"a": 0.1})
    model_store.save_model("default", model, filename="case.xlsx", scenario_name="")
    assert "needs partial_outage_capacity_pu" in client.get("/api/chain/partial-outages").json()["problem"]
