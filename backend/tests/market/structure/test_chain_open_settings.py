"""Settings of the chain that were fixed before, each against a value worked out by hand."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi import HTTPException

from backend.market.structure.stages.chain import adequacy_loop, handoff, ranking
from backend.market.structure.stages.chain.figures import shown
from backend.market.structure.stages.chain.pasa_network import failing_lines
from backend.tests.market.structure.test_chain_paths import _energy, _limit_plan, _model, _run
from backend.tests.market.structure.test_chain_water_values import _lake
from backend.tests.market.structure.test_pasa_network import _model as _regions
from backend.tests.market.structure.test_pasa_network import _set, _system


def test_what_a_limit_leaves_unused_is_spread_by_hours_or_by_use() -> None:
    """20 of 40 MWh are used, on days 2 and 3. By hours 5 MWh come to each day; by use the two days have 20 each. A plan has a point a day."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=4, freq="D"))
    n.snapshot_weightings.loc[:, :] = 24.0
    values = {how: [r["value"] for r in handoff.use_path_rows(n, "x", np.array([0.0, 10, 10, 0]) / 24, 40.0, -1.0, sense="<=", unit="MWh", unused=how)] for how in ("hours", "use")}
    assert values["hours"] == pytest.approx([0, 5, 20, 35, 40]) and values["use"] == pytest.approx([0, 0, 20, 40, 40])


def test_which_outage_sample_is_shown() -> None:
    solved = [{"sample": i, "cost": c} for i, c in enumerate((1.0, 3.0, 4.0, 12.0), start=1)]  # mean 5
    assert {r: shown(solved, r) for r in ("mean", "median", "highest", "lowest")} == {"mean": 3, "median": 2, "highest": 4, "lowest": 1}


def test_the_order_of_the_outage_samples() -> None:
    unserved, margin, hours = np.array([50.0, 40, 10]), np.array([-5.0, -20, -10]), np.array([1.0, 2, 8])
    assert [list(ranking.order(unserved, margin, hours, by)) for by in ("unserved", "hours", "margin")] == [[0, 1, 2], [2, 1, 0], [1, 2, 0]]


def test_the_target_may_be_on_unserved_energy() -> None:
    """20 MW are missing in the south 10 % of the time: 876 h and 17,520 MWh a year. 10 MW more leave half of the energy, and the same hours."""
    system = _system(reliabilityMeasure="eue", eueTarget=8760)
    assert (system.lole()[0], system.eue()[0]) == pytest.approx((876, 17520))
    assert system.shortfall(8760) == pytest.approx(10, abs=1e-2)
    with pytest.raises(HTTPException, match="eueTarget"):
        adequacy_loop._measured(_set(reliabilityMeasure="eue"))


def test_a_stated_credit_takes_the_place_of_the_test() -> None:
    model = _regions()
    model["generators"][1]["capacity_credit"] = 0.5
    credits = _system(model).credits([("generators", "local"), ("generators", "big")], 20)
    assert [c["credit"] for c in credits] == pytest.approx([0.5, 0], abs=2e-3) and credits[0]["stated"]
    model["generators"][1]["capacity_credit"] = "half"
    with pytest.raises(HTTPException) as caught:
        _system(model)
    assert "capacity_credit must be a number" in str(caught.value.detail)


def test_the_power_factor_of_a_line_in_pasa() -> None:
    """A line of 100 MVA at 0.8 carries the 80 MW of the link in the example by hand: 876 h. At 1 the south has the 100 MW it needs."""
    line = [{"name": "tie", "bus0": "n", "bus1": "s", "s_nom": 100.0, "x": 0.1}]
    assert _system(_regions(links=[], lines=line), pasaPowerFactor=0.8).lole()[0] == pytest.approx(876)
    assert _system(_regions(links=[], lines=line)).lole()[0] == 0
    units = failing_lines(_regions(links=[], lines=[line[0] | {"forced_outage_rate": 0.02, "mean_time_to_repair": 24}]), _set())
    assert [(u.component, u.name) for u in units] == [("lines", "tie")]


def test_a_stated_cap_is_the_highest_price_of_a_plan() -> None:
    """C saves 20 per MWh in window 1. A plan at 190 that may cost at most 16 is left for it (2,400,000); at most 100 keeps it (700,000)."""
    model: Any = _model(limit=True, plan=_limit_plan(190.0))
    assert _energy(_run(model, chainSettings={"priceCap": 100.0}), "C") == pytest.approx(10_000)
    cost = {cap: _run(model, chainSettings={"priceCap": cap})["costBreakdown"] for cap in (16.0, 100.0)}
    assert cost[16.0] != cost[100.0]


def test_an_inflow_that_is_no_number_is_not_zero() -> None:
    model = _lake([{"name": "dry", "probability": 0.5, "factor": 0.5}, {"name": "normal", "probability": 0.5}])
    model["storage_units-inflow"][3]["R"] = "n/a"
    from backend.tests.market.structure.test_chain_stages import _mt

    with pytest.raises(HTTPException) as caught:
        _mt(model, {"inflowScenarios": "on"})
    assert caught.value.status_code == 400 and "n/a" in str(caught.value.detail)
