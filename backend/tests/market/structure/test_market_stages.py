"""Any combination of LT, PASA, MT and ST: what each leaves, what stands in the place of one that is off, and that all four are the run as it was.

Finance, PASA and ledger are the real parts. Actors and dispatch are stand-ins, except where a stated outage has to reach the real dispatch.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Iterable
from contextlib import closing
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.app.project_settings import mago_gate
from backend.market.market.companies import market_ledger, project_finance
from backend.market.market.companies.market_ledger.routes import read_statement
from backend.market.structure.stages import market_pasa
from backend.market.structure.stages.market_baseline.compare import compare
from backend.market.structure.stages.market_baseline.results import Stored
from backend.market.structure.stages.market_clock.calendar import END, OPEN, plan, step_row
from backend.market.structure.stages.market_clock.files import RunError
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts, resolve
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.market.structure.stages.market_clock.settings import (
    STAGES,
    SettingsError,
    changed,
    choices,
    clean,
    missing,
    running,
)
from backend.market.structure.stages.market_clock.store import RunStore
from backend.market.structure.stages.market_game.day import from_opening
from backend.paths import BACKEND_DIR
from backend.tests._market_example import actors, dispatch, sheets

ANY = [c for n in range(1, 5) for c in combinations(STAGES, n)]
BASE = {"fromYear": 2030, "toYear": 2031, "seriesYear": 2030}


def _decide(tables: Tables, step: Row) -> Tables:
    """One decision per stage: a wind farm in the first year, an outage in every month, and the demand of the example."""
    year = str(step["start"])[:4]
    if step["stage"] == "LT":
        rows = [("Entrant", "build", "wind_n", 50, None)] if year == "2030" else []
    elif step["stage"] == "MT":
        rows = [("GenA", "outage", "gas2", 100, str(step["start"])[:7])]
    else:
        return actors(tables, step)
    return {"decisions": [{"step": step["step"], "actor": a, "kind": k, "subject": s, "quantity": q, "unit": "MW", "time": t} for a, k, s, q, t in rows]}


PARTS = Parts(_decide, dispatch, market_ledger.run, project_finance.run, market_pasa.run)


def _ways(simulated: Iterable[str], other: str = "off") -> dict[str, str]:
    return {s: "simulate" if s in simulated else other for s in STAGES}


def _settings(stages: tuple[str, ...], **more: Any) -> dict[str, Any]:
    """Only what these stages are asked for."""
    out: dict[str, Any] = {**BASE, "stages": _ways(stages)}
    out |= {"days": "all"} if "ST" in stages else {}
    return out | ({"seed": 7, "actors": "table"} if set(stages) - {"PASA"} else {}) | more


def _run(stages: tuple[str, ...], tables: Tables | None = None, parts: Parts = PARTS, name: str = "r", **more: Any) -> tuple[RunStore, list[Done], Simulation]:
    tables, settings = tables or sheets("zonal"), _settings(stages, **more)
    store = RunStore.create(name, tables, {"title": name, "session": "t", "settings": settings, "steps": 0})
    sim, done = Simulation(tables, settings, parts, name, history=store.history), []
    while not sim.finished:
        before = sim.state
        done.append(sim.advance())
        store.save(done[-1], before, sim.state, 0.0)
    return store, done, sim


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_a_project_without_the_setting_runs_as_before_there_were_switches(rule: str) -> None:
    """The fixture was written by the code before the stages could be switched."""
    want = json.loads((BACKEND_DIR / "tests" / "fixtures/market_all_stages.json").read_text(encoding="utf-8"))[rule]
    for more in ({}, {"stages": _ways(STAGES)}, {"stages": {"ST": "simulate"}}):
        settings = clean({**BASE, "days": "all", "seed": 7, "actors": "table", **more})
        sim, got = Simulation(sheets(rule), settings, Parts(actors, dispatch, market_ledger.run), f"stand_{rule}"), []
        while not sim.finished:
            d = sim.advance()
            assert not any(v for k, v in vars(d.entry).items() if k not in want["steps"][0]["entry"])  # what the later settings add
            got.append({"entry": {k: vars(d.entry)[k] for k in want["steps"][0]["entry"]}, "notes": d.notes, "info": d.info, **{k: d.results.get(k, []) for k in ("decisions", "prices", "ledger")}})
        assert json.loads(json.dumps(got)) == want["steps"]
        assert sim.state["tables"]["state_accounts"] == want["accounts"]
        assert "stages" not in step_row(sim.plan[0], "r", settings)


def test_the_setting_asks_only_for_what_its_stages_need() -> None:
    assert running({}) == STAGES and len(missing({})) == 5
    assert clean({"stages": {"ST": "off", "LT": "optimise", "MT": None}}) == {"stages": {"LT": "optimise", "ST": "off"}} and clean({"stages": None}) == {}
    years = {"fromYear": 2030, "toYear": 2031}

    def asks(*stages: str, **more: Any) -> list[str]:
        return [m.split()[0] for m in missing({**years, "stages": _ways(stages), **more})]

    assert (asks("PASA"), asks("LT", "MT"), asks("ST")) == ([], ["seed", "actors"], ["days", "seed", "actors"])
    assert asks("LT", seed=1, actors="x", days="periods") == []
    assert "every stage is off" in missing({**years, "stages": _ways(())})[0]
    for wrong in ("LT", ["LT"], {"XX": "off"}, {"LT": "on"}, {"LT": True}):
        with pytest.raises(SettingsError, match="stages"):
            clean({"stages": wrong})


def test_an_optimised_stage_runs_and_asks_for_nobody() -> None:
    settings = clean(_settings(("PASA", "ST")) | {"stages": {"LT": "optimise", "MT": "off"}})
    assert choices(settings) == {"LT": "optimise", "PASA": "simulate", "MT": "off", "ST": "simulate"} and running(settings) == ("LT", "PASA", "ST")
    found = check_inputs(sheets("zonal"), settings)
    assert found["optimised"] == ["LT"] and any("RAGNAROK_SimBaseline" in p for p in found["problems"])  # what the solve needs, not that it is refused
    assert missing({**BASE, "days": "all", "stages": _ways((), "optimise")}) == []
    step = step_row(plan(sheets("zonal"), settings)[0], "r", settings)
    assert step["optimised"] == "LT" and "optimised" not in step_row(plan(sheets("zonal"), settings)[0], "r", _settings(("LT",)))


def test_a_change_of_one_stage_leaves_the_others() -> None:
    now = changed({"seed": 7, "stages": {"LT": "off"}}, {"stages": {"ST": "off"}})
    assert now == {"seed": 7, "stages": {"LT": "off", "ST": "off"}}
    assert changed(now, {"stages": {"LT": None}}) == {"seed": 7, "stages": {"ST": "off"}} and changed(now, {"stages": None}) == {"seed": 7}


def test_a_day_has_the_same_number_whichever_other_stages_run() -> None:
    def days(stages: tuple[str, ...]) -> list[tuple[int, str]]:
        return [(e.number, e.start) for e in plan(sheets(), _settings(stages)) if e.stage == "ST"]

    want = days(STAGES)
    assert want and all(days(c) == want for c in ANY if "ST" in c)
    assert [e.stage for e in plan(sheets(), _settings(("PASA",)))] == [OPEN, "PASA", END] * 2


@pytest.mark.parametrize("stages", ANY, ids="-".join)
def test_every_combination_finishes_and_leaves_the_results_of_its_stages_only(stages: tuple[str, ...]) -> None:
    checked = check_inputs(sheets("zonal"), _settings(stages))
    assert checked["problems"] == [] and checked["stages"] == list(stages)
    store, done, _ = _run(stages)
    count = {t: store.page(t, 0, 1)["total"] for t in ("project_finance", "fleet", "pasa", "dispatch", "prices", "demand", "decisions", "seen")}
    assert {t for t in ("project_finance", "fleet") if count[t]} == ({"project_finance", "fleet"} if "LT" in stages else set())
    assert bool(count["pasa"]) == ("PASA" in stages)
    assert {t for t in ("dispatch", "prices", "demand") if count[t]} == ({"dispatch", "prices", "demand"} if "ST" in stages else set())
    kinds = {r["kind"] for r in store.page("decisions", 0, 1000)["rows"]}
    assert kinds == {k for k, s in (("build", "LT"), ("outage", "MT"), ("demand", "ST")) if s in stages}
    assert {s["stage"] for s in store.steps()} - {OPEN, END} == set(stages) - ({"PASA"} if {"LT", "MT"} & set(stages) else set())
    paid = {r["reason"] for r in store.page("ledger", 0, 10000)["rows"]}
    assert ("sale" in paid or "energy" in paid or len(paid) > 3) == ("ST" in stages), paid
    if not {"LT", "ST"} & set(stages):
        assert paid == set()
    assert store.stages() == stages and [d.entry.year for d in done if d.entry.stage == END] == [2030, 2031]


def test_later_stages_use_what_the_earlier_ones_decided_or_the_model_states() -> None:
    """gas2 is out where MT runs; wind_n, decided by LT in 2030, runs from 2031 and only where LT runs."""
    ran = {}
    for stages in (("LT", "ST"), ("PASA", "ST"), ("ST",), ("MT", "ST")):
        tables = sheets("zonal")
        tables["RAGNAROK_SimProjects"][0]["lead_years"] = 1
        store, _, sim = _run(stages, tables, name="-".join(stages))
        rows = store.page("dispatch", 0, 1000)["rows"]
        ran[stages] = {(r["snapshot"][:4], r["asset"]): r["available_mw"] for r in rows}
        assert {a["asset"] for a in sim.state["tables"]["state_assets"]} >= ({"wind_n"} if "LT" in stages else set())
    assert ("2031", "wind_n") in ran["LT", "ST"] and ("2030", "wind_n") not in ran["LT", "ST"]
    assert not any(asset == "wind_n" for s in (("PASA", "ST"), ("ST",)) for _, asset in ran[s])
    assert ran["PASA", "ST"] == ran["ST",]
    assert ran["MT", "ST"]["2030", "gas2"] == 0 and ran["ST",]["2030", "gas2"] == 100


def test_pasa_by_itself_looks_at_every_year_and_does_not_count_what_is_out_by_the_schedule() -> None:
    """Without coal 300 MW are left in S for its 210 MW, and the line brings 60 of the 90 that remain to the 100 MW of N, or less where S needs them."""
    whole, _, _ = _run(("PASA",), name="whole")
    assert {(r["time"], r["value"]) for r in whole.page("pasa", 0, 100)["rows"]} == {("2030-01", 0), ("2031-01", 0)}
    tables = sheets("zonal", RAGNAROK_MaintenanceSchedule=[{"component": "generators", "name": "coal", "start": "2031-01-01", "end": "2031-01-01"}])
    store, done, _ = _run(("PASA",), tables)
    rows = store.page("pasa", 0, 100)["rows"]
    assert {r["time"] for r in rows if r["value"] > 0} == {"2031-01"} and {r["asked"] for r in rows} == {1}
    assert any(n.startswith("PASA: N is") and "2031-01-01" in n for d in done for n in d.notes)
    note = next(n for n in check_inputs(tables, _settings(("PASA",)))["notes"] if n.startswith("MT does not run"))
    assert "0 in 2030, 1 in 2031" in note


def test_a_stated_outage_reaches_the_day_and_pasa_when_no_mt_decides_it() -> None:
    """The real dispatch: coal is out on the first day by RAGNAROK_MaintenanceSchedule and back on the second."""
    tables = sheets("zonal", RAGNAROK_MaintenanceSchedule=[{"component": "generators", "name": "coal", "start": "2030-01-01", "end": "2030-01-01", "share_out": 0.5}])
    tables["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    store, _, _ = _run(("PASA", "ST"), tables, replace(resolve(tables, "table"), actors=_decide), toYear=2030)
    coal = store.page("dispatch", 0, 100, {"asset": "coal"})["rows"]
    assert {r["snapshot"][:10]: r["available_mw"] for r in coal} == {"2030-01-01": 150, "2030-01-02": 300}


def _being_built() -> Tables:
    """wind_n comes into service in 2031, gas2 retires in 2031, and a loan of coal is paid back until 2031."""
    plant = {"component": "generators", "status": "running"}
    return sheets(
        "zonal",
        RAGNAROK_Sim_state_assets=[
            {"asset": "coal", "actor": "GenA", "mw": 300, **plant}, {"asset": "gas1", "actor": "GenB", "mw": 200, **plant},
            {"asset": "gas2", "actor": "GenA", "mw": 100, "retire_year": 2031, **plant},
            {"asset": "wind_n", "actor": "Entrant", "mw": 50, "component": "generators", "status": "building", "decided_year": 2029, "online_year": 2031, "project": "wind_n"}],
        RAGNAROK_Sim_state_loans=[{"loan": "old", "borrower": "GenA", "lender": "outside", "asset": "coal", "balance": 1000, "rate": 0.1, "end_year": 2031}],
    )


@pytest.mark.parametrize("stages", [c for c in ANY if "LT" not in c], ids="-".join)
def test_what_is_due_is_carried_out_without_lt(stages: tuple[str, ...]) -> None:
    store, done, sim = _run(stages, _being_built(), parts=replace(PARTS, actors=lambda t, s: {"decisions": []}))
    status = {a["asset"]: a["status"] for a in sim.state["tables"]["state_assets"]}
    assert status == {"coal": "running", "gas1": "running", "gas2": "retired", "wind_n": "running"}
    said = [n for d in done for n in d.notes]
    assert any("2031: wind_n (Entrant, 50 MW) came into service" in n for n in said) and any("2031: gas2 (GenA, 100 MW) was retired" in n for n in said)
    # An annuity of 1000 at 10 % over two years is 576.19: 100 of interest, then 52.38 on the 523.81 that are left.
    assert sim.state["tables"]["state_loans"][0]["balance"] == pytest.approx(1000 - 476.190476)
    if "ST" in stages:
        paid = {(r["time"], r["reason"]): r["amount"] for r in store.page("ledger", 0, 1000, {"subject": "old"})["rows"]}
        assert paid == pytest.approx({("2030", "interest"): 100, ("2030", "principal"): 476.190476, ("2031", "interest"): 52.380952, ("2031", "principal"): 523.809524})
        assert {r["snapshot"][:4] for r in store.page("dispatch", 0, 1000, {"asset": "wind_n"})["rows"]} == {"2031"}
        assert {r["snapshot"][:4] for r in store.page("dispatch", 0, 1000, {"asset": "gas2"})["rows"]} == {"2030"}
    if "PASA" in stages and "MT" not in stages:
        assert store.page("pasa", 0, 100)["total"] == 4
    note = next(n for n in check_inputs(_being_built(), _settings(stages))["notes"] if n.startswith("LT does not run"))
    assert "gas2 retires in 2031" in note and "wind_n comes into service in 2031" in note


def test_a_run_without_lt_goes_on_from_its_middle_to_the_same_rows() -> None:
    whole, _, end = _run(("PASA", "ST"), _being_built(), name="whole")
    settings, tables = _settings(("PASA", "ST")), _being_built()
    for stop in range(1, len(end.plan)):
        store = RunStore.create(f"p{stop}", tables, {"title": "p", "session": "t", "settings": settings, "steps": 0})
        sim = Simulation(tables, settings, PARTS, "whole", history=store.history)
        while not sim.finished:
            if sim.state["next"] == stop:  # the process is gone; only what is stored is left
                sim = Simulation(store.sheets(), store.meta()["settings"], PARTS, "whole", store.state(), store.history)
            before = sim.state
            store.save(sim.advance(), before, sim.state, 0.0)
        assert store.state() == whole.state()
        assert all(store.page(t, 0, 1000)["rows"] == whole.page(t, 0, 1000)["rows"] for t in ("pasa", "dispatch", "prices", "ledger", "decisions"))


def test_lt_alone_gives_wacc_and_needed_price_and_says_that_no_price_is_expected() -> None:
    """The first year has a stated price of the year before; the second has none, because ST does not run."""
    store, done, sim = _run(("LT",))
    rows = {(r["time"], r["project"]): r for r in store.page("project_finance", 0, 100)["rows"]}
    first, second = rows[2030, "wind_s"], rows[2031, "wind_s"]
    assert first["expected_price"] > 0 and second["expected_price"] is None
    assert second["wacc_after_tax"] == pytest.approx(0.05) and second["needed_price"] == pytest.approx(first["needed_price"])  # own money at 5 %, no tax, no inflation
    assert any(n.startswith("2031: no expected price is available for wind_s (Entrant)") for d in done for n in d.notes)
    assert {(r["time"], r["asset"]): r["status"] for r in store.page("fleet", 0, 100)["rows"] if r["asset"] == "wind_n"} == {(2030, "wind_n"): "building", (2031, "wind_n"): "building"}
    checked = check_inputs(sheets("zonal"), _settings(("LT",)))
    assert checked["problems"] == [] and any("no expected price is available" in n and "2031: wind_n in 2030, wind_s in 2030" in n for n in checked["notes"])
    # Nobody works out an income, so the balances stay and the statement says why there is none.
    assert sim.state["tables"]["state_accounts"] == sheets("zonal")["RAGNAROK_Sim_state_accounts"]
    said = read_statement("r")
    assert "ST did not run" in said["note"] and all(a["closing"] == {"cash": None, "debt": None} for a in said["actors"])


def test_lt_alone_shows_the_loans_of_each_year_and_books_only_what_does_not_need_an_income() -> None:
    store, _, _ = _run(("LT",), _being_built(), parts=replace(PARTS, actors=lambda t, s: {"decisions": []}))
    loans = {r["time"]: r for r in store.page("loans", 0, 10)["rows"]}
    assert [loans[y]["balance"] for y in (2030, 2031)] == pytest.approx([1000, 523.809524])
    assert [loans[y]["interest"] for y in (2030, 2031)] == pytest.approx([100, 52.380952]) and loans[2030]["drawn"] in (None, 0)
    fleet = {(r["time"], r["asset"]): r["status"] for r in store.page("fleet", 0, 100)["rows"]}
    assert (fleet[2030, "wind_n"], fleet[2031, "wind_n"], fleet[2030, "gas2"], fleet[2031, "gas2"]) == ("building", "running", "running", "retired")
    paid = {r["reason"] for r in store.page("ledger", 0, 1000)["rows"]}
    assert {"interest", "principal"} <= paid and not paid & {"energy", "tariff", "sale"}
    # gas2 closes in 2031, the year stated with the fleet: a row of its own, an entry of the ledger, and a line of the statement of that year only.
    gone = store.page("retirements", 0, 10)["rows"]
    assert [(r["time"], r["asset"], r["actor"], r["mw"], r["rule"]) for r in gone] == [(2031, "gas2", "GenA", 100, "stated")]
    entry = store.page("ledger", 0, 10, {"reason": "retirement_stated"})["rows"]
    assert [(r["time"], r["subject"], r["amount"], r["quantity"]) for r in entry] == [("2031", "gas2", 0, gone[0]["fixed_cost_ends"])]
    assert [r["asset"] for r in read_statement("r", 2031, "GenA")["retired"]] == ["gas2"] and not read_statement("r", 2031, "GenB")["retired"]
    assert not read_statement("r", 2030)["retired"] and "retirement_stated" not in read_statement("r", 2031)["actors"][0]["paid"]


def _expects(price: float, asked: list[int]) -> Any:
    """A price outlook of one price. ``asked`` keeps the year of each decision it was asked for."""
    def outlook(tables: Tables, step: Row, years: Collection[int]) -> tuple[Tables, list[str]]:
        asked.append(int(str(step["start"])[:4]))
        days = [f"{y}-01-01 00:00" for y in years]
        return {"prices": [{"name": "zone", "place": b, "snapshot": t, "value": price} for t in days for b in "NS"], "dispatch": [],
                "step": [{"step": 0, "stage": "ST", "start": t, "end": t, "weight": 1} for t in days]}, [f"prices of {', '.join(map(str, years))}"]
    return outlook


def test_an_outlook_serves_the_years_that_st_did_not_and_nobody_stated() -> None:
    asked: list[int] = []
    store, done, _ = _run(("LT",), parts=replace(PARTS, outlook=_expects(77.0, asked)))
    price = {(r["time"], r["project"]): r["expected_price"] for r in store.page("project_finance", 0, 100)["rows"]}
    assert asked == [2031]  # 2029 is stated, so nobody asks for it in 2030; both calls of the finance part use one answer
    assert "prices of 2033" in next(d.notes for d in done if d.entry.stage == "LT" and d.entry.year == 2031)
    assert price[2031, "wind_s"] == pytest.approx(77) and price[2030, "wind_s"] != pytest.approx(77)
    assert not any("no expected price" in n for d in done for n in d.notes)

    asked.clear()
    with_days, _, _ = _run(("LT", "ST"), name="days", parts=replace(PARTS, outlook=_expects(77.0, asked)))
    plain, _, _ = _run(("LT", "ST"), name="plain")
    assert asked == [] and with_days.page("project_finance", 0, 100)["rows"] == plain.page("project_finance", 0, 100)["rows"]

    tables = sheets("zonal", RAGNAROK_SimOutlookValues=[])  # now the year before the run has no price either, and ST runs from the first year on
    begun, _, _ = _run(("LT", "ST"), tables, name="begun", parts=replace(PARTS, outlook=_expects(77.0, asked)))
    price = {(r["time"], r["project"]): r["expected_price"] for r in begun.page("project_finance", 0, 100)["rows"]}
    assert asked == [2030] and price[2030, "wind_s"] == pytest.approx(77) and price[2031, "wind_s"] != pytest.approx(77)


def test_a_loan_without_an_expected_price_names_the_row_that_is_missing() -> None:
    tables = sheets("zonal", RAGNAROK_SimOutlookValues=[])
    tables["RAGNAROK_SimFinance"][0]["max_debt_share"] = 0.5
    tables["RAGNAROK_SimProjects"] = [p | {"debt_energy": 1} for p in tables["RAGNAROK_SimProjects"]]
    with pytest.raises(ExchangeError, match=r"LT 2030.*its loan is sized at the expected price. RAGNAROK_SimOutlookValues: no row for wind_n in 2029"):
        _run(("LT",), tables)
    waiting = _being_built() | {"RAGNAROK_SimFinance": tables["RAGNAROK_SimFinance"], "RAGNAROK_SimProjects": tables["RAGNAROK_SimProjects"], "RAGNAROK_SimOutlookValues": []}
    waiting["RAGNAROK_Sim_state_assets"][3] |= {"status": "waiting", "online_year": None}
    assert any("RAGNAROK_SimOutlookValues: no row for wind_n in 2029" in p for p in check_inputs(waiting, _settings(("ST",)))["problems"])


def test_what_needs_st_says_so() -> None:
    with pytest.raises(ExchangeError, match="one day of ST, and ST is not simulated"):
        from_opening(sheets(), _settings(("LT", "MT")), "2030-01-01")
    store, _, _ = _run(("LT",), name="no_days")
    with pytest.raises(RunError, match="ran without ST"):
        store.state_before("2030-01-01")
    _run(("LT", "ST"), name="days")
    with pytest.raises(ExchangeError, match=r"needs runs with ST. Without ST: no_days \(LT\)"):
        compare({"actors": Stored("no_days"), "yearly": Stored("days")})


def test_missing_inputs_are_named_with_the_stage_that_needs_them() -> None:
    tables = sheets("zonal")
    for name in ("RAGNAROK_SimActors", "RAGNAROK_SimMarket"):
        del tables[name]
    assert check_inputs(tables, _settings(("PASA",)))["problems"] == []
    assert any(p == "RAGNAROK_SimMarket: the sheet has no rows (ST needs it)" for p in check_inputs(tables, _settings(("PASA", "ST")))["problems"])
    assert any(p.startswith("stages: every stage is off") for p in check_inputs(sheets(), BASE | {"stages": _ways(())})["problems"])


def test_a_run_of_an_earlier_version_still_opens_and_goes_on() -> None:
    """It has neither the setting nor the tables of LT."""
    tables, settings = sheets("zonal"), {k: v for k, v in _settings(STAGES).items() if k != "stages"}
    store = RunStore.create("old", tables, {"title": "old", "session": "t", "settings": settings, "steps": 0})
    with closing(sqlite3.connect(store.path)) as db, db:
        for name in ("project_finance", "fleet", "loans"):
            db.execute(f'DROP TABLE "{name}"')
    assert store.page("fleet", 0, 10)["total"] == 0 and store.stages() == STAGES
    sim = Simulation(tables, settings, PARTS, "old", history=store.history)
    store.save(sim.advance(), sim.state, sim.state, 0.0)
    assert store.page("fleet", 0, 10)["total"] == 4


@pytest.mark.skipif(not mago_gate.mago_installed()[0], reason=str(mago_gate.mago_installed()[1]))
@pytest.mark.parametrize(("stated", "built"), [([], []), (["wind_s"], ["wind_s"]), (["wind_n", "wind_s"], ["wind_n", "wind_s"])])
def test_the_pack_builds_only_what_has_an_expected_price(stated: list[str], built: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """LT alone, one year, a price of 500 stated for some projects: the others are left out and do not stop the choice."""
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    tables = sheets("zonal", RAGNAROK_SimOutlookValues=[{"applies_to": p, "year": 2029, "price": 500, "source": "test"} for p in stated])
    store, _, _ = _run(("LT",), tables, resolve(tables, "mago", ("LT",)), toYear=2030, actors="mago")
    chosen = {r["subject"] for r in store.page("decisions", 0, 100, {"kind": "build"})["rows"] if r["quantity"]}
    assert chosen <= set(built) and bool(chosen) == bool(built)
