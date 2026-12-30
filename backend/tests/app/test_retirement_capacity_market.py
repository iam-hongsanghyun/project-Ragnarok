r"""Economic retirement and the capacity market, on a case solved by hand.

100 h: load 100 MW, in the last 10 h 150 MW. ``base``: 100 MW at 10/MWh, always there. ``old``: 100 MW at 50/MWh, may retire. Unserved load costs
1,000/MWh. A MW of ``old`` earns 10 h * (1,000 - 50) = 9,500 in the run while load would else go unserved (the first 50 MW), and nothing beyond.
The run is y = 100/8760 years long, so a fixed cost of f per MW and year costs f*y in the run: 876,000 -> 10,000; 438,000 -> 5,000.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.session.payloads import RunPayload
from backend.run.engine.results import run_pypsa
from backend.run.engine.results.derive_outputs import derive_results_from_outputs
from backend.run.queue import submit

Y = 100 / 8760
RETIRE = {"enabled": True, "units": "selected"}
CREDITS = [{"carrier": "coal", "credit": 1.0}, {"carrier": "gas", "credit": 1.0}]


def _model(fixed: float | None = 438_000.0, hours: int = 100, **old: Any) -> dict[str, Any]:
    times = pd.date_range("2030-01-01", periods=hours, freq="h")
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": c} for c in ("coal", "gas")],
        "snapshots": [{"snapshot": t.isoformat()} for t in times],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": t.isoformat(), "L": 150.0 if i % 100 >= 90 else 100.0} for i, t in enumerate(times)],
        "generators": [
            {"name": "base", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "owner": "A"},
            {"name": "old", "bus": "b", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 50.0, "owner": "B", "can_retire": True, "capital_cost": 777.0,
             **({} if fixed is None else {"retirement_fixed_cost": fixed}), **old},
        ],
    }


def _run(model: dict[str, Any], market: dict[str, Any] | None = None, retire: dict[str, Any] | None = RETIRE, **options: Any) -> dict[str, Any]:
    count = options.pop("snapshotCount", len(model["snapshots"]))
    made = submit._resolve_payload_model(RunPayload(sessionId="none", model=model, scenario={"discountRate": 0.05}, options={
        "snapshotStart": 0, "snapshotCount": count, "enableLoadShedding": True, "loadSheddingCost": 1000.0, **({"retirementConfig": retire} if retire else {}),
        **({"capacityMarketConfig": {"enabled": True, "mode": "clearing", "credits": CREDITS, **market}} if market else {}), **options}))
    return run_pypsa(made.model, made.scenario or {}, made.options or {})


def _kept(result: dict[str, Any]) -> dict[str, float]:
    return {r["name"]: r["keptMw"] for r in result["retirement"]["rows"]}


def _total(result: dict[str, Any]) -> float:
    return sum(c["value"] for c in result["costBreakdown"])


@pytest.mark.parametrize("fixed,kept,cost", [
    (438_000.0, 50.0, 100_000 + 10 * 50 * 50 + 50 * 5_000),  # 9,500 earned, 5,000 to keep: the MW that serve load stay
    (876_000.0, 0.0, 100_000 + 10 * 50 * 1_000),  # 10,000 to keep: it is cheaper not to serve the load
])
def test_a_unit_stays_only_while_its_margin_covers_its_fixed_cost(fixed: float, kept: float, cost: float) -> None:
    res = _run(_model(fixed))
    row = res["retirement"]["rows"][0]
    assert _kept(res) == {"old": pytest.approx(kept, abs=1e-6)} and row["retiredMw"] == pytest.approx(100 - kept)
    assert _total(res) == pytest.approx(cost, rel=1e-6)  # sunk capital (777 per MW) is in no line
    assert row["fixedCostSaved"] == pytest.approx(fixed * (100 - kept)) and row["sunkCostPerYear"] == pytest.approx(777 / Y * 100)
    assert res["retirement"]["years"] == pytest.approx(Y) and "not a year of closure" in res["retirement"]["note"]


@pytest.mark.parametrize("requirement,kept,price", [
    (130.0, 30.0, (10_000 - 9_500) / Y),  # the last MW still serves load: only 500 per MW are missing
    (165.0, 65.0, 876_000.0),  # it never runs: the whole fixed cost is missing
    (90.0, 0.0, 0.0),  # base alone is enough
])
def test_the_price_is_the_missing_money_of_the_marginal_unit(requirement: float, kept: float, price: float) -> None:
    m = _run(_model(876_000.0), {"requirement": "mw", "requirementMw": requirement})
    market = m["capacityMarket"]
    assert _kept(m)["old"] == pytest.approx(kept, abs=1e-6) and market["price"] == pytest.approx(price, rel=1e-6, abs=1e-6)
    income = {r["name"]: r for r in market["rows"]}
    assert income["base"]["incomePerYear"] == pytest.approx(100 * price) and income["old"]["incomeRun"] == pytest.approx(kept * price * Y)
    assert market["paidPerYear"] == pytest.approx((100 + kept) * price) and market["creditedMw"] == pytest.approx(100 + kept)


def test_the_peak_with_its_margin_and_credits() -> None:
    model = _model(876_000.0, capacity_credit=0.8)
    res = _run(model, {"requirement": "peak", "marginPct": 10})["capacityMarket"]
    assert (res["peakMw"], res["requirementMw"]) == (150.0, pytest.approx(165.0))
    old = next(r for r in res["rows"] if r["name"] == "old")
    assert old["creditedMw"] == pytest.approx(65) and old["capacityMw"] == pytest.approx(65 / 0.8)
    assert res["price"] == pytest.approx(876_000 / 0.8)


def test_a_payment_decides_as_an_equal_clearing_price() -> None:
    """Two old units beyond what load needs, one cheap to keep and one dear. Capacity is short at 200,000, which is then the price."""
    model = _model(100_000.0, p_nom=80.0)
    model["generators"].append({**model["generators"][1], "name": "dear", "p_nom": 50.0, "retirement_fixed_cost": 300_000.0, "marginal_cost": 60.0})
    cleared = _run(model, {"requirement": "mw", "requirementMw": 230.0, "shortfallPrice": 200_000})
    paid = _run(model, {"mode": "fixed", "payment": 200_000})
    assert _kept(cleared) == pytest.approx({"old": 80.0, "dear": 0.0}, abs=1e-6) and _kept(paid) == pytest.approx(_kept(cleared), abs=1e-6)
    assert cleared["capacityMarket"]["price"] == pytest.approx(200_000) and cleared["capacityMarket"]["shortfallMw"] == pytest.approx(50)
    assert [r["incomePerYear"] for r in paid["capacityMarket"]["rows"]] == pytest.approx([r["incomePerYear"] for r in cleared["capacityMarket"]["rows"]])
    energy = 100_000 + 25_000 + 80 * 100_000 * Y
    assert _total(paid) == pytest.approx(energy, rel=1e-5)  # a transfer: not in the cost
    assert _total(cleared) == pytest.approx(energy + 50 * 200_000 * Y, rel=1e-5)  # what is missing is one


def test_new_capacity_competes_with_the_old() -> None:
    model = _model(876_000.0)
    model["generators"].append({"name": "new", "bus": "b", "carrier": "gas", "p_nom_extendable": True, "p_nom_max": 1_000.0, "capital_cost": 4_000.0, "marginal_cost": 50.0})
    res = _run(model, {"requirement": "mw", "requirementMw": 165.0})
    built = {r["name"]: r["capacityMw"] for r in res["capacityMarket"]["rows"]}
    assert built == pytest.approx({"base": 100, "new": 65, "old": 0}, abs=1e-6) and res["capacityMarket"]["price"] == pytest.approx(4_000 / Y)


def test_whole_units_and_why_there_is_no_price() -> None:
    res = _run(_model(438_000.0, outage_unit_mw=25.0), retire={**RETIRE, "wholeUnits": True})
    assert _kept(res)["old"] == pytest.approx(50)
    res = _run(_model(876_000.0, outage_unit_mw=40.0, p_nom=120.0), {"requirement": "mw", "requirementMw": 165.0}, retire={**RETIRE, "wholeUnits": True})
    assert _kept(res)["old"] == pytest.approx(80) and res["capacityMarket"]["price"] is None and "whole-number" in res["capacityMarket"]["priceReason"]
    with pytest.raises(HTTPException, match="not a whole number of units"):
        _run(_model(outage_unit_mw=30.0), retire={**RETIRE, "wholeUnits": True})


@pytest.mark.parametrize("force_lp", [False, True])
def test_unit_commitment_with_a_chosen_size(force_lp: bool) -> None:
    res = _run(_model(438_000.0, committable=True, p_min_pu=0.2, start_up_cost=10.0), forceLp=force_lp)
    assert _kept(res)["old"] == pytest.approx(50, abs=1e-4)


def test_a_storage_unit_and_a_link_retire() -> None:
    model = _model(None, can_retire=None)
    model["buses"].append({"name": "gas", "carrier": "gas"})
    model["generators"].append({"name": "supply", "bus": "gas", "carrier": "gas", "p_nom": 1_000.0, "marginal_cost": 5.0})
    model["links"] = [{"name": "ccgt", "bus0": "gas", "bus1": "b", "carrier": "gas", "efficiency": 0.5, "p_nom": 60.0, "retirement_fixed_cost": 1.0},
                      {"name": "spare", "bus0": "gas", "bus1": "b", "carrier": "gas", "efficiency": 0.1, "p_nom": 60.0, "retirement_fixed_cost": 1.0}]
    model["storage_units"] = [{"name": "bat", "bus": "b", "carrier": "gas", "p_nom": 10.0, "max_hours": 1.0, "retirement_fixed_cost": 5e6}]
    res = _run(model, {"requirement": "mw", "requirementMw": 125.0, "shortfallPrice": 10.0}, retire={"enabled": True, "units": "all"})
    kept = _kept(res)
    assert kept["bat"] == pytest.approx(0, abs=1e-6) and kept["ccgt"] == pytest.approx(60, abs=1e-6) and kept["spare"] <= 1e-6
    rows = {r["name"]: r for r in res["capacityMarket"]["rows"]}
    assert rows["ccgt"]["creditPerMw"] == pytest.approx(0.5) and rows["ccgt"]["creditedMw"] == pytest.approx(30)  # MW of electric output
    left = {r["name"]: r["reason"] for r in res["retirement"]["left"]}
    assert "no power to the electric system" in left["supply"] and "no avoidable fixed cost" in left["old"]


def test_a_run_shorter_than_the_model_scales_the_yearly_cost_in_either_column() -> None:
    whole, short = _run(_model(hours=200)), _run(_model(hours=200), snapshotCount=100)
    assert _kept(whole)["old"] == pytest.approx(50, abs=1e-6) and short["retirement"]["years"] == pytest.approx(Y) and _kept(short)["old"] == pytest.approx(50, abs=1e-6)
    for options in ({}, {"snapshotCount": 100}):  # fom_cost is per year too, so the part of the axis that runs does not matter
        same = _run(_model(None, hours=200, fom_cost=438_000.0), **options)
        assert _kept(same)["old"] == pytest.approx(50, abs=1e-6) and same["retirement"]["rows"][0]["fixedCostPerMwYear"] == pytest.approx(438_000)


def test_the_floor_and_units_that_may_not_retire() -> None:
    assert _kept(_run(_model(876_000.0, p_nom_min=20.0)))["old"] == pytest.approx(20)
    model = _model(876_000.0)
    model["generators"][0] |= {"retirement_fixed_cost": 1.0, "can_retire": False}
    res = _run(model, retire={"enabled": True, "units": "all"})
    assert set(_kept(res)) == {"old"}
    by_rule = _run(_model(876_000.0, can_retire=None), retire={**RETIRE, "rules": [{"component": "generators", "column": "carrier", "values": ["gas"]}]})
    assert _kept(by_rule) == {"old": pytest.approx(0, abs=1e-6)}


@pytest.mark.parametrize("market,retire,options,words", [
    (None, RETIRE, {"rollingConfig": {"enabled": True, "horizonHours": 24, "overlapHours": 0}}, "rolling run"),
    (None, RETIRE, {"pathwayConfig": {"enabled": True, "periods": [{"period": 2030}]}}, "investment periods"),
    (None, RETIRE, {"mgaConfig": {"enabled": True, "slack": 0.05}}, "MGA"),
    (None, {**RETIRE, "rules": [{"component": "generators", "column": "carrier", "values": ["oil"]}]}, {}, "no row of generators has carrier = oil"),
    ({"requirement": "peak"}, RETIRE, {}, "(capacityMarketConfig.marginPct)"),
    ({"requirement": "mw"}, RETIRE, {}, "(capacityMarketConfig.requirementMw)"),
    ({"mode": "fixed"}, RETIRE, {}, "(capacityMarketConfig.payment)"),
    ({"requirement": "target"}, RETIRE, {}, "adequacyLoop"),
    ({"requirement": "mw", "requirementMw": 100}, None, {}, "nothing can clear"),
    ({"requirement": "mw", "requirementMw": 100, "credits": []}, RETIRE, {}, "no unit has a capacity credit"),
    ({"requirement": "mw", "requirementMw": 100, "credits": [{"carrier": "Gas", "credit": 1}]}, RETIRE, {}, "no unit has the carrier Gas"),
    ({"requirement": "mw", "requirementMw": 100, "credits": [{"carrier": "gas", "credit": 2}]}, RETIRE, {}, "between 0 and 1"),
])
def test_what_cannot_work_is_refused_before_the_solve(market: Any, retire: Any, options: dict[str, Any], words: str) -> None:
    with pytest.raises(HTTPException) as err:
        _run(_model(), market, retire, **options)
    assert err.value.status_code == 400 and words in err.value.detail


def test_no_unit_may_retire_without_a_stated_cost() -> None:
    with pytest.raises(HTTPException, match="no avoidable fixed cost is stated"):
        _run(_model(None))


def test_a_payment_above_the_cost_of_an_unlimited_unit_is_refused() -> None:
    model = _model()
    model["generators"].append({"name": "new", "bus": "b", "carrier": "gas", "p_nom_extendable": True, "capital_cost": 1_000.0, "marginal_cost": 50.0})
    with pytest.raises(HTTPException, match="without end"):
        _run(model, {"mode": "fixed", "payment": 1_001 / Y})
    model["generators"][-1]["p_nom_max"] = 10.0
    res = _run(model, {"mode": "fixed", "payment": 1_001 / Y})
    assert next(r for r in res["capacityMarket"]["rows"] if r["name"] == "new")["capacityMw"] == pytest.approx(10)


def test_an_investment_limit_that_would_count_todays_units_is_refused() -> None:
    model = _model()
    model["global_constraints"] = [{"name": "cap", "type": "tech_capacity_expansion_limit", "carrier_attribute": "gas", "sense": "<=", "constant": 10.0}]
    with pytest.raises(HTTPException, match="global constraint cap"):
        _run(model)


def test_company_results_have_the_income_and_the_fixed_cost() -> None:
    price = 876_000.0
    res = _run(_model(price), {"requirement": "mw", "requirementMw": 165.0}, financeConfig={"defaultLifetimeYears": 20})
    line = {c["company"]: c for c in res["companyStatement"]["companies"]}
    assert line["A"]["capacityIncome"] == pytest.approx(100 * price) and line["B"]["capacityIncome"] == pytest.approx(65 * price)
    assert line["B"]["capexAnnual"] == pytest.approx(65 * price) and line["B"]["ebit"] == pytest.approx(0, abs=1)  # the marginal unit breaks even
    assert res["companyStatement"]["totals"]["capacityIncome"] == pytest.approx(res["capacityMarket"]["paidPerYear"])
    assert {c["company"]: c["capacityIncome"] for c in res["companies"]["companies"]}["A"] == pytest.approx(100 * price * Y, abs=0.01)
    finance = {c["company"]: c for c in res["companyFinance"]["companies"]}
    assert finance["B"]["overnightCapex"] == 0 and finance["B"]["annualMargin"] == pytest.approx(0, abs=1) and finance["A"]["annualMargin"] == pytest.approx(
        100 * price + 100 * 10 * (50 - 10) / Y, rel=1e-6)  # and what base earns while old sets the price


def test_off_is_exactly_the_run_of_before() -> None:
    model = _model()
    plain = _run(model, retire=None)
    off = _run(model, retire={**RETIRE, "enabled": False}, capacityMarketConfig={"enabled": False, "mode": "fixed", "payment": 5})
    assert plain["retirement"] is None and plain["capacityMarket"] is None and "capacityIncome" not in plain["companyStatement"]["companies"][0]
    for key in ("costBreakdown", "companyStatement", "companies", "companyFinance", "narrative", "expansionResults", "dispatchSeries"):
        assert plain[key] == off[key], key


def test_a_result_read_again_from_its_outputs_keeps_what_retired() -> None:
    options = {"snapshotStart": 0, "snapshotCount": 100, "enableLoadShedding": True, "loadSheddingCost": 1000.0, "retirementConfig": RETIRE,
               "capacityMarketConfig": {"enabled": True, "mode": "clearing", "requirement": "mw", "requirementMw": 165.0, "credits": CREDITS}}
    model = {**_model(876_000.0), "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}]}  # else it is read as an old file, with other cost columns
    fresh = run_pypsa(model, {"discountRate": 0.05}, options)
    again = derive_results_from_outputs(model, fresh["outputs"], {"discountRate": 0.05}, options)
    assert again["retirement"]["rows"] == fresh["retirement"]["rows"] and _total(again) == pytest.approx(_total(fresh))
    assert again["capacityMarket"] is None  # the dual is not among the outputs, and no price is made up
