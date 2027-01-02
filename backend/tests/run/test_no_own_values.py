"""Ragnarok brings no values of its own (runs, model tools, units), on the smallest model: one bus, generator, load and hour.

For each function: (A) in use without its value, it stops with the message that names the input; (B) not in use, nothing is asked for;
(C) with the required values and every optional one empty, it runs with the neutral value or the default of the project Settings.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.session.fragment_merge import merge_fragment
from backend.app.session.timeseries import retarget_rows
from backend.app.setting_defaults import thresholds
from backend.app.units.fuel import to_thermal
from backend.app.upstream.conversion import at_hub, solar_cf, wind_cf
from backend.model.build import conversions
from backend.model.time.temporal_cluster import temporal_cluster
from backend.run.engine.results import run_pypsa
from backend.run.flow import schema
from backend.run.queue.options.guards import run_input_problems
from backend.run.scenarios import presets, run_settings

AT = "2030-01-01 00:00"
SCENARIO = {"constraints": [], "carbonPrice": 0, "discountRate": 0.05}
OUTAGES = {"forcedOutageRate": 0.1, "mttrHours": 10}

#: option block -> (switched on without its values, the required values, words of the message)
FUNCTIONS: dict[str, tuple[dict[str, Any], dict[str, Any], tuple[str, ...]]] = {
    "rampConfig": ({}, {"rampLimitUp": 0.5, "rampLimitDown": 0.5}, ("rampLimitUp", "RAGNAROK_TimeUnits", "g")),
    "reserveConfig": ({}, {"fraction": 0.1}, ("Operating reserve", "fraction")),
    "outageMcConfig": ({"nMembers": 5}, OUTAGES, ("forced_outage_rate", "forcedOutageRate")),
    "elccConfig": ({"nMembers": 5, "carriers": ["gas"]}, OUTAGES, ("forced_outage_rate", "forcedOutageRate")),
    "convergenceConfig": ({"batchSize": 5, "maxMembers": 10}, OUTAGES, ("forced_outage_rate", "forcedOutageRate")),
    "correlatedSamplingConfig": ({"nMembers": 5}, {k: 0.0 for k in ("loadSensitivity", "renewableSensitivity", "inflowSensitivity", "loadStd", "renewableStd", "inflowStd")},
                                 ("Correlated sampling", "loadSensitivity")),
    "mgaConfig": ({}, {"slack": 0.05}, ("slack",)),
    "merchantConfig": ({"owner": "me", "priceSource": "series"}, {"flatPrice": 50}, ("Merchant", "flatPrice")),
    "bidStrategyConfig": ({"owner": "me"}, {"markup": 0.1}, ("Bid strategy", "markup")),
    "assetSwapConfig": ({"removeFilters": [{"field": "name", "values": ["g"]}], "addCarrier": "new"}, {"addCapitalCost": 1, "addMarginalCost": 5}, ("Asset swap", "addCapitalCost")),
    "essConfig": ({"bus": "b", "steps": 1}, {"maxHours": 1, "capitalCostPerMW": 100, "minSizeMW": 1, "maxSizeMW": 1}, ("ESS business case", "capitalCostPerMW")),
    "ppaConfig": ({"owner": "me"}, {"strikePrice": 40}, ("PPA contract", "strikePrice")),
    "dayAheadConfig": ({"loadErrorPct": 5}, {"errorPersistence": 0, "errorCorrelation": 0}, ("errorPersistence", "errorCorrelation")),
}
#: What a function needs beside its own block.
BESIDE = {"dayAheadConfig": {"rollingConfig": {"enabled": True, "horizonHours": 1, "overlapHours": 0}}}


def small(**generator: Any) -> dict[str, Any]:
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}], "snapshots": [{"snapshot": AT}], "loads": [{"name": "l", "bus": "b", "p_set": 50}],
        "generators": [{"name": "g", "bus": "b", "carrier": "gas", "owner": "me", "p_nom": 100, "marginal_cost": 10, **generator}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
    }


def run(model: dict[str, Any], scenario: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    return run_pypsa(model, {**SCENARIO, **(scenario or {})}, options)


def price(result: dict[str, Any]) -> float:
    return float(result["systemPriceSeries"][0]["value"])


@pytest.mark.parametrize("name", FUNCTIONS)
def test_a_missing_value_stops_the_run_by_name(name: str) -> None:
    given, _, words = FUNCTIONS[name]
    options = {**BESIDE.get(name, {}), name: {**presets.config_blocks()[name][0](), **given, "enabled": True}}
    with pytest.raises(HTTPException) as stop:
        run(small(), **options)
    assert stop.value.status_code == 400 and all(w in str(stop.value.detail) for w in words), stop.value.detail


def test_nothing_is_asked_for_what_is_not_in_use() -> None:
    off = {name: {**default(), "enabled": False} for name, (default, _) in presets.config_blocks().items()}
    assert run_input_problems(small(), SCENARIO, off) == []
    assert price(run(small(), **off)) == price(run(small())) == 10


@pytest.mark.parametrize("name", FUNCTIONS)
def test_the_required_values_are_enough(name: str) -> None:
    given, required, _ = FUNCTIONS[name]
    options = {**BESIDE.get(name, {}), name: {**presets.config_blocks()[name][0](), **given, **required, "enabled": True}}
    assert run_input_problems(small(), SCENARIO, options) == []
    assert price(run(small(), **options)) == 10


def test_a_ramp_without_a_limit() -> None:
    assert price(run(small())) == 10  # off: an empty ramp is no limit
    free = small() | {"RAGNAROK_TimeUnits": [{"component": "generators", "name": "g", "attribute": a, "value": None, "unit": "unlimited"} for a in ("ramp_limit_up", "ramp_limit_down")]}
    assert price(run(free, rampConfig={"enabled": True})) == 10


def test_an_empty_setting_takes_the_default_of_settings() -> None:
    assert presets.fill_unset({"discountRate": None}, {})[0]["discountRate"] == run_settings.by_key()["discountRate"].default == 0.05
    short = small(p_nom=20)
    keys = {k: v[2] for k, v in thresholds.THRESHOLDS.items()}
    assert price(run(short, enableLoadShedding=True, loadSheddingCost=None)) == run_settings.by_key()["loadSheddingCost"].default
    blank, same = (run(small(), thresholds=t) for t in ({k: None for k in keys}, keys))
    assert blank["summary"] == same["summary"] and blank["narrative"] == same["narrative"]
    assert [thresholds.of_run({}, k) for k in keys] == list(keys.values())


def test_cvar_asks_for_both_numbers() -> None:
    with pytest.raises(HTTPException, match=r"alpha.*omega"):
        run(small(), riskPreference={"alpha": None, "omega": None})


def test_the_market_simulation_has_no_values_of_its_own() -> None:
    sim = {**presets.config_blocks()["marketSimConfig"][0](), "enabled": True}
    numbers = ("voll", "chargeQuantile", "dischargeQuantile", "demandElasticFraction", "demandWtp")
    assert [sim[k] for k in numbers] == [None] * 5
    assert [presets.fill_unset({}, {"marketSimConfig": sim})[1]["marketSimConfig"][k] for k in numbers] == [None] * 5


def _flow(years: list[int]) -> list[str]:
    flow = schema.normalize_flow({"groups": [{"id": "g", "name": "Loop", "kind": "loop", "loop": {"mode": "years", "years": years}}],
                                  "nodes": [{"id": "n", "groupId": "g", "name": "Start", "kind": "base"}]})
    return schema.missing_inputs(flow, {"n"})


def test_flow() -> None:
    assert "enter the years of the loop" in " ".join(_flow([]))
    assert _flow([2030]) == []


def _pump(extendable: bool = False, **values: Any) -> dict[str, Any]:
    template = conversions.with_values(conversions.get_template("heat_pump"), values)
    return conversions.build_conversion_fragment(template, anchor_bus="b", p_nom=10, extendable=extendable, name="p", model=small(), discount_rate=0.05)["sheets"]["links"][0]


def _demand(covered: bool) -> dict[str, Any]:
    model = small()
    del model["loads"][0]["p_set"]
    model["snapshots"].append({"snapshot": "2030-01-01 01:00"})
    model["loads-p_set"] = [{"snapshot": r["snapshot"], "l": 50 if i == 0 or covered else None} for i, r in enumerate(model["snapshots"])]
    return run(model)


TWO = [{"snapshot": AT, "l": 1}]
ASKED: dict[str, tuple[Callable[[], Any], str]] = {
    "conversion": (lambda: _pump(extendable=True), "enter the capital cost"),
    "fuel": (lambda: to_thermal("coal", 100, "tonne"), "enter how many MWh"),
    "turbine": (lambda: wind_cf([8.0]), "cut-in, rated, cut-out"),
    "axis": (lambda: retarget_rows(TWO, "snapshot", [AT, "2030-01-01 01:00"], None), "state fill"),
    "clustering": (lambda: temporal_cluster(small(), method="resample"), "offset, such as 3h or 1D) is not given"),
    "demand": (lambda: _demand(False), "l has no demand in 1 of 2 snapshots"),
}


@pytest.mark.parametrize("name", ASKED)
def test_a_tool_asks_for_its_value(name: str) -> None:
    tool, words = ASKED[name]
    with pytest.raises((ValueError, HTTPException)) as stop:
        tool()
    assert words in str(getattr(stop.value, "detail", stop.value))


def test_a_tool_with_only_its_required_values_is_neutral() -> None:
    assert _pump(capitalCost=1000, lifetime=20)["efficiency"] == 1  # no loss
    assert to_thermal("coal", 100, "tonne", 5) == 20 and to_thermal("coal", 100, "MWh_th") == 100
    assert solar_cf([500.0]) == [0.5]  # performance ratio 1
    assert at_hub([8.0], 100.0) == [8.0]  # no hub height: the wind as measured
    assert wind_cf([8.0, 15.0], 3, 12, 25)[1] == 1
    assert [r["l"] for r in retarget_rows(TWO, "snapshot", [AT, "2030-01-01 01:00"], "tile")] == [1, 1]
    assert price(_demand(True)) == 10
    assert merge_fragment(small(), {"sheets": {}})
