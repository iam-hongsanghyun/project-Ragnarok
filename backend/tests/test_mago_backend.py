"""The mago backend (agent-based market on mago), checked against hand-worked clearings and against PyPSA.

The case: one bus, four hourly snapshots. A 100 MW generator at 10 and a 1 000 MW peaker at 100 serve a load of
50, 50, 150, 150 MW. Merit order clears at 10, 10, 100, 100; the cheap unit runs 50, 50, 100, 100 and the peaker
0, 0, 50, 50, which is also PyPSA's optimum (cost 13 000).
"""
from __future__ import annotations

import copy
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.backends.registry import available_backends, get_backend
from backend.mago.world import world_from_network
from backend.pypsa.network import build_network
from backend.pypsa.results import run_pypsa

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}
SNAPS = [f"2030-01-01T0{h}:00:00" for h in range(4)]
OPTIONS: dict[str, Any] = {"snapshotStart": 0, "snapshotCount": len(SNAPS), "snapshotWeight": 1.0}
LOAD = [50.0, 50.0, 150.0, 150.0]


def _model(load: list[float] = LOAD) -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [{"name": "b", "carrier": "AC"}],
        "carriers": [{"name": "cheap"}, {"name": "peaker"}, {"name": "AC"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": s, "L": load[i]} for i, s in enumerate(SNAPS)],
        "generators": [
            {"name": "G_cheap", "bus": "b", "carrier": "cheap", "p_nom": 100.0, "marginal_cost": 10.0, "owner": "A"},
            {"name": "G_peak", "bus": "b", "carrier": "peaker", "p_nom": 1000.0, "marginal_cost": 100.0, "owner": "B"},
        ],
    }


def _ring() -> dict[str, list[dict[str, Any]]]:
    """Three buses in a ring with unequal reactances, cheap supply in the north, load in the south and centre."""
    return {
        "buses": [{"name": n, "carrier": "AC", "v_nom": 380.0} for n in ("north", "centre", "south")],
        "carriers": [{"name": "coal"}, {"name": "gas"}, {"name": "AC"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "lines": [
            {"name": "L1", "bus0": "north", "bus1": "centre", "x": 10.0, "r": 0.0, "s_nom": 2000.0},
            {"name": "L2", "bus0": "centre", "bus1": "south", "x": 10.0, "r": 0.0, "s_nom": 2000.0},
            {"name": "L3", "bus0": "north", "bus1": "south", "x": 20.0, "r": 0.0, "s_nom": 2000.0},
        ],
        "loads": [{"name": "Lc", "bus": "centre"}, {"name": "Ls", "bus": "south"}],
        "loads-p_set": [{"snapshot": s, "Lc": 200.0 + 50 * i, "Ls": 300.0 - 40 * i} for i, s in enumerate(SNAPS)],
        "generators": [
            {"name": "coal", "bus": "north", "carrier": "coal", "p_nom": 400.0, "marginal_cost": 20.0},
            {"name": "gas", "bus": "south", "carrier": "gas", "p_nom": 400.0, "marginal_cost": 60.0},
        ],
    }


def _mago(model: dict[str, Any], options: dict[str, Any] | None = None, scenario: dict[str, Any] = SCENARIO):
    return get_backend("mago").run(model, scenario, {**OPTIONS, **(options or {})})


def _price(res: dict[str, Any]) -> list[float]:
    return [r["value"] for r in res["systemPriceSeries"]]


def _unit(res: dict[str, Any], name: str) -> dict[str, Any]:
    return next(u for u in res["mago"]["units"] if u["name"] == name)


def test_registered_next_to_pypsa() -> None:
    names = [b["name"] for b in available_backends()]
    assert "pypsa" in names and "mago" in names
    caps = get_backend("mago").capabilities()
    assert caps["features"]["storage"] is True and caps["features"]["agents"] is True


def test_merit_order_by_hand() -> None:
    res = _mago(_model())
    assert _price(res) == pytest.approx([10.0, 10.0, 100.0, 100.0])
    assert _unit(res, "G_cheap")["energyMWh"] == pytest.approx(300.0)
    assert _unit(res, "G_peak")["energyMWh"] == pytest.approx(100.0)
    assert res["runMeta"]["studyMode"] == "mago" and res["runMeta"]["backend"] == "mago"
    assert res["mago"]["summary"]["unservedMWh"] == 0.0
    assert res["dispatchSeries"][2]["values"] == {"cheap": 100.0, "peaker": 50.0}


def test_companies_profit_by_hand() -> None:
    """A: revenue 2 x 50 x 10 + 2 x 100 x 100 = 21 000, cost 300 x 10 = 3 000; B sells 100 MWh at its own cost."""
    parts = {p["owner"]: p for p in _mago(_model())["mago"]["participants"]}
    assert parts["A"]["revenue"] == pytest.approx(21000.0) and parts["A"]["profit"] == pytest.approx(18000.0)
    assert parts["B"]["profit"] == pytest.approx(0.0, abs=1e-6)


def test_markup_lifts_the_price_the_peaker_sets() -> None:
    model = _model()
    model["generators"][1]["markup"] = 0.2
    res = _mago(model, {"magoConfig": {"bidMode": "profit"}})
    assert _price(res) == pytest.approx([10.0, 10.0, 120.0, 120.0])
    assert _unit(res, "G_peak")["profit"] == pytest.approx(100.0 * 20.0)
    assert _unit(res, "G_peak")["priceSettingHours"] == 2


def test_markup_default_comes_from_the_run_settings() -> None:
    res = _mago(_model(), {"magoConfig": {"bidMode": "profit", "markup": 0.5}})
    assert _price(res) == pytest.approx([15.0, 15.0, 150.0, 150.0])


def test_shortage_clears_at_the_cap_and_reports_unserved() -> None:
    res = _mago(_model([50.0, 50.0, 1200.0, 150.0]), {"magoConfig": {"priceCap": 500}})
    assert _price(res)[2] == pytest.approx(500.0)
    assert res["mago"]["summary"]["unservedMWh"] == pytest.approx(100.0)
    assert res["dispatchSeries"][2]["values"]["unserved"] == pytest.approx(100.0)


def test_snapshot_weightings_scale_energy_and_money() -> None:
    model = _model()
    model["snapshots"] = [{"snapshot": s, "objective": 2.0, "generators": 2.0, "stores": 2.0} for s in SNAPS]
    res = _mago(model)
    assert _unit(res, "G_cheap")["energyMWh"] == pytest.approx(600.0)
    assert res["runMeta"]["modeledHours"] == pytest.approx(8.0)


def test_carbon_price_is_in_the_offer() -> None:
    """The peaker emits 0.5 t/MWh: at 40/t it offers at 100 + 20 = 120."""
    model = _model()
    model["carriers"][1]["co2_emissions"] = 0.5
    res = _mago(model, scenario={**SCENARIO, "carbonPrice": 40.0})
    assert _price(res) == pytest.approx([10.0, 10.0, 120.0, 120.0])
    assert _unit(res, "G_peak")["emissionsT"] == pytest.approx(50.0)


def test_varying_availability_becomes_a_profile() -> None:
    model = _model()
    model["generators-p_max_pu"] = [{"snapshot": s, "G_cheap": v} for s, v in zip(SNAPS, [1.0, 0.2, 1.0, 0.5])]
    res = _mago(model)
    assert _price(res) == pytest.approx([10.0, 100.0, 100.0, 100.0])
    assert _unit(res, "G_cheap")["energyMWh"] == pytest.approx(50 + 20 + 100 + 50)


def test_same_dispatch_and_price_as_pypsa_without_congestion() -> None:
    for model in (_model(), _ring()):
        mago_res = _mago(model)
        lp = run_pypsa(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
        np.testing.assert_allclose(_price(mago_res), [r["value"] for r in lp["systemPriceSeries"]], rtol=1e-9)
        for row_m, row_p in zip(mago_res["dispatchSeries"], lp["dispatchSeries"]):
            assert set(row_m["values"]) == {k for k, v in row_p["values"].items() if abs(v) > 1e-9}
            for k, v in row_m["values"].items():
                assert v == pytest.approx(row_p["values"][k], abs=1e-6)


def test_line_flows_match_a_dc_load_flow_of_the_same_dispatch() -> None:
    model = _ring()
    res = _mago(model)
    n, _ = build_network(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
    p = {g: [r["values"].get(c, 0.0) for r in res["dispatchSeries"]] for g, c in (("coal", "coal"), ("gas", "gas"))}
    n.generators_t.p_set = pd.DataFrame(p, index=n.snapshots)
    n.lpf()
    flows = {r["name"]: r["peakFlowMW"] for r in res["mago"]["lines"]}
    for line in ("L1", "L2", "L3"):
        assert flows[line] == pytest.approx(float(n.lines_t.p0[line].abs().max()), rel=1e-9)


def test_overloaded_lines_are_reported_not_enforced() -> None:
    model = _ring()
    model["lines"][2]["s_nom"] = 50.0
    res = _mago(model)
    worst = res["mago"]["lines"][0]
    assert worst["name"] == "L3" and worst["overloadedHours"] > 0 and worst["peakLoading"] > 1.0
    assert any("exceed s_nom" in note for note in res["narrative"])


def test_names_outside_ascii_map_back() -> None:
    model = _model()
    model["generators"][0]["name"] = "발전기 1"
    model["generators"][1]["name"] = "발전기 2"
    model["generators"][0]["owner"] = "한국 발전"
    res = _mago(model)
    assert {u["name"] for u in res["mago"]["units"]} == {"발전기 1", "발전기 2"}
    assert "한국 발전" in {p["owner"] for p in res["mago"]["participants"]}


def test_ids_are_short_and_owners_without_a_name_share_one_unit() -> None:
    model = _model()
    for g in model["generators"]:
        g.pop("owner")
    n, _ = build_network(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
    world = world_from_network(n, model=model)
    assert [g["id"] for g in world.world_tables["generators"]] == ["g0", "g1"]
    assert list(world.names["units"].values()) == ["(unassigned)"]


def test_storage_is_refused_with_its_name_in_profit_mode() -> None:
    model = _model()
    model["storage_units"] = [{"name": "bess", "bus": "b", "p_nom": 10.0, "max_hours": 2.0}]
    with pytest.raises(HTTPException) as exc:
        _mago(model, {"magoConfig": {"bidMode": "profit"}})
    assert exc.value.status_code == 400 and "storage unit" in exc.value.detail and "bess" in exc.value.detail


def test_cost_is_the_default_bid_mode_and_says_a_markup_is_not_applied() -> None:
    model = _model()
    model["generators"][1]["markup"] = 0.2
    res = _mago(model)
    assert res["mago"]["model"] == "cost_pool" and res["mago"]["bidMode"] == "cost"
    assert _price(res) == pytest.approx([10.0, 10.0, 100.0, 100.0])
    assert any("markups are not applied" in note for note in res["narrative"])


def test_unknown_bid_mode_is_refused() -> None:
    with pytest.raises(HTTPException) as exc:
        _mago(_model(), {"magoConfig": {"bidMode": "capacity"}})
    assert exc.value.status_code == 400 and "bidMode" in exc.value.detail


def test_a_cost_series_prices_each_snapshot_as_pypsa_does() -> None:
    model = _model()
    model["generators-marginal_cost"] = [{"snapshot": s, "G_peak": v} for s, v in zip(SNAPS, [90, 100, 110, 140])]
    res = _mago(model)
    assert _price(res) == pytest.approx([10.0, 10.0, 110.0, 140.0])
    assert _unit(res, "G_peak")["cost"] == pytest.approx(50 * 110 + 50 * 140)
    lp = run_pypsa(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
    np.testing.assert_allclose(_price(res), [r["value"] for r in lp["systemPriceSeries"]], rtol=1e-9)


def test_the_carbon_charge_is_in_the_cost_once_and_shown_apart() -> None:
    """The peaker makes 100 MWh at 100 + 40 x 0.5 = 120: cost 12 000, of which carbon 2 000."""
    model = _model()
    model["carriers"][1]["co2_emissions"] = 0.5
    peak = _unit(_mago(model, scenario={**SCENARIO, "carbonPrice": 40.0}), "G_peak")
    assert peak["cost"] == pytest.approx(12000.0) and peak["carbonCost"] == pytest.approx(2000.0)
    assert peak["profit"] == pytest.approx(0.0, abs=0.01)


def test_a_cost_below_the_floor_is_named_not_lowered() -> None:
    res = _mago(_model(), {"magoConfig": {"priceFloor": 30}})
    assert _price(res) == pytest.approx([30.0, 30.0, 100.0, 100.0])
    assert any("G_cheap" in n and "below the price floor" in n for n in res["narrative"])


def test_both_bid_modes_agree_without_markups() -> None:
    model = _ring()
    model["transformers"] = [{"name": "T", "bus0": "south", "bus1": "town", "x": 0.1, "r": 0.0, "s_nom": 300.0}]
    model["buses"].append({"name": "town", "carrier": "AC", "v_nom": 110.0})
    model["loads"][1]["bus"] = "town"
    cost, profit = _mago(model), _mago(model, {"magoConfig": {"bidMode": "profit"}})
    np.testing.assert_allclose(_price(cost), _price(profit), rtol=1e-9)
    flows = [{r["name"]: r["peakFlowMW"] for r in res["mago"]["lines"]} for res in (cost, profit)]
    assert set(flows[0]) == {"L1", "L2", "L3", "T"} and flows[0] == pytest.approx(flows[1], abs=1e-6)
    for key in ("energyMWh", "revenue", "cost", "profit"):
        for name in ("coal", "gas"):
            assert _unit(cost, name)[key] == pytest.approx(_unit(profit, name)[key], abs=0.01)


@pytest.mark.parametrize("mode", ["cost", "profit"])
def test_a_model_without_generators_is_refused(mode: str) -> None:
    model = _model()
    model["generators"] = []
    with pytest.raises(HTTPException) as exc:
        _mago(model, {"magoConfig": {"bidMode": mode}})
    assert exc.value.status_code == 400


def test_kept_decisions_are_capped_and_said() -> None:
    res = _mago(_model(), {"magoConfig": {"decisionRows": 3}})
    assert len(res["mago"]["decisions"]) == 3
    assert any("decisionRows" in note for note in res["narrative"])


def test_lp_run_modes_are_refused() -> None:
    with pytest.raises(HTTPException) as exc:
        _mago(_model(), {"rollingConfig": {"enabled": True}})
    assert exc.value.status_code == 400 and "rolling horizon" in exc.value.detail


# Market rules (magoConfig.marketRules). Two buses, a line of 50 MW. west makes 100 at 20; in the east mid makes 40
# at 30 and dear 50 at 50; the load of 110 is in the east. Cleared: west 100, mid 10, price 30, the line carries 100.
# Redispatched: west 50, mid 40, dear 20. The fourth snapshot needs 40: west alone, price 20, no line over.
BASE_RULES = [{"rule": "offer_at_cost"}, {"rule": "clear_merit_order"}]


def _split(need: list[float] | None = None, **load: Any) -> dict[str, list[dict[str, Any]]]:
    need = need or [110.0, 110.0, 110.0, 40.0]
    return {
        "buses": [{"name": n, "carrier": "AC", "v_nom": 380.0} for n in ("W", "E")],
        "carriers": [{"name": "coal"}, {"name": "gas"}, {"name": "AC"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "lines": [{"name": "L", "bus0": "W", "bus1": "E", "x": 10.0, "r": 0.0, "s_nom": 50.0}],
        "loads": [{"name": "D", "bus": "E", **load}],
        "loads-p_set": [{"snapshot": s, "D": v} for s, v in zip(SNAPS, need)],
        "generators": [
            {"name": "west", "bus": "W", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 20.0, "owner": "A"},
            {"name": "mid", "bus": "E", "carrier": "gas", "p_nom": 40.0, "marginal_cost": 30.0, "owner": "B"},
            {"name": "dear", "bus": "E", "carrier": "gas", "p_nom": 50.0, "marginal_cost": 50.0, "owner": "B"},
        ],
    }


def _ruled(model: dict[str, Any], *rules: Any, base: list[dict[str, Any]] = BASE_RULES, **tables: Any) -> dict[str, Any]:
    named = [{"rule": r} if isinstance(r, str) else r for r in rules]
    return _mago(model, {"magoConfig": {"marketRules": [*base, *named], "marketTables": tables}})


def test_redispatch_keeps_the_line_limit_and_leaves_the_price() -> None:
    plain, res = _mago(_split()), _ruled(_split(), "redispatch")
    assert _price(res) == _price(plain) == pytest.approx([30.0, 30.0, 30.0, 20.0])
    assert plain["mago"]["lines"][0]["overloadedHours"] == 3
    line = res["mago"]["lines"][0]
    assert line["peakFlowMW"] == pytest.approx(50.0, abs=1e-3) and line["overloadedHours"] == 0
    assert res["dispatchSeries"][0]["values"] == pytest.approx({"coal": 50.0, "gas": 60.0}, abs=1e-3)
    west, dear = _unit(res, "west"), _unit(res, "dear")
    assert west["loweredMWh"] == pytest.approx(150.0, abs=0.01) and dear["raisedMWh"] == pytest.approx(60.0, abs=0.01)
    # the price is the clearing's: mid set it three times, dear never did
    assert _unit(res, "mid")["priceSettingHours"] == 3 and dear["priceSettingHours"] == 0
    assert dear["profit"] == pytest.approx(60 * (30 - 50), abs=0.1)
    assert any("redispatch then moves" in n for n in res["narrative"])


def test_redispatch_dispatch_is_pypsas_optimum_with_the_line_limit() -> None:
    res = _ruled(_split(), "redispatch")
    lp = run_pypsa(copy.deepcopy(_split()), SCENARIO, dict(OPTIONS))
    for row_m, row_p in zip(res["dispatchSeries"], lp["dispatchSeries"]):
        for k, v in row_p["values"].items():
            assert row_m["values"].get(k, 0.0) == pytest.approx(v, abs=2e-3)


def test_constrained_settlement_by_hand() -> None:
    """Three snapshots: west loses 50 x (30 - 20), dear makes 20 that cost 50 and sell at 30."""
    res = _ruled(_split(), "redispatch", "settle_constrained")
    west, dear = _unit(res, "west"), _unit(res, "dear")
    assert west["settlement"]["settle_constrained"] == pytest.approx(1500.0, abs=0.1)
    assert dear["settlement"]["settle_constrained"] == pytest.approx(1200.0, abs=0.1)
    assert dear["profit"] == pytest.approx(0.0, abs=0.1)
    assert west["settled"] - west["revenue"] == pytest.approx(1500.0, abs=0.1)
    assert res["mago"]["summary"]["settlementBesidesPrice"] == pytest.approx(2700.0, abs=0.2)


def test_a_load_is_shed_only_with_a_price() -> None:
    need = [150.0, 40.0, 40.0, 40.0]  # the east makes 90 and the line brings 50: 10 short
    kept = _ruled(_split(need), "redispatch")
    assert kept["mago"]["summary"]["shedMWh"] == 0.0 and kept["mago"]["lines"][0]["overloadedHours"] == 1
    shed = _ruled(_split(need, shed_price=400.0), "redispatch")
    assert shed["mago"]["summary"]["shedMWh"] == pytest.approx(10.0, abs=0.01)
    assert shed["mago"]["summary"]["unservedMWh"] == pytest.approx(10.0, abs=0.01)
    assert shed["mago"]["lines"][0]["overloadedHours"] == 0
    unused = _mago(_split(need, shed_price=400.0))
    assert any("shed_price is not used" in n for n in unused["narrative"])


def test_capacity_payment_and_adjustment_by_hand_and_weighted() -> None:
    """Weight 2 h: west offers 100 MW for 8 h at 3 = 2 400; half its margin (3 x 100 x 10 x 2 h = 6 000) is taken."""
    model = _split()
    model["snapshots"] = [{"snapshot": s, "objective": 2.0, "generators": 2.0, "stores": 2.0} for s in SNAPS]
    res = _ruled(model, {"rule": "pay_capacity", "values": "capacity"}, {"rule": "adjust_settlement", "values": "share"},
                 capacity=[{"carrier": "coal", "value": 3.0, "unit": "$/MW/h"}],
                 share=[{"generator": "west", "start": "2030-01-01", "value": 0.5}])
    west = _unit(res, "west")
    assert west["settlement"] == pytest.approx({"pay_capacity": 2400.0, "adjust_settlement": -3000.0})
    assert west["profit"] == pytest.approx(6000.0 + 2400.0 - 3000.0)
    assert _unit(res, "mid")["settlement"] == {}
    parts = {p["owner"]: p for p in res["mago"]["participants"]}
    assert parts["A"]["profit"] == pytest.approx(5400.0)
    assert any("acts on 1 of 3 generators" in n for n in res["narrative"])
    assert res["mago"]["settings"]["marketTables"] == {"capacity": 1, "share": 1}


def test_declared_offers_bound_the_dispatch_and_may_cover_more_than_the_run() -> None:
    declared = [{"snapshot": s.replace("T", " "), "west": 60.0, "mid": 40.0, "dear": 50.0}
                for s in [*SNAPS, "2030-01-01T04:00:00"]]
    res = _ruled(_split(), base=[{"rule": "offer_declared", "values": "offers"}, {"rule": "clear_merit_order"}],
                 offers=declared)
    assert _price(res) == pytest.approx([50.0, 50.0, 50.0, 20.0])  # 60 + 40 fall 10 short of 110: dear sets it
    assert _unit(res, "west")["energyMWh"] == pytest.approx(3 * 60 + 40)


@pytest.mark.parametrize(("config", "said"), [
    ({"marketRules": [*BASE_RULES, {"rule": "pay_capacity", "values": "absent"}]}, "absent"),
    ({"marketRules": [*BASE_RULES, {"rule": "pay_capacity", "values": "buses"}], "marketTables": {"buses": []}}, "another"),
    ({"marketRules": [*BASE_RULES, {"rule": "pay_capacity", "values": "carbon_price"}],
      "marketTables": {"carbon_price": [{"carrier": "gas", "value": 1.0, "unit": "$/MW/h"}]}}, "another"),
    ({"marketRules": [*BASE_RULES, {"rule": "settle_constrained"}]}, "redispatch"),
    ({"marketRules": [*BASE_RULES, {"rule": "no_such_rule"}]}, "no_such_rule"),
    ({"marketRules": BASE_RULES, "bidMode": "profit"}, "bidMode"),
])
def test_a_market_that_cannot_run_is_refused_by_name(config: dict[str, Any], said: str) -> None:
    with pytest.raises(HTTPException) as exc:
        _mago(_split(), {"magoConfig": config})
    assert exc.value.status_code == 400 and said in exc.value.detail


def _refused(model: dict[str, Any], config: dict[str, Any]) -> str:
    with pytest.raises(HTTPException) as exc:
        _mago(model, {"magoConfig": config})
    assert exc.value.status_code == 400
    return exc.value.detail


def _with_island(supply: float = 100.0, cost: float = 40.0) -> dict[str, list[dict[str, Any]]]:
    """The split network and an island of its own: a load of 30 and, with ``supply``, a generator."""
    model = _split([40.0] * 4)
    model["buses"].append({"name": "island", "carrier": "AC", "v_nom": 380.0})
    model["loads"].append({"name": "Di", "bus": "island", "p_set": 30.0})
    if supply:
        model["generators"].append({"name": "diesel", "bus": "island", "carrier": "gas", "p_nom": supply, "marginal_cost": cost})
    return model


# A network in parts: the market clears as one pool, and each part must balance by itself.
@pytest.mark.parametrize("mode", ["cost", "profit"])
def test_a_part_that_does_not_balance_stops_the_run_by_name(mode: str) -> None:
    said = _refused(_with_island(supply=0.0), {"bidMode": mode})
    assert "island" in said and "short by 30" in said
    joined = _with_island(supply=0.0)
    joined["lines"].append({"name": "L2", "bus0": "E", "bus1": "island", "x": 10.0, "r": 0.0, "s_nom": 50.0})
    assert _mago(joined, {"magoConfig": {"bidMode": mode}})["mago"]["summary"]["unservedMWh"] == 0.0


def test_a_bus_nothing_uses_is_no_hindrance() -> None:
    model = _split()
    model["buses"].append({"name": "spare", "carrier": "AC", "v_nom": 380.0})
    assert _price(_mago(model)) == pytest.approx([30.0, 30.0, 30.0, 20.0])


def test_redispatch_balances_each_part_as_pypsa_does() -> None:
    model = _with_island()
    res = _ruled(model, "redispatch")
    assert _unit(res, "diesel")["energyMWh"] == pytest.approx(120.0, abs=0.01)
    lp = run_pypsa(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
    assert res["dispatchSeries"][0]["values"] == pytest.approx(lp["dispatchSeries"][0]["values"], abs=2e-3)


# Storage. One bus; G_cheap makes 100 at 10, G_peak 1000 at 100; loads 50, 50, 150, 150.
def _with_storage(**more: Any) -> dict[str, list[dict[str, Any]]]:
    model = _model()
    model["storage_units"] = [{"name": "bess", "bus": "b", "carrier": "cheap", "p_nom": 40.0, "max_hours": 2.0,
                               "efficiency_store": 0.8, "efficiency_dispatch": 0.5, "owner": "B", **more}]
    return model


def _storage(res: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in res["mago"]["storage"] if r["name"] == name)


def test_storage_on_a_plan_by_hand() -> None:
    """Takes 40 twice (32 held each), gives 20 and then what is left: 64 - 20 / 0.5 = 24 held, so 12."""
    plan = [{"snapshot": s, "bess": v} for s, v in zip(SNAPS, [-40.0, -40.0, 20.0, 20.0])]
    res = _ruled(_with_storage(), {"rule": "storage_schedule", "values": "plan"}, plan=plan)
    assert [r["bess"] for r in res["outputs"]["series"]["storage_units-p"]] == pytest.approx([-40.0, -40.0, 20.0, 12.0])
    assert [r["bess"] for r in res["outputs"]["series"]["storage_units-state_of_charge"]] == pytest.approx([32.0, 64.0, 24.0, 0.0])
    assert _price(res) == pytest.approx([10.0, 10.0, 100.0, 100.0])
    bess = _storage(res, "bess")
    assert (bess["chargedMWh"], bess["dischargedMWh"]) == pytest.approx((80.0, 32.0))
    assert bess["profit"] == pytest.approx(32 * 100 - 80 * 10) and bess["owner"] == "B"
    assert _unit(res, "G_cheap")["energyMWh"] == pytest.approx(90 + 90 + 100 + 100)
    assert _unit(res, "G_peak")["energyMWh"] == pytest.approx(30 + 38)
    parts = {p["owner"]: p for p in res["mago"]["participants"]}
    assert parts["B"]["profit"] == pytest.approx(2400.0)  # the peaker sells at its own cost
    assert len(res["storageSeries"]) == len(SNAPS) and len(res["storageSocSeries"]) == len(SNAPS)


def test_a_snapshot_fills_a_storage_for_as_long_as_it_lasts_whatever_its_weight() -> None:
    model = _with_storage()
    model["snapshots"] = [{"snapshot": s, "objective": 10.0, "generators": 10.0, "stores": 0.5} for s in SNAPS]
    plan = [{"snapshot": s, "bess": v} for s, v in zip(SNAPS, [-40.0, 0.0, 0.0, 0.0])]
    res = _ruled(model, {"rule": "storage_schedule", "values": "plan"}, plan=plan)
    assert res["outputs"]["series"]["storage_units-state_of_charge"][0]["bess"] == pytest.approx(40 * 0.8 * 0.5)
    assert _storage(res, "bess")["chargedMWh"] == pytest.approx(400.0)


def test_storage_at_its_own_prices_costs_what_pypsas_optimum_does() -> None:
    model = _with_storage(efficiency_store=1.0, efficiency_dispatch=1.0)
    base = [{"rule": "offer_at_cost"}, {"rule": "clear_merit_order_bids_in_part"}]
    res = _ruled(model, {"rule": "storage_by_price", "values": "prices"}, base=base,
                 prices=[{"storage_unit": "bess", "charge_price": 30.0, "discharge_price": 60.0}])
    # 40 and 40 bought at 10, sold where the peaker sets 100: 80 MWh of the peaker's 100 are replaced
    assert sum(u["cost"] for u in res["mago"]["units"]) == pytest.approx(380 * 10 + 20 * 100)
    n, _ = build_network(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
    n.optimize(solver_name="highs")
    assert sum(u["cost"] for u in res["mago"]["units"]) == pytest.approx(n.objective, rel=1e-6)


def test_a_store_and_a_steady_inflow() -> None:
    model = _with_storage(inflow=10.0, efficiency_store=1.0, efficiency_dispatch=1.0)
    model["stores"] = [{"name": "tank", "bus": "b", "carrier": "cheap", "e_nom": 30.0, "e_initial": 30.0}]
    plan = [{"snapshot": s, "bess": 0.0, "tank": v} for s, v in zip(SNAPS, [0.0, 0.0, 30.0, 0.0])]
    res = _ruled(model, {"rule": "storage_schedule", "values": "plan"}, plan=plan)
    assert [r["bess"] for r in res["outputs"]["series"]["storage_units-state_of_charge"]] == pytest.approx([10, 20, 30, 40])
    assert [r["tank"] for r in res["outputs"]["series"]["stores-e"]] == pytest.approx([30.0, 30.0, 0.0, 0.0])
    assert _storage(res, "tank")["kind"] == "store" and _storage(res, "tank")["profit"] == pytest.approx(3000.0)


def test_what_storage_cannot_do_is_refused_by_name() -> None:
    plan = [{"snapshot": s, "bess": 0.0} for s in SNAPS]
    rules = {"marketRules": [*BASE_RULES, {"rule": "storage_schedule", "values": "plan"}], "marketTables": {"plan": plan}}
    said = _refused(_with_storage(cyclic_state_of_charge=True), rules)
    assert "bess" in said and "cyclic" in said
    assert "bess" in _refused(_with_storage(), {})  # no rule says when it moves


# Links. The island's load of 30 and no supply of its own; a cable from the east.
def _cabled(**link: Any) -> dict[str, list[dict[str, Any]]]:
    model = _with_island(supply=0.0)
    model["links"] = [{"name": "cable", "bus0": "E", "bus1": "island", "carrier": "DC", "p_nom": 50.0, "efficiency": 0.75, **link}]
    return model


def test_a_link_moved_by_redispatch_is_pypsas_optimum() -> None:
    """30 arrive of 40 taken in the east, where 40 more are used: 80 in all, 50 of them over the line."""
    model = _cabled(marginal_cost=1.0)
    res = _ruled(model, "redispatch")
    cable = res["mago"]["links"][0]
    assert cable["carriedMWh"] == pytest.approx(160.0, abs=0.01) and cable["lostMWh"] == pytest.approx(40.0, abs=0.01)
    assert cable["cost"] == pytest.approx(160.0, abs=0.01)
    assert res["outputs"]["series"]["links-p1"][0]["cable"] == pytest.approx(-30.0, abs=2e-3)
    n, _ = build_network(copy.deepcopy(model), SCENARIO, dict(OPTIONS))
    n.optimize(solver_name="highs")
    assert sum(u["cost"] for u in res["mago"]["units"]) + cable["cost"] == pytest.approx(n.objective, rel=1e-4)


def test_a_link_on_a_plan_needs_no_cost() -> None:
    plan = [{"snapshot": s, "cable": 40.0} for s in SNAPS]
    res = _ruled(_cabled(), {"rule": "link_schedule", "values": "plan"}, plan=plan)
    assert res["mago"]["links"][0]["cost"] is None and res["mago"]["links"][0]["peakLoading"] == pytest.approx(0.8)
    assert res["mago"]["summary"]["unservedMWh"] == pytest.approx(0.0, abs=1e-6)


def test_what_a_link_cannot_do_is_refused_by_name() -> None:
    redispatch = {"marketRules": [*BASE_RULES, {"rule": "redispatch"}]}
    assert "cable" in _refused(_cabled(), redispatch)  # redispatch moves it and it has no cost
    assert "cable" in _refused(_cabled(marginal_cost=1.0, p_min_pu=-1.0), redispatch)  # both ways with a loss
    hydrogen = _cabled(marginal_cost=1.0)
    hydrogen["buses"][-1]["carrier"] = "H2"
    assert "H2" in _refused(hydrogen, redispatch)


def test_a_static_s_max_pu_is_the_lines_limit() -> None:
    model = _split()
    model["lines"][0].update(s_nom=100.0, s_max_pu=0.5)
    line = _ruled(model, "redispatch")["mago"]["lines"][0]
    assert line["peakFlowMW"] == pytest.approx(50.0, abs=1e-3) and line["overloadedHours"] == 0


@pytest.mark.parametrize("mode", ["cost", "profit"])
def test_what_is_in_the_model_and_not_applied_is_said(mode: str) -> None:
    model = _model()
    model["generators"][0].update(ramp_limit_up=0.1, marginal_cost_quadratic=0.5)
    model["global_constraints"] = [{"name": "cap", "type": "primary_energy", "sense": "<=", "constant": 1.0}]
    said = " ".join(_mago(model, {"magoConfig": {"bidMode": mode}})["narrative"])
    assert "ramp limits" in said and "quadratic" in said and "cap" in said
    plain = " ".join(_mago(_model(), {"magoConfig": {"bidMode": mode}})["narrative"])
    assert "not applied:" not in plain
