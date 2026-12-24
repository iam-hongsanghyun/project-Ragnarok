"""The price outlook in the clock: LT takes it where neither simulated days nor the user give a price, and the check names what is missing.

One bus: coal at 30 and gas at 70, a day with a peak that needs gas and a day without one. Over 100 and 265 days the mean price is
(100 (12 x 30 + 12 x 70) + 265 (24 x 30)) / (365 x 24) = 310,800 / 8,760; over the peak day alone it is 50. Both projects take a year to build.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from backend.market.market.companies import project_finance
from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.settings import STAGES
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests.market.structure.test_market_price_outlook import DAYS, small

VALUES = "RAGNAROK_SimOutlookValues"
MEAN, PEAK = 310800 / 8760, 50.0
#: Days of ST: both, as many as they stand for. The outlook looks at the peak day alone, so the two sources give different prices.
PERIODS = [{"from": "01-01", "to": "01-01", "weight": 100}, {"from": "01-02", "to": "01-02", "weight": 265}]
PEAK_DAY = [{"from": "01-01", "to": "01-01", "weight": 365}]


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))


def _tables(**more: list[Row]) -> Tables:
    """The small case as a project: its fleet is that of the sheets, and nobody decides anything."""
    out = {k: v for k, v in small().items() if k != "state_assets"} | {"RAGNAROK_Sim_decisions": []}
    out["RAGNAROK_SimMarket"].append({"name": "buyer", "value": "Town"})
    return out | more


def _settings(*stages: str, **more: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"fromYear": 2031, "toYear": 2032, "seriesYear": 2031, "seed": 1, "actors": "table", "stages": {s: "simulate" if s in stages else "off" for s in STAGES}}
    return out | ({"days": "periods", "periods": PERIODS} if "ST" in stages else {}) | more


def _run(tables: Tables, settings: dict[str, Any], watch: Callable[..., Any] | None = None) -> tuple[dict[tuple[int, str], Row], dict[int, list[str]], Simulation]:
    """The finance of every project by year, the remarks of each LT step, and the run."""
    parts = resolve(tables, "table", [s for s, way in settings["stages"].items() if way != "off"])
    if watch is not None and parts.finance is not None:
        parts = replace(parts, finance=watch(parts.finance))
    store = RunStore.create(f"r{len(list(RunStore.folder().glob('*.db')))}", tables, {"title": "r", "session": "t", "settings": settings, "steps": 0})
    sim, notes = Simulation(tables, settings, parts, "r", history=store.history), {}
    while not sim.finished:
        before = sim.state
        done = sim.advance()
        store.save(done, before, sim.state, 0.0)
        if done.entry.stage == "LT":
            notes[done.entry.year] = [n for n in done.notes if n.startswith("price outlook")]
    return {(r["time"], r["project"]): r for r in store.page("project_finance", 0, 100)["rows"]}, notes, sim


def test_lt_alone_expects_the_prices_of_the_outlook() -> None:
    tables, settings = _tables(), _settings("LT")
    rows, notes, _ = _run(tables, settings)
    assert {k: r["expected_price"] for k, r in rows.items()} == {(y, p): pytest.approx(MEAN) for y in (2031, 2032) for p in ("sun", "atom")}
    assert "prices are those of 2032" in notes[2031][0] and "prices are those of 2033" in notes[2032][0]
    said = check_inputs(tables, settings)
    assert said["problems"] == [] and not any("no expected price" in n for n in said["notes"])


def test_in_a_loop_the_first_year_has_the_outlook_and_the_second_the_simulated_days() -> None:
    tables, settings = _tables(**{DAYS: PEAK_DAY}), _settings("LT", "ST")
    assert check_inputs(tables, settings)["problems"] == []
    rows, notes, _ = _run(tables, settings)
    assert {y: rows[y, "sun"]["expected_price"] for y in (2031, 2032)} == pytest.approx({2031: PEAK, 2032: MEAN})
    assert notes[2031] and notes[2032] == []
    # With once no day has run when LT decides, so both years have the outlook.
    rows, notes, _ = _run(tables, _settings("LT", "ST", order="once"))
    assert {y: rows[y, "sun"]["expected_price"] for y in (2031, 2032)} == pytest.approx({2031: PEAK, 2032: PEAK})
    assert notes[2031] and notes[2032]


@pytest.mark.parametrize("stages", [("LT",), ("LT", "ST")])
def test_prices_the_user_states_go_first_and_change_nothing(stages: tuple[str, ...]) -> None:
    """The same run with and without days for an outlook. No day is dispatched for it."""
    stated = [{"applies_to": "all", "year": y, "price": 42} for y in (2030, 2031)]
    got = [_run(_tables(**{DAYS: days, VALUES: stated}), _settings(*stages)) for days in ([], PEAK_DAY)]
    assert got[0][0] == got[1][0] and got[0][0][2031, "sun"]["expected_price"] == pytest.approx(42) and got[0][2].state == got[1][2].state
    assert all(n == [] for _, notes, _ in got for n in notes.values())


def test_each_project_has_its_own_source() -> None:
    """A stated price for one project: the other takes the outlook in the same step."""
    rows, _, _ = _run(_tables(**{VALUES: [{"applies_to": "sun", "year": 2030, "price": 42}]}), _settings("LT", toYear=2031))
    assert {p: rows[2031, p]["expected_price"] for p in ("sun", "atom")} == pytest.approx({"sun": 42, "atom": MEAN})


def test_a_project_that_looks_at_more_years_takes_simulated_ones_only_when_it_has_all() -> None:
    """Three years back: in 2032 one is simulated and two are neither simulated nor stated, so the whole outlook counts; with those two stated it does not."""
    outlooks = [{"applies_to": "all", "price": "mean_years", "years": 3, "sells": "available", "curtailment": "ignored", "building": "ignored"}]
    more = {DAYS: PEAK_DAY, "RAGNAROK_SimOutlooks": outlooks}
    rows, _, _ = _run(_tables(**more), _settings("LT", "ST"))
    assert rows[2032, "sun"]["expected_price"] == pytest.approx(PEAK)
    stated = [{"applies_to": "all", "year": y, "price": 20} for y in (2028, 2029, 2030)]
    rows, _, _ = _run(_tables(**more, **{VALUES: stated}), _settings("LT", "ST"))
    assert rows[2031, "sun"]["expected_price"] == pytest.approx(20) and rows[2032, "sun"]["expected_price"] == pytest.approx((MEAN + 20 + 20) / 3)


def test_the_outlook_is_worked_out_once_for_both_calls_of_finance() -> None:
    calls: list[list[int]] = []

    def watch(finance: Callable[..., Any]) -> Callable[..., Any]:
        def run(tables: Tables, step: Row) -> Tables:
            calls.append(sorted({int(r["snapshot"][:4]) for r in tables["prices"]}))
            return finance(tables, step)
        return run

    _run(_tables(), _settings("LT", toYear=2031), watch)
    assert calls == [[2032], [2032]]


def test_a_plant_that_waits_to_be_built_has_its_loan_sized_at_the_outlook() -> None:
    """Without LT nobody decides, and the project is complete; the price is asked for all the same."""
    waits = [*small()["state_assets"], {"asset": "sun", "component": "generators", "actor": "New", "status": "waiting", "mw": 10, "decided_year": 2030}]
    tables = _tables(RAGNAROK_Sim_state_assets=waits)
    tables["RAGNAROK_SimFinance"][0] |= {"max_debt_share": 0.5}
    tables["RAGNAROK_SimProjects"] = [p | {"debt_energy": 1} for p in tables["RAGNAROK_SimProjects"]]
    settings = _settings("ST")
    assert check_inputs(tables, settings)["problems"] == []
    _, _, sim = _run(tables, settings)
    assert [(loan["asset"], loan["balance"] > 0) for loan in sim.state["tables"]["state_loans"]] == [("sun", True)]
    [problem] = [p for p in check_inputs(tables | {DAYS: []}, settings)["problems"] if "no row for sun" in p]
    assert VALUES in problem and DAYS in problem
    with pytest.raises(ExchangeError, match=f"no row for sun in 2030.*{DAYS}"):
        _run(tables | {DAYS: []}, settings)


def test_the_check_names_both_ways_to_have_a_price() -> None:
    bare = _tables(**{DAYS: []})
    loop = check_inputs(bare, _settings("LT", "ST"))["problems"]
    assert len(loop) == 2 and all(VALUES in p and DAYS in p for p in loop)
    alone = check_inputs(bare, _settings("LT"))
    assert alone["problems"] == [] and any(VALUES in n and DAYS in n and "no expected price" in n for n in alone["notes"])
    # Days that cannot be used are named, but only when a project needs them.
    wrong = _tables(**{DAYS: [{"from": "01-01", "to": "01-09", "weight": 1}]})
    for stages in (("LT",), ("LT", "ST")):
        assert any(DAYS in p for p in check_inputs(wrong, _settings(*stages))["problems"])
    stated = {VALUES: [{"applies_to": "all", "year": y, "price": 42} for y in (2030, 2031)]}
    assert check_inputs(wrong | stated, _settings("LT"))["problems"] == []
    # A project whose price is to be stated cannot take the outlook.
    own = _tables(RAGNAROK_SimOutlooks=[{"applies_to": "all", "price": "stated", "sells": "available", "curtailment": "ignored", "building": "ignored"}])
    said = check_inputs(own, _settings("LT", "ST"))["problems"]
    assert len(said) == 2 and all("in 2032" in p and DAYS not in p for p in said)


def test_the_finance_of_one_project_still_reads_the_outlook_beside_no_other_price() -> None:
    from backend.market.structure.stages.market_price_outlook import outlook
    from backend.tests.market.structure.test_market_price_outlook import step

    tables = small()
    now = tables | outlook(tables, step(2031))
    assert project_finance.describe(now, "sun", 2031, "")["outlook"]["years"] == [2032]
    now[VALUES] = [{"applies_to": "all", "year": 2030, "price": 42}]
    assert project_finance.describe(now, "sun", 2031, "")["outlook"]["years"] == [2030]
