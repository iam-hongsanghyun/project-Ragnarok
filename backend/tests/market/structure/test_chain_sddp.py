"""The SDDP solver (``backend/market/structure/stages/chain/sddp.py``) against the whole scenario tree solved as one LP.

The small system: load per stage, D at 30/MWh (limited), diesel at 200/MWh, and lakes in a line whose turbined water reaches the lake below, in the
same stage or a stage later. Inflow is dry, normal or wet.
"""
from __future__ import annotations

import numpy as np
import pytest
import scipy.sparse as sp

from backend.market.structure.stages.chain.sddp import (
    Lp,
    Options,
    Sddp,
    SddpError,
    chain_steps,
    tree,
)

TIGHT = Options(samples=6, iterations=60, stable=3, tolerance=1e-7, simulations=2000, penalty=20.0)
LOAD = [100.0, 160.0, 120.0, 180.0]
START = 60.0


def _system(inflows: np.ndarray, *, lakes: int = 1, delay: int = 0, budget: float | None = None, steps_per_stage: int = 1) -> tuple[list[Lp], np.ndarray, list[int]]:
    """``inflows``: (outcomes, steps), water into every lake. ``(LPs, stage of each column, columns of the levels)``. ``budget``: most energy of D over the run."""
    count = inflows.shape[1]
    per = 2 + 3 * lakes  # D, diesel; per lake: turbine, spill, level
    n = per * count
    rows: list[dict[int, float]] = []
    sense: list[str] = []
    fixed: list[float] = []
    water: list[tuple[int, int]] = []  # row, step
    c, lb, ub = np.zeros(n), np.zeros(n), np.full(n, np.inf)
    for t in range(count):
        o = per * t
        c[o], c[o + 1], ub[o] = 30.0, 200.0, 70.0
        rows.append({o: 1.0, o + 1: 1.0, **{o + 2 + 3 * i: 1.0 for i in range(lakes)}})
        sense.append("=")
        fixed.append(LOAD[t % len(LOAD)])
        for i in range(lakes):
            turbine, spill, level = (o + 2 + 3 * i + d for d in range(3))
            ub[turbine], ub[level] = 60.0, 150.0
            row = {level: 1.0, turbine: 1.0, spill: 1.0}
            if t:
                row[level - per] = -1.0
            if i and t >= delay:
                row[turbine - 3 - per * delay] = row[spill - 3 - per * delay] = -1.0
            water.append((len(rows), t))
            rows.append(row)
            sense.append("=")
            fixed.append(0.0 if t else START)
    if budget is not None:
        rows.append({per * t: 1.0 for t in range(count)})
        sense.append("<")
        fixed.append(budget)
    at = [(r, col, v) for r, row in enumerate(rows) for col, v in row.items()]
    A = sp.csr_array((np.array([v for *_, v in at]), (np.array([r for r, *_ in at]), np.array([col for _, col, _ in at]))), shape=(len(rows), n))
    lps = []
    for flow in inflows:
        b = np.array(fixed)
        for r, t in water:
            b[r] += flow[t]
        lps.append(Lp(A, np.array(sense), b, c, lb, ub))
    stage = np.repeat(np.arange(count) // steps_per_stage, per)
    return lps, stage, [per * t + 4 + 3 * i for t in range(count) for i in range(lakes)]


THREE = np.array([[0.0, 5.0, 0.0, 0.0], [40.0, 50.0, 30.0, 20.0], [120.0, 90.0, 100.0, 80.0]])
CHANCE = np.array([0.3, 0.5, 0.2])


@pytest.mark.parametrize("stay", [0.0, 0.6])
@pytest.mark.parametrize("shape", [{}, {"lakes": 2}, {"lakes": 2, "delay": 1}, {"lakes": 2, "delay": 2}, {"budget": 180.0}, {"lakes": 3, "budget": 200.0}])
def test_the_bound_is_the_cost_of_the_whole_tree_and_so_is_the_policy(stay: float, shape: dict[str, float]) -> None:
    lps, stage, _ = _system(THREE, **shape)
    problem = Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, stay), options=TIGHT)
    found = problem.solve()
    exact, _ = tree(problem)
    assert found.status == "converged"
    assert found.bounds[-1] == pytest.approx(exact, rel=1e-6)
    assert found.simulated.exact and found.simulated.mean == pytest.approx(exact, rel=1e-6)  # all 81 paths
    assert found.simulated.missed == pytest.approx(0.0, abs=1e-6)
    assert all(b >= a - 1e-6 * abs(a) for a, b in zip(found.bounds, found.bounds[1:])) and max(found.bounds) <= exact * (1 + 1e-6)
    # The first decision: fixing it in the tree does not make the tree dearer. (More than one decision can be best.)
    for j, x in enumerate(problem.decisions()):
        level = x[4]
        lower, upper = problem.lower[j].copy(), problem.upper[j].copy()
        problem.lower[j][4] = problem.upper[j][4] = level
        assert tree(problem)[0] == pytest.approx(exact, rel=1e-6)
        problem.lower[j], problem.upper[j] = lower, upper


def test_a_state_per_storage_limit_and_water_under_way() -> None:
    lps, stage, _ = _system(THREE, lakes=2, delay=1, budget=180.0)
    problem = Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, 0.0), options=TIGHT)
    # The level of the upper lake; that of the lower one with the water that reaches it in the next step, which share a row; the use of the budget.
    assert [len(s) for s in problem.states] == [3, 3, 3] and [s.column >= 0 for s in problem.states[1]].count(True) == 1
    longer = Sddp(_system(THREE, lakes=2, delay=2, budget=180.0)[0], stage, CHANCE, chain_steps(CHANCE, 3, 0.0), options=TIGHT)
    assert [len(s) for s in longer.states] == [4, 4, 3]  # and what arrives a step later, while there is one


def test_one_certain_inflow_is_the_deterministic_problem() -> None:
    lps, stage, _ = _system(THREE[1:2], lakes=2, budget=180.0)
    problem = Sddp(lps, stage, np.ones(1), chain_steps(np.ones(1), 3, 0.0), options=TIGHT)
    from scipy.optimize import linprog

    lp = lps[0]
    equal = lp.sense == "="
    whole = linprog(lp.c, A_ub=lp.A[~equal], b_ub=lp.b[~equal], A_eq=lp.A[equal], b_eq=lp.b[equal], bounds=np.column_stack([lp.lb, lp.ub]))
    found = problem.solve()
    assert found.bounds[-1] == pytest.approx(whole.fun, rel=1e-7) and found.simulated.mean == pytest.approx(whole.fun, rel=1e-7)
    assert len(found.simulated.cost) == 1


def test_it_solves_after_another_highs_solve_in_the_thread() -> None:
    """HiGHS keeps its number of threads per thread of the process; the auction leaves the default behind."""
    import highspy

    before = highspy.Highs()
    before.setOptionValue("output_flag", False)
    highspy.Highs.resetGlobalScheduler(True)
    before.setOptionValue("threads", 2)
    before.addVar(0, 1)
    before.run()
    try:
        test_one_certain_inflow_is_the_deterministic_problem()
    finally:
        highspy.Highs.resetGlobalScheduler(True)


@pytest.mark.parametrize("stay", [0.0, 0.6])
def test_no_cut_lies_above_the_true_cost_of_what_comes_later(stay: float) -> None:
    """Also after few iterations, and at states no pass has visited."""
    lps, stage, _ = _system(THREE, lakes=2, budget=180.0)
    problem = Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, stay), options=Options(samples=2, iterations=3, tolerance=1e-7, simulations=5))
    problem.solve()
    rng, touched = np.random.default_rng(0), 0
    for border in range(3):
        for _ in range(12):
            state = np.array([rng.uniform(0, 150) if s.column >= 0 else rng.uniform(0, 70 * (border + 1)) for s in problem.states[border]])
            for j in range(3):
                try:
                    true, _ = tree(problem, border=border, outcome=j, state=state)
                except SddpError:
                    continue
                cut = problem.later_cost(border, j, state)
                assert cut <= true + 1e-6 * abs(true)
                touched += 1
    assert touched > 20
    for j in range(3):  # nothing is estimated after the last border, so a cut is exact where it was made
        for cut in problem.cuts[2][int(problem.pool_of[2][j])]:
            assert problem.later_cost(2, j, cut.at) == pytest.approx(tree(problem, border=2, outcome=j, state=cut.at)[0], rel=1e-6)


def test_a_state_that_cannot_go_on_costs_the_penalty_and_the_cuts_learn_it() -> None:
    """At least 50 must be in the lake at the end, and there is no inflow: it must be kept from the first stage on."""
    lps, stage, levels = _system(np.zeros((1, 4)))
    lps[0].lb = lps[0].lb.copy()
    lps[0].lb[levels[-1]] = 50.0
    problem = Sddp(lps, stage, np.ones(1), chain_steps(np.ones(1), 3, 0.0), options=TIGHT)
    found = problem.solve()
    assert found.bounds[-1] == pytest.approx(tree(problem)[0], rel=1e-7) and found.simulated.missed == pytest.approx(0.0, abs=1e-6)


def test_borders_inside_a_stage_of_the_user_change_nothing() -> None:
    """Two steps a stage, or a stage a step with the same outcome on both sides of the border inside: the same information, so the same cost."""
    lps, coarse, _ = _system(THREE, steps_per_stage=2)
    one = Sddp(lps, coarse, CHANCE, chain_steps(CHANCE, 1, 0.2), options=TIGHT)
    fine = Sddp(lps, _system(THREE)[1], CHANCE, chain_steps(CHANCE, 3, 0.2, np.array([True, False, True])), options=TIGHT)
    assert one.solve().bounds[-1] == pytest.approx(fine.solve().bounds[-1], rel=1e-6)
    assert tree(one)[0] == pytest.approx(tree(fine)[0], rel=1e-9)


def test_the_same_seed_gives_the_same_result_and_drawn_paths_have_the_stated_chances() -> None:
    lps, stage, _ = _system(THREE)
    o = Options(samples=2, iterations=4, simulations=10, seed=7)
    a, b = (Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, 0.5), options=o).solve() for _ in range(2))
    assert a.bounds == b.bounds and a.simulated.cost.tolist() == b.simulated.cost.tolist() and not a.simulated.exact
    drawn = Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, 0.5)).draw(np.random.default_rng(1), 20_000)
    for k in range(4):
        assert np.bincount(drawn[:, k]) / 20_000 == pytest.approx(CHANCE, abs=0.02)
    assert (drawn[:, 0] == drawn[:, 1]).mean() == pytest.approx(0.5 + 0.5 * float(CHANCE @ CHANCE), abs=0.02)


def test_a_sampled_simulation_covers_the_true_cost() -> None:
    lps, stage, _ = _system(THREE)
    problem = Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, 0.0), options=TIGHT)
    problem.solve()
    exact = tree(problem)[0]
    drawn = problem.simulate(80, 3)
    assert not drawn.exact and abs(drawn.mean - exact) <= 1.5 * drawn.half_width(0.99)


def test_what_is_not_one_linear_problem_is_refused() -> None:
    lps, stage, _ = _system(THREE)
    with pytest.raises(SddpError, match="not linear"):
        Lp(lps[0].A, lps[0].sense, lps[0].b, lps[0].c, lps[0].lb, lps[0].ub, linear=False)
    lps[1].c = lps[1].c * 2
    with pytest.raises(SddpError, match="differ in more than"):
        Sddp(lps, stage, CHANCE, chain_steps(CHANCE, 3, 0.0))
