"""PP2 procurement optimizer — CVaR-constrained instrument mix.

Analytical anchors: on a flat price the buyer is indifferent to hedging;
CVaR is monotone in the tail; the efficient frontier trades expected cost for
risk monotonically; a fixed-price PPA at strike < E[spot] both lowers cost and
cuts tail risk, so it dominates when available.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.results.analysis.contracts.procurement import (
    empirical_cvar,
    generate_scenarios,
    optimize_portfolio,
)
from backend.results.analysis.contracts.procurement.routes import OptimizeRequest, optimize

TWO_HOURS = np.full(24, 2.0)  # 24 snapshots are two days


def test_empirical_cvar_is_worst_tail_mean() -> None:
    costs = np.array([10.0, 20, 30, 40, 100])
    # alpha 0.8 → worst 20% = 1 scenario = the max.
    assert empirical_cvar(costs, 0.8) == pytest.approx(100.0)
    # alpha 0.6 → worst 40% = 2 scenarios = mean(40, 100).
    assert empirical_cvar(costs, 0.6) == pytest.approx(70.0)
    # alpha 0.5 → 2.5 scenarios = (100 + 40 + half of 30) / 2.5, as the linear program counts them.
    assert empirical_cvar(costs, 0.5) == pytest.approx(62.0)
    assert empirical_cvar(np.array([]), 0.95) == 0.0


def test_scenarios_lead_with_observed_and_append_stress() -> None:
    prices = np.arange(24.0)
    found = generate_scenarios(prices, n_bootstrap=10, block_hours=6, stress=[{"label": "x2", "multiplier": 2.0}])
    scen, labels = found.prices, found.labels
    np.testing.assert_array_equal(found.source[[0, -1]], [np.arange(24)] * 2)  # load and output as observed in both
    assert scen.shape == (12, 24)  # observed + 10 bootstrap + 1 stress
    assert labels[0] == "observed"
    np.testing.assert_allclose(scen[0], prices)          # first row is the truth
    np.testing.assert_allclose(scen[-1], prices * 2.0)   # last is the stress case
    assert labels[-1] == "x2"


def test_flat_price_makes_a_fair_forward_irrelevant() -> None:
    # Constant 50 €/MWh, forward priced exactly at 50 → the forward's payoff is
    # zero in every scenario, so expected cost equals the spot baseline.
    prices = np.full(24, 50.0)
    scen = generate_scenarios(prices, n_bootstrap=0)
    load = np.full(24, 10.0)
    res = optimize_portfolio(scen, load, {
        "forward": {"enabled": True, "price": 50.0, "maxMw": 10.0},
    }, alpha=0.95)
    assert res["optimal"]["expectedCost"] == pytest.approx(res["baseline"]["expectedCost"])


def test_cheap_ppa_dominates_lowering_both_cost_and_risk() -> None:
    # A spiky price with a PPA struck below the mean: taking it must reduce both
    # expected cost and the CVaR tail versus pure spot.
    rng = np.random.default_rng(1)
    prices = np.abs(rng.normal(60, 40, 24))
    scen = generate_scenarios(prices, n_bootstrap=80, block_hours=6, seed=1, hours=TWO_HOURS)
    load = np.full(24, 100.0)
    res = optimize_portfolio(scen, load, {
        "ppa": {"enabled": True, "strike": 45.0, "maxMw": 100.0, "profile": None},
    }, alpha=0.95)
    assert res["optimal"]["mix"]["ppa"] == pytest.approx(100.0, abs=1e-3)  # take the max
    assert res["optimal"]["expectedCost"] < res["baseline"]["expectedCost"]
    assert res["optimal"]["cvar"] < res["baseline"]["cvar"]


def test_frontier_is_monotone_cost_falls_as_risk_budget_rises() -> None:
    # For a genuine cost-vs-risk tradeoff the hedge must be a STABILISER priced
    # at a premium: a PPA struck ABOVE the mean caps the tail (cuts CVaR) but
    # raises expected cost. Min-expected-cost then stays on spot (risky, cheap)
    # while min-CVaR buys the PPA — the two anchors differ, so the frontier has
    # interior points.
    rng = np.random.default_rng(2)
    prices = np.abs(rng.normal(60, 45, 24))
    scen = generate_scenarios(prices, n_bootstrap=100, block_hours=6, seed=2, hours=TWO_HOURS)
    load = np.full(24, 100.0)
    res = optimize_portfolio(scen, load, {
        "ppa": {"enabled": True, "strike": float(prices.mean()) + 5.0, "maxMw": 100.0, "profile": None},
    }, alpha=0.9, frontier_points=6)
    pts = res["frontier"]
    assert len(pts) >= 2
    costs = [p["expectedCost"] for p in pts]
    cvars = [p["cvar"] for p in pts]
    # As we allow more risk (higher CVaR budget), expected cost is non-increasing.
    assert all(costs[i + 1] <= costs[i] + 1e-6 for i in range(len(costs) - 1))
    assert all(cvars[i + 1] >= cvars[i] - 1e-6 for i in range(len(cvars) - 1))


def test_risk_budget_binds_and_is_respected() -> None:
    rng = np.random.default_rng(3)
    prices = np.abs(rng.normal(60, 50, 24))
    scen = generate_scenarios(prices, n_bootstrap=120, block_hours=6, seed=3, hours=TWO_HOURS)
    load = np.full(24, 100.0)
    unc = optimize_portfolio(scen, load, {
        "ppa": {"enabled": True, "strike": 55.0, "maxMw": 100.0, "profile": None},
        "forward": {"enabled": True, "price": 57.0, "maxMw": 100.0},
    }, alpha=0.9)
    lo = unc["riskRange"]["minCvar"]
    hi = unc["riskRange"]["maxCvar"]
    budget = lo + 0.3 * (hi - lo)
    res = optimize_portfolio(scen, load, {
        "ppa": {"enabled": True, "strike": 55.0, "maxMw": 100.0, "profile": None},
        "forward": {"enabled": True, "price": 57.0, "maxMw": 100.0},
    }, alpha=0.9, cvar_budget=budget)
    # 121 scenarios: the worst tenth is 12.1 of them, in the program and in the reported CVaR.
    assert res["optimal"]["cvar"] <= budget + 0.01  # respects the budget, rounded to 2 decimals


def test_no_instruments_reports_error() -> None:
    scen = generate_scenarios(np.full(24, 50.0), n_bootstrap=0)
    res = optimize_portfolio(scen, np.full(24, 10.0), {}, alpha=0.95)
    assert res["optimal"] is None
    assert "instruments" in res["error"].lower()


# ── price, load and output are resampled together and keep the hour of the day ──


@pytest.mark.parametrize("block", [3, 24])
def test_output_of_the_day_never_meets_a_price_of_the_night(block: int) -> None:
    """Price 20 by day and 100 by night, output by day only: the captured price is 20 in every scenario."""
    clock = np.arange(24) * 2 % 24
    day = (clock >= 6) & (clock < 18)
    scen = generate_scenarios(np.where(day, 20.0, 100.0), n_bootstrap=20, block_hours=block, hours=TWO_HOURS)
    output = scen.along(day.astype(float)) * scen.hours
    np.testing.assert_allclose((scen.prices * output).sum(axis=1) / output.sum(axis=1), 20.0, rtol=1e-12)
    # A PPA struck at 20 is worth nothing in every scenario, so the cost stays that of the market.
    res = optimize_portfolio(scen, np.full(24, 1.0), {"ppa": {"enabled": True, "strike": 20.0, "minMw": 5, "maxMw": 5, "profile": day.astype(float)}})
    np.testing.assert_allclose(res["scenarioCosts"], 48 * 60.0, atol=0.01)


def test_price_load_and_output_move_together_into_the_cost() -> None:
    """Two days of two 12 h snapshots. Each half day is drawn from day 1 or day 2 with all its values, so a cost is a sum of two known parts."""
    price, load, output = np.array([10.0, 40.0, 30.0, 80.0]), np.array([1.0, 2.0, 3.0, 5.0]), np.array([1.0, 0.0, 0.5, 0.2])
    scen = generate_scenarios(price, n_bootstrap=12, block_hours=12, hours=np.full(4, 12.0))
    assert len({tuple(row) for row in scen.source.tolist()}) > 3 and scen.notes == []
    np.testing.assert_array_equal(scen.source % 2, [[0, 1, 0, 1]] * 13)
    res = optimize_portfolio(scen, load, {"ppa": {"enabled": True, "strike": 50.0, "minMw": 2, "maxMw": 2, "profile": output}}, alpha=0.5)
    part = 12 * (load * price + 2 * output * (50 - price))
    by_hand = part[scen.source].sum(axis=1)
    np.testing.assert_allclose(res["scenarioCosts"], by_hand, atol=0.01)
    np.testing.assert_allclose(res["optimal"]["cvar"], empirical_cvar(by_hand, 0.5), atol=0.01)
    np.testing.assert_allclose(res["frontier"][-1]["expectedCost"], by_hand.mean(), atol=0.01)
    retail = optimize_portfolio(scen, load, {"retail": {"enabled": True, "price": 0.0}})
    np.testing.assert_allclose(retail["scenarioCosts"], 0.0, atol=0.01)  # the whole load of each scenario is covered


def test_the_seed_repeats_and_more_samples_keep_the_first() -> None:
    def source(**more: int) -> np.ndarray:
        return generate_scenarios(np.arange(24.0), block_hours=6, hours=TWO_HOURS, **more).source

    np.testing.assert_array_equal(source(n_bootstrap=5, seed=3), source(n_bootstrap=9, seed=3)[:6])
    assert (source(n_bootstrap=5, seed=3) != source(n_bootstrap=5, seed=4)).any()


@pytest.mark.parametrize(("hours", "block", "said"), [
    ([6.0] * 4, 6, "at least two days"),                    # one day
    ([1.0] * 5, 2, "at least two days"),                    # shorter than a day
    ([12.0] * 4, 100, "No"),                                # a block as long as the series
    ([12.0] * 3, 24, "incomplete day of 12 h"),             # a day and a half: day 1 as observed, the last half from either
    ([12.0] * 4, 18, "the blocks last 12 to 24 h"),         # not a whole number of days, and inside a snapshot
    ([12.0] * 4, 5, "the blocks last 12 h"),                # shorter than a snapshot
    ([6.0, 18.0, 12.0, 12.0, 6.0, 18.0], 24, "1 of the 3"),  # the second day has other steps
])
def test_edges_keep_the_clock_and_the_hours_and_are_said(hours: list[float], block: int, said: str) -> None:
    h = np.array(hours)
    clock = (np.cumsum(h) - h) % 24
    scen = generate_scenarios(np.arange(len(h), dtype=float), n_bootstrap=12, block_hours=block, hours=h)
    np.testing.assert_allclose(scen.along(clock), np.tile(clock, (13, 1)))
    np.testing.assert_allclose(scen.along(h), np.tile(h, (13, 1)))
    assert said.lower() in " ".join(scen.notes).lower()
    same = bool((scen.source == np.arange(len(h))).all())
    assert same == any("Every sample is the series as observed" in n for n in scen.notes)


def test_the_route_says_that_one_day_gives_no_variation() -> None:
    answer = optimize(OptimizeRequest(prices=[10.0, 30.0], hours=[12.0, 12.0], loadMw=[1.0, 2.0], bootstrap=3, forward={"enabled": True, "price": 25, "maxMw": 1}))
    assert answer["scenarioCount"] == 4 and "at least two days" in answer["notes"][0]
    np.testing.assert_allclose(answer["baseline"]["cvar"], 12 * 70.0)
