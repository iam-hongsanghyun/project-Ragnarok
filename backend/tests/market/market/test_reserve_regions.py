r"""Operating reserve by region (``regionColumn``, ``regions``, ``regionSharing``) against cases worked by hand.

Two buses without a line, each with 100 MW of load. North: ``an`` 150 MW at 10, ``bn`` 100 MW at 50. South: ``as`` 150 MW at 20, ``bs`` 100 MW at 90.
Only ``an`` and ``as`` hold reserve. Each has 50 MW to spare; every MW above that moves energy to the dear unit: 40 in the north, 70 in the south.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.component.demand.flexible import flex
from backend.file.files.project_file import workbook as pw
from backend.market.market.reserves import regions, reserves
from backend.market.structure.stages.chain import adequacy_loop
from backend.run.engine.network import build_network
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.derive_outputs import derive_results_from_outputs
from backend.run.scenarios import presets, run_settings
from backend.tests.market.market.test_reserves import SCENARIO
from backend.tests.market.structure.test_chain_invest import _capacity
from backend.tests.market.structure.test_chain_invest import _total as _chain_total
from backend.tests.market.structure.test_chain_paths import STAMPS
from backend.tests.market.structure.test_chain_reserve_share import _model as _pasa_model
from backend.tests.market.structure.test_chain_reserve_share import _set
from backend.tests.market.structure.test_chain_reserves import RESERVE, _runs
from backend.tests.market.structure.test_chain_run import store  # noqa: F401 - a fixture

HOLD = "carrier=main"
ONE = {"enabled": True, "requirementType": "fixed", "providerSelector": HOLD, "regionColumn": "region"}
FREE = 100 * 10 + 100 * 20  # cost of an hour without reserve
VOLL = 1000.0


def _model(hours: int = 2, units: dict[str, dict[str, Any]] | None = None, **sheets: Any) -> dict[str, Any]:
    base = {
        "an": {"bus": "n", "carrier": "main", "p_nom": 150.0, "marginal_cost": 10.0}, "bn": {"bus": "n", "carrier": "dear", "p_nom": 100.0, "marginal_cost": 50.0},
        "as": {"bus": "s", "carrier": "main", "p_nom": 150.0, "marginal_cost": 20.0}, "bs": {"bus": "s", "carrier": "dear", "p_nom": 100.0, "marginal_cost": 90.0},
    }
    for name, more in (units or {}).items():
        base[name] = {**base.get(name, {}), **more}
    return {
        "buses": [{"name": "n", "carrier": "AC", "region": "north", "all": "one"}, {"name": "s", "carrier": "AC", "region": "south", "all": "one"}],
        "carriers": [{"name": c} for c in ("AC", "main", "dear", "wind", "battery")],
        "snapshots": [{"snapshot": str(t)} for t in pd.date_range("2030-01-01", periods=hours, freq="h")],
        "generators": [{"name": k, **v} for k, v in base.items()],
        "loads": [{"name": "Ln", "bus": "n", "p_set": 100.0}, {"name": "Ls", "bus": "s", "p_set": 100.0}], **sheets,
    }


def _run(model: dict[str, Any] | None = None, *, options: dict[str, Any] | None = None, **reserve: Any) -> dict[str, Any]:
    return run_pypsa(model or _model(), SCENARIO, {"reserveConfig": {**ONE, **reserve}, **(options or {})})


def _asks(north: Any = None, south: Any = None, **more: Any) -> dict[str, Any]:
    """A fixed requirement for each region; ``None``: none."""
    return {"regions": [{"region": z, **({"requirementMw": mw} if mw is not None else {"requirementType": "none"})} for z, mw in (("north", north), ("south", south))], **more}


def _share(mw: float, to: str = "south", source: str | None = "north") -> dict[str, Any]:
    return {"regionSharing": [{"to": to, "from": source, "mostMw": mw}]}


def _in(block: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in block["regions"]}


def _mw(block: dict[str, Any], key: str) -> list[float]:
    return [r["value"] for r in block[key]]


def _seen(res: dict[str, Any], *keys: str) -> dict[str, tuple[float, ...]]:
    """First snapshot by region: requirement, held, received, lent, price."""
    keys = keys or ("requirementMwSeries", "providedMwSeries", "receivedMwSeries", "lentMwSeries", "priceSeries")
    return {z: tuple(round(_mw(b, k)[0], 5) + 0.0 for k in keys) for z, b in _in(res["reserve"]).items()}


def _cost(res: dict[str, Any]) -> float:
    return sum(c["value"] for c in res["costBreakdown"])


# ── one requirement for each region ──────────────────────────────────────────


def test_each_region_holds_its_own_and_has_its_own_price() -> None:
    """60 MW in the north and 80 in the south: 10 and 30 MW above what is free."""
    res = _run(**_asks(60, 80))
    assert _seen(res) == {"north": (60, 60, 0, 0, 40), "south": (80, 80, 0, 0, 70)}
    assert _cost(res) == pytest.approx(2 * (FREE + 10 * 40 + 30 * 70))
    whole = res["reserve"]
    assert _mw(whole, "requirementMwSeries") == pytest.approx([140, 140]) and _mw(whole, "providedMwSeries") == pytest.approx([140, 140])
    assert whole["priceSeries"] == [] and whole["regionColumn"] == "region" and whole["sharing"] == []
    assert {g["name"]: g["meanReservePriceRevenue"] for g in whole["byGenerator"]} == pytest.approx({"an": 2 * 60 * 40, "as": 2 * 80 * 70})


def test_the_value_of_the_product_holds_where_a_region_states_none() -> None:
    res = _run(requirementMw=60, regions=[{"region": "south", "requirementMw": 80}])
    assert _seen(res) == {"north": (60, 60, 0, 0, 40), "south": (80, 80, 0, 0, 70)}


def test_the_terms_count_what_is_in_the_region() -> None:
    """Largest holder 150 MW; 10 % of 100 and of 60 MW of load; 20 % of 0.5 * 40 MW of wind."""
    model = _model(units={"as": {"p_nom": 120.0}, "w": {"bus": "s", "carrier": "wind", "p_nom": 40.0, "p_max_pu": 0.5}})
    model["loads"][1]["p_set"] = 60.0
    rows = [{"region": "south", "requirementType": "both", "fraction": 0.2}]
    res = _run(model, requirementType="fraction", fraction=0.1, windError=0.2, shortfallPrice=500, regions=rows)
    assert {z: v[0] for z, v in _seen(res).items()} == {"north": 10, "south": 0.2 * 60 + 120 + 0.2 * 20}


def test_the_largest_unit_the_run_builds_is_that_of_the_region() -> None:
    """Both regions build from nothing at 1 per MW: energy 100 MW, and a stand-by as large as the larger unit: 100 + 100. South keeps its fleet."""
    new = {"bus": "n", "carrier": "main", "p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 1.0}
    model = _model(units={"an": new, "extra": {**new, "marginal_cost": 11.0}})
    model["generators"] = [g for g in model["generators"] if g["name"] != "bn"]
    res = _run(model, regions=[{"region": "north", "requirementType": "largestUnit"}, {"region": "south", "requirementMw": 10}])
    built = {g: float(res["outputs"]["static"]["generators"][g]["p_nom_opt"]) for g in ("an", "extra")}
    assert built == pytest.approx({"an": 100, "extra": 100}, abs=1e-4)
    assert {z: v[0] for z, v in _seen(res).items()} == pytest.approx({"north": 100, "south": 10}, abs=1e-4)


def test_one_region_with_every_bus_is_the_system_product() -> None:
    by_region = _run(regionColumn="all", requirementMw=140)
    system = _run(regionColumn="", requirementMw=140)
    (one,) = by_region["reserve"]["regions"]
    assert _cost(by_region) == pytest.approx(_cost(system)) == pytest.approx(2 * (FREE + 40 * 40))
    for key in ("requirementMwSeries", "providedMwSeries", "priceSeries"):
        assert _mw(one, key) == pytest.approx(_mw(system["reserve"], key))
    assert one["byGenerator"] == system["reserve"]["byGenerator"] and "regions" not in system["reserve"]


def test_blank_settings_of_regions_change_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _run(regionColumn=None, requirementMw=140)
    monkeypatch.setattr(regions, "require", None)
    after = _run(regionColumn=" ", requirementMw=140, regions=[], regionSharing=[])
    assert after["reserve"] == before["reserve"] and after["costBreakdown"] == before["costBreakdown"]


# ── reserve held for another region ──────────────────────────────────────────


@pytest.mark.parametrize("sharing", [_share(20), _share(20, source=None)])
def test_sharing_lowers_the_cost_until_its_limit(sharing: dict[str, Any]) -> None:
    """A MW for the south costs 40 in the north and 70 at home. 20 MW may come: 20 * 30 saved, and the prices stay apart."""
    alone, res = _run(**_asks(60, 80)), _run(**_asks(60, 80), **sharing)
    assert _seen(res) == {"north": (60, 80, 0, 20, 40), "south": (80, 60, 20, 0, 70)}
    assert _cost(alone) - _cost(res) == pytest.approx(2 * 20 * 30)
    assert res["reserve"]["sharing"] == [{"from": "north", "to": "south", "mostMw": 20.0, "meanMw": pytest.approx(20), "maxMw": pytest.approx(20)}]
    assert _mw(res["reserve"], "providedMwSeries") == pytest.approx([140, 140])


def test_with_enough_sharing_both_regions_have_one_price() -> None:
    """South holds the 50 MW it has free, the other 30 come from the north."""
    res = _run(**_asks(60, 80), **_share(100))
    assert _seen(res) == {"north": (60, 90, 0, 30, 40), "south": (80, 50, 30, 0, 40)}
    assert _cost(res) == pytest.approx(2 * (FREE + 40 * 40))


def test_the_limit_from_all_others_together_binds_over_the_pairs() -> None:
    """A third region like the north. Each pair allows 20 MW, all together 25."""
    model = _model(units={"at": {"bus": "t", "carrier": "main", "p_nom": 150.0, "marginal_cost": 10.0}})
    model["buses"].append({"name": "t", "carrier": "AC", "region": "third", "all": "one"})
    rows = [{"to": "south", "from": z, "mostMw": 20} for z in ("north", "third")] + [{"to": "south", "mostMw": 25}]
    res = _run(model, regions=[{"region": "south", "requirementMw": 80}], regionSharing=rows)
    assert _seen(res)["south"] == (80, 55, 25, 0, 70)
    assert sum(s["meanMw"] for s in res["reserve"]["sharing"]) == pytest.approx(25)


def test_a_pair_stated_beside_all_others_has_its_own_limit() -> None:
    rows = [{"to": "south", "mostMw": 30}, {"to": "south", "from": "north", "mostMw": 5}]
    assert _seen(_run(**_asks(60, 80), regionSharing=rows))["south"][2] == 5


def test_a_region_without_a_requirement_holds_for_another_and_is_paid() -> None:
    """110 MW in the north. South has 50 MW free and lends all; north holds 60, 10 above its free 50, at 40. A MW more in the south would save 40."""
    res = _run(**_asks(110), **_share(200, "north", None))
    assert _seen(res) == {"north": (110, 60, 50, 0, 40), "south": (0, 50, 0, 50, 40)}
    south = _in(res["reserve"])["south"]
    assert not south["asks"] and south["requirementType"] == "none"
    assert south["byGenerator"][0]["meanReservePriceRevenue"] == pytest.approx(2 * 50 * 40)


def test_a_region_that_lends_all_it_holds_is_paid_more_than_its_price() -> None:
    """North asks 10 MW and may get 10 from the third, which has them free: its price is 0. It lends its 50 free MW and 5 more at 40 to the south."""
    model = _model(units={"at": {"bus": "t", "carrier": "main", "p_nom": 10.0, "marginal_cost": 10.0}})
    model["buses"].append({"name": "t", "carrier": "AC", "region": "third"})
    rows = [{"to": "north", "from": "third", "mostMw": 20}, {"to": "south", "from": "north", "mostMw": 200}]
    res = _run(model, regions=[{"region": "north", "requirementMw": 5}, {"region": "south", "requirementMw": 105}], regionSharing=rows)
    north = _in(res["reserve"])["north"]
    assert _seen(res)["north"][:2] == (5, 55) and _seen(res)["north"][3:] == (55, 0) and _seen(res)["north"][2] >= 5
    assert _mw(north, "heldPriceSeries") == pytest.approx([40, 40])
    assert north["byGenerator"][0]["meanReservePriceRevenue"] == pytest.approx(2 * 55 * 40)
    assert _seen(res)["south"][-1] == 40


def test_received_reserve_is_not_passed_on() -> None:
    """Third -> north -> south is no way: only what the north itself holds may go on, and it holds nothing here."""
    model = _model(units={"an": {"carrier": "dear"}, "at": {"bus": "t", "carrier": "main", "p_nom": 90.0, "marginal_cost": 10.0}})
    model["buses"].append({"name": "t", "carrier": "AC", "region": "third"})
    rows = [{"to": "north", "from": "third", "mostMw": 90}, {"to": "south", "from": "north", "mostMw": 90}]
    res = _run(model, **{**_asks(10, 80), "regions": [*_asks(10, 80)["regions"], {"region": "third", "requirementType": "none"}]}, regionSharing=rows)
    assert _seen(res)["south"] == (80, 80, 0, 0, 70)


# ── missing reserve ──────────────────────────────────────────────────────────


def test_one_region_is_short_and_the_other_is_not() -> None:
    """At 30 per MW it is cheaper to be short than to pay 70: 80 - 50. North has no such price and holds all."""
    res = _run(regions=[{"region": "north", "requirementMw": 60}, {"region": "south", "requirementMw": 80, "shortfallPrice": 30}])
    north, south = (_in(res["reserve"])[z] for z in ("north", "south"))
    assert _mw(south, "shortfallMwSeries") == pytest.approx([30, 30]) and _mw(south, "priceSeries") == pytest.approx([30, 30])
    assert north["shortfallMwh"] is None and _mw(north, "priceSeries") == pytest.approx([40, 40])
    assert (res["reserve"]["shortfallMwh"], res["reserve"]["shortfallCost"]) == pytest.approx((60, 1800))
    assert _cost(res) == pytest.approx(2 * (FREE + 10 * 40 + 30 * 30))
    assert next(c["value"] for c in res["costBreakdown"] if "shortfall" in c["label"]) == pytest.approx(1800)


def test_missing_reserve_is_not_lent() -> None:
    """North may be short at 5, south at 1,000 and holds nothing itself. What the north lends must be there: 150 MW is all it has, less nothing."""
    model = _model(units={"as": {"carrier": "dear"}})
    res = _run(model, regions=[{"region": "north", "requirementMw": 60, "shortfallPrice": 5}, {"region": "south", "requirementMw": 170, "shortfallPrice": 1000}],
               **_share(500))
    assert _seen(res, "providedMwSeries", "lentMwSeries", "shortfallMwSeries") == {"north": (150, 150, 60), "south": (0, 0, 20)}


def test_the_reason_when_a_region_cannot_hold_its_reserve() -> None:
    model = _model(units={"as": {"carrier": "dear"}})
    with pytest.raises(HTTPException, match="region south: 80 MW are asked for, but nothing there can hold it"):
        _run(model, **_asks(60, 80))
    assert _seen(_run(model, **_asks(60, 80), **_share(80)))["south"][:3] == (80, 0, 80)


# ── several products, storage, flexible demand ───────────────────────────────


def _named(name: str, **fields: Any) -> dict[str, Any]:
    return {"name": name, "direction": "up", "requirementType": "fixed", "providerSelector": HOLD, **fields}


def test_a_mw_counts_for_a_region_or_for_the_system() -> None:
    """40 in each region and 50 for the system on the same units: 130 MW, 30 more than are free. South has 10 left; the north gives 40 at 40 each.
    One more MW anywhere ends in the north."""
    res = _run(regionColumn="", requirementMw=50, products=[_named("local", requirementMw=40, regionColumn="region")])
    local = res["reserve"]["products"][0]
    assert _mw(res["reserve"], "priceSeries") == pytest.approx([40, 40]) and "regions" not in res["reserve"]
    assert {z: _mw(b, "priceSeries")[0] for z, b in _in(local).items()} == pytest.approx({"north": 40, "south": 40})
    assert _cost(res) == pytest.approx(2 * (FREE + 30 * 40))
    held = {k: sum(float(r.get(k, 0.0)) for s in ("generators-r", "generators-r2") for r in res["outputs"]["series"][s][:1]) for k in ("an", "as")}
    assert held == pytest.approx({"an": 80, "as": 50})


def test_a_downward_product_by_region() -> None:
    """``as`` may not go below 90 MW, so it has 10 MW of the 25; the south lacks 15 at 7. The north has 100."""
    model = _model(units={"as": {"p_min_pu": 0.6}})
    down = _named("down", direction="down", requirementMw=25, regionColumn="region", shortfallPrice=7)
    block = _run(model, regionColumn="", requirementMw=10, products=[down])["reserve"]["products"][0]
    assert {z: _mw(b, "shortfallMwSeries")[0] for z, b in _in(block).items()} == pytest.approx({"north": 0, "south": 15})
    shared = _run(model, regionColumn="", requirementMw=10, products=[{**down, **_share(15)}])["reserve"]["products"][0]
    assert shared["shortfallMwh"] == pytest.approx(0, abs=1e-6) and _mw(_in(shared)["south"], "receivedMwSeries") == pytest.approx([15, 15])


def test_storage_holds_for_the_region_it_is_in() -> None:
    battery = {"name": "bat", "bus": "s", "carrier": "battery", "p_nom": 40.0, "max_hours": 10.0, "state_of_charge_initial": 400.0, "marginal_cost": 500.0}
    res = _run(_model(storage_units=[battery]), **_asks(60, 80), includeStorageUnits=True)
    assert _seen(res) == {"north": (60, 60, 0, 0, 40), "south": (80, 80, 0, 0, 0)}
    assert {g["name"] for g in _in(res["reserve"])["south"]["byGenerator"]} == {"as", "bat"}


@pytest.mark.parametrize("load, region, price", [("Ls", "south", (40, 0)), ("Ln", "north", (0, 70))])
def test_flexible_demand_holds_for_the_region_of_its_load(load: str, region: str, price: tuple[float, float]) -> None:
    """A load that may drop 30 MW at 600 per MWh holds 30 MW of reserve where it is: that region then has enough."""
    cut = {"name": "cut", "kind": "reduce", "load": load, "p_max_mw": 35, "cost": 600}
    res = _run(_model(**{flex.SHEET: [cut]}), **_asks(60, 80), includeFlexDemand=True)
    assert tuple(_seen(res)[z][-1] for z in ("north", "south")) == pytest.approx(price, abs=1e-6)
    assert [r["name"] for r in _in(res["reserve"])[region]["byGenerator"] if r["carrier"] == "Flexible demand"] == ["cut"]
    assert _seen(res)[region][0] == {"north": 60, "south": 80}[region]


def test_a_plant_with_configurations_holds_for_the_region_it_feeds() -> None:
    """At 170 MW the plant has 30 of its 200 MW left: 10 of the 40 MW are missing in its region, and the empty region beside it has nothing."""
    from backend.tests.component.generation.test_plants_configurations_runs import case_of, model_of
    from backend.tests.component.generation.test_plants_configurations_runs import run as run_plant

    model = model_of(case_of([170.0] * 3, start=None), configurationReserve=True)
    for g in model["generators"]:
        g["reserve_max_pu"] = 0.0
    plant_bus = model["loads"][0]["bus"]
    for bus in model["buses"]:
        bus.update({"region": "here"} if bus["name"] == plant_bus else {})
    model["buses"].append({"name": "far", "carrier": next(b.get("carrier") for b in model["buses"] if b["name"] == plant_bus), "region": "there"})
    cfg = {"enabled": True, "requirementType": "fixed", "requirementMw": 40, "shortfallPrice": 20, "regionColumn": "region", "regions": [{"region": "there", "requirementType": "none"}]}
    blocks = _in(run_plant(model, reserveConfig=cfg)["reserve"])
    assert _mw(blocks["here"], "providedMwSeries") == pytest.approx([30] * 3, abs=1e-4) and _mw(blocks["here"], "shortfallMwSeries") == pytest.approx([10] * 3, abs=1e-4)
    assert [g["name"] for g in blocks["here"]["byGenerator"]] == ["ccgt"] and blocks["there"]["byGenerator"] == []


@pytest.mark.parametrize("kind", [{"kind": "serve", "bus": "s", "p_max_mw": 40, "energy_mwh": 80}, {"kind": "shift", "load": "Ls", "p_min_mw": 60, "p_max_mw": 140, "energy_mwh": 100}])
def test_work_and_shifted_load_count_in_their_region(kind: dict[str, Any]) -> None:
    """The load that a resource moves to a bus of its own still counts in the requirement, and what it can delay holds reserve there."""
    res = _run(_model(8, **{flex.SHEET: [{"name": "f", **kind}]}), requirementType="fraction", fraction=0.8, includeFlexDemand=True)
    assert {z: v[0] for z, v in _seen(res).items()} == {"north": 80, "south": 80}
    south, north = (_in(res["reserve"])[z] for z in ("south", "north"))
    assert "f" in {r["name"] for r in south["byGenerator"]} and "f" not in {r["name"] for r in north["byGenerator"]}


# ── rolling windows, periods, day-ahead and real time ────────────────────────


def test_rolling_windows_give_the_same() -> None:
    whole = _run(_model(8), **_asks(60, 80), **_share(20))
    rolled = _run(_model(8), **_asks(60, 80), **_share(20), options={"rollingConfig": {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 2}})
    for z in ("north", "south"):
        for key in ("requirementMwSeries", "providedMwSeries", "receivedMwSeries", "lentMwSeries", "priceSeries"):
            np.testing.assert_allclose(_mw(_in(rolled["reserve"])[z], key), _mw(_in(whole["reserve"])[z], key), atol=1e-6)
    assert _cost(rolled) == pytest.approx(_cost(whole)) and rolled["reserve"]["sharing"][0]["meanMw"] == pytest.approx(20)


def test_periods_carry_their_weight() -> None:
    model = _model()
    model["snapshots"] = [{"snapshot": s["snapshot"], "period": y} for y in (2030, 2040) for s in model["snapshots"]]
    periods = [{"period": y, "objectiveWeight": w, "yearsWeight": 10} for y, w in ((2030, 1.0), (2040, 0.5))]
    res = _run(model, **_asks(60, 80), **_share(20), options={"pathwayConfig": {"enabled": True, "periods": periods}})
    assert {z: _mw(b, "priceSeries") for z, b in _in(res["reserve"]).items()} == {"north": pytest.approx([40] * 4), "south": pytest.approx([70] * 4)}


def test_a_commitment_run_has_no_price_but_all_amounts() -> None:
    res = _run(_model(units={"bn": {"committable": True, "p_min_pu": 0.05}}), **_asks(60, 80), **_share(20))
    assert {z: v for z, v in _seen(res, "providedMwSeries", "receivedMwSeries").items()} == {"north": (80, 0), "south": (60, 20)}
    assert all(b["priceSeries"] == [] for b in res["reserve"]["regions"])


def _two_stages(day: dict[str, Any] | None, **reserve: Any) -> dict[str, Any]:
    options = {"snapshotStart": 0, "snapshotCount": 4, "snapshotWeight": 1.0, "enableLoadShedding": True, "loadSheddingCost": VOLL,
               "rollingConfig": {"enabled": True, "horizonHours": 4, "overlapHours": 0}, **({"dayAheadConfig": {"enabled": True, **day}} if day is not None else {})}
    return _run(_model(4), **reserve, options=options)


def test_day_ahead_and_real_time_hold_and_pay_by_region() -> None:
    """All of the reserve is held in real time and the forecast is right, so nothing changes after day-ahead. ``an`` is paid 40, ``as`` 70."""
    reserve = {**_asks(60, 80), **_share(20)}
    rolling, res = _two_stages(None, **reserve), _two_stages({"reserveHeldPct": 100}, **reserve)
    assert _cost(res) == pytest.approx(_cost(rolling)) and _seen(res) == _seen(rolling)
    paid = {a["name"]: a["reserveRevenue"] for a in res["dayAhead"]["assets"] if a.get("reserveRevenue")}
    assert paid == pytest.approx({"an": 4 * 80 * 40, "as": 4 * 60 * 70})


def test_day_ahead_states_what_a_region_lacks() -> None:
    rows = [{"region": "north", "requirementMw": 60}, {"region": "south", "requirementMw": 80, "shortfallPrice": 30}]
    res = _two_stages({"reserveHeldPct": 50}, regions=rows)
    assert res["dayAhead"]["cost"]["reserveDayAhead"] == pytest.approx(4 * 30 * 30)
    assert res["dayAhead"]["cost"]["reserveRealTime"] == pytest.approx(0, abs=1e-6)  # 40 of the 50 free MW
    assert {z: v[0] for z, v in _seen(res).items()} == {"north": 30, "south": 40}


# ── the chain and PASA ───────────────────────────────────────────────────────


def _two_region_chain() -> dict[str, Any]:
    """Each region is the case of ``_sized``: load 100 then 200 MW, base at 2,000 per MW and 10, peak at 500 and 40."""
    new = {"p_nom": 0.0, "p_nom_extendable": True}
    return {
        "buses": [{"name": "b", "region": "north"}, {"name": "c", "region": "south"}], "carriers": [{"name": "coal"}, {"name": "gas"}],
        "snapshots": [{"snapshot": s.isoformat()} for s in STAMPS],
        "loads": [{"name": "L", "bus": "b", "p_set": 0.0}, {"name": "M", "bus": "c", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": s.isoformat(), "L": 100.0 if i < 100 else 200.0, "M": 100.0 if i < 100 else 200.0} for i, s in enumerate(STAMPS)],
        "generators": [{"name": f"{kind}_{bus}", "bus": bus, "carrier": carrier, "capital_cost": cost, "marginal_cost": energy, **new}
                       for bus in "bc" for kind, carrier, cost, energy in (("base", "coal", 2000.0, 10.0), ("peak", "gas", 500.0 if bus == "b" else 700.0, 40.0))],
    }


@pytest.mark.parametrize("most, built, energy", [(0, (20, 40), 0), (15, (35, 25), 15)])
def test_lt_mt_and_st_hold_the_reserve_of_each_region(store: Path, most: float, built: tuple[float, float], energy: float) -> None:  # noqa: F811
    """10 % of 200 MW in the north, 20 % in the south. Base makes all energy; the reserve is peak, at 500 per MW in the north and 700 in the south.
    Sharing 15 MW builds them in the north. MT and ST then hold the same amounts."""
    reserve = {**RESERVE, "regionColumn": "region", "regions": [{"region": "south", "fraction": 0.2}], **(_share(most) if most else {})}
    runs = _runs(store, _two_region_chain(), reserveConfig=reserve)
    lt = runs["lt", None]["result"]
    assert _capacity(lt) == pytest.approx({"base_b": 200, "peak_b": built[0], "base_c": 200, "peak_c": built[1]}, abs=1e-3)
    assert _chain_total(lt) == pytest.approx(2 * 700_000 + built[0] * 500 + built[1] * 700, rel=1e-6)
    assert {stage for stage, _ in runs} == {"lt", "mt", "st"}
    for run in runs.values():
        block = run["result"]["reserve"]
        assert {z: _mw(b, "requirementMwSeries")[-1] for z, b in _in(block).items()} == pytest.approx({"north": 20, "south": 40})
        assert _mw(_in(block)["south"], "receivedMwSeries")[-1] == pytest.approx(energy, abs=1e-3)
        assert _mw(block, "providedMwSeries")[-1] >= 60 - 1e-3


def test_pasa_adds_the_regions_up_also_with_transmission() -> None:
    model = _pasa_model()
    model["buses"] = [{"name": "b", "carrier": "AC", "region": "north"}, {"name": "c", "carrier": "AC", "region": "south"}]
    model["loads"].append({"name": "M", "bus": "c", "p_set": 50.0})
    options = {"reserveConfig": {"enabled": True, "requirementType": "fixed", "regionColumn": "region", "requirementMw": 20, "regions": [{"region": "south", "requirementMw": 25}],
                                 "regionSharing": [{"to": "south", "mostMw": 25}]}}
    about = adequacy_loop.System(model, options, _set(), [{}]).share.about()
    assert about["peakMw"] == 45 and "added up" in about["note"]
    grid = adequacy_loop.System(model, options, _set(pasaNetwork="column", pasaRegionColumn="region"), [{}]).share.about()
    assert grid["peakMw"] == 45 and grid["note"] != about["note"]  # the note says how the regions of the reserve are counted
    with pytest.raises(HTTPException, match="no bus has west"):
        adequacy_loop.System(model, {"reserveConfig": {**options["reserveConfig"], "regions": [{"region": "west"}]}}, _set(), [{}])


# ── what cannot be used ──────────────────────────────────────────────────────


@pytest.mark.parametrize(("bad", "text"), [
    ({"requirementMw": 5, "regionColumn": "", "regions": [{"region": "north"}]}, "without reserveConfig.regionColumn"), ({"requirementMw": 5, "regionColumn": None, **_share(5)}, "without reserveConfig.regionColumn"),
    ({}, "no region asks for reserve"), (_asks(), "no region asks for reserve"),
    ({"requirementMw": 5, "regionColumn": "zone"}, "no values in a column 'zone'.*all, carrier, region"),
    (_asks(5) | {"regions": [{"region": "west", "requirementMw": 5}]}, "no bus has west.*north, south"),
    ({"requirementMw": 5, **_share(5, "west")}, "no bus has west"), ({"requirementMw": 5, **_share(5, source="west")}, "no bus has west"),
    ({"requirementMw": 5, "regions": [{"region": "north"}, {"region": "north"}]}, "north is stated twice"),
    ({"requirementMw": 5, "regions": [{"requirementMw": 5}]}, "row 1: name the region"), ({"requirementMw": 5, "regions": [{"region": "north", "size": 5}]}, r"unknown field\(s\) size"),
    ({"requirementMw": 5, "regions": "north"}, "list of rows"), ({"requirementMw": 5, "regions": [{"region": "north", "requirementMw": -5}]}, "region north"),
    ({"requirementMw": 5, "regions": [{"region": "north", "requirementType": "biggest"}]}, "region north"),
    ({"requirementMw": 5, **_share(-1)}, "mostMw must be"), ({"requirementMw": 5, **_share("many")}, "mostMw must be"),  # type: ignore[arg-type]
    ({"requirementMw": 5, **_share(5, "south", "south")}, "from itself"), ({"requirementMw": 5, "regionSharing": [{"mostMw": 5}]}, "receives the reserve"),
    ({"requirementMw": 5, "regionSharing": [*_share(5)["regionSharing"]] * 2}, "stated twice"),
    ({"requirementMw": 5, "regionSharing": [*_share(5)["regionSharing"], {"to": "south", "mostMw": 0}]}, "0 MW from all others"),
])
def test_what_cannot_be_used_stops_the_run_with_the_reason(bad: dict[str, Any], text: str) -> None:
    with pytest.raises(HTTPException, match=text) as stopped:
        _run(**bad)
    assert stopped.value.status_code == 400


def test_a_bus_without_a_region_stops_the_run() -> None:
    model = _model()
    del model["buses"][1]["region"]
    with pytest.raises(HTTPException, match=r"1 electric bus\(es\) with loads or units have no value in the column 'region'.*: s"):
        _run(model, requirementMw=5)
    model["buses"].append({"name": "h2", "carrier": "H2"})  # one of another carrier needs none
    model["buses"][1]["region"] = 2.0
    model["generators"].append({"name": "well", "bus": "h2", "carrier": "main", "p_nom": 10.0})
    res = _run(model, requirementMw=5)
    assert set(_in(res["reserve"])) == {"north", "2"}
    assert any("1 unit(s) at buses without a value in the column 'region' hold none: well." in str(note) for note in res["narrative"])


def test_a_downward_product_has_no_largest_unit_in_a_region_either() -> None:
    down = _named("down", direction="down", requirementMw=5, regionColumn="region", regions=[{"region": "north", "requirementType": "largestUnit"}])
    with pytest.raises(HTTPException, match=r"down.*region north: the largest unit is an upward requirement"):
        _run(requirementMw=5, products=[down])


def test_the_auction_refuses_regions_and_says_what_to_do() -> None:
    with pytest.raises(HTTPException, match=r"cannot clear one by region.*regionColumn"):
        _run(requirementMw=5, options={"marketSimConfig": {"enabled": True, "engine": "auction"}})


# ── settings, project, stored runs ───────────────────────────────────────────


def test_the_settings_are_kept_in_the_project_and_a_scenario_has_its_own_copy() -> None:
    cfg = {**ONE, **_asks(60, 80), **_share(20), "products": [_named("local", requirementMw=5, regionColumn="region", **_share(3))]}
    state = run_settings.apply({}, {"reserveConfig": cfg})
    kept = run_settings.read(state)["reserveConfig"]
    assert {k: kept[k] for k in cfg} == cfg
    copied = presets._clone_reserve(cfg)
    copied["regions"][0]["requirementMw"] = 1
    copied["products"][0]["regionSharing"][0]["mostMw"] = 1
    assert cfg["regions"][0]["requirementMw"] == 60 and cfg["products"][0]["regionSharing"][0]["mostMw"] == 3
    with pytest.raises(HTTPException, match="itself"):
        run_settings.apply({}, {"reserveConfig": {**cfg, **_share(5, "south", "south")}})


def test_a_stored_run_shows_what_each_region_held() -> None:
    model, options = _model(), {"reserveConfig": {**ONE, **_asks(60, 80, shortfallPrice=30)}}
    res = run_pypsa(model, SCENARIO, options)
    back = pw.workbook_to_bundle(pw.bundle_to_workbook({"model": model, "scenario": SCENARIO, "options": options, "result": res}))
    again = _in(derive_results_from_outputs(back["model"], back["result"]["outputs"], SCENARIO, options)["reserve"])
    for z, block in _in(res["reserve"]).items():
        for key in ("requirementMwSeries", "providedMwSeries", "shortfallMwSeries"):
            assert _mw(again[z], key) == pytest.approx(_mw(block, key), abs=1e-6)
    shared = {"reserveConfig": {**options["reserveConfig"], **_share(20)}}
    south = _in(derive_results_from_outputs(model, run_pypsa(model, SCENARIO, shared)["outputs"], SCENARIO, shared)["reserve"])["south"]
    assert south["shortfallMwh"] is None  # what the north held for it is not stored


def test_the_requirement_of_a_network_is_the_sum_of_its_regions() -> None:
    model = _model()
    n, _ = build_network(model, SCENARIO, {})
    cfg = {**ONE, "requirementType": "both", "fraction": 0.1, "regions": [{"region": "south", "requirementType": "fixed", "requirementMw": 7}]}
    assert reserves.requirement_of_network(n, cfg, n.snapshots, model).tolist() == pytest.approx([10 + 150 + 7] * 2)
