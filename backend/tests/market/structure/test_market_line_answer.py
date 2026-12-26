"""The lines in a year in which the actors decide: the plan or the least cost, the debt limit, and the way from cost to tariff to ledger. All by hand."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.market.market.companies import project_finance
from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.market.structure.stages.market_baseline.line_answer import answer, lacking
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests.market.structure.test_market_baseline import FULL, project, step, two_places
from backend.tests.market.structure.test_market_baseline_clock import full

#: What a MW of the line saves in a year: coal at 40 in the place of gas at 80.
SAVES = 40 * FULL
LOAN: Row = {"line": "all", "source": "bank", "kind": "loan", "share": 1, "rate": 0, "years": 10, "provider": "outside"}


def state(tables: Tables) -> Tables:
    return tables | {"state_assets": [{"asset": r["name"], "component": sheet, "actor": r["owner"], "status": "running", "mw": r.get("p_nom", r.get("s_nom"))}
                                      for sheet in ("generators", "lines") for r in tables[sheet]]}


def case(yearly: float, rule: str | None = "optimise", plan: float | None = None, **more: Any) -> Tables:
    """The line of 60 MW between coal and 100 MW of use, a wider MW of which costs ``yearly`` a year (0 % over 10 years)."""
    tables = two_places(yearly * 10, rate=0, life_years=10)
    tables["RAGNAROK_SimBaseline"] = [{"name": "time", "value": "all"}, {"name": "series_year", "value": 2030}, {"name": "demand", "value": "uses"}]
    tables["RAGNAROK_SimMarket"] += [{"name": "line_rule", "value": rule}] if rule else []
    tables["RAGNAROK_SimLinePlan"] = [{"line": "ns", "year": 2031, "mw": plan}] if plan else []
    return state(tables) | more


def begun(tables: Tables, year: int = 2030, decided: list[Row] | None = None) -> dict[str, float]:
    return {r["subject"]: r["quantity"] for r in answer(tables, step(year), decided or [])[0]}


def test_a_line_is_widened_when_congestion_costs_more_than_it_and_never_less_than_its_plan() -> None:
    assert begun(case(SAVES * 0.9)) == pytest.approx({"ns": 40})
    assert begun(case(SAVES * 1.1)) == {}
    assert begun(case(SAVES * 1.1, plan=15)) == pytest.approx({"ns": 15})
    assert begun(case(SAVES * 0.9, plan=15)) == pytest.approx({"ns": 40})
    assert begun(case(SAVES * 0.9, "plan", plan=15)) == {"ns": 15} == begun(case(SAVES * 0.9, None, plan=15))
    assert begun(case(SAVES * 0.9, None)) == {}


def test_what_companies_decided_is_given() -> None:
    """40 MW that run for nothing beside the use leave the line of 60 MW wide enough. The solve may not build the project itself."""
    tables = case(SAVES * 0.9, RAGNAROK_SimProjects=[project("new", bus="S", capex=1)])
    assert begun(tables) == pytest.approx({"ns": 40})
    tables["state_assets"].append({"asset": "new", "component": "generators", "actor": "E", "status": "building", "mw": 40, "decided_year": 2030, "online_year": 2031, "project": "new"})
    assert begun(tables) == {}


def test_a_line_somebody_decided_is_not_decided_twice() -> None:
    mine = [{"step": 2030, "actor": "T", "kind": "expand_line", "subject": "ns", "quantity": 5, "unit": "MW"}]
    for rule in ("plan", "optimise"):
        assert begun(case(SAVES * 0.9, rule, plan=15), decided=mine) == {}


def test_a_plan_that_is_late_begins_at_once_and_says_so() -> None:
    for rule in ("plan", "optimise"):
        rows, notes = answer(case(SAVES * 1.1, rule, plan=15), step(2031), [])
        assert [r["quantity"] for r in rows] == pytest.approx([15]) and notes == ["15 MW of ns are stated for 2031 and can come online in 2032 at the earliest"]
    tables = case(SAVES, "plan", plan=15)
    tables["RAGNAROK_SimLinePlan"][0]["year"] = 2032
    assert begun(tables) == {} and begun(tables, 2031) == {"ns": 15}


def two_lines(first: float, second: float, limit: float, **more: Any) -> Tables:
    """Coal at 40 behind ``a`` and at 60 behind ``b``, both of 20 MW and to be widened by 30 MW; gas at 80. A MW of either line costs 1000. ``T`` borrows all of it."""
    tables = case(1)
    line = tables["RAGNAROK_SimLines"][0] | {"max_mw": 30, "capex": 1000, "fixed_cost": 0}
    return state(tables | {
        "buses": [{"name": n} for n in "ABS"], "lines": [{"name": x, "bus0": x.upper(), "bus1": "S", "s_nom": 20, "x": 0.1, "owner": "T"} for x in "ab"],
        "generators": [{"name": f"g{n}", "bus": n, "carrier": "c", "owner": "G", "p_nom": 300, "marginal_cost": c} for n, c in (("A", first), ("B", second), ("S", 80))],
        "RAGNAROK_SimLines": [line | {"line": x} for x in "ab"], "RAGNAROK_SimGridFinance": [LOAN], "RAGNAROK_SimDebtLimits": [{"actor": "T", "debt_limit": limit}]} | more)


def test_the_money_goes_to_the_megawatts_that_save_most() -> None:
    assert begun(two_lines(40, 60, 1e9)) == pytest.approx({"a": 30, "b": 30})
    for first, second, better, other in ((40, 60, "a", "b"), (60, 40, "b", "a")):
        rows, notes = answer(two_lines(first, second, 40_000), step(2030), [])
        assert {r["subject"]: r["quantity"] for r in rows} == pytest.approx({better: 30, other: 10})
        assert len(notes) == 1 and notes[0].startswith(f"20 MW of {other} are not begun in 2030: with all of its lines T would owe 60000, more than its debt limit of 40000")
    owes = [{"actor": "T", "account": "debt", "value": 35_000, "rate": 0}]
    assert begun(two_lines(40, 60, 40_000, state_accounts=owes)) == pytest.approx({"a": 5})
    own = [LOAN | {"kind": "own", "source": "own", "years": None, "provider": None}]  # 25 MW from cash, 40 MW lent
    assert begun(two_lines(40, 60, 0, RAGNAROK_SimGridFinance=own, state_accounts=[{"actor": "T", "account": "cash", "value": 25_000}])) == pytest.approx({"a": 25})


def test_what_is_left_goes_to_the_plan_and_the_finance_part_takes_all_of_it() -> None:
    """``b`` is worth nothing: 20 MW of it are only planned. 30 MW of ``a`` come first; of 45,000 the plan of ``b`` does not fit, of 50,000 it does."""
    plan = [{"line": "b", "year": 2031, "mw": 20}]
    assert begun(two_lines(40, 80, 45_000, RAGNAROK_SimLinePlan=plan)) == pytest.approx({"a": 30})
    tables = two_lines(40, 80, 50_000, RAGNAROK_SimLinePlan=plan)
    assert begun(tables) == pytest.approx({"a": 30, "b": 20})
    rows, _ = answer(tables, step(2030), [])
    out = run_part("project_finance", project_finance.run, tables | {"decisions": rows, "state_loans": [], "state_loan_payments": []}, step(2030))
    assert {r["line"]: r["status"] for r in out["state_grid"]} == {"a": "added", "b": "added"} and sum(r["drawn"] for r in out["state_loan_payments"]) == pytest.approx(50_000)
    tables["RAGNAROK_SimMarket"][-1]["value"] = "plan"  # nothing is solved: the plan by its year, then by its row
    tables["RAGNAROK_SimLinePlan"] = [{"line": "a", "year": 2031, "mw": 30}, {"line": "b", "year": 2030, "mw": 25}]
    assert list(begun(tables)) == ["b", "a"]
    out = run_part("project_finance", project_finance.run, tables | {"decisions": answer(tables, step(2030), [])[0], "state_loans": [], "state_loan_payments": []}, step(2030))
    assert {r["line"]: r["status"] for r in out["state_grid"]} == {"b": "added", "a": "held"}


def test_the_check_says_which_choice_holds() -> None:
    def said(tables: Tables, solved: str | None = None) -> tuple[list[str], str]:
        problems, notes = lacking(tables, solved, ["2030-01-01"])
        return problems, " ".join(notes)

    assert "no line is widened" in said(case(1, None))[1] and "begun in time for their year (plan)" in said(case(1, None, plan=5))[1]
    assert said(case(1, "plan"))[0] == ["line_rule of RAGNAROK_SimMarket is plan, and RAGNAROK_SimLinePlan has no rows"]
    lost = said(case(1, RAGNAROK_SimBaseline=[{"name": "time", "value": "periods"}]))[0]
    assert ["'demand'" in lost[0], "RAGNAROK_SimBaselinePeriods" in lost[1]] == [True, True]
    assert "is not read" in said(case(1), "yearly")[1] and answer(case(1), step(2030), [], "yearly") == ([], [])
    assert "RAGNAROK_SimLines has no rows" in said(case(1, RAGNAROK_SimLines=[]))[0][0]
    with pytest.raises(ExchangeError, match="more than max_mw"):
        begun(case(1, "plan", plan=500))


def test_a_debt_limit_holds_back_a_plant_too_and_the_next_in_the_queue_goes() -> None:
    """10 MW of ``new`` cost 20 million of its owner's own money. With 5 million in cash E would owe 15 million; F has a project of its own."""
    def run(limit: float, cash: float) -> Tables:
        tables = two_places(1)
        tables["RAGNAROK_SimActors"].append({"actor": "F", "type": "entrant"})
        tables["RAGNAROK_SimProjects"] = [project("new", actor="E", bus="S", building_years=2), project("next", actor="F", bus="S", building_years=2)]
        tables["RAGNAROK_SimBuildLimits"] = [{"kind": "building", "applies_to": "all", "mw": 10}]
        tables["RAGNAROK_SimDebtLimits"] = [{"actor": "E", "debt_limit": limit}]
        tables["state_assets"] = state(tables)["state_assets"] + [
            {"asset": n, "component": "generators", "actor": a, "status": "waiting", "mw": 10, "decided_year": 2029, "project": n} for n, a in (("new", "E"), ("next", "F"))]
        tables["state_accounts"] = [{"actor": "E", "account": "cash", "value": cash}]
        times = [r["snapshot"] for r in tables["snapshots"]]
        prices = [{"name": "smp", "snapshot": f"2029{t[4:]}", "value": 90} for t in times]
        return run_part("project_finance", project_finance.run, tables | {"state_loans": [], "state_loan_payments": [], "prices": prices, "decisions": []}, step(2030))

    status = {a["asset"]: (a["status"], a.get("note")) for a in run(14e6, 5e6)["state_assets"]}
    assert status["next"] == ("building", None) and status["new"][0] == "waiting"
    assert status["new"][1] == "debt limit: 10 MW of new are not begun in 2030: E would owe 1.5e+07, more than its debt limit of 1.4e+07"
    status = {a["asset"]: (a["status"], a.get("note")) for a in run(16e6, 5e6)["state_assets"]}
    assert status["new"] == ("building", None) and status["next"] == ("waiting", None)


# ── the whole run ──────────────────────────────────────────────────────────────
@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))


def played(sheets: Tables, last: int, actors: str = "table") -> tuple[Simulation, list[Done]]:
    chosen = {"fromYear": 2030, "toYear": last, "days": "all", "seriesYear": 2030, "seed": 1, "actors": actors}
    store = RunStore.create(actors, sheets, {"title": "t", "session": "t", "settings": chosen, "steps": 0})
    run, done = Simulation(sheets, chosen, resolve(sheets, actors), actors, history=store.history), []
    while not run.finished:
        before = run.state
        done.append(run.advance())
        store.save(done[-1], before, run.state, 0.0)
    return run, done


def test_two_line_owners_and_two_sellers_from_cost_to_tariff_to_ledger(folder: None) -> None:
    """``a`` of T1 is lent at 0 % over 10 years, ``b`` of T2 is its own money at 10 %. T2 may owe 5,000 on top of 10,000 in cash, so 15 of its 30 MW are begun.

    Yearly cost from 2031 on: 30 MW x 1000 / 10 = 3000 and 15 MW x 1000 / a(10 %, 10). R1 sells 60 MW and covers both, R2 sells 40 MW and covers T2 only.
    """
    tables = full(two_lines(40, 60, 1e9))
    tables["RAGNAROK_SimActors"] += [{"actor": a, "type": "x"} for a in ("T1", "T2", "R1", "R2", "C2")]
    for x, owner in (("a", "T1"), ("b", "T2")):
        next(r for r in tables["lines"] if r["name"] == x)["owner"] = next(r for r in tables["RAGNAROK_SimLines"] if r["line"] == x)["actor"] = owner
    tables["RAGNAROK_SimGridFinance"] = [LOAN | {"line": "a"}, {"line": "b", "source": "own", "kind": "own", "share": 1, "rate": 0.1}]
    tables["RAGNAROK_SimDebtLimits"] = [{"actor": "T1", "debt_limit": 30_000}, {"actor": "T2", "debt_limit": 5_000}]
    tables["RAGNAROK_SimSites"].append({"site": "village", "actor": "C2", "bus": "S"})
    tables["RAGNAROK_SimDemands"] = [{"demand": d, "site": s, "use": "homes", "annual_mwh": mw * FULL, "shape": "flat"} for d, s, mw in (("use", "town", 60), ("other", "village", 40))]
    tables["RAGNAROK_SimDemandPath"] = []
    tables["RAGNAROK_SimContracts"] = [{"contract": f"t{s}", "kind": "tariff", "seller": s, "buyer": c, "price": 1, "price_unit": "currency/MWh"} for s, c in (("R1", "C"), ("R2", "C2"))]
    rule = {"costs": "grid", "margin": 0, "energy_share": 1, "follow": 1}
    tables["RAGNAROK_SimTariffRules"] = [rule | {"seller": "R1", "line_owners": "T1, T2"}, rule | {"seller": "R2", "line_owners": "T2"}]
    tables["RAGNAROK_Sim_state_accounts"] = [{"actor": a["actor"], "account": k, "value": v, "rate": 0} for a in tables["RAGNAROK_SimActors"]
                                             for k, v in (("cash", 10_000 if a["actor"] == "T2" else 1e12), ("debt", 0))]
    tables.pop("state_assets")
    _, done = played(tables, 2032)
    begun_ = {(d["subject"], d["time"]): d["quantity"] for x in done for d in x.results.get("decisions", []) if d["kind"] == "expand_line"}
    own = 15_000 / sum(1.1**-t for t in range(1, 11))
    # Of the other 15 MW T2 begins as many in 2032 as the grid fees of 2031 pay for.
    assert begun_ == pytest.approx({("a", "2030"): 30, ("b", "2030"): 15, ("b", "2032"): own / 1000}, rel=1e-6)
    assert any("15 MW of b are not begun in 2030" in n and "T2 would owe 20000, more than its debt limit of 5000" in n for n in done[0].notes)

    ledger = [r | {"year": x.entry.year} for x in done for r in x.results.get("ledger", [])]

    def paid(reason: str, payer: str, receiver: str, year: int) -> float:
        return sum(r["amount"] for r in ledger if (r["reason"], r["payer"], r["receiver"], r["year"]) == (reason, payer, receiver, year))

    assert paid("building", "T1", "outside", 2030) == pytest.approx(30_000) and paid("building", "T2", "outside", 2030) == pytest.approx(15_000, rel=1e-6)
    assert paid("loan", "outside", "T1", 2030) == pytest.approx(30_000) and paid("principal", "T1", "outside", 2031) == pytest.approx(3_000)
    for y in (2031, 2032):
        assert paid("grid_fee", "R1", "T1", y) == pytest.approx(3_000)
        assert [paid("grid_fee", s, "T2", y) for s in ("R1", "R2")] == pytest.approx([own * 0.6, own * 0.4], rel=1e-6)
    # No line ran in 2030, so the tariff of 2031 is 0. That of 2032 is the cost of 2031 over its MWh, which are those of 2030: the same use in a year of as many hours.
    for buyer, seller, cost in (("C", "R1", 3_000 + own * 0.6), ("C2", "R2", own * 0.4)):
        used = {y: sum(r["quantity"] for r in ledger if (r["reason"], r["payer"], r["year"]) == ("tariff", buyer, y)) for y in (2030, 2032)}
        assert paid("tariff", buyer, seller, 2031) == 0 and paid("tariff", buyer, seller, 2032) == pytest.approx(cost * used[2032] / used[2030], rel=1e-6)
    everybody = {r["payer"] for r in ledger} | {r["receiver"] for r in ledger}
    assert sum(r["amount"] * ((r["receiver"] == a) - (r["payer"] == a)) for a in everybody for r in ledger) == pytest.approx(0, abs=1e-3)


def test_an_optimised_lt_begins_again_what_was_held_back(folder: None) -> None:
    """Way 1 decides 40 MW once. They do not fit in 2030, and are begun when the limit has risen."""
    tables = full(two_places(1000, rate=0, life_years=10))
    tables["RAGNAROK_SimBaseline"] = [r for r in tables["RAGNAROK_SimBaseline"] if r["name"] != "last_year"] + [{"name": "last_year", "value": 2032}]
    tables["RAGNAROK_SimGridFinance"] = [LOAN]
    tables["RAGNAROK_SimDebtLimits"] = [{"actor": "T", "debt_limit": 1000}, {"actor": "T", "from_year": 2031, "debt_limit": 50_000}]
    for way in ("whole", "yearly"):
        run, _ = played(tables, 2032, way)
        assert [(r["investment"], r["status"]) for r in run.state["tables"]["state_grid"]] == [("ns 2030", "held"), ("ns 2031", "added")]
        assert next(a["mw"] for a in run.state["tables"]["state_assets"] if a["asset"] == "ns") == pytest.approx(100, abs=1e-3)


def stages(sheets: Tables, last: int, **more: Any) -> tuple[Simulation, list[Done]]:
    chosen = {"fromYear": 2030, "toYear": last, "days": "all", "seriesYear": 2030, "seed": 1, "actors": "table"} | more
    run, done = Simulation(sheets, chosen, resolve(sheets, "table", [s for s in ("LT", "PASA", "MT", "ST") if more.get("stages", {}).get(s) != "off"]), "t"), []
    while not run.finished:
        done.append(run.advance())
    return run, done


@pytest.mark.parametrize("plan", ["yearly", "whole"])
def test_an_optimised_stage_decides_the_lines_once_whatever_line_rule_says(folder: None, plan: str) -> None:
    """The solve widens the line by 40 MW. The owners do not answer again, though ``line_rule`` asks a simulated LT for it."""
    tables = full(two_places(SAVES * 5, rate=0, life_years=10))
    tables["RAGNAROK_SimMarket"].append({"name": "line_rule", "value": "optimise"})
    tables["RAGNAROK_SimBaseline"] = [r for r in tables["RAGNAROK_SimBaseline"] if r["name"] != "last_year"] + [{"name": "last_year", "value": 2031}]
    tables["RAGNAROK_SimGridFinance"] = [LOAN]
    run, done = stages(tables, 2031, stages={"LT": "optimise", "PASA": "off", "MT": "off"}, ltPlan=plan)
    wider = [d["quantity"] for x in done for d in x.results.get("decisions", []) if d["kind"] == "expand_line"]
    assert wider == pytest.approx([40], abs=1e-3)
    assert [r["investment"] for r in run.state["tables"]["state_grid"]] == ["ns 2030"]


def test_a_plan_and_what_was_held_back_go_on_in_years_without_lt(folder: None) -> None:
    """LT decides in 2030 only. 15 MW wanted by 2031 are begun in 2030 and held back; the limit rises in 2031, and 5 MW wanted by 2032 begin then too."""
    tables = full(case(SAVES * 0.5, "plan", plan=15))
    tables["RAGNAROK_SimLinePlan"].append({"line": "ns", "year": 2032, "mw": 5})
    cost = 15 * SAVES * 0.5 * 10
    tables["RAGNAROK_SimGridFinance"] = [LOAN]
    tables["RAGNAROK_SimDebtLimits"] = [{"actor": "T", "debt_limit": cost / 2}, {"actor": "T", "from_year": 2031, "debt_limit": cost * 2}]
    tables.pop("state_assets")
    run, done = stages(tables, 2032, timing={"LT": {"every": 3}}, stages={"PASA": "off", "MT": "off"})
    assert [x.entry.year for x in done if x.entry.stage == "LT"] == [2030]
    grid = run.state["tables"]["state_grid"]
    assert sum(r["mw"] for r in grid if r["status"] == "added") == pytest.approx(20) and {r["begun"] for r in grid if r["status"] == "added"} == {2031}
    assert next(a["mw"] for a in run.state["tables"]["state_assets"] if a["asset"] == "ns") == pytest.approx(80)
