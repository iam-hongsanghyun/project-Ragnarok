"""Operating reserve from flexible demand (F5): cases by hand, and after every possible call an LP of its own that has to finish the work.

One bus. ``G`` makes 10 per MWh and alone among the units holds reserve; ``H`` makes 50 and has no end. A MW of ``G`` kept free costs 40.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from scipy.optimize import linprog

from backend.component.demand.flexible import flex_reserve
from backend.file.files.project_file import workbook as pw
from backend.run.engine.results.derive_outputs import derive_results_from_outputs
from backend.tests.component.demand.test_flex_demand import SNAPS, _model
from backend.tests.component.demand.test_flex_demand_time import _days, _run
from backend.tests.component.demand.test_flex_demand_time import _series as _any_series
from backend.tests.market.structure.test_chain_run import store  # noqa: F401 - a fixture

WORK = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 40}
MOVES = {"name": "move", "kind": "shift", "load": "L", "p_min_mw": 85, "p_max_mw": 115, "energy_mwh": 20}
CUTS = {"name": "cut", "kind": "reduce", "load": "L", "p_max_mw": 30, "cost": 60}
CALLS = {**CUTS, "p_min_mw": 10}


def _series(got: dict[str, Any], sheet: str, name: str) -> list[float]:
    """A series; a sheet in which nothing held reserve is not stored."""
    return _any_series(got, sheet, name) if sheet in got["outputs"]["series"] else [0.0] * len(got["outputs"]["series"]["links-p0" if "links-p0" in got["outputs"]["series"] else "generators-p"])


def _units(model: dict[str, Any], g: float = 130.0, dear: list[float] | None = None) -> dict[str, Any]:
    snaps = [r["snapshot"] for r in model["snapshots"]]
    model["carriers"] += [{"name": "oil"}]
    model["generators"] = [{"name": "G", "bus": "b", "carrier": "gas", "p_nom": g, "marginal_cost": 10.0}, {"name": "H", "bus": "b", "carrier": "oil", "p_nom": 1000.0}]
    model["generators-marginal_cost"] = [{"snapshot": s, "H": p} for s, p in zip(snaps, dear or [50.0] * len(snaps))]
    return model


def _reserve(mw: float = 30, flex: bool = True, products: Any = (), **more: Any) -> dict[str, Any]:
    first = {"enabled": True, "requirementType": "fixed", "requirementMw": mw, "providerSelector": "carrier=gas", "reserveDurationHours": 1, **({"includeFlexDemand": True} if flex else {}), **more}
    return {"reserveConfig": {**first, **({"products": list(products)} if products else {})}}


def _down(mw: float, **more: Any) -> dict[str, Any]:
    return {"name": "down", "direction": "down", "requirementMw": mw, "providerSelector": "carrier=gas", "reserveDurationHours": 1, "includeFlexDemand": True, "shortfallPrice": 30, **more}


def _price(block: dict[str, Any]) -> list[float]:
    return [round(r["value"], 4) + 0.0 for r in block["priceSeries"]]


def _total(got: dict[str, Any]) -> float:
    return sum(c["value"] for c in got["costBreakdown"])


# ── by hand ─────────────────────────────────────────────────────────────────


def test_work_that_can_still_finish_holds_reserve() -> None:
    """Load 100, 40 MWh of work, 30 MW of reserve. G alone may make 100, so the work comes from H at 50. The work itself holds what it draws, if it
    runs early enough to catch up: then G makes everything and the reserve is free."""
    without = _run(_units(_model(WORK)), **_reserve(flex=False))
    got = _run(_units(_model(WORK)), **_reserve())
    assert _total(without) == pytest.approx(400 * 10 + 40 * 50) and _total(got) == pytest.approx(440 * 10)
    drawn, held = _series(got, "links-p0", "flexlink_job"), _series(got, "links-r_flex", "flexlink_job")
    assert held == pytest.approx(drawn) and drawn[3] == 0  # nothing can be caught up after the deadline
    assert max(_price(got["reserve"])[:3]) == 0 and _price(without["reserve"]) == [40] * 4
    (row,) = [r for r in got["reserve"]["byGenerator"] if r["name"] == "job"]
    assert row["carrier"] == "Flexible demand" and row["meanReserveMw"] == pytest.approx(10)
    assert [r["value"] for r in got["reserve"]["providedMwSeries"]] == pytest.approx([30] * 4, abs=1e-6)


def test_work_with_little_time_left_holds_little() -> None:
    """70 of 80 MWh: 10 MWh can be caught up as long as the free 10 MW come last. H makes 10 MW in every hour."""
    got = _run(_units(_model({**WORK, "energy_mwh": 70})), **_reserve())
    assert _series(got, "links-r_flex", "flexlink_job") == pytest.approx([10, 10, 10, 0], abs=1e-5)
    assert _total(got) == pytest.approx(430 * 10 + 40 * 50)


def test_a_reduction_holds_what_its_power_and_energy_allow() -> None:
    """The reduction costs more than H and is not used, but holds 30 MW. For two hours, 40 MWh are 20 MW."""
    got = _run(_units(_model(CUTS)), **_reserve())
    assert _series(got, "generators-r_flex", "load_shedding_elastic_cut")[0] <= 30 and max(_price(got["reserve"])) == 0
    m = _units(_model({**CUTS, "energy_mwh": 40}), g=100)
    got = _run(m, **_reserve(reserveDurationHours=2))
    assert _series(got, "generators-r_flex", "load_shedding_elastic_cut") == pytest.approx([20] * 4)
    assert _price(got["reserve"]) == [40] * 4 and _total(got) == pytest.approx(360 * 10 + 40 * 50)


def test_two_products_and_two_resources_never_use_a_mw_twice() -> None:
    """A load of 20 MW with two reductions of 15: they hold 20 together and not 30, for both products together."""
    a, b = ({**CUTS, "name": x, "p_max_mw": 15} for x in "ab")
    slow = {"name": "slow", "direction": "up", "requirementMw": 25, "providerSelector": "carrier=gas", "reserveDurationHours": 1, "includeFlexDemand": True, "shortfallPrice": 20}
    got = _run(_units(_model(a, b, load=[20.0] * 4), g=20), **_reserve(15, shortfallPrice=30, products=[slow]))
    held = sum(np.array(_series(got, "generators-" + s, "load_shedding_elastic_" + x)) for s in ("r_flex", "r2_flex") for x in "ab")
    np.testing.assert_allclose(held, 20, atol=1e-6)
    assert [r["value"] for r in got["reserve"]["products"][0]["shortfallMwSeries"]] == pytest.approx([20] * 4)


def test_a_buffer_that_is_empty_in_the_middle_of_a_call_holds_nothing() -> None:
    """Hour 0 uses up the buffer (dearest), hour 1 fills it. A call of two hours from hour 0 on would be 5 MWh behind after its first hour."""
    dear = [95.0, 10.0, 90.0, 90.0]
    m = _units(_days(dear, {**MOVES, "p_min_mw": 80, "energy_mwh": 15}, hours=1), g=50, dear=dear)
    got = _run(m, **_reserve(500, shortfallPrice=0.01, reserveDurationHours=2))
    assert _series(got, "links-p0", "drlink_L") == pytest.approx([85, 115, 100, 100])
    held = _series(got, "links-r_flex", "drlink_L")
    assert held[0] == pytest.approx(0, abs=1e-6) and held[1] == pytest.approx(7.5)


def test_downward_reserve_is_more_draw_now_and_less_later() -> None:
    """Work of 40 MWh within 20 MW: what is drawn ahead has to be drawn less later, so the last hour holds none."""
    got = _run(_units(_model(WORK), g=1000), **_reserve(5, products=[_down(200, providerSelector="carrier=gas")]))
    down = _series(got, "links-r2_flex", "flexlink_job")
    drawn = _series(got, "links-p0", "flexlink_job")
    assert down[3] == 0 and all(d <= 20 - g + 1e-6 for d, g in zip(down, drawn)) and sum(down) > 0


def test_sites_hold_the_reserve_at_the_grid_and_once() -> None:
    """The work draws at two sites; at c a MWh takes 1.25 MWh, so 10 MW served there are 12.5 MW of reserve."""
    m = _units(_model({**WORK, "energy_mwh": 30, "p_max_mw": 10}, {"name": "c", "kind": "site", "load": "job", "bus": "b", "p_max_mw": 50, "factor": 1.25}), g=1000)
    got = _run(m, **_reserve(1000, shortfallPrice=100))
    assert _series(got, "links-r_flex", "flexsite_c") == pytest.approx([12.5, 12.5, 12.5, 0]) or max(_series(got, "links-r_flex", "flexsite_c")) == pytest.approx(12.5)
    assert max(_series(got, "links-r_flex", "flexlink_job")) == 0
    assert [r["name"] for r in got["reserve"]["byGenerator"] if r["carrier"] == "Flexible demand"] == ["c"]


@pytest.mark.parametrize(("limits", "most"), [
    ({"max_calls": 1}, 30),
    ({"max_calls": 1, "max_call_h": 1}, 30),
    ({"max_calls": 1, "energy_mwh": 25, "min_call_h": 2}, 15),  # an hour of 10 MW follows the hour of the reserve
    ({"levels": "10, 20", "p_min_mw": None}, 20),
])
def test_a_call_of_its_own_holds_reserve(limits: dict[str, Any], most: float) -> None:
    got = _run(_units(_model({**CALLS, **limits}), g=1000), **_reserve(2000, shortfallPrice=100))
    held = _series(got, "generators-r_flex", "load_shedding_elastic_cut")
    assert held[0] == pytest.approx(most) and max(held) <= most + 1e-6


def test_calls_that_the_plan_uses_are_not_there_for_the_reserve() -> None:
    """The plan reduces in hour 1 at a price of 900. With one call there is none left; with two and two hours of rest, only hour 3 is free."""
    dear = [50, 900, 50, 50, 50, 50]
    for calls, free in ((1, []), (2, [4, 5])):
        m = _units(_days(dear, {**CALLS, "max_calls": calls, "max_call_h": 1, "rest_h": 2}, hours=1), g=60, dear=dear)
        got = _run(m, **_reserve(500, shortfallPrice=5))
        cut = _series(got, "generators-p", "load_shedding_elastic_cut")
        assert cut == pytest.approx([0, 30, 0, 0, 0, 0])
        assert [t for t, r in enumerate(_series(got, "generators-r_flex", "load_shedding_elastic_cut")) if r > 1e-6] == free


def test_a_call_in_progress_can_give_more_or_less() -> None:
    """Levels 10 and 30 %: the plan holds 30 for four hours, so 20 MW can come back, and none can be added."""
    m = _units(_model({**CALLS, "p_min_mw": None, "levels": "10, 30", "cost": 1}, load=[100.0] * 4), g=1000)
    got = _run(m, **_reserve(5, products=[_down(1000, shortfallPrice=3)]))
    assert _series(got, "generators-p", "load_shedding_elastic_cut") == [30] * 4
    assert _series(got, "generators-r2_flex", "load_shedding_elastic_cut") == pytest.approx([20] * 4)
    assert _series(got, "generators-r_flex", "load_shedding_elastic_cut") == [0] * 4


def test_the_response_time_limits_what_a_slow_resource_holds() -> None:
    """60 MW per hour are 10 MW in 10 minutes."""
    m = _units(_model({**WORK, "ramp_mw_per_h": 60, "energy_mwh": 30}), g=1000)
    got = _run(m, **_reserve(2000, shortfallPrice=100, responseMinutes=10))
    assert max(_series(got, "links-r_flex", "flexlink_job")) == pytest.approx(10)


# ── any schedule: the call, then an LP that finishes the work ───────────────

def _finishes(g: list[float], held: list[float], up: bool, h: int, demand: np.ndarray, low: float, high: float, bounds: list[tuple[float, float]],
              start: tuple[float, float], ramp: float | None, block: int) -> None:
    """After a call at any hour the resource finds a schedule from the last hour of the call on. ``bounds``: of the level after each hour.

    Every ``block`` hours a new window makes a new plan, so a call holds against the plan up to there, and from there on the resource is free."""
    size = len(g)
    level = start[0] + np.cumsum(np.array(g) - demand)
    for t in range(size):
        if held[t] < 1e-6:
            continue
        assert t + h <= size, "a call would run beyond the end"
        begin = min(t + h, (t // block + 1) * block)
        after = np.array(g) + 0.0
        after[t:begin] += -held[t] if up else held[t]
        assert low - 1e-5 <= after[t:begin].min() and after[t:begin].max() <= high + 1e-5
        # free: base of the buffer and the draw from the end of the call on
        n = size - begin
        a_ub: list[Any] = []
        b_ub: list[float] = []
        for s in range(size):
            row = np.zeros(1 + n)
            row[0] = 1.0
            fixed = start[0] + (after[:min(s + 1, begin)] - demand[:min(s + 1, begin)]).sum() - demand[begin:s + 1].sum()
            row[1:max(1, s - begin + 2)] = 1.0
            a_ub += [row, -row]
            b_ub += [bounds[s][1] - fixed + 1e-5, fixed - bounds[s][0] + 1e-5]
            if ramp is not None and s >= 1 and s >= t:
                step, known = np.zeros(1 + n), 0.0
                for x, sign in ((s, 1.0), (s - 1, -1.0)):
                    if x >= begin:
                        step[1 + x - begin] = sign
                    else:
                        known += sign * after[x]
                a_ub += [step, -step]
                b_ub += [ramp - known + 1e-5, ramp + known + 1e-5]
        total = np.concatenate([[0.0], np.ones(n)])
        a_eq, b_eq = [total], [level[-1] - start[0] - (after[:begin] - demand[:begin]).sum() + demand[begin:].sum()]
        if n == 0:
            assert abs(b_eq[0]) < 1e-5
            continue
        base = (0.0, start[1])
        out = linprog(np.zeros(1 + n), A_ub=np.array(a_ub), b_ub=b_ub, A_eq=np.array(a_eq), b_eq=b_eq, bounds=[base] + [(low - 1e-6, high + 1e-6)] * n)
        assert out.status == 0, f"a call at {t} of {held[t]:g} MW leaves work that cannot be done"


CASES = [
    ("serve", {}, 1, None), ("serve", {"ramp_mw_per_h": 6}, 2, None), ("serve", {}, 3, 4),
    ("shift", {}, 1, None), ("shift", {"ramp_mw_per_h": 8}, 2, None), ("shift", {"per": "12h"}, 1, 5), ("shift", {"ramp_mw_per_h": 8}, 1, 4), ("shift", {}, 3, None),
]


@pytest.mark.parametrize(("kind", "limits", "h", "window"), CASES)
def test_after_any_call_the_work_can_be_finished(kind: str, limits: dict[str, Any], h: int, window: int | None) -> None:
    rng = np.random.default_rng(7)
    size = 12
    dear = (rng.uniform(20, 90, size)).round().tolist()
    load = (100 + rng.uniform(-5, 5, size)).round(2)
    row = {**({**WORK, "energy_mwh": 150} if kind == "serve" else MOVES), **limits}
    m = _units(_days(dear, row, load=load.tolist(), hours=1), g=105, dear=dear)
    got = _run(m, window, 1 if window else 0, **_reserve(40, shortfallPrice=35, reserveDurationHours=h, products=[_down(200, reserveDurationHours=h)]))
    link = "flexlink_job" if kind == "serve" else "drlink_L"
    g = _series(got, "links-p0", link)
    low, high = (0.0, 20.0) if kind == "serve" else (85.0, 115.0)
    if kind == "serve":
        demand, bounds, start = np.zeros(size), [(0.0, 150.0)] * (size - 1) + [(150.0, 150.0)], (0.0, 0.0)
    else:
        demand, bounds, start = load, [(0.0, 20.0)] * size, (0.0, 20.0)
    some = 0.0
    for up, sheet in ((True, "links-r_flex"), (False, "links-r2_flex")):
        held = _series(got, sheet, link)
        some += sum(held)
        for a in range(0, size, 12):
            _finishes(g[a:a + 12], held[a:a + 12], up, h, demand[a:a + 12], low, high, bounds, start, limits.get("ramp_mw_per_h"), window - 1 if window else size)
    assert some > 1


# ── more providers never cost more, none change nothing ─────────────────────


@pytest.mark.parametrize("row", [WORK, MOVES, CUTS, {**CALLS, "max_calls": 1}])
def test_the_run_and_the_price_are_never_dearer_with_flexible_demand(row: dict[str, Any]) -> None:
    without, got = (_run(_units(_model(row)), **_reserve(flex=x)) for x in (False, True))
    assert _total(got) <= _total(without) + 1e-6
    if _price(got["reserve"]):
        assert sum(_price(got["reserve"])) <= sum(_price(without["reserve"])) + 1e-6


def test_without_providers_the_problem_is_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.market.market.reserves import reserves

    seen: list[tuple[int, int]] = []
    build = reserves.apply_reserve_constraints

    def look(n: Any, *args: Any, **kwargs: Any) -> None:
        build(n, *args, **kwargs)
        seen.append((n.model.nvars, n.model.ncons))

    monkeypatch.setattr("backend.market.market.reserves.hooks.apply_reserve_constraints", look)
    runs = [_run(_units(_model(*rows)), **_reserve(flex=x)) for rows, x in (([WORK], False), ([], False), ([], True))]
    monkeypatch.setattr(flex_reserve, "provide", lambda *a, **k: pytest.fail("asked without includeFlexDemand"))
    assert seen[1] == seen[2] and _total(runs[1]) == _total(runs[2])
    assert "links-r_flex" not in runs[0]["outputs"]["series"]


def test_a_name_that_holds_nothing_stops_the_run() -> None:
    with pytest.raises(HTTPException, match="nobody is no shift"):
        _run(_units(_model(WORK)), **_reserve(flexDemandNames="job, nobody"))
    with pytest.raises(HTTPException, match=r"this run has none|it has none"):
        _run(_units(_model()), **_reserve(flexDemandNames="job"))
    got = _run(_units(_model(WORK, CUTS)), **_reserve(1000, shortfallPrice=10, flexDemandNames="cut"))
    assert "links-r_flex" not in got["outputs"]["series"] or max(_series(got, "links-r_flex", "flexlink_job")) == 0
    assert max(_series(got, "generators-r_flex", "load_shedding_elastic_cut")) > 0


# ── windows, a chain, and a stored run ──────────────────────────────────────


def test_calls_in_windows_leave_a_call_of_its_own_for_the_reserve() -> None:
    """Two calls of an hour a day, two hours of rest. In the dear hour the plan takes one; the reserve needs the other and never overlaps the rest."""
    dear = [50.0, 50, 900, 50, 50, 50, 50, 50]
    m = _units(_days(dear, {**CALLS, "max_calls": 2, "max_call_h": 1, "rest_h": 2}, hours=1), g=60, dear=dear)
    got = _run(m, 3, 0, **_reserve(500, shortfallPrice=5))
    cut, held = (_series(got, s, "load_shedding_elastic_cut") for s in ("generators-p", "generators-r_flex"))
    assert cut == pytest.approx([0, 0, 30, 0, 0, 0, 0, 0])
    assert held[3] == held[4] == 0 and held[5] == pytest.approx(30)


def test_every_stage_of_a_chain_holds_it(store: Path) -> None:  # noqa: F811
    from backend.tests.market.structure.test_chain_reserves import RESERVE, _fleet, _runs

    job = {"name": "job", "kind": "serve", "bus": "b", "p_max_mw": 20, "energy_mwh": 200, "per": "day"}
    cut = {"name": "cut", "kind": "reduce", "load": "L", "p_min_mw": 1, "p_max_mw": 5, "cost": 500, "max_calls": 2, "per": "week", "max_call_h": 2}
    model = _fleet()
    cut["load"] = model["loads"][0]["name"]
    model["RAGNAROK_FlexDemand"] = [job, cut]
    for (stage, _), run in _runs(store, model, reserveConfig={**RESERVE, "providerSelector": "carrier=coal", "reserveDurationHours": 1, "includeFlexDemand": True}).items():
        block = run["result"]["reserve"] if "result" in run else run["reserve"]
        assert block["enabled"] and any(x["carrier"] == "Flexible demand" for x in block["byGenerator"]), stage
        assert all(h["value"] >= r["value"] - 1e-5 for h, r in zip(block["providedMwSeries"], block["requirementMwSeries"])), stage


def test_a_stored_run_shows_the_same_holders() -> None:
    m = _units(_model(MOVES, {**CUTS, "p_max_mw": 5}))
    options = {"snapshotStart": 0, "snapshotCount": len(SNAPS), "snapshotWeight": 1.0, **_reserve(200, shortfallPrice=100)}
    got = _run(m, **_reserve(200, shortfallPrice=100))
    again = derive_results_from_outputs(m, got["outputs"], {"discountRate": 0.0, "carbonPrice": 0.0}, options)
    held = {r["name"]: r["meanReserveMw"] for r in got["reserve"]["byGenerator"]}
    assert {"move", "cut"} <= set(held)
    back = pw.workbook_to_bundle(pw.bundle_to_workbook({"model": m, "scenario": {}, "options": options, "result": got}))
    assert back["result"]["outputs"]["series"]["links-r_flex"][0].get("drlink_L") == pytest.approx(got["outputs"]["series"]["links-r_flex"][0].get("drlink_L"))
    assert {r["name"]: r["meanReserveMw"] for r in again["reserve"]["byGenerator"]} == pytest.approx(held, abs=1e-3)
