"""Operating configurations of a combined-cycle plant: every number against a hand calculation or against trying all ways to run it.

The plants here are made up for the arithmetic; none is a real one.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.component.generation.plants import configurations as cc
from backend.component.generation.plants import configurations_solve as cs
from backend.run.engine.network import build_network
from backend.tests._configurations_enumeration import OFF, Case, best
from backend.tests._plants_fixtures import SCENARIO, add_plant, build, grid, stamps

QUIET = {"ccgt.min_up_time": 0, "ccgt.min_down_time": 0, "ccgt.vom": 0}
SMALL = {"min": 20.0, "max": 60.0, "eta": 0.36}
LARGE = {"min": 80.0, "max": 200.0, "eta": 0.55, "eta_min": 0.48}
ALL_FREE = {(OFF, "gt"): {}, ("gt", OFF): {}, (OFF, "cc"): {}, ("cc", OFF): {}, ("gt", "cc"): {}, ("cc", "gt"): {}}


def spec_of(case: Case, **more: Any) -> dict[str, Any]:
    keys = {"min": "minMw", "max": "maxMw", "eta": "efficiency", "eta_min": "minLoadEfficiency", "vom": "vom", "up": "minUpHours", "down": "minDownHours"}
    modes = [{"name": k, "rampMwPerMin": m.get("ramp", 6e4) / 60.0, **{keys[x]: v for x, v in m.items() if x in keys}} for k, m in case.modes.items()]
    names = {"cost": "cost", "fuel": "fuelMwhTh", "hours": "hours", "output": "outputMw"}
    moves = [{"from": a, "to": b, **{names[x]: v for x, v in m.items()}} for (a, b), m in case.moves.items()]
    return {"committable": True, "gasPrice": case.gas, "params": {**QUIET, "ccgt.vom": case.vom}, "configurations": modes, "transitions": moves,
            "startConfiguration": case.start or "", **more}


def model_of(case: Case, **more: Any) -> dict[str, Any]:
    model = grid(len(case.load))
    model["loads-p_set"] = [{"snapshot": s, "demand": v} for s, v in zip(stamps(len(case.load)), case.load)]
    model["generators"] = [{"name": "backstop", "bus": "grid", "carrier": "AC", "p_nom": 1e4, "marginal_cost": case.backstop}]
    return add_plant(model, "ccgt", spec_of(case, **more))[0]


def solve(model: dict[str, Any], options: dict[str, Any] | None = None) -> tuple[Any, float, mh.RunContext]:
    options = options or {}
    n, notes = build_network(model, SCENARIO, options)
    ctx = mh.RunContext(model=model, options=options, notes=notes, network=n)
    extra = mh.compose_constraints(ctx)
    status, condition = n.optimize(solver_name="highs", extra_functionality=extra, include_objective_constant=False, log_to_console=False,
                                   linearized_unit_commitment=bool(options.get("forceLp")), solver_options={"mip_rel_gap": 1e-9})
    assert (status, condition) == ("ok", "optimal")
    cs.restore_output(n, cs.resolve_plans(model))
    return n, float(n.objective), ctx


def states(n: Any, case: Case) -> list[str]:
    on = np.array([n.links_t[f"config_on_{i}"]["ccgt"] for i in range(1, len(case.modes) + 1)])
    names = list(case.modes)
    return [names[int(on[:, t].argmax())] if on[:, t].max() > 0.5 else OFF if n.links_t["status"]["ccgt"].iloc[t] < 0.5 else "moving" for t in range(on.shape[1])]


def compare(case: Case) -> tuple[Any, list[str], np.ndarray]:
    """Solve, and check the cost against all ways to run the plant, and the books of the run against each other."""
    cost, path, output = best(case)
    n, objective, _ = solve(model_of(case))
    assert_allclose(objective, cost, rtol=1e-7)
    served = n.links_t["config_mw"]["ccgt"].to_numpy() + n.generators_t.p["backstop"].to_numpy()
    assert_allclose(served, case.load, atol=1e-6)
    assert_allclose(n.links_t.p1["ccgt"], -n.links_t["config_mw"]["ccgt"])
    assert_allclose(n.generators_t.p["ccgt_gas_supply"], n.links_t.p0["ccgt"], atol=1e-6)                          # fuel is burnt once
    return n, path, output


def test_one_plain_configuration_is_the_plant_of_today() -> None:
    load = [40.0, 90.0, 150.0, 30.0, 0.0, 120.0]
    case = Case({"cc": {"min": 40.0, "max": 160.0, "eta": 0.55, "eta_min": 0.5, "up": 2, "ramp": 90.0}}, {(OFF, "cc"): {"cost": 900.0}, ("cc", OFF): {}}, load, 25.0, 80.0)
    configured = model_of(case)
    today = {"committable": True, "gasPrice": 25.0, "pNom": 160.0, "efficiency": 0.55, "minLoadEfficiency": 0.5,
             "params": {**QUIET, "ccgt.min_load": 0.25, "ccgt.start_up_cost": 900.0 / 160.0, "ccgt.min_up_time": 2, "ccgt.ramp_rate": 90.0 / 60 / 160 * 100}}
    base = {k: v for k, v in configured.items() if not k.startswith("RAGNAROK")}
    base = {**base, "links": [], "generators": base["generators"][:1], "buses": base["buses"][:1], "carriers": base["carriers"][:1], "links-efficiency-pw": []}
    plain = add_plant(base, "ccgt", today)[0]
    assert configured["links"] == plain["links"] and configured["links-efficiency-pw"] == plain["links-efficiency-pw"]
    assert configured["RAGNAROK_TimeUnits"] == plain["RAGNAROK_TimeUnits"]
    n1, cost1, _ = solve(configured)
    n2, cost2, _ = solve(plain)
    assert_allclose(cost1, cost2, rtol=1e-9)
    # the same plant through the rows of the configurations (it may hold reserve, so it is not written as the plain one)
    n3, cost3, _ = solve(model_of(case, configurationReserve=True))
    assert "config_mw" in n3.links_t and "config_mw" not in n1.links_t
    assert_allclose(cost3, cost2, rtol=1e-6)
    assert_allclose(n3.links_t.p0["ccgt"], n2.links_t.p0["ccgt"], atol=1e-4)
    assert_allclose(n3.links_t.p1["ccgt"], n2.links_t.p1["ccgt"], atol=1e-4)


def test_a_plant_without_configurations_is_stored_as_before() -> None:
    built = build("ccgt", {"pNom": 100.0}, grid(4))
    assert not set(cc.FIELDS) & set(built["spec"]) and "configurations" not in built["registry"]


@pytest.mark.parametrize("cost, switches", [(100.0, True), (100000.0, False)])
def test_a_switch_happens_only_when_it_pays(cost: float, switches: bool) -> None:
    moves = {**ALL_FREE, ("gt", "cc"): {"cost": cost}, (OFF, "cc"): {"cost": 1e6}, (OFF, "gt"): {"cost": 1e6}}
    case = Case({"gt": SMALL, "cc": LARGE}, moves, [50.0, 50.0, 180.0, 180.0, 180.0], 25.0, 100.0, start="gt")
    n, path, _ = compare(case)
    assert ("cc" in states(n, case)) is switches and states(n, case) == path
    # by hand: the gain of 180 MW from cc instead of 60 MW from gt and 120 MW from the backstop
    if switches:
        slope = (200 / 0.55 - 80 / 0.48) / 120
        none = 200 / 0.55 - 200 * slope
        assert_allclose(n.objective, 2 * 50 / 0.36 * 25 + 100 + 3 * 25 * (none + slope * 180), rtol=1e-7)


def test_a_transition_that_is_not_stated_never_happens() -> None:
    free = Case({"gt": SMALL, "cc": LARGE}, ALL_FREE, [50.0, 50.0, 180.0, 180.0], 25.0, 100.0, start="gt")
    assert states(compare(free)[0], free) == ["gt", "gt", "cc", "cc"]
    none = Case(free.modes, {k: v for k, v in ALL_FREE.items() if k not in ((OFF, "cc"), ("gt", "cc"))}, free.load, 25.0, 100.0, start="gt")
    assert "cc" not in states(compare(none)[0], none)
    detour = Case(free.modes, {k: v for k, v in ALL_FREE.items() if k != ("gt", "cc")}, free.load, 25.0, 100.0, start="gt")
    assert states(compare(detour)[0], detour) == ["gt", OFF, "cc", "cc"]                                                    # one hour off between


def test_transition_time_fuel_and_output() -> None:
    moves = {**{k: {"cost": 1e6} for k in ALL_FREE}, ("gt", "cc"): {"hours": 2, "fuel": 90.0, "cost": 50.0, "output": 35.0}}
    case = Case({"gt": SMALL, "cc": LARGE}, moves, [50.0, 50.0, 100.0, 180.0, 180.0, 180.0, 180.0], 25.0, 100.0, start="gt")
    n, path, _ = compare(case)
    assert states(n, case) == ["gt", "gt", "moving", "moving", "cc", "cc", "cc"] or path.count("gt>cc") == 2
    moving = [t for t, s in enumerate(states(n, case)) if s == "moving"]
    assert len(moving) == 2
    assert_allclose(n.links_t["config_mw"]["ccgt"].iloc[moving], 35.0)
    assert_allclose(n.links_t.p0["ccgt"].iloc[moving], 35.0 / 0.36 + 45.0)                                                  # 90 MWh over two hours


def test_minimum_time_in_a_configuration() -> None:
    load = [30.0, 180.0, 50.0, 50.0, 50.0, 50.0]                       # 30 MW is below the minimum of cc
    modes = {"gt": SMALL, "cc": {**LARGE, "min": 50.0, "eta_min": 0.30}}
    short = Case(modes, ALL_FREE, load, 25.0, 100.0, start="gt")
    assert states(compare(short)[0], short).count("cc") == 1
    held = Case({**modes, "cc": {**modes["cc"], "up": 3}}, ALL_FREE, load, 25.0, 100.0, start="gt")
    assert states(compare(held)[0], held) == ["gt", "cc", "cc", "cc", "gt", "gt"]


def test_minimum_time_away_from_a_configuration() -> None:
    load = [180.0, 40.0, 180.0, 180.0, 180.0]
    back = Case({"gt": SMALL, "cc": LARGE}, ALL_FREE, load, 25.0, 100.0, start="cc")
    assert states(compare(back)[0], back) == ["cc", "gt", "cc", "cc", "cc"]
    away = Case({"gt": SMALL, "cc": {**LARGE, "down": 3}}, ALL_FREE, load, 25.0, 100.0, start="cc")
    assert states(compare(away)[0], away) in (["cc", "gt", "gt", "gt", "cc"], ["cc", "cc", "cc", "cc", "cc"])


def test_ramp_holds_over_a_switch() -> None:
    """60 MW in gt, then up 45 MW an hour in cc: 100 is out of reach in the first hour when the hour before gave 50."""
    case = Case({"gt": {**SMALL, "ramp": 45.0}, "cc": {**LARGE, "ramp": 45.0}}, {("gt", "cc"): {}, ("cc", "gt"): {}}, [50.0, 180.0, 180.0, 180.0], 25.0, 100.0, start="gt")
    n, _, output = compare(case)
    assert states(n, case) == ["gt", "cc", "cc", "cc"]
    assert_allclose(n.links_t["config_mw"]["ccgt"], [50.0, 95.0, 140.0, 180.0], atol=1e-6)
    assert_allclose(output, [50.0, 95.0, 140.0, 180.0], atol=1e-6)


@pytest.mark.parametrize("seed", range(12))
def test_random_plants_against_all_ways_to_run_them(seed: int) -> None:
    rng = np.random.default_rng(seed)
    modes: dict[str, dict[str, Any]] = {}
    for name, low, high in (("a", 20, 60), ("b", 50, 120), ("c", 90, 220)):
        eta = float(rng.uniform(0.35, 0.58))
        modes[name] = {"min": float(low + rng.integers(0, 10)), "max": float(high + rng.integers(0, 20)), "eta": eta, "eta_min": eta * float(rng.uniform(0.8, 0.98)),
                       "up": int(rng.integers(0, 4)), "down": int(rng.integers(0, 3)), "ramp": float(rng.integers(40, 200)), "vom": float(rng.uniform(0, 5))}
    names = [OFF, *modes]
    moves: dict[tuple[str, str], dict[str, float]] = {}
    for a in names:
        for b in names:
            if a == b or rng.random() < 0.25:
                continue
            moves[a, b] = {"cost": float(rng.uniform(0, 2000)), "hours": float(rng.integers(0, 3)), "fuel": 0.0 if rng.random() < 0.5 else float(rng.uniform(0, 60))}
    size = 6
    for (a, b), m in moves.items():
        if m["hours"] and OFF not in (a, b):
            m["output"] = min(modes[a]["min"], modes[b]["min"])
    # nothing that begins may be cut off by the end: the fuel of a transition is spread over its hours
    for m in moves.values():
        if m["hours"] > 1:
            m["fuel"] = 0.0
    load = [float(x) for x in rng.integers(0, 230, size)]
    compare(Case(modes, moves, load, float(rng.uniform(10, 40)), float(rng.uniform(60, 150)), start=str(rng.choice(names)) if rng.random() < 0.7 else None))
