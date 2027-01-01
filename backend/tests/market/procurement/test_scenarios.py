"""The scenario maker of the risk: blocks of days drawn from the observed series, price, load and output together."""
from __future__ import annotations

import numpy as np
import pytest

from backend.market.procurement.risk import empirical_cvar
from backend.market.procurement.scenarios import generate_scenarios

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


# ── price, load and output are resampled together and keep the hour of the day ──


@pytest.mark.parametrize("block", [3, 24])
def test_output_of_the_day_never_meets_a_price_of_the_night(block: int) -> None:
    """Price 20 by day and 100 by night, output by day only: the captured price is 20 in every scenario."""
    clock = np.arange(24) * 2 % 24
    day = (clock >= 6) & (clock < 18)
    scen = generate_scenarios(np.where(day, 20.0, 100.0), n_bootstrap=20, block_hours=block, hours=TWO_HOURS)
    output = scen.along(day.astype(float)) * scen.hours
    np.testing.assert_allclose((scen.prices * output).sum(axis=1) / output.sum(axis=1), 20.0, rtol=1e-12)


def test_price_load_and_output_move_together() -> None:
    """Two days of two 12 h snapshots. Each half day is drawn from day 1 or day 2 with all its values, so the cost of an hour is one of the observed ones."""
    price, load, output = np.array([10.0, 40.0, 30.0, 80.0]), np.array([1.0, 2.0, 3.0, 5.0]), np.array([1.0, 0.0, 0.5, 0.2])
    scen = generate_scenarios(price, n_bootstrap=12, block_hours=12, hours=np.full(4, 12.0))
    assert len({tuple(row) for row in scen.source.tolist()}) > 3 and scen.notes == []
    np.testing.assert_array_equal(scen.source % 2, [[0, 1, 0, 1]] * 13)
    part = 12 * (load * price + 2 * output * (50 - price))
    np.testing.assert_allclose(12 * (scen.along(load) * scen.prices + 2 * scen.along(output) * (50 - scen.prices)), part[scen.source])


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
