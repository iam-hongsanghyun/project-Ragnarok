"""The two-region example with every real part: clock, power pack, PyPSA dispatch, project finance and ledger; nothing stands in.

The first year is compared with the hand answers of ``docs/market-exchange/two_regions.json``. Skipped without the power pack.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from backend.app.market.market_clock import pack
from backend.app.market.market_clock.inputs import check_inputs
from backend.app.market.market_clock.parts import resolve
from backend.app.market.market_clock.runner import Done, Simulation
from backend.app.market.market_clock.store import RunStore
from backend.tests._market_example import EXAMPLE, sheets

if pack.unavailable():
    pytest.skip(str(pack.unavailable()), allow_module_level=True)

LAST = 2032  # wind takes two years, so it runs in the last one


def _settings(last: int) -> dict[str, object]:
    return {"fromYear": 2030, "toYear": last, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "mago"}


def _net(done: Done) -> dict[str, float]:
    net: Counter[str] = Counter()
    for r in done.results["ledger"]:
        net[r["receiver"]] += r["amount"]
        net[r["payer"]] -= r["amount"]
    return dict(net)


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_three_years_with_every_real_part(rule: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    want, tables, settings = EXAMPLE["answers"][rule], sheets(rule), _settings(LAST)
    # Only January is simulated, so from the second year every plant would choose it for its outage, and no PASA is connected to say so.
    tables["RAGNAROK_SimRules"] = [r for r in tables["RAGNAROK_SimRules"] if r["decision"] != "outage"]
    assert check_inputs(tables, settings)["problems"] == []
    store = RunStore.create(rule, tables, {"title": rule, "session": "t", "settings": settings, "steps": 0})
    sim, done = Simulation(tables, settings, resolve(tables, "mago"), rule, history=store.history), []
    while not sim.finished:
        before = sim.state
        done.append(sim.advance())
        store.save(done[-1], before, sim.state, 0.0)

    assert {(r["kind"], r["subject"], r["quantity"]) for r in done[0].results["decisions"]} == {("build", want["build"], 50)}
    days = [d for d in done if d.results.get("dispatch")]
    assert len(days) == 2 * 3
    for number, day in enumerate(days[:2], start=1):
        price = {(r.get("place"), str(r["snapshot"])[11:13]): r["value"] for r in day.results["prices"]}
        for block, hour in (("night", "00"), ("day", "12")):
            for bus, value in want["price"][f"day{number}"][block].items():
                assert price[(bus if rule == "zonal" else None, hour)] == pytest.approx(value)
        if f"result_day{number}" in want:
            assert {k: v for k, v in _net(day).items() if abs(v) > 1e-6} == pytest.approx({k: v for k, v in want[f"result_day{number}"].items() if v})
    assert {r["place"] for r in days[1].results["decisions"] if r["subject"] == "training"} == {want["training_site"]["day2"]}
    for step in done:
        assert sum(_net(step).values() if step.results.get("ledger") else [0]) == pytest.approx(0, abs=1e-6)

    ran = [{r["asset"]: r["mw"] for r in d.results["dispatch"]} for d in days]
    assert want["build"] not in ran[3] and ran[4][want["build"]] > 0  # not before 2032


def test_the_check_says_that_the_outlook_has_no_first_price() -> None:
    problems = check_inputs(sheets("uniform", RAGNAROK_SimOutlookValues=[]), _settings(2030))["problems"]
    assert any("RAGNAROK_SimOutlookValues" in p and "2029" in p for p in problems)
