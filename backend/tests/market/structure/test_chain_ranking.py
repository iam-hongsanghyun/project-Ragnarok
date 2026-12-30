"""Which outage samples ST solves: PASA's ranking and the rule that picks from it (docs/optimisation-chain.md, section 1.9).

Case by hand: load 100 MW for 4 hours, units a = 60 MW and c = 80 MW, both up: 140 MW.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.outages import samples as outages
from backend.app.outages import units as chain_outages
from backend.market.structure.stages.chain import ranking, report, settings
from backend.results.results.history import run_store
from backend.run.engine.network.snapshots import run_times
from backend.tests._chain_small import STEP4, _work, store  # noqa: F401 - store is a fixture
from backend.tests._chain_small import _model as _windows
from backend.tests._outage_data import with_outages
from backend.tests.market.structure.test_chain_report import _solve_again

A, C = ("generators", "a"), ("generators", "c")


def _model(hours: int = 4, **sheets: Any) -> dict[str, Any]:
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}, {"name": "battery"}],
        "snapshots": [{"snapshot": t.isoformat()} for t in pd.date_range("2030-01-01", periods=hours, freq="h")],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [{"name": "a", "bus": "b", "carrier": "gas", "p_nom": 60.0}, {"name": "c", "bus": "b", "carrier": "gas", "p_nom": 80.0}], **sheets,
    }


def _failing(*args: Any, **sheets: Any) -> dict[str, Any]:
    return with_outages(_model(*args, **sheets), 0.1, 5)


def _settings(**values: Any) -> Any:
    return settings.to_settings(settings.clean({"outages": "samples", **values}))


def test_the_ranking_of_a_case_by_hand(monkeypatch: pytest.MonkeyPatch) -> None:
    """MWh short: none out 0; a out 1 h: 20; c out 1 h: 40; a out 2 h: 40. The last two tie, and c out has the smaller margin (-40 < -20)."""
    given = [{}, {A: np.array([0, 1, 0, 0])}, {A: np.array([0, 1, 1, 0])}, {C: np.array([0, 0, 1, 0])}, {}]
    monkeypatch.setattr(outages, "shares_out", lambda *_, sample, **__: given[sample - 1])
    unserved, margin, *_ = ranking.measure(_failing(), {}, _settings(), 5)
    assert unserved == pytest.approx(np.array([0, 20, 40, 40, 0]) * 8760 / 4)
    assert margin == pytest.approx([40, -20, -20, -40, 40])
    assert list(ranking.order(unserved, margin) + 1) == [4, 3, 2, 1, 5]  # equal samples in the order of their numbers
    one, ranked, *_ = ranking.choose(_failing(), {}, _settings(outagePick="middle", outageSamples=1, loleSamples=5))
    assert ranked == 5 and one == [{"sample": 2, "rank": 3, "unservedMwh": pytest.approx(20 * 8760 / 4), "marginMw": pytest.approx(-20), "shortHours": pytest.approx(8760 / 4)}]


def test_storage_fills_the_shortfall_but_not_the_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    given = [{A: np.array([0, 0, 1, 0])}, {C: np.array([0, 0, 1, 0])}]
    monkeypatch.setattr(outages, "shares_out", lambda *_, sample, **__: given[sample - 1])
    battery = {"name": "s", "bus": "b", "carrier": "battery", "p_nom": 50.0, "max_hours": 4.0, "state_of_charge_initial": 200.0}
    unserved, margin, *_ = ranking.measure(_failing(storage_units=[battery]), {}, _settings(), 2)
    assert list(unserved) == [0, 0] and margin == pytest.approx([-20, -40])
    assert list(ranking.order(unserved, margin)) == [1, 0]


def test_the_places_of_each_rule() -> None:
    assert ranking.places("middle", 200, 1, 42) == [100]
    assert ranking.places("middle", 12, 4, 42) == [2, 5, 8, 11]
    assert ranking.places("middle", 4, 4, 42) == ranking.places("groups", 4, 4, 42) == [1, 2, 3, 4]
    got = ranking.places("groups", 200, 10, 42)
    assert [(r - 1) // 20 for r in got] == list(range(10)) and got == ranking.places("groups", 200, 10, 42) != ranking.places("groups", 200, 10, 43)
    # Every place is drawn equally often, which is what makes the mean fair: 2,000 seeds, 5 places, 400 +- 18 each.
    counts = np.bincount([ranking.places("groups", 10, 2, seed)[1] - 6 for seed in range(2000)], minlength=5)
    assert counts == pytest.approx([400] * 5, abs=75)


def test_first_is_the_first_samples_without_a_ranking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ranking, "measure", lambda *_: pytest.fail("ranked"))
    picked, ranked, *_ = ranking.choose(_failing(), {}, _settings(outageSamples=3, loleSamples=1))
    assert [p["sample"] for p in picked] == [1, 2, 3] and ranked == 0 and {p["rank"] for p in picked} == {None}


def test_groups_stay_equal_and_too_few_samples_are_refused() -> None:
    picked, ranked, *_ = ranking.choose(_failing(24), {}, _settings(outagePick="groups", outageSamples=3, loleSamples=11))
    assert ranked == 9 and len({p["sample"] for p in picked}) == 3 and max(p["sample"] for p in picked) <= 9
    with pytest.raises(HTTPException, match="Raise loleSamples"):
        ranking.check(_settings(outagePick="middle", outageSamples=3, loleSamples=2))


def test_the_ranked_shares_are_the_events_that_st_gets() -> None:
    times = pd.date_range("2030-01-01", periods=24, freq="h")
    units = [outages.Unit("generators", "a", 0.4, 4.0, 3), outages.Unit("links", "a", 0.4, 4.0), outages.Unit("generators", "sure", 0.0, 10.0)]
    shares = outages.shares_out(units, times, seed=5, sample=7)
    from_events = {key: np.zeros(24) for key in shares}
    for r in outages.draw(units, times, seed=5, sample=7):
        from_events[r["component"], r["name"]] += r["share_out"] * ((times >= r["start"]) & (times < r["end"]))
    assert set(shares) == {("generators", "a"), ("links", "a")}
    for key, share in shares.items():
        assert share.any() and share == pytest.approx(from_events[key])


def test_a_chain_solves_the_samples_that_were_ranked(store: Path) -> None:  # noqa: F811
    """24 hours in two windows. Diesel never fails, so every sample has a solution."""
    chain = {**STEP4, "outages": "samples", "outageSeed": 5, "outageSamples": 2, "loleSamples": 9, "outagePick": "middle"}
    model = with_outages(_windows(limit=True), 0.1, 10)
    model["generators"][1]["forced_outage_rate"] = 0
    signal, outcome = _work(store, model, chainSettings=chain)
    assert signal == "ok", outcome
    name = outcome["runName"]
    seen = report.compare(name, settings.to_settings({}))
    drawn = seen["outages"]
    assert (drawn["pick"], drawn["ranked"], [s["rank"] for s in drawn["samples"]]) == ("middle", 8, [2, 6])
    assert "chosen by PASA's ranking (middle)" in seen["about"]
    # The events in the run are those of the ranked numbers, and ranking them again gives the same places.
    stored = run_store.get_run(name)
    used, numbers = settings.of_run(stored["options"]), [s["sample"] for s in drawn["samples"]]
    units, times = chain_outages.units(stored["model"]), run_times(stored["model"], stored["options"])
    def key(r):
        return (r["sample"], r["component"], r["name"], r["start"], r["end"])
    assert sorted(map(key, stored["model"][outages.SHEET])) == sorted(key(r) for k in numbers for r in outages.draw(units, times, seed=5, sample=k))
    assert [p["sample"] for p in ranking.choose(stored["model"], stored["options"], used)[0]] == numbers
    assert drawn["shown"] in numbers

    # ST again may rank another number of samples, but not without a ranking.
    again = report.compare(_solve_again(store, name, loleSamples=4, outagePick="groups"), settings.to_settings({}))["outages"]
    assert (again["pick"], again["ranked"]) == ("groups", 4)
    for change in ({"loleSamples": 4, "outagePick": "first"}, {"loleSamples": 1}):
        with pytest.raises(HTTPException):
            report.st_again(name, None, change)
