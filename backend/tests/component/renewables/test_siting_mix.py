"""The best mix of places within a stated total, against known optima and an independent solver."""
from __future__ import annotations

import itertools

import numpy as np
import pytest
from scipy.optimize import LinearConstraint, linprog, minimize

from backend.component.renewables.siting import mix


def case(series, load, mw, total, shape="", group=None, scope=None, w1=None, w2=None, hours=None):
    series = np.asarray(series, float)
    t, n = series.shape
    load = np.asarray(load, float)
    one = np.ones(t)
    return mix.Case(np.asarray(mw, float), np.zeros(n, int) if group is None else np.asarray(group), np.atleast_1d(np.asarray(total, float)), series, np.arange(n),
                    np.zeros(n, int) if scope is None else np.asarray(scope), load.reshape(t, -1), one if hours is None else np.asarray(hours, float),
                    one if w1 is None else np.asarray(w1, float), one if w2 is None else np.asarray(w2, float), shape)


def test_generation_alone_fills_the_best_place_first():
    """Two places of 50 MW with 0.5 and 0.2; 60 MW: the good one is full and the other takes the 10 MW that remain."""
    got = mix.best(case([[0.2, 0.5], [0.2, 0.5]], [0, 0], [50, 50], 60, hours=[1, 3]), 1, 0)
    np.testing.assert_allclose(got.mw, [10, 50])
    assert got.values["mix"]["generation"] == pytest.approx(4 * (10 * 0.2 + 50 * 0.5))


def test_squares_share_between_opposite_profiles():
    """Profiles (1, 0) and (0, 1), load (30, 50), 40 MW. min (30 - x)^2 + (50 - 40 + x)^2: x = 10, and R = 20 in both hours. Both ways give the same generation."""
    got = mix.best(case([[1, 0], [0, 1]], [30, 50], [100, 100], 40, mix.SQUARES), 0, 1)
    np.testing.assert_allclose(got.mw, [10, 30], rtol=1e-7)
    assert got.values["residual"]["residual"] == pytest.approx(800)
    assert got.same  # 40 MWh whatever is chosen: the generation term has no range


def test_the_peak_is_cut_where_it_stands():
    """Load (100, 90), profiles (1, 0) and (0, 0.5), 25 MW: equal residuals need 100 - x = 90 - (25 - x)/2, so x = 15 and the peak is 85."""
    got = mix.best(case([[1, 0], [0, 0.5]], [100, 90], [100, 100], 25, mix.PEAK), 0, 1)
    np.testing.assert_allclose(got.mw, [15, 10], rtol=1e-7)
    assert got.values["residual"]["residual"] == pytest.approx(85)


def test_a_peak_weight_scales_the_mw_of_an_hour():
    """The first hour counts half: 100 MW are 50 there, so all goes to the second hour."""
    got = mix.best(case([[1, 0], [0, 0.5]], [100, 90], [100, 100], 25, mix.PEAK, w2=[0.5, 1]), 0, 1)
    np.testing.assert_allclose(got.mw, [0, 25], atol=1e-7)
    assert got.values["residual"]["residual"] == pytest.approx(77.5)


def test_above_zero_leaves_surplus_alone():
    """Load (10, 100): beyond 10 MW the first profile only adds surplus. 60 MW: at least 50 in the second; equal ways differ only up to x = 10."""
    got = mix.best(case([[1, 0], [0, 0.9]], [10, 100], [100, 100], 60, mix.ABOVE), 0, 1)
    np.testing.assert_allclose(got.mw, [10, 50], rtol=1e-7)
    assert got.values["residual"]["residual"] == pytest.approx(100 - 45)


def test_equal_ways_for_the_residual_are_decided_by_generation():
    """The peak is in an hour that neither place serves, so every choice has the same one: the place with more generation is taken."""
    got = mix.best(case([[0, 0], [0.3, 0.6]], [100, 50], [50, 50], 50, mix.PEAK), 0, 1)
    np.testing.assert_allclose(got.mw, [0, 50], atol=1e-6)
    assert got.same


def test_equal_ways_to_generate_are_decided_by_the_residual():
    got = mix.best(case([[1, 0, 0.1], [0, 1, 0.1]], [30, 50], [100, 100, 100], 40, mix.SQUARES), 1, 0)
    np.testing.assert_allclose(got.mw, [10, 30, 0], atol=1e-5)


def test_the_weight_of_an_hour_flips_the_choice():
    """A summer evening place against a spring noon place that generates more."""
    noon, evening = [0.9, 0.1], [0.1, 0.8]
    both = case(np.c_[noon, evening], [0, 0], [10, 10], 10)
    np.testing.assert_allclose(mix.best(both, 1, 0).mw, [10, 0])
    both.generation_weight = np.array([1.0, 2.0])
    np.testing.assert_allclose(mix.best(both, 1, 0).mw, [0, 10])


def test_the_two_weights_move_between_the_ends():
    """min -a (G - 30) / 10 + b F / ... : from all in the first place to all in the second."""
    one = case([[0.8, 0.0], [0.0, 0.6]], [10, 60], [50, 50], 50, mix.SQUARES)
    share = [mix.best(one, 1, b).mw[1] for b in (0, 0.2, 1, 5, 1e6)] + [mix.best(one, 0, 1).mw[1]]
    assert share[0] == 0 and all(x <= y + 1e-6 for x, y in itertools.pairwise(share)) and share[-2] == pytest.approx(share[-1], rel=1e-3)
    # by hand for weights 1 and 1: x MW in the second place
    x = np.linspace(0, 50, 500_001)
    g, f = 0.8 * (50 - x) + 0.6 * x, (10 - 0.8 * (50 - x)) ** 2 + (60 - 0.6 * x) ** 2
    k = f.argmin()
    assert share[2] == pytest.approx(x[(-g / (g[0] - g[k]) + f / (f[0] - f[k])).argmin()], abs=2e-3)


def test_totals_hold_in_each_group_and_equal_places_are_taken_in_order():
    a = np.array([[0.5], [0.4]])
    c = case(np.repeat(a, 4, axis=1), [10, 10], [5, 5, 5, 5], [7, 3], mix.SQUARES, group=[0, 0, 1, 1])
    c.series, c.column = a, np.zeros(4, int)
    np.testing.assert_allclose(mix.best(c, 1, 1).mw, [5, 2, 3, 0], atol=1e-9)


def independent(c: mix.Case, a: float, b: float) -> float:
    """The least -a G + b F, from another solver and a plain form of the problem."""
    (t, s), g = c.rest.shape, len(c.total)
    eq = (c.group[None, :] == np.arange(g)[:, None]).astype(float)
    bounds = [(0, m) for m in c.mw]
    if c.shape == mix.SQUARES:
        def f(x):
            r = c.residual(x)
            y = 2 * (c.hours * c.residual_weight)[:, None] * r
            return b * c.measure(x) - a * c.value() @ x, -a * c.value() - b * (c.series.T @ y)[c.column, c.scope]
        x0 = np.concatenate([c.mw[c.group == k] * c.total[k] / c.mw[c.group == k].sum() for k in range(g)])
        got = minimize(f, x0, jac=True, bounds=bounds, constraints=LinearConstraint(eq, c.total, c.total), method="SLSQP", options={"maxiter": 2000, "ftol": 1e-15})
        return got.fun
    rows, right = [], []
    extra = t * s if c.shape == mix.ABOVE else s
    for i in range(t):
        for k in range(s):
            e = np.zeros(extra)
            w = 1.0 if c.shape == mix.ABOVE else c.residual_weight[i]
            e[i * s + k if c.shape == mix.ABOVE else k] = -1
            rows.append(np.r_[-w * c.series[i, c.column] * (c.scope == k), e])
            right.append(-w * c.rest[i, k])
    cost = np.repeat(c.hours * c.residual_weight, s) if c.shape == mix.ABOVE else np.ones(s)
    got = linprog(np.r_[-a * c.value(), b * cost], rows, right, np.c_[eq, np.zeros((g, extra))], c.total, bounds + [(0, None)] * extra)
    return got.fun


@pytest.mark.parametrize("shape", [mix.SQUARES, mix.PEAK, mix.ABOVE])
@pytest.mark.parametrize("seed", range(8))
def test_random_cases_match_an_independent_solver(shape, seed):
    rng = np.random.default_rng(seed)
    n, t, s = 12, 30, 1 + seed % 3
    group = np.repeat([0, 1], n // 2)
    mw = rng.uniform(1, 20, n)
    total = [rng.uniform(0.2, 0.9) * mw[group == k].sum() for k in (0, 1)]
    c = case(rng.random((t, n)) * (rng.random((t, n)) > 0.3), rng.uniform(0, 80 / s, (t, s)), mw, total, shape, group, rng.integers(0, s, n), rng.uniform(0, 2, t), rng.uniform(0, 2, t) * (rng.random(t) > 0.2),
             rng.uniform(0.5, 3, t))
    got = mix.best(c, 1.0, 0.7)
    assert got.gap <= 1e-7
    assert (got.mw >= 0).all() and (got.mw <= mw).all()
    np.testing.assert_allclose(np.bincount(group, got.mw), total, rtol=1e-9)
    most, least = got.values["generation"], got.values["residual"]
    assert least["residual"] == pytest.approx(independent(c, 0, 1), rel=1e-5)
    assert most["generation"] == pytest.approx(-linprog(-c.value(), A_eq=np.array([group == 0, group == 1], float), b_eq=total, bounds=[(0, m) for m in mw]).fun, rel=1e-9)
    a, b = 1.0 / (most["generation"] - least["generation"]), 0.7 / (most["residual"] - least["residual"])
    assert b * got.values["mix"]["residual"] - a * got.values["mix"]["generation"] == pytest.approx(independent(c, a, b), rel=1e-6)
    assert got.values["mix"]["residual"] == pytest.approx(c.measure(got.mw)) and got.values["mix"]["generation"] == pytest.approx(c.value() @ got.mw)
