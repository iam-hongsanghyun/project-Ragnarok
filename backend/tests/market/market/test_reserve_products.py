r"""Several operating-reserve products, up and down (``reserveConfig.products``), against cases worked by hand.

Three units of 100 MW on one bus: ``a`` at 10, ``b`` at 30 (minimum 50 MW, coal), ``c`` at 50 per MWh. Product 1 is ``reserveConfig`` itself, upward.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException

from backend.file.files.project_file import workbook as pw
from backend.market.market.reserves import products, reserves
from backend.market.structure.stages.chain import adequacy_loop, figures, reserve_share
from backend.results.results.analytics.assets import details, metric_options
from backend.results.results.history import run_store
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.derive_outputs import derive_results_from_outputs
from backend.run.scenarios import run_settings
from backend.tests.market.market.test_reserves import SCENARIO
from backend.tests.market.structure.test_chain_reserve_share import HOURS, _set
from backend.tests.market.structure.test_chain_reserve_share import C as OUT_C
from backend.tests.market.structure.test_chain_reserve_share import _model as _pasa_model
from backend.tests.market.structure.test_chain_reserves import RESERVE, WINDOWS, _fleet, _runs
from backend.tests.market.structure.test_chain_run import store  # noqa: F401 - a fixture

ONE = {"enabled": True, "requirementType": "fixed", "requirementMw": 30}


def _model(load: float = 150.0, hours: int = 2, units: dict[str, dict[str, Any]] | None = None, **sheets: Any) -> dict[str, list[dict[str, Any]]]:
    base = {"a": {"carrier": "nuclear", "marginal_cost": 10.0}, "b": {"carrier": "coal", "marginal_cost": 30.0, "p_min_pu": 0.5}, "c": {"carrier": "gas", "marginal_cost": 50.0}}
    base = {name: {**base.get(name, {}), **(units or {}).get(name, {})} for name in (*base, *(set(units or {}) - set(base)))}
    snaps = [f"2030-01-01T{h:02d}:00:00" for h in range(hours)]
    return {
        "buses": [{"name": "b0"}], "carriers": [{"name": c} for c in ("nuclear", "coal", "gas", "wind", "solar", "battery")],
        "snapshots": [{"snapshot": s} for s in snaps],
        "generators": [{"name": k, "bus": "b0", "p_nom": 100.0, **v} for k, v in base.items()],
        "loads": [{"name": "L", "bus": "b0", "p_set": load}], **sheets,
    }


def _run(model: dict[str, Any], *more: dict[str, Any], first: dict[str, Any] | None = None, **options: Any) -> dict[str, Any]:
    cfg = {**ONE, **(first or {}), **({"products": list(more)} if more else {})}
    return run_pypsa(model, SCENARIO, {"reserveConfig": cfg, **options})


def _down(mw: float, **fields: Any) -> dict[str, Any]:
    return {"name": "down", "direction": "down", "requirementMw": mw, **fields}


def _up(mw: float, **fields: Any) -> dict[str, Any]:
    return {"name": "slow", "direction": "up", "requirementMw": mw, **fields}


def _by_unit(res: dict[str, Any], sheet: str, at: int = 0) -> dict[str, float]:
    rows = res["outputs"]["series"].get(sheet) or [{}]
    return {k: float(v) for k, v in rows[at].items() if k != "snapshot"}


def _price(block: dict[str, Any]) -> list[float]:
    return [r["value"] for r in block["priceSeries"]]


def _short(block: dict[str, Any]) -> list[float]:
    return [r["value"] for r in block["shortfallMwSeries"]]


# ── what a unit gives is shared ──────────────────────────────────────────────


def test_downward_reserve_is_the_room_above_the_minimum() -> None:
    """Load 150: a 100, b 50, its minimum. Only coal and gas may turn down: 20 MW need b at 70 instead of a, 30 - 10 = 20 per MW."""
    res = _run(_model(), _down(20, providerSelector="carrier=coal|gas"))
    (down,) = res["reserve"]["products"]
    assert _by_unit(res, "generators-p") == pytest.approx({"a": 80, "b": 70, "c": 0}, abs=1e-6)
    assert _by_unit(res, "generators-r2") == pytest.approx({"b": 20}, abs=1e-6)
    assert _price(down) == pytest.approx([20, 20], abs=1e-6) and _price(res["reserve"]) == pytest.approx([0, 0], abs=1e-6)
    assert (down["name"], down["direction"], down["series"]) == ("down", "down", "r2") and res["reserve"]["direction"] == "up"
    assert down["byGenerator"][0]["meanReservePriceRevenue"] == pytest.approx(2 * 20 * 20)


def test_two_upward_products_do_not_use_the_same_headroom() -> None:
    """Load 270 of 300 MW: 30 MW are free, 50 are asked. The cheaper shortfall is taken, 20 MW at 200, and it is the price of both products."""
    res = _run(_model(270), _up(20, shortfallPrice=200), first={"shortfallPrice": 500})
    slow = res["reserve"]["products"][0]
    assert _short(res["reserve"]) == pytest.approx([0, 0], abs=1e-6) and _short(slow) == pytest.approx([20, 20])
    assert _price(slow) == pytest.approx([200, 200]) and _price(res["reserve"]) == pytest.approx([200, 200])
    p, r, r2 = (_by_unit(res, f"generators-{s}") for s in ("p", "r", "r2"))
    assert all(p[g] + r.get(g, 0) + r2.get(g, 0) <= 100 + 1e-6 for g in p)
    assert {c["label"]: c["value"] for c in res["costBreakdown"]}["Reserve shortfall, slow"] == pytest.approx(2 * 20 * 200)
    assert figures.of_result(res)["reserveShortMwh"] == pytest.approx(40)


def test_products_within_a_response_time_come_out_of_one_ramp() -> None:
    """Only b holds: it ramps 60 % of 100 MW per hour, 10 MW in 10 min and 30 MW in 30 min. 8 MW fast and 25 MW slow need 33 in 30 min: 3 are short."""
    only = {"providerSelector": "carrier=coal"}
    rate = {"RAGNAROK_TimeUnits": [{"component": "generators", "name": "b", "attribute": "ramp_limit_up", "value": 0.01, "unit": "per_minute"}]}
    fast = {**only, "requirementMw": 8, "responseMinutes": 10}
    for model in (_model(**rate), _model(units={"b": {"ramp_limit_up": 0.6}})):  # per minute, or per snapshot of one hour
        res = _run(model, _up(25, responseMinutes=30, shortfallPrice=100, **only), first=fast)
        assert _short(res["reserve"]["products"][0]) == pytest.approx([3, 3]) and _by_unit(res, "generators-r") == pytest.approx({"b": 8})
    # Alone, product 1 meets its own limit: 10 MW in 10 min.
    res = _run(_model(**rate), first={**fast, "requirementMw": 12, "shortfallPrice": 100})
    assert _short(res["reserve"]) == pytest.approx([2, 2])
    # A rate of 1 per snapshot or more says nothing about the minutes.
    res = _run(_model(units={"b": {"ramp_limit_up": 1.0}}), first={**fast, "requirementMw": 12, "shortfallPrice": 100})
    assert _short(res["reserve"]) == pytest.approx([0, 0], abs=1e-6)


def test_downward_products_use_the_downward_ramp() -> None:
    model = _model(180, units={"b": {"ramp_limit_down": 0.6, "ramp_limit_up": 0.1}})
    res = _run(model, _down(15, responseMinutes=10, providerSelector="carrier=coal", shortfallPrice=100))
    assert _short(res["reserve"]["products"][0]) == pytest.approx([5, 5])


def test_the_ceiling_of_a_unit_holds_for_the_sum() -> None:
    """``reserve_max_pu`` 0.2 of b: 20 MW for both products together, and 20 more for the other direction."""
    only = {"providerSelector": "carrier=coal"}
    res = _run(_model(180, units={"b": {"reserve_max_pu": 0.2}}), _up(10, shortfallPrice=50, **only), _down(25, shortfallPrice=50, **only), first={"requirementMw": 15, **only})
    up, down = res["reserve"]["products"]
    assert _short(up) == pytest.approx([5, 5]) and _short(down) == pytest.approx([5, 5])


def test_the_spinning_rule_with_both_directions() -> None:
    """One unit at 50 MW with a minimum stable load of 40 MW: it can go down by 10, not by 15, and up by 50."""
    model = _model(50)
    model["generators"] = [{"name": "g", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0}]
    spin = {"spinning": True, "minStableLoad": 0.4}
    res = _run(model, _down(15, spinning=True, shortfallPrice=100), first={**spin, "requirementMw": 50})
    assert _short(res["reserve"]["products"][0]) == pytest.approx([5, 5]) and _by_unit(res, "generators-r") == pytest.approx({"g": 50})
    # 0.4 * 50 up + down <= 0.6 * 50: without the upward product it is on for 1/0.4 * less: 0 up leaves min(30, 50) down.
    res = _run(model, _down(35, spinning=True, shortfallPrice=100), first={**spin, "requirementMw": 0.0, "requirementType": "fraction", "fraction": 0.0})
    assert _short(res["reserve"]["products"][0]) == pytest.approx([5, 5])


def test_committable_units() -> None:
    """g runs at 70 of 100 MW, minimum 50: 20 MW down, 10 of 30 are short. h is off: it holds no spinning reserve, and all of the other product."""
    model = _model(70)
    unit = {"bus": "b0", "carrier": "gas", "p_nom": 100.0, "committable": True, "p_min_pu": 0.5}
    model["generators"] = [{"name": "g", **unit, "marginal_cost": 10.0}, {"name": "h", **unit, "marginal_cost": 40.0, "start_up_cost": 1e6}]
    res = _run(model, _up(90), _down(30, shortfallPrice=500), first={"spinning": True, "minStableLoad": 0.4, "requirementMw": 30})
    assert _by_unit(res, "generators-r") == pytest.approx({"g": 30}, abs=1e-5)
    assert set(_by_unit(res, "generators-r2")) == {"h"} and _by_unit(res, "generators-r2")["h"] >= 90 - 1e-5
    down = res["reserve"]["products"][1]
    assert _short(down) == pytest.approx([10, 10], abs=1e-5) and down["priceSeries"] == [] and "unavailable" in down["note"]


@pytest.mark.parametrize("unit", [
    {"p_nom_extendable": True, "capital_cost": 1.0, "p_nom": 0.0},
    {"p_nom_extendable": True, "capital_cost": 1.0, "p_nom": 0.0, "p_nom_max": 400.0, "committable": True},
    {"p_nom": 200.0, "p_nom_mod": 50.0, "committable": True},
    {"p_nom_extendable": True, "p_nom_mod": 50.0, "committable": True, "capital_cost": 1.0, "p_nom": 0.0},
])
def test_units_that_are_sized_or_modular(unit: dict[str, Any]) -> None:
    """x is the only one to hold reserve, at 5 per MWh and minimum 0.5. Load 100: p + up + slow <= P, p - down >= P / 2 (or its modules that are on)."""
    model = _model(100, units={"x": {"carrier": "battery", "marginal_cost": 5.0, "p_min_pu": 0.5, **unit}, "b": {"p_min_pu": 0.0}})
    only = {"providerSelector": "carrier=battery"}
    res = _run(model, _up(10, **only), _down(30, **only), first={"requirementMw": 20, "spinning": True, "minStableLoad": 0.5, **only})
    built = float(res["outputs"]["static"]["generators"]["x"].get("p_nom_opt", unit["p_nom"]))
    p, r, r2, r3 = (_by_unit(res, f"generators-{s}")["x"] for s in ("p", "r", "r2", "r3"))
    assert (r, r2) == pytest.approx((20, 10), abs=1e-4) and r3 >= 30 - 1e-4 and p + 30 <= built + 1e-4
    if not unit.get("p_nom_mod"):
        assert p - r3 >= built / 2 - 1e-4
    else:
        assert p - 30 >= 50 * np.ceil((p + 20) / 50 - 1e-6) / 2 - 1e-4


def test_a_unit_in_maintenance_does_not_block_the_run() -> None:
    """PyPSA places one hour of maintenance for b, whose minimum is 50 MW. It holds downward reserve in the other hours."""
    model = _model(180, hours=4, units={"b": {"maintainable": True, "maintenance_duration": 1, "maintenance_events": 1, "maintenance_pu": 1.0}, "c": {"p_nom": 200.0}})
    res = _run(model, _up(5, providerSelector="carrier=coal", shortfallPrice=100), _down(20, providerSelector="carrier=coal", shortfallPrice=100), first={"requirementMw": 1})
    out = [i for i in range(4) if _by_unit(res, "generators-p", i)["b"] < 1e-6]
    up, down = res["reserve"]["products"]
    assert len(out) == 1
    assert _short(down) == pytest.approx([20 if i in out else 0 for i in range(4)], abs=1e-5)
    assert _short(up) == pytest.approx([5 if i in out else 0 for i in range(4)], abs=1e-5)


# ── storage ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("sized", [False, True])
def test_storage_holds_downward_reserve_by_charging_or_by_discharging_less(sized: bool) -> None:
    """100 MWh, 90 full, charging at 0.8. 4 h down with no discharge: (100 - 90) / 0.8 / 4 = 3.125 MW. The generators may give nothing."""
    size = {"p_nom_extendable": True, "p_nom_min": 50.0, "p_nom_max": 50.0, "p_nom": 0.0} if sized else {"p_nom": 50.0}
    unit = {"name": "s", "bus": "b0", "carrier": "battery", "max_hours": 2.0, "efficiency_store": 0.8, "efficiency_dispatch": 0.5,
            "state_of_charge_initial": 90.0, "cyclic_state_of_charge": False, "marginal_cost": 5000.0, **size}
    idle = {g: {"reserve_max_pu": 0.0, "p_min_pu": 0.0} for g in "abc"}
    small = {"requirementType": "fraction", "fraction": 0.0, "requirementMw": None}
    res = _run(_model(100, 1, idle, storage_units=[unit]), _down(10, includeStorageUnits=True, reserveDurationHours=4, shortfallPrice=100), first=small)
    assert _by_unit(res, "storage_units-r2") == pytest.approx({"s": 3.125}, abs=1e-6)
    # It must serve 20 MW now (320 MW of load): 50 MWh are left, and 1 h down is limited by power: 20 less and 50 of charging.
    res = _run(_model(320, 1, idle, storage_units=[unit]), _down(90, includeStorageUnits=True, reserveDurationHours=1, shortfallPrice=100), first=small)
    assert _by_unit(res, "storage_units-r2") == pytest.approx({"s": 70}, abs=1e-6)


def test_upward_products_share_power_and_energy_of_storage() -> None:
    """30 MWh at 0.5: 1 h and 2 h products share r1 * 1 / 0.5 + r2 * 2 / 0.5 <= 30. With 5 MW of the first, (30 - 10) / 4 = 5 MW of the second."""
    unit = {"name": "s", "bus": "b0", "carrier": "battery", "p_nom": 50.0, "max_hours": 2.0, "efficiency_dispatch": 0.5, "state_of_charge_initial": 30.0, "marginal_cost": 5000.0}
    idle = {g: {"reserve_max_pu": 0.0, "p_min_pu": 0.0} for g in "abc"}
    model = _model(299.999, 1, idle, storage_units=[unit])  # no power left to charge
    res = _run(model, _up(20, includeStorageUnits=True, reserveDurationHours=2, shortfallPrice=100), first={"requirementMw": 5, "includeStorageUnits": True, "reserveDurationHours": 1})
    assert _by_unit(res, "storage_units-r") == pytest.approx({"s": 5}) and _by_unit(res, "storage_units-r2") == pytest.approx({"s": 5}, abs=1e-3)


# ── the requirement ──────────────────────────────────────────────────────────


def test_forecast_errors_of_wind_and_solar_are_part_of_the_requirement() -> None:
    units = {"w": {"carrier": "wind", "p_max_pu": 0.5}, "s": {"carrier": "solar", "p_max_pu": 0.4}}
    res = _run(_model(units=units), _down(0, windError=0.1, solarError=0.25), first={"windError": 0.2})
    assert [r["value"] for r in res["reserve"]["requirementMwSeries"]] == pytest.approx([30 + 0.2 * 50] * 2)
    assert [r["value"] for r in res["reserve"]["products"][0]["requirementMwSeries"]] == pytest.approx([0.1 * 50 + 0.25 * 40] * 2)


def test_the_error_of_wind_that_the_run_builds() -> None:
    """Wind of any size at 0 per MWh and pmax 0.5 serves 100 MW: P = 200 at least, error 0.2 * 0.5 * P. Reserve comes from c, one MW built for each."""
    units = {"w": {"carrier": "wind", "p_max_pu": 0.5, "p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 1.0}, "c": {"p_nom": 0.0, "p_nom_extendable": True, "capital_cost": 1.0}}
    model = _model(100, units=units)
    model["generators"] = [g for g in model["generators"] if g["name"] in "wc"]
    res = _run(model, _up(0, windError=0.1, providers="thermal"), first={"providers": "thermal", "requirementMw": 10, "windError": 0.2})
    built = {g: float(res["outputs"]["static"]["generators"][g]["p_nom_opt"]) for g in "wc"}
    assert built == pytest.approx({"w": 200, "c": 10 + 0.2 * 100 + 0.1 * 100}, abs=1e-4)
    assert [r["value"] for r in res["reserve"]["requirementMwSeries"]] == pytest.approx([30, 30], abs=1e-4)
    assert [r["value"] for r in res["reserve"]["products"][0]["requirementMwSeries"]] == pytest.approx([10, 10], abs=1e-4)


# ── one product is the reserve of before ─────────────────────────────────────


def test_one_product_adds_nothing_to_the_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Numbers of the code before there were products (commit ea7a0635): 30 MW at load 280, 10 of them short at 500."""
    monkeypatch.setattr(products, "_Rows", None)
    for extra in ({}, {"products": []}, {"products": None}):
        res = _run(_model(280), first={"shortfallPrice": 500, **extra})
        assert _short(res["reserve"]) == pytest.approx([10, 10]) and _price(res["reserve"]) == pytest.approx([500, 500])
        assert not {"products", "name", "direction", "series"} & set(res["reserve"])
        assert sum(c["value"] for c in res["costBreakdown"]) == pytest.approx(2 * (1000 + 3000 + 80 * 50 + 5000))
        assert "generators-r2" not in res["outputs"]["series"]


# ── data that cannot be used ─────────────────────────────────────────────────


@pytest.mark.parametrize(("bad", "text"), [
    ([{"direction": "up"}], "give it a name"), ([_down(5), _down(6)], "another product has this name"), ([{"name": "Reserve", "direction": "up", "requirementMw": 1}], "has this name"),
    ([_down(5, direction="sideways")], "up or down"), ([_down(5, size=4)], "unknown field(s) size"), ([_down(0)], "requirementMw > 0"), ([_down(5, providers="gas")], "providers must be one of all, thermal"),
    ([_down(5, requirementType="fraction")], "needs fraction"), ([_down(5, responseMinutes=0)], "responseMinutes must be > 0"), ([_down(5, windError="much")], "must be numbers"),
    ([_down(5, spinning=True)], "minStableLoad"), ("x", "list of products"), ([_down(5, providerSelector="carrier=none")], "down: no generator"),
])
def test_a_product_that_cannot_be_held_as_written_stops_the_run(bad: Any, text: str) -> None:
    with pytest.raises(HTTPException) as stopped:
        run_pypsa(_model(), SCENARIO, {"reserveConfig": {**ONE, "products": bad}})
    assert stopped.value.status_code == 400 and text in stopped.value.detail


def test_the_reserve_is_named_when_one_product_has_no_price() -> None:
    cfg = {**ONE, "shortfallPrice": 100}
    assert reserves.infeasible_hint(cfg) is None and reserves.infeasible_hint({**cfg, "products": [_up(5, shortfallPrice=5)]}) is None
    assert "may be the cause" in str(reserves.infeasible_hint({**cfg, "products": [_up(5)]}))


# ── settings, project, results ───────────────────────────────────────────────


def test_products_are_run_settings() -> None:
    state = run_settings.apply({}, {"reserveConfig": {**ONE, "products": [_down(5, shortfallPrice=None)]}})
    assert run_settings.read(state)["reserveConfig"]["products"] == [_down(5, shortfallPrice=None)]
    again = run_settings.apply(state, {"reserveConfig": {"requirementMw": 40}})
    assert run_settings.payload_defaults(again)[1]["reserveConfig"]["products"] == [_down(5, shortfallPrice=None)]
    with pytest.raises(HTTPException, match="up, down"):
        run_settings.apply({}, {"reserveConfig": {**ONE, "products": [_down(5, direction="left")]}})


def test_the_hourly_reserve_of_every_product_is_stored_and_charted() -> None:
    model, options = _model(), {"reserveConfig": {**ONE, "products": [_down(20, providerSelector="carrier=coal|gas")]}}
    res = run_pypsa(model, SCENARIO, options)
    again = derive_results_from_outputs(model, res["outputs"], SCENARIO, options)["reserve"]["products"][0]
    assert again["byGenerator"][0]["meanReserveMw"] == pytest.approx(20)
    back = pw.workbook_to_bundle(pw.bundle_to_workbook({"model": model, "scenario": SCENARIO, "options": options, "result": res}))
    assert [r["b"] for r in back["result"]["outputs"]["series"]["generators-r2"]] == pytest.approx([20, 20]) and "generators-r2" not in back["model"]
    assert metric_options.reads("generator", "generators-r2") and not metric_options.reads("generator", "generators-p_max_pu")
    seen = details.derive_asset_details(model, {**res["outputs"], "reserveProducts": {"r2": "down"}}, "EUR", kinds=["generators"])
    for keys in (["b"], ["b", "c"]):
        items = {i["key"]: i for i in metric_options.build_metric_options(seen, model, "generator", keys, "asset", "EUR", [], [])}
        assert items["reserve_r2"]["label"] == "Reserve held, down"
        assert [r.get("reserve", r.get("b")) for r in items["reserve_r2"]["rows"]] == pytest.approx([20, 20])


def test_rolling_windows_and_periods_hold_every_product() -> None:
    res = _run(_model(hours=8), _down(20, providerSelector="carrier=coal|gas"), rollingConfig={"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 2})
    assert _price(res["reserve"]["products"][0]) == pytest.approx([20] * 8)
    model = _model(hours=2)
    model["snapshots"] = [{"snapshot": s["snapshot"], "period": y} for y in (2030, 2040) for s in model["snapshots"]]
    periods = [{"period": y, "objectiveWeight": w, "yearsWeight": 10} for y, w in ((2030, 1.0), (2040, 0.5))]
    res = _run(model, _down(20, providerSelector="carrier=coal|gas"), pathwayConfig={"enabled": True, "periods": periods})
    assert _price(res["reserve"]["products"][0]) == pytest.approx([20] * 4)


# ── the chain and PASA ───────────────────────────────────────────────────────


def test_mt_and_st_hold_the_same_products(store: Path) -> None:  # noqa: F811
    """Load 100 then 200 MW; C at 10, D at 30, diesel at 200. 10 % up and 5 % more up need 30 MW of D free at 200 MW: price 170. C can go down by its output."""
    more = [{"name": "slow", "direction": "up", "requirementType": "fraction", "fraction": 0.05, "providerSelector": "carrier=coal|gas"},
            {"name": "down", "direction": "down", "requirementType": "fraction", "fraction": 0.2}]
    runs = _runs(store, _fleet(), reserveConfig={**RESERVE, "products": more})
    for stage, low in (("mt", 25), ("st", 100)):
        result = run_store.get_run(runs[stage, None]["name"])["result"] if "name" in runs[stage, None] else runs[stage, None]["result"]
        for block, mw in zip([result["reserve"], *result["reserve"]["products"]], (20, 10, 40)):
            assert [r["value"] for r in block["requirementMwSeries"]] == pytest.approx([mw / 2] * low + [mw] * low)
        assert _price(result["reserve"]) == pytest.approx([0] * low + [170] * low, abs=1e-6)
        assert _price(result["reserve"]["products"][0]) == pytest.approx([0] * low + [170] * low, abs=1e-6)
    assert WINDOWS


def test_pasa_keeps_every_upward_product_free() -> None:
    """Load 100. With c out, 140 MW are left: 20 + 25 MW of upward reserve are 5 too many, the downward product counts nothing."""
    options = {"reserveConfig": {**ONE, "requirementMw": 20, "products": [_up(25, includeStorageUnits=True, reserveDurationHours=3), _down(500)]}}
    system = adequacy_loop.System(_pasa_model(), options, _set(), [{}, {OUT_C: np.ones(HOURS)}])
    assert system.share.about() == {"counted": True, "peakMw": 45.0, "note": "PASA kept the operating reserve free, up to 45 MW (2 upward products)."}
    assert system.lole()[0] == pytest.approx(8760 / 2) and float((system.load - system.available)[1, 0]) == pytest.approx(5)
    assert system.share.storage is not None and system.share.storage.tolist() == [25.0] * HOURS and system.share.hours == 3
    assert reserve_share.of(system.network, _pasa_model(), {"reserveConfig": {**ONE}}, _set()).storage is None
