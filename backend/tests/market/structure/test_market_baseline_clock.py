"""The baselines in the real clock with the real dispatch and ledger, and the comparison of the stored runs. Skipped where those parts are not there yet."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("backend.market.structure.stages.market_clock.store", reason="the market clock is not merged")
if not hasattr(pytest.importorskip("backend.market.structure.stages.market_dispatch"), "run"):
    pytest.skip("the daily dispatch is not merged", allow_module_level=True)

from backend.app.exchange import ExchangeError, Tables
from backend.market.structure.stages.market_baseline import Stored, compare
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests.market.structure.test_market_baseline import (
    FULL,
    path,
    project,
    settings,
    system,
    two_places,
)

PARTS = "actors.whole=backend.market.structure.stages.market_baseline:run_whole,actors.yearly=backend.market.structure.stages.market_baseline:run_yearly"


@pytest.fixture(autouse=True)
def _folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAGNAROK_MARKET_PARTS", PARTS)


def simulate(sheets: Tables, actors: str, last: int) -> Stored:
    """A run of two days a year, kept as the worker of the clock keeps it."""
    chosen = {"fromYear": 2030, "toYear": last, "days": "all", "seriesYear": 2030, "seed": 1, "actors": actors}
    parts = resolve(sheets, actors)
    store = RunStore.create(actors, sheets, {"title": actors, "session": "t", "settings": chosen, "steps": 0})
    run = Simulation(sheets, chosen, parts, actors, history=store.history)
    while not run.finished:
        before = run.state
        store.save(run.advance(), before, run.state, 0.0)
    return Stored(actors)


def full(sheets: Tables) -> Tables:
    """Two days of two halves with the same use; the rules the dispatch and the ledger need."""
    times = [f"2030-{d} {h}:00" for d in ("01-01", "07-01") for h in ("00", "12")]
    sheets["snapshots"] = [{"snapshot": t, "objective": 12, "stores": 12, "generators": 12} for t in times]
    sheets["RAGNAROK_SimShapes"] = [{"snapshot": t, "flat": 1} for t in times]
    sheets["RAGNAROK_SimActors"].append({"actor": "Pool", "type": "grid"})
    sheets["RAGNAROK_SimMarket"] += [{"name": "buyer", "value": "Pool"}, {"name": "offer_rule", "value": "cost"}, {"name": "price_setting", "value": "units"}, {"name": "shortage_value", "value": 3000, "unit": "currency/MWh"}]
    sheets["RAGNAROK_SimOutlookValues"] = [{"applies_to": "all", "year": 2029, "price": 100}]  # the year before the run
    sheets["RAGNAROK_Sim_state_accounts"] = [{"actor": a["actor"], "account": "cash", "value": 1e12} for a in sheets["RAGNAROK_SimActors"]]
    return sheets


def test_the_three_ways_through_the_real_clock() -> None:
    years = [(y, 100, None) for y in range(2030, 2034)] + [(2033, 10, 2032)]
    sheets = full(system(RAGNAROK_SimDemandPath=path(*years), RAGNAROK_SimProjects=[project("new", capex=6_000_000)],
                         RAGNAROK_SimBaseline=settings(last_year=2033, discount_rate=0, curtailed_carriers="new")))
    runs = {w: simulate(sheets, w, 2033) for w in ("whole", "yearly")}
    out = compare(runs)
    assert {w: out["ways"][w]["years"][2033]["capacity_mw"].get("new", 0) for w in runs} == pytest.approx({"whole": 10, "yearly": 50})
    last = out["differences"]["foresight"]["years"][2033]
    assert last["curtailment_mwh"] == pytest.approx(40 * FULL) and last["running_cost"] == pytest.approx(0, abs=1)
    assert out["differences"]["foresight"]["total"]["system_cost"] > 0
    for way in runs:  # the solve and the days are the same problem here
        assert out["ways"][way]["expected"][2032]["running_cost"]["difference"] == pytest.approx(0, abs=10)
        assert out["ways"][way]["years"][2030]["consumer_payments"] == pytest.approx(100 * 100 * FULL)
        assert out["ways"][way]["years"][2032]["demand_mwh"] == pytest.approx(100 * 8784)
    with pytest.raises(ExchangeError, match=r"yearly is given as whole .* its decisions are those of yearly"):
        compare({"whole": runs["yearly"], "yearly": runs["whole"]})


def test_the_check_asks_for_the_settings_of_the_baseline_that_decides() -> None:
    chosen = {"fromYear": 2030, "toYear": 2036, "days": "all", "seriesYear": 2030, "seed": 1, "actors": "whole"}
    sheets = full(system())
    assert "RAGNAROK_SimBaseline: last_year is 2034, and LT decides for 2036. All years are solved together, so last_year must reach the last of them" in check_inputs(sheets, chosen)["problems"]
    del sheets["RAGNAROK_SimBaseline"]
    assert "RAGNAROK_SimBaseline: no row with name 'last_year'" in check_inputs(sheets, chosen | {"actors": "yearly"})["problems"]


def test_a_wider_line_carries_more_in_the_real_dispatch() -> None:
    sheets = full(two_places(1.0))
    sheets["RAGNAROK_SimBaseline"] = settings(last_year=2031)
    out = compare({"yearly": simulate(sheets, "yearly", 2031), "actors": simulate(sheets, "table", 2031)})
    assert out["ways"]["yearly"]["years"][2031]["lines_mw"] == pytest.approx(40, abs=1e-3)
    assert out["ways"]["yearly"]["years"][2031]["generation_mwh"] == pytest.approx({"coal": 100 * FULL, "gas": 0}, abs=100)
    assert out["differences"]["actors"]["years"][2031]["running_cost"] == pytest.approx(40 * 40 * FULL, rel=1e-3)
