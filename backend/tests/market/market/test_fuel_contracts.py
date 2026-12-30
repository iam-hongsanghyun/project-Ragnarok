"""Fuel contracts and take-or-pay, against cases solved by hand (docs/ALGORITHM.md, "Fuel contracts").

The model of the hand cases: one bus, one hour that stands for a year of 8760 h, load 100 MW, two generators of 150 MW.

* ``gas``: efficiency 0.5, so 2 MWh of fuel per MWh; market price 30 per MWh of fuel -> 60 per MWh of electricity
* ``coal``: 40 per MWh of electricity, stated in the workbook

The cases with windows, a plan or two years run 24 hours from noon to noon (``day``), so that midnight, where a plan of the chain has its point, parts them.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.hook_registry import module_hooks
from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.market.market.fuel import contract_solve, contracts
from backend.market.structure.stages.chain import paths, plans
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.from_outputs import derive_imported_result
from backend.tests.market.market.test_no_contract_baseline import pathway, priced
from backend.tests.market.policy.test_co2_only_baseline import _run

H = 8760.0
SCENARIO = {"carbonPrice": 0.0, "discountRate": 0.0}


def two(*rows: dict[str, Any], coal: float = 40.0, gas_mw: float = 150.0, **sheets: Any) -> dict[str, Any]:
    return {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00", "objective": H, "generators": H, "stores": H}],
        "buses": [{"name": "b"}],
        "carriers": [{"name": "coal"}, {"name": "gas", "fuel_cost_thermal": 30.0}],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [
            {"name": "coal", "bus": "b", "carrier": "coal", "p_nom": 150, "marginal_cost": coal},
            {"name": "gas", "bus": "b", "carrier": "gas", "p_nom": gas_mw, "efficiency": 0.5},
        ],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
        "RAGNAROK_FuelContracts": [{"name": "LNG", "carrier": "gas", **r} for r in rows],
        **sheets,
    }


def run(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    return run_pypsa(model, dict(SCENARIO), {"enableLoadShedding": False, **options})


def energy(result: dict[str, Any]) -> dict[str, float]:
    return {r["name"]: r["value"] for r in result["generatorEnergy"]}


def costs(result: dict[str, Any]) -> dict[str, float]:
    return {r["label"]: r["value"] for r in result["costBreakdown"]}


def close(got: Any, want: Any) -> None:
    np.testing.assert_allclose(got, want, rtol=1e-6, atol=1e-6)


@pytest.fixture
def hourly(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The contracts of every run of the test, with the fuel of each hour (``taken``)."""
    seen: list[Any] = []
    results = contract_solve.ContractRun.results
    monkeypatch.setattr(contract_solve.ContractRun, "results", lambda self: (seen.append(self), results(self))[1])
    return seen


def one(result: dict[str, Any], name: str = "LNG", year: int = 2030) -> dict[str, Any]:
    return next(c for c in result["fuelContracts"]["contracts"] if c["name"] == name and c["year"] == year)


# ── by hand ──────────────────────────────────────────────────────────────────


def test_a_maximum_binds_and_coal_does_the_rest() -> None:
    """Contract 15 -> gas at 30 beats coal at 40, spot at 60 does not. 100 MW of fuel give 50 MW. One more MWh of fuel: 0.5 * 40 - 15 = 5."""
    result = run(two({"price": 15, "quantity": 100 * H}))
    assert energy(result) == {"coal": pytest.approx(50 * H), "gas": pytest.approx(50 * H)}
    row, [fuel] = one(result), result["fuelContracts"]["fuels"]
    close([row["taken"], row["quantity"], row["shadowPrice"], row["cost"]], [100 * H, 100 * H, 5.0, 15 * 100 * H])
    assert row["binding"] and row["takeOrPay"] is None and row["takePrice"] is None
    close([fuel["burnt"], fuel["spot"], fuel["cost"], fuel["averagePrice"]], [100 * H, 0.0, 15 * 100 * H, 15.0])
    close(result["systemPriceSeries"][0]["value"], 40.0)
    # coal 50 MW at 40, gas 50 MW at 30
    assert sum(costs(result).values()) == pytest.approx((50 * 40 + 50 * 30) * H, abs=2)


def test_beyond_the_maximum_fuel_costs_the_market_price() -> None:
    """Coal at 70: gas carries all 100 MW, half of its 200 MW of fuel from the contract. Shadow price 30 - 15 - 2 = 13 with transport 2."""
    result = run(two({"price": 15, "transport": 2, "quantity": 100 * H}, coal=70))
    row, [fuel] = one(result), result["fuelContracts"]["fuels"]
    close([row["taken"], fuel["spot"], row["shadowPrice"], row["transportCost"]], [100 * H, 100 * H, 13.0, 2 * 100 * H])
    close([fuel["cost"], fuel["atMarketPrice"], fuel["averagePrice"]], [(17 + 30) * 100 * H, 30 * 200 * H, 23.5])
    close(result["systemPriceSeries"][0]["value"], 60.0)
    assert costs(result)["Fuel contracts, difference from the market price"] == round(-13 * 100 * H)


def test_without_a_spot_market_the_maximum_is_a_limit_on_the_fuel() -> None:
    result = run(two({"price": 15, "quantity": 100 * H, "beyond": "none"}, coal=70))
    assert energy(result) == {"coal": pytest.approx(50 * H), "gas": pytest.approx(50 * H)}
    close(one(result)["shadowPrice"], 0.5 * 70 - 15)


def test_take_or_pay_that_cannot_be_used_up_is_still_paid() -> None:
    """The gas unit has 30 MW, so it burns 60 MW of the 100 MW of fuel that are paid for."""
    result = run(two({"price": 25, "take_or_pay": 100 * H}, gas_mw=30))
    row = one(result)
    assert energy(result) == {"coal": pytest.approx(70 * H), "gas": pytest.approx(30 * H)}
    close([row["taken"], row["unused"], row["takeOrPayCost"], row["cost"], row["takePrice"]], [60 * H, 40 * H, 25 * 40 * H, 25 * 100 * H, 25.0])
    assert costs(result)["Take-or-pay payments"] == round(25 * 40 * H)
    assert sum(costs(result).values()) == pytest.approx((70 * 40 + 25 * 100) * H, abs=2)


def test_a_small_payment_does_not_make_dear_fuel_worth_burning() -> None:
    """Paying 3 for unused fuel saves 25 - 3 = 22 per MWh of fuel, 44 per MWh of electricity: coal at 40 stays cheaper."""
    result = run(two({"price": 25, "take_or_pay": 100 * H, "unused_price": 3}))
    assert energy(result) == {"coal": pytest.approx(100 * H)}
    close([one(result)["taken"], one(result)["takeOrPayCost"]], [0.0, 3 * 100 * H])


def test_a_duty_that_binds_moves_the_dispatch() -> None:
    """Paying 10: gas from the duty costs 2 * 15 = 30 < 40, gas beyond it 50. So the duty is used exactly; its price is 25 - 0.5 * 40 = 5."""
    result = run(two({"price": 25, "take_or_pay": 100 * H, "unused_price": 10}))
    assert energy(result) == {"coal": pytest.approx(50 * H), "gas": pytest.approx(50 * H)}
    close([one(result)["taken"], one(result)["unused"], one(result)["takePrice"]], [100 * H, 0.0, 5.0])


def test_a_duty_below_the_use_costs_nothing() -> None:
    row = one(run(two({"price": 15, "take_or_pay": 100 * H})))
    close([row["taken"], row["unused"], row["takePrice"]], [200 * H, 0.0, 0.0])


def test_two_contracts_are_a_price_by_quantity() -> None:
    model = two({"price": 10, "quantity": 60 * H}, coal=70)
    model["RAGNAROK_FuelContracts"].append({"name": "B", "carrier": "gas", "price": 20, "quantity": 80 * H})
    result = run(model)
    close([one(result)["taken"], one(result, "B")["taken"], result["fuelContracts"]["fuels"][0]["spot"]], [60 * H, 80 * H, 60 * H])


def test_fuel_burnt_by_a_link_is_counted_where_it_is_bought() -> None:
    """A gas bus with a supply generator, and one without: the same link, the same answer as the generator of the first case."""
    for supplier in (True, False):
        model = two({"price": 15, "quantity": 100 * H})
        model["buses"].append({"name": "g", "carrier": "gas"})
        model["generators"][1] = {"name": "supply", "bus": "g", "carrier": "gas" if supplier else "well", "p_nom": 1000}
        model["links"] = [{"name": "ccgt", "bus0": "g", "bus1": "b", "carrier": "gas", "p_nom": 300, "efficiency": 0.5}]
        result = run(model)
        assert energy(result)["coal"] == pytest.approx(50 * H)
        close([one(result)["taken"], one(result)["shadowPrice"]], [100 * H, 5.0])


@pytest.mark.parametrize("options", [{"twoStage": {"enabled": True}}, {"forceLp": True}])
def test_a_run_that_solves_twice_counts_once(options: dict[str, Any]) -> None:
    row = one(run(two({"price": 15, "quantity": 100 * H}), **options))
    close([row["taken"], row["shadowPrice"]], [100 * H, 5.0])


def test_unit_commitment_keeps_the_contract_and_has_no_price() -> None:
    model = two({"price": 15, "quantity": 100 * H})
    model["generators"][1].update(committable=True, p_min_pu=0.1)
    row = one(run(model))
    close(row["taken"], 100 * H)
    assert row["shadowPrice"] is None and row["binding"]


def test_a_security_constrained_run_keeps_the_contract() -> None:
    model = two({"price": 15, "quantity": 100 * H})
    model["buses"] = [{"name": "b", "v_nom": 380}, {"name": "c", "v_nom": 380}]
    model["generators"][1]["bus"] = "c"
    model["lines"] = [{"name": n, "bus0": "c", "bus1": "b", "x": 0.1, "r": 0.01, "s_nom": 200} for n in ("l1", "l2")]
    row = one(run(model, securityConstrainedConfig={"enabled": True}))
    close([row["taken"], row["shadowPrice"]], [100 * H, 5.0])


# ── years ────────────────────────────────────────────────────────────────────

DAY = 24 / 8760.0
ROLLING = {"rollingConfig": {"enabled": True, "horizonHours": 12, "overlapHours": 0}}


def day(start: str = "2030-01-01T12:00", hours: int = 24, **sheets: Any) -> dict[str, Any]:
    """``priced`` in ``hours`` hours: every second hour of the first ones, high load first and low load after it."""
    model = priced(**sheets)
    stamps = [t.isoformat() for t in pd.date_range(start, periods=hours, freq="h")]
    for sheet in ("snapshots", "loads-p_set", "RAGNAROK_FuelPrices"):
        model[sheet] = [{**r, "snapshot": s} for r, s in zip(model[sheet][:: 48 // hours], stamps, strict=True)]
    return model


def test_a_contract_over_two_calendar_years_keeps_each_year() -> None:
    model = day("2030-12-31T12:00")
    model["RAGNAROK_FuelContracts"] = [
        {"name": "LNG", "carrier": "gas", "price": 5, "quantity": 1000 * 365, "to_year": 2030},
        {"name": "LNG", "carrier": "gas", "price": 6, "quantity": 800 * 365, "from_year": 2031}]
    for options in ({}, ROLLING, {"rollingConfig": {"enabled": True, "horizonHours": 10, "overlapHours": 4}}):
        result = _run(model, **options)
        close([one(result)["taken"], one(result, year=2031)["taken"]], [500.0, 400.0])
        close([one(result)["fuelCost"], one(result, year=2031)["fuelCost"]], [2500.0, 2400.0])


@pytest.mark.parametrize("windows", [{"horizonHours": 12, "overlapHours": 0}, {"horizonHours": 10, "overlapHours": 4}])
def test_rolling_windows_keep_the_quantities_of_the_whole_period(windows: dict[str, Any], hourly: list[Any]) -> None:
    """Gas burns about 3300 MWh of fuel, 840 of it in the second half. 2000 are cheap; a duty of 4500 cannot be used up and is paid once."""
    rolling = {"rollingConfig": {"enabled": True, **windows}}
    result, by_hour = _run(day(RAGNAROK_FuelContracts=[{"name": "LNG", "carrier": "gas", "price": 5, "quantity": 2000 / DAY}]), **rolling), hourly[-1]
    row = one(result)
    close(row["quantity"], 2000.0)
    close(row["taken"], by_hour.taken.sum())
    assert row["taken"] <= 2000 + 1e-6 and (by_hour.taken[:, 0] <= by_hour._burn("gas") + 1e-6).all()
    if windows["overlapHours"] == 0:  # half for each window, and the second cannot burn its half
        close([by_hour.taken[:12].sum(), by_hour.taken[12:].sum()], [1000.0, by_hour._burn("gas")[12:].sum()])
        assert by_hour._burn("gas")[12:].sum() < 1000
    assert row["shadowPrice"] is None and len(row["shadowPriceWindows"]) > 1
    assert any("every window gets its hours' share" in n for n in result["narrative"])

    duty = [{"name": "LNG", "carrier": "gas", "price": 5, "take_or_pay": 4500 / DAY}]
    result, whole = _run(day(RAGNAROK_FuelContracts=duty), **rolling), _run(day(RAGNAROK_FuelContracts=duty))
    row = one(result)
    close([row["taken"] + row["unused"], row["takeOrPayCost"]], [4500.0, 5 * (4500 - row["taken"])])
    assert row["unused"] > 500 and costs(result)["Take-or-pay payments"] == round(row["takeOrPayCost"])
    assert sum(costs(result).values()) >= sum(costs(whole).values()) - 3  # windows see less than one solve over all hours


def _both(**contract: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """MT, which makes the plan, ST, which follows it, and one solve over all hours."""
    model = day(RAGNAROK_FuelContracts=[{"name": "LNG", "carrier": "gas", **contract}])
    data = module_hooks.run_submit({"model": model, "scenario": dict(SCENARIO), "options": {
        "snapshotStart": 0, "snapshotCount": 24, "snapshotWeight": 1.0, "enableLoadShedding": False, "chainStage": {"kind": "dispatch"}, "chainSettings": {"stepHours": 1}, **ROLLING}})
    mt = run_pypsa(data["model"], data["scenario"], data["options"])
    return mt, _run({**model, paths.SHEET: mt["chainPlan"]["rows"]}, **ROLLING), _run(model)


def test_the_plan_of_mt_divides_the_contract_and_st_keeps_its_sum() -> None:
    """The windows of 12 hours follow the plan; both together use the whole contract, as one solve over all hours does."""
    mt, st, whole = _both(price=5, quantity=1000 / DAY)
    [first, *_, last] = [r for r in mt["chainPlan"]["rows"] if r["name"] == "LNG maximum 2030"]
    close([first["value"], last["value"], last["price"]], [0.0, 1000.0, one(whole)["shadowPrice"]])
    close([one(st)["taken"], one(whole)["taken"]], [1000.0, 1000.0])
    [follow] = st["chainFollow"]
    assert (follow["name"], follow["unit"]) == ("LNG maximum 2030", "MWh_fuel")
    close(follow["end"], 1000.0)
    assert sum(costs(st).values()) == pytest.approx(sum(costs(whole).values()), rel=1e-3)


def test_st_uses_the_duty_that_mt_planned() -> None:
    """Contract fuel at 80 is dearer than oil and gas at the market; only the duty is taken, and all of it, over both windows."""
    mt, st, whole = _both(price=80, take_or_pay=1500 / DAY)
    close([one(r)["taken"] for r in (mt, st, whole)], [1500.0] * 3)
    close([one(r)["takeOrPayCost"] for r in (mt, st, whole)], [0.0] * 3)
    assert [r["value"] for r in mt["chainPlan"]["rows"] if r["name"] == "LNG take 2030"][-1] == pytest.approx(1500.0)


def test_a_duty_that_stays_unused_is_paid_once_over_the_chain() -> None:
    mt, st, whole = _both(price=5, take_or_pay=10_000 / DAY)
    assert one(whole)["unused"] > 500
    close(one(st)["taken"] + one(st)["unused"], 10_000.0)
    close([one(mt)["taken"], one(st)["taken"]], [one(whole)["taken"]] * 2)
    close(one(st)["takeOrPayCost"], one(whole)["takeOrPayCost"])


@pytest.mark.parametrize("method", ["target", "hard", "price"])
def test_every_method_of_a_plan_keeps_the_maximum(method: str, hourly: list[Any]) -> None:
    model = day(RAGNAROK_FuelContracts=[{"name": "LNG", "carrier": "gas", "price": 5, "quantity": 1000 / DAY, "take_or_pay": 750 / DAY}])
    rows = [r for name, total in (("maximum", 1000.0), ("take", 750.0)) for r in [
        {"kind": paths.LIMIT, "name": f"LNG {name} 2030", "time": t, "value": v * total, "price": 6.0, "method": method, "unit": "MWh_fuel"}
        for t, v in (("2030-01-01T12:00:00", 0.0), ("2030-01-02T00:00:00", 0.7), ("2030-01-02T12:00:00", 1.0))]]
    result = _run({**model, paths.SHEET: rows}, **ROLLING)
    close([one(result)["taken"], one(result)["unused"]], [1000.0, 0.0])
    assert {f["name"] for f in result["chainFollow"]} == {"LNG maximum 2030", "LNG take 2030"}
    if method == "hard":
        assert hourly[-1].taken[:12].sum() <= 0.7 * 1000 + 1e-6  # the plan holds at the end of the window


def test_investment_periods_have_their_own_quantities() -> None:
    """Two periods of 12 hours each."""
    share = 12 / 8760
    model = day(hours=12, RAGNAROK_FuelContracts=[
        {"name": "LNG", "carrier": "gas", "price": 5, "quantity": 500 / share, "to_year": 2035},
        {"name": "LNG", "carrier": "gas", "price": 80, "take_or_pay": 2250 / share, "from_year": 2036}])
    result = pathway(model)
    first, second = one(result), one(result, year=2040)
    close([first["taken"], first["shadowPrice"] > 0], [500.0, True])
    close(second["taken"] + second["unused"], 2250.0)
    close(second["takePrice"], 80.0)
    assert costs(result)["Take-or-pay payments"] == round(0.5 * second["takeOrPayCost"])  # objective weight of 2040
    assert contracts.of_year(model, 2040) == [{"name": "LNG", "carrier": "gas", "price": 80, "take_or_pay": 2250 / share}]


def test_a_chain_plan_can_name_the_quantities() -> None:
    model = day(RAGNAROK_FuelContracts=[{"name": "LNG", "carrier": "gas", "price": 5, "quantity": 100, "take_or_pay": 50}])
    found = [r for r in plans.candidates(model)[paths.LIMIT] if r["source"] == contracts.SHEET]
    assert [(r["name"], r["total"], r["unit"]) for r in found] == [("LNG maximum 2030", 100.0, "MWh_fuel"), ("LNG take 2030", 50.0, "MWh_fuel")]


# ── what stops a run ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("rows", "reason"), [
    ([{"price": None}], "no price"),
    ([{"price": "cheap"}], "price 'cheap' is not a number"),
    ([{"price": 1, "quantity": -1}], "quantity -1 is not a number"),
    ([{"price": 1, "quantity": 5, "take_or_pay": 6}], "take_or_pay 6 is above quantity 5"),
    ([{"price": 1, "unused_price": 6}], "unused_price needs a take_or_pay"),
    ([{"price": 1, "beyond": "maybe"}], "beyond must be spot or none"),
    ([{"price": 1, "from_year": 2031, "to_year": 2030}], "to_year 2030 is before from_year 2031"),
    ([{"price": 1, "from_year": "soon"}], "from_year 'soon' is not a year"),
    ([{"price": 1, "to_year": 2031}, {"price": 2, "from_year": 2031}], "already has a row for these years"),
    ([{"price": 1, "to_year": 2030}, {"price": 2, "from_year": 2031, "carrier": "coal"}], "is a contract for gas in another row"),
    ([{"price": 1}, {"name": "B", "price": 2, "beyond": "none"}], "of the same fuel says spot"),
    ([{"price": 1, "name": ""}], "no name"),
    ([{"price": 1, "carrier": "coal"}], "'coal' has no market price"),
])
def test_a_wrong_row_stops_the_run_with_its_reason(rows: list[dict[str, Any]], reason: str) -> None:
    with pytest.raises(HTTPException) as stop:
        run(two(*rows))
    assert stop.value.status_code == 400 and reason in str(stop.value.detail)


@pytest.mark.parametrize("key", ["mgaConfig", "bidStrategyConfig", "assetSwapConfig", "merchantConfig", "marketSimConfig", "stochasticConfig", "powerFlowConfig"])
def test_a_mode_that_cannot_keep_a_contract_stops_the_run(key: str) -> None:
    needed = {"slack": 0.05, "markup": 0.2, "priceSource": "series", "flatPrice": 50}  # so that the contract is the only reason
    with pytest.raises(HTTPException) as stop:
        run(two({"price": 1}), **{key: {"enabled": True, "scenarios": [{"name": "a", "weight": 1.0}], **needed}})
    assert stop.value.status_code == 400 and "LNG" in str(stop.value.detail)


def test_fuel_whose_cost_is_not_known_apart_stops_the_run() -> None:
    model = two({"price": 1})
    model["generators"][1]["stand_by_cost"] = 5.0
    with pytest.raises(HTTPException) as stop:
        run(model)
    assert "gas burns gas, but its fuel cost is not known apart" in str(stop.value.detail)


def test_switching_the_module_off_says_that_the_contracts_are_not_used() -> None:
    result = run(two({"price": 1}), fuelCosts={"enabled": False})
    assert result["fuelContracts"] is None
    assert any("the contracts are not used" in n for n in result["narrative"])


def test_fuel_nobody_burns_is_still_paid_for() -> None:
    model = two({"price": 10, "take_or_pay": 5 * H})
    model["generators"].pop()
    result = run(model)
    close([one(result)["unused"], one(result)["takeOrPayCost"]], [5 * H, 50 * H])
    assert any("Nothing in the model burns gas" in n for n in result["narrative"])


# ── API ──────────────────────────────────────────────────────────────────────


def test_rows_are_read_changed_and_refused_over_the_api(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path)
    client, sid = TestClient(app), "fuel-contracts-api"
    model_store.save_model(sid, two({"price": 15, "quantity": 100.0}))

    def post(**body: Any) -> Any:
        return client.post("/api/fuel-costs/contracts/set", json={"sessionId": sid, **body})

    assert post(contracts=[{"name": "LNG", "take_or_pay": 60}, {"name": "B", "carrier": "gas", "price": 9, "from_year": 2031}]).status_code == 200
    got = client.get("/api/fuel-costs/contracts", params={"session_id": sid, "effective": True}).json()
    assert got["problem"] is None and [r["name"] for r in got["contracts"]] == ["LNG", "B"]
    assert got["contracts"][0]["price"] == 15 and got["contracts"][0]["take_or_pay"] == 60
    assert got["quantities"] == [{"name": "LNG", "carrier": "gas", "year": 2030, "quantity": 100.0, "takeOrPay": 60.0}]
    for rows, reason in (([{"name": "LNG", "take_or_pay": 600}], "above quantity"), ([{"name": "C", "carrier": "peat", "price": 1}], "no carrier peat"),
                         ([{"name": "C", "remove": True}], "to remove")):
        refused = post(contracts=rows)
        assert refused.status_code == 400 and reason in refused.json()["detail"]
    assert len(client.get("/api/fuel-costs/contracts", params={"session_id": sid}).json()["contracts"]) == 2
    saved = client.get("/api/project-file", params={"session_id": sid})
    assert client.post("/api/project-file", params={"session_id": f"{sid}-2"}, files={"file": ("x.db", saved.content)}).status_code == 200
    back, kept = (contracts.read(model_store.load_full_model(s)) for s in (f"{sid}-2", sid))
    assert back == kept and [c.name for c in back] == ["LNG", "B"]
    assert post(contracts=[], replace=True).json()["contracts"] == []


def test_an_imported_result_says_that_the_split_by_contract_is_missing() -> None:
    model, options = two({"price": 15, "quantity": 100 * H}), {"enableLoadShedding": False}
    again = derive_imported_result(model, SCENARIO, options, run(model)["outputs"])
    assert any("the contract figures are missing here" in n for n in again["narrative"])
