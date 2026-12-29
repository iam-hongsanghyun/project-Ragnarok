"""What the reliability studies count: the buses, the carriers that follow the weather, the hours of a year."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest

from backend.app.outages.partial_outages import check
from backend.app.utils.renewables import weather_driven
from backend.results.analysis.reliability.adequacy import build_adequacy
from backend.results.analysis.reliability.convergence import build_convergence
from backend.results.analysis.reliability.correlated_sampling import build_correlated_sampling
from backend.results.analysis.reliability.elcc import build_elcc
from backend.results.analysis.reliability.outage_mc import build_outage_mc
from backend.results.analysis.reliability.scope import scope_of


def _network() -> pypsa.Network:
    """Power bus: load 100, coal 90, wind 20 at 0.5. Gas bus: load 40, a supply of 200, a turbine 60 MW at 0.5 to the power bus."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range("2030-01-01", periods=4, freq="h"))
    n.add("Carrier", ["AC", "gas", "coal", "wind", "tide", "turbine"])
    n.add("Bus", "power", carrier="AC")
    n.add("Bus", "gas", carrier="gas")
    n.add("Load", "d", bus="power", p_set=100.0)
    n.add("Load", "heat", bus="gas", p_set=40.0)
    n.add("Generator", "coal", bus="power", carrier="coal", p_nom=90.0)
    n.add("Generator", "w", bus="power", carrier="wind", p_nom=20.0, p_max_pu=pd.Series([0.5, 0.5, 0.5, 0.4], n.snapshots))
    n.add("Generator", "well", bus="gas", carrier="gas", p_nom=200.0)
    n.add("Link", "ccgt", bus0="gas", bus1="power", carrier="turbine", p_nom=60.0, efficiency=0.5)
    n.generators["p_nom_opt"] = n.generators["p_nom"]
    n.links["p_nom_opt"] = n.links["p_nom"]
    n._objective = 0.0  # marked as solved
    return n


def test_the_carriers_sheet_says_what_follows_the_weather() -> None:
    driven = weather_driven([{"name": "tide", "weather_driven": True}, {"name": "solar thermal", "weather_driven": "false"}, {"name": "wind"}])
    assert [driven(c) for c in ("tide", "solar thermal", "wind", "coal")] == [True, False, True, False]


def test_electricity_only_counts_the_power_bus_and_the_turbine() -> None:
    n = _network()
    everything = scope_of(n, {}, {})
    np.testing.assert_allclose(everything.load(), 140.0)
    assert everything.converters() == [] and "all buses" in everything.notes[0]
    only = scope_of(n, {"outageMcConfig": {"electricityOnly": True}}, {})
    np.testing.assert_allclose(only.load(), 100.0)
    assert only.leaves_out("well") and not only.leaves_out("coal")
    (name, carrier, mw, profile), = only.converters()
    assert (name, carrier) == ("ccgt", "turbine")
    np.testing.assert_allclose(mw, 30.0, rtol=1e-12)  # 60 MW of gas x 0.5
    np.testing.assert_allclose(profile, 1.0)


def test_hours_per_year_scale_the_window() -> None:
    """Coal 90 + wind 10 (or 8) against 100, without the turbine: short in the last of 4 hours, 1/4 of the year."""
    n = _network()
    n.remove("Link", "ccgt")
    for hours in (8760.0, 8784.0):
        out = build_adequacy(n, scope=scope_of(n, {"outageMcConfig": {"electricityOnly": True, "hoursPerYear": hours}}, {}), members=1, variability=0.0)
        np.testing.assert_allclose(out["lole"], hours / 4, rtol=1e-6)
        np.testing.assert_allclose(out["eens"], 2.0 * hours / 4, rtol=1e-6)


def test_a_wind_unit_with_its_own_rate_is_drawn_with_its_profile() -> None:
    n = _network()
    model: dict[str, Any] = {"generators": [{"name": "w", "carrier": "wind", "forced_outage_rate": 0.1}]}
    assert scope_of(n, {}, {}).follows_weather("w", "wind")
    assert not scope_of(n, {}, model).follows_weather("w", "wind")
    out = build_outage_mc(n, {"outageMcConfig": {"enabled": True, "nMembers": 3, "electricityOnly": True, "forcedOutageRate": 0.05, "mttrHours": 48}}, model=model)
    assert {r["value"] for r in out["summary"] if r["label"] == "Thermal units sampled"} == {"3"}  # coal, w and the turbine
    assert "0.05" in out["note"]


def test_partial_outages_of_wind_are_refused_only_where_a_chain_draws() -> None:
    row = {"name": "w", "carrier": "wind", "partial_outage_rate": 0.1, "partial_outage_capacity_pu": 0.5}
    check({"generators": [row]})
    with pytest.raises(ValueError, match="a chain draws no forced outages for wind"):
        check({"generators": [row]}, chain=True)


def test_values_that_cannot_be_used_are_named_and_not_replaced() -> None:
    n = _network()
    with pytest.raises(ValueError, match="targetMetric"):
        build_convergence(n, {"convergenceConfig": {"enabled": True, "targetMetric": "lolp"}}, model={})
    with pytest.raises(ValueError, match="nMembers is 0"):
        build_outage_mc(n, {"outageMcConfig": {"enabled": True, "nMembers": 0}}, model={})


def test_minimum_members_and_a_small_ensemble() -> None:
    cfg = {"enabled": True, "batchSize": 2, "maxMembers": 40, "minMembers": 4, "tolerance": 10.0, "forcedOutageRate": 0.3, "mttrHours": 48}
    assert build_convergence(_network(), {"convergenceConfig": cfg}, model={})["achievedMembers"] == 4
    assert build_convergence(_network(), {"convergenceConfig": {**cfg, "minMembers": None}}, model={})["achievedMembers"] == 40


def test_elcc_names_a_carrier_that_is_not_there_and_river_plants_follow_the_inflow() -> None:
    n = _network()
    out = build_elcc(n, {"elccConfig": {"enabled": True, "nMembers": 2, "carriers": ["wind", "geothermal"], "forcedOutageRate": 0.05, "mttrHours": 48}}, model={})
    assert "geothermal" in out["note"]
    cfg = {"enabled": True, "nMembers": 5, "loadSensitivity": 0, "loadStd": 0, "renewableSensitivity": 0, "renewableStd": 0, "inflowSensitivity": 1.0, "inflowStd": 0.5}
    options = {"outageMcConfig": {"electricityOnly": True}, "correlatedSamplingConfig": cfg}
    n.links.loc["ccgt", "p_nom_opt"] = 20.0  # 90 + 8 + 10 MW: short only when the coal is lower
    dry = build_correlated_sampling(n, options, model={})
    river = build_correlated_sampling(n, {**options, "correlatedSamplingConfig": {**cfg, "inflowCarriers": ["coal"]}}, model={})
    assert dry["eueDistribution"]["max"] == 0.0 < river["eueDistribution"]["max"]
