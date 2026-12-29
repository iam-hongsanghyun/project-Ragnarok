"""Retirement and the capacity market in a chain: LT decides, MT and ST take its sizes and its price over. Model by hand, 200 h."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from backend.market.structure.stages.chain import report, settings
from backend.results.results.history import run_store
from backend.tests._outage_data import with_outages
from backend.tests.app.test_retirement_capacity_market import _run
from backend.tests.market.structure.test_chain_adequacy import LOOP, _units
from backend.tests.market.structure.test_chain_paths import _model
from backend.tests.market.structure.test_chain_run import STEP4, _chain, _work, store  # noqa: F401

Y = 200 / 8760
START = settings.to_settings({})
COST = 300_000.0
RETIRE = {"enabled": True, "units": "selected", "rules": [{"component": "generators", "column": "carrier", "values": ["gas"]}]}
CREDITS = [{"carrier": "coal", "credit": 1}, {"carrier": "gas", "credit": 1}]


def _old() -> dict[str, Any]:
    """``base`` 100 MW and ``old`` 150 MW, load 100 then 200 MW, and 220 MW in one hour that a mean over 4 h hides (205 MW)."""
    model = _model()
    model["loads-p_set"][150]["L"] = 220.0
    model["generators"] = [
        {"name": "base", "bus": "b", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 10.0, "owner": "A"},
        {"name": "old", "bus": "b", "carrier": "gas", "p_nom": 150.0, "marginal_cost": 40.0, "retirement_fixed_cost": COST, "owner": "B"},
    ]
    return model


def _without_lt() -> dict[str, Any]:
    chain = _chain()
    stages = [s for s in chain["stages"] if s["kind"] != "invest"]
    return {**chain, "stages": stages, "links": [k for k in chain["links"] if k["from"] in {s["id"] for s in stages}]}


def test_mt_and_st_take_over_what_lt_decided(store: Path) -> None:  # noqa: F811
    market = {"enabled": True, "mode": "clearing", "requirement": "peak", "marginPct": 10, "credits": CREDITS}
    signal, outcome = _work(store, _old(), chainSettings=STEP4, retirementConfig=RETIRE, capacityMarketConfig=market)
    assert signal == "ok", outcome
    st = run_store.get_run(outcome["runName"])
    kept, cleared = st["result"]["retirement"], st["result"]["capacityMarket"]
    assert (kept["from"], cleared["from"]) == ("LT", "LT")
    assert cleared["peakMw"] == 220 and cleared["requirementMw"] == pytest.approx(242)  # not the 205 MW that LT sees
    assert kept["rows"][0]["keptMw"] == pytest.approx(142) and kept["rows"][0]["retiredMw"] == pytest.approx(8)
    assert next(g for g in st["model"]["generators"] if g["name"] == "old")["p_nom"] == pytest.approx(142)
    assert cleared["price"] == pytest.approx(COST)  # its last MW never runs
    line = {c["company"]: c for c in st["result"]["companyStatement"]["companies"]}
    assert line["B"]["capacityIncome"] == pytest.approx(142 * COST) == pytest.approx(line["B"]["capexAnnual"])
    assert next(r for r in cleared["rows"] if r["name"] == "old")["incomeRun"] == pytest.approx(142 * COST * Y)
    again = report.st_again(outcome["runName"], None, {})["options"]["chainRun"]
    assert again["retirement"]["rows"] == kept["rows"] and again["capacityMarket"]["price"] == cleared["price"]
    assert abs(report.compare(outcome["runName"], START)["lt"]["atMostPercent"]) < 1.0


def test_the_price_of_the_reliability_target(store: Path) -> None:  # noqa: F811
    """A peaking unit costs 500 per MW in the run and its last MW earns nothing with energy, so 1 MW firm costs 500 / 0.9."""
    model = _units()
    model["generators"].append({"name": "stands", "bus": "b", "carrier": "gas", "p_nom": 40.0, "marginal_cost": 60.0, "outage_unit_mw": 20.0})
    signal, outcome = _work(store, with_outages(model, 0.1, 10), chainSettings=LOOP, capacityMarketConfig={"enabled": True, "mode": "clearing", "requirement": "target"})
    assert signal == "ok", outcome
    result = run_store.get_run(outcome["runName"])["result"]
    cleared, loop = result["capacityMarket"], report.compare(outcome["runName"], START)["adequacy"]
    assert cleared["price"] == pytest.approx(500 / 0.9 / Y, rel=1e-6)
    rows = {r["name"]: r for r in cleared["rows"]}
    assert rows["stands"]["creditedMw"] == pytest.approx(36) and not rows["stands"]["sized"]
    assert cleared["requirementMw"] == pytest.approx(loop["passes"][loop["used"] - 1]["requiredMw"] + 36) == pytest.approx(cleared["creditedMw"])
    # The same requirement over ALL units, stated in MW in a single run, clears at the same price and with the same capacity.
    single = _run(model, {"mode": "clearing", "requirement": "mw", "requirementMw": cleared["requirementMw"], "credits": [{"carrier": c, "credit": 0.9} for c in ("coal", "gas")]}, None,
                  enableLoadShedding=False)["capacityMarket"]
    assert single["price"] == pytest.approx(cleared["price"], rel=1e-6)
    assert {r["name"]: r["capacityMw"] for r in single["rows"]} == pytest.approx({k: r["capacityMw"] for k, r in rows.items()}, abs=1e-3)


def test_the_target_brings_back_what_a_first_pass_retires(store: Path) -> None:  # noqa: F811
    model = _old()
    model["generators"][1] |= {"p_nom": 300.0, "outage_unit_mw": 20.0}
    model["generators"][0]["outage_unit_mw"] = 20.0
    signal, outcome = _work(store, with_outages(model, 0.1, 10), chainSettings=LOOP, retirementConfig=RETIRE, capacityMarketConfig={"enabled": True, "mode": "clearing", "requirement": "target"})
    assert signal == "ok", outcome
    result = run_store.get_run(outcome["runName"])["result"]
    loop = report.compare(outcome["runName"], START)["adequacy"]
    kept = result["retirement"]["rows"][0]["keptMw"]
    assert loop["met"] and len(loop["passes"]) > 1 and 105 < kept < 300
    assert result["capacityMarket"]["price"] == pytest.approx(COST / 0.9, rel=1e-6)


def test_a_payment_reaches_st_without_lt(store: Path) -> None:  # noqa: F811
    signal, outcome = _work(store, _old(), chain=_without_lt(),
                            chainSettings=STEP4, capacityMarketConfig={"enabled": True, "mode": "fixed", "payment": 1_000, "credits": CREDITS})
    assert signal == "ok", outcome
    paid = run_store.get_run(outcome["runName"])["result"]["capacityMarket"]
    assert paid["from"] is None and paid["paidPerYear"] == pytest.approx(250_000)


@pytest.mark.parametrize("market,extra,words", [
    ({"requirement": "target"}, {}, "which is off"),
    ({"requirement": "mw", "requirementMw": 100, "credits": CREDITS}, {"adequacyLoop": "on", "loleTarget": 1}, "two requirements"),
])
def test_a_chain_has_one_requirement(store: Path, market: dict[str, Any], extra: dict[str, Any], words: str) -> None:  # noqa: F811
    with pytest.raises(HTTPException) as err:
        _work(store, _old(), chainSettings={**STEP4, **extra}, retirementConfig=RETIRE, capacityMarketConfig={"enabled": True, "mode": "clearing", **market})
    assert err.value.status_code == 400 and words in err.value.detail


def test_a_chain_without_lt_cannot_retire(store: Path) -> None:  # noqa: F811
    with pytest.raises(HTTPException, match="LT stage"):
        _work(store, _old(), chain=_without_lt(), chainSettings=STEP4, retirementConfig=RETIRE)
