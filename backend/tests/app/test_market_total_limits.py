"""The greatest total capacity at a place: cases by hand in the finance part, the queue, the optimisations and the clock."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.market.market.companies.build_limits import edit, routes, view
from backend.market.market.companies.build_limits.total_limits import Totals, faults
from backend.market.market.companies.project_finance import run
from backend.market.structure.stages.market_baseline import decide_year
from backend.market.structure.stages.market_baseline.ways import run_whole, run_yearly
from backend.market.structure.stages.market_clock import seen as clock_seen
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_optimise import lt, notes
from backend.mcp.tools.app import capacity_limits as tools
from backend.tests._market_example import sheets as _example
from backend.tests.market.market.test_market_project_finance import seen, step, world
from backend.tests.market.structure.test_market_baseline import play, settings, system
from backend.tests.market.structure.test_market_baseline import project as line
from backend.tests.market.structure.test_market_baseline import step as lt_step

LIMITS = "RAGNAROK_SimBuildLimits"


def most(mw: float, who: str = "all", **more: Any) -> Row:
    return {"kind": "total", "applies_to": who, "mw": mw, **more}


def place(limits: list[Row], *projects: tuple[str, str, str, float], **sheets: Any) -> Tables:
    """Projects (name, carrier, bus, MW) of ``Sun`` and ``Wind`` with a lead of 2 years on the buses N, S and E."""
    tables = world()
    pv = {k: v for k, v in tables["RAGNAROK_SimProjects"][0].items() if k != "actor"}
    tables["RAGNAROK_SimProjects"] = [{**pv, "project": p, "carrier": c, "bus": b, "max_mw": mw} for p, c, b, mw in projects]
    tables["buses"] = [{"name": "N", "area": "north"}, {"name": "S", "area": "south"}, {"name": "E", "area": "south"}]
    tables["RAGNAROK_SimMarket"].append({"name": "pasa_region_column", "value": "area"})
    return tables | {LIMITS: limits} | sheets


def ask(tables: Tables, year: int, *rows: tuple[str, str, float], kind: str = "build") -> Tables:
    """One year as the clock has it: before the decisions (actor, project, MW), and with them. The state goes on in ``tables``."""
    s = step(year, str(year))
    for decided in ([], rows):
        tables["decisions"] = [{"step": str(year), "actor": a, "kind": kind, "subject": n, "quantity": q, "unit": "MW"} for a, n, q in decided]
        out = run_part("project_finance", run, tables, s)
        tables.update({k: v for k, v in out.items() if k != "seen"})
    assert run_part("project_finance", run, tables, s) == out
    return out


def states(out: Tables) -> dict[str, str]:
    return {a["asset"]: a["status"] for a in out["state_assets"]}


def plant(name: str, mw: float, **more: Any) -> tuple[Row, Row]:
    """A plant that stands at N: its sheet row and its state."""
    return ({"name": name, "bus": "N", "carrier": "coal", "p_nom": mw},
            {"asset": name, "component": "generators", "actor": "Wind", "status": "running", "mw": mw, **more})


# ── the simulated LT ───────────────────────────────────────────────────────────
def test_the_bus_stops_before_its_technologies() -> None:
    """10 GW at N, solar 6 and wind 5: after 6 GW of solar 4 GW are left, though wind alone could have 5."""
    tables = place([most(10_000, bus="N"), most(6_000, "solar", bus="N"), most(5_000, "wind", bus="N")], ("pv", "solar", "N", 9_000), ("wt", "wind", "N", 9_000))
    before = run(tables, step(2030))
    assert seen(before, "buildable_mw", "pv") == 6_000 and seen(before, "buildable_mw", "wt") == 5_000
    out = ask(tables, 2030, ("Sun", "pv", 6_000))
    assert seen(out, "buildable_mw", "pv") == 0 and seen(out, "buildable_mw", "wt") == 4_000
    assert {r["item"]: r["value"] for r in out["seen"] if r["name"] == "room_mw"} == {"all@bus:N": 4_000, "solar@bus:N": 0, "wind@bus:N": 5_000}
    out = ask(tables, 2031, ("Wind", "wt", 4_000))
    assert states(out) == {"pv": "building", "wt": "building"} and seen(out, "buildable_mw", "wt") == 0


def test_a_decision_too_large_ends_with_its_reason_and_holds_up_nobody() -> None:
    tables = place([most(10_000, bus="N")], ("pv", "solar", "N", 9_000), ("wt", "wind", "N", 9_000), ("far", "wind", "S", 50))
    tables[LIMITS].append({"kind": "building", "applies_to": "wind", "mw": 9_000})
    out = ask(tables, 2030, ("Sun", "pv", 6_000), ("Wind", "wt", 5_000), ("Wind", "far", 50))
    wt = next(a for a in out["state_assets"] if a["asset"] == "wt")
    assert states(out) == {"pv": "building", "wt": "retired", "far": "building"}  # far is behind wt in the queue of wind
    assert "online_year" not in wt and wt["note"] == f"never began: {LIMITS}, row 1: at most 10000 MW of all@bus:N in 2032, 4000 MW are left, and it has 5000 MW"
    told = [r for r in out["seen"] if r["name"] == "not_begun_mw"]
    assert told == [{"actor": "Wind", "name": "not_begun_mw", "item": "wt", "time": 2030, "value": 5_000, "unit": "MW"}]
    out = ask(tables, 2031, ("Wind", "wt", 4_000))  # told at the start of the next year, it decides again
    assert states(out)["wt 2031"] == "building" and seen(out, "not_begun_mw", "wt") == 5_000
    assert not [r for r in ask(tables, 2032)["seen"] if r["name"] == "not_begun_mw"]


@pytest.mark.parametrize("first,second", [("Sun", "Wind"), ("Wind", "Sun")])
def test_two_companies_for_the_last_room(first: str, second: str) -> None:
    """The order of the decisions counts, as for the yearly limits."""
    tables = place([most(100, bus="N")], ("a", "solar", "N", 60), ("b", "solar", "N", 60))
    out = ask(tables, 2030, (first, "b", 60), (second, "a", 60))
    assert states(out) == {"b": "building", "a": "retired"} and next(a for a in out["state_assets"] if a["asset"] == "b")["actor"] == first


def test_what_retires_by_then_leaves_its_place() -> None:
    """100 MW at N are full of coal. With a lead of 2 years, a plant decided in 2030 comes online in 2032."""
    for gone, want in ((2032, ("building", 2032)), (2034, ("waiting", None)), (None, ("retired", None))):
        sheet, state = plant("coal", 80, **({} if gone is None else {"retire_year": gone}))
        tables = place([most(100, bus="N")], ("pv", "solar", "N", 100), generators=[sheet], state_assets=[state])
        assert seen(run(tables, step(2030)), "buildable_mw", "pv") == (100 if gone == 2032 else 20)
        out = ask(tables, 2030, ("Sun", "pv", 100))
        a = out["state_assets"][-1]
        assert (a["status"], a.get("online_year")) == want
        if gone == 2034:
            assert a["note"].startswith("waits until 2032: ")
            assert states(ask(tables, 2031))["pv"] == "waiting"
            a = ask(tables, 2032)["state_assets"][-1]
            assert (a["status"], a["online_year"]) == ("building", 2034) and "note" not in a


def test_a_retirement_frees_room_the_year_it_happens() -> None:
    sheet, state = plant("coal", 80)
    tables = place([most(100, bus="N")], ("pv", "solar", "N", 100), generators=[sheet], state_assets=[state])
    assert seen(ask(tables, 2030), "buildable_mw", "pv") == 20
    assert seen(ask(tables, 2031, ("Wind", "coal", 80), kind="retire"), "buildable_mw", "pv") == 100
    assert states(ask(tables, 2032, ("Sun", "pv", 100)))["pv"] == "building"


def test_who_waits_keeps_its_place_and_others_fit_beside_it() -> None:
    """Coal of 80 MW goes in 2036. A plant of 90 MW waits for it; of the 20 MW free now, those behind may take what leaves it its 90."""
    sheet, state = plant("coal", 80, retire_year=2036)
    tables = place([most(100, bus="N")], ("big", "solar", "N", 90), ("ten", "solar", "N", 10), ("more", "solar", "N", 10), generators=[sheet], state_assets=[state])
    out = ask(tables, 2030, ("Sun", "big", 90), ("Wind", "ten", 10), ("Wind", "more", 10))
    assert states(out) == {"coal": "running", "big": "waiting", "ten": "building", "more": "retired"}


def test_over_the_limit_nothing_is_torn_down_and_nothing_begins() -> None:
    sheet, state = plant("coal", 80)
    tables = place([most(50, bus="N")], ("pv", "solar", "N", 100), ("far", "solar", "S", 10), generators=[sheet], state_assets=[state])
    out = ask(tables, 2030, ("Sun", "pv", 10), ("Sun", "far", 10))
    assert states(out) == {"coal": "running", "pv": "retired", "far": "building"} and seen(out, "room_mw", "all@bus:N") == 0
    totals = Totals(tables)
    assert totals.exceeded(totals.standing([state]), 2030) == [
        f"{LIMITS}, row 1: 80 MW of all@bus:N stand or are decided in 2030, more than its 50 MW. Nothing is torn down for it, and nothing new begins there"]


def test_a_limit_that_falls_later_counts_from_now_and_one_that_ends_makes_room() -> None:
    fall = [most(100, bus="N", to_year=2034), most(40, bus="N", from_year=2035)]
    tables = place(fall, ("pv", "solar", "N", 100))
    assert seen(run(tables, step(2030)), "buildable_mw", "pv") == 40
    tables = place([most(40, bus="N", to_year=2033)], ("pv", "solar", "N", 100))
    out = ask(tables, 2030, ("Sun", "pv", 100))
    assert out["state_assets"][0]["note"].startswith("waits until 2032: ")
    assert ask(tables, 2032)["state_assets"][0]["online_year"] == 2034


def test_a_region_over_two_buses_a_carrier_everywhere_and_all_rows_at_once() -> None:
    limits = [most(100, region="south"), most(120, "solar"), most(70, "wind", region="south")]
    tables = place(limits, ("s", "solar", "S", 100), ("e", "wind", "E", 100), ("n", "solar", "N", 100))
    out = ask(tables, 2030, ("Sun", "s", 60))
    assert {n: seen(out, "buildable_mw", n) for n in "sen"} == {"s": 40, "e": 40, "n": 60}
    assert {r["item"]: r["value"] for r in out["seen"] if r["name"] == "room_mw"} == {"all@region:south": 40, "solar@everywhere": 60, "wind@region:south": 70}


def test_what_a_storage_and_a_link_count_as() -> None:
    """A storage of 30 MW with 4 hours counts 30. A gas link of 100 MW fuel at 50 % gives 50 MW at N. An interconnector and an electrolyser are no plants."""
    tables = place([most(200, bus="N")], buses=None)
    tables |= {
        "buses": [{"name": "N", "carrier": "AC"}, {"name": "S", "carrier": "AC"}, {"name": "gas", "carrier": "gas"}],
        "RAGNAROK_SimMarket": [], "storage_units": [{"name": "battery", "bus": "N", "carrier": "battery", "p_nom": 30, "max_hours": 4}],
        "links": [{"name": "ccgt", "bus0": "gas", "bus1": "N", "carrier": "gas", "p_nom": 100, "efficiency": 0.5},
                  {"name": "tie", "bus0": "S", "bus1": "N", "carrier": "DC", "p_nom": 500}, {"name": "h2", "bus0": "N", "bus1": "gas", "carrier": "h2", "p_nom": 40}],
    }
    assets = [{"asset": n, "component": c, "actor": "Sun", "status": "running", "mw": mw} for n, c, mw in
              (("battery", "storage_units", 30), ("ccgt", "links", 100), ("tie", "links", 500), ("h2", "links", 40))]
    totals = Totals(tables)
    assert {h.name: h.mw for h in totals.standing(assets)} == {"battery": 30, "ccgt": 50} and totals.left(totals.standing(assets), 2030) == {"all@bus:N": 120}


def test_faults_are_named_and_a_yearly_row_only_gets_a_remark() -> None:
    rows = [most(1, bus="X"), most(1, region="west"), most(1, "sun"), most(1, bus="N", region="north"), most(1, from_year=2035, to_year=2030), {**most(1), "kind": "sum"},
            {"kind": "building", "applies_to": "sun", "mw": 1}, {"kind": "building", "applies_to": "all", "mw": 1, "bus": "N"}, most(-1)]
    wrong, odd = faults(place(rows, ("pv", "solar", "N", 100)))
    assert [wrong[i].split(": ", 1)[1] for i in wrong] == [
        "bus X is not in buses", "region 'west' is no value of area in buses; there are north, south", "applies_to sun is no carrier of the plants and projects, and not all",
        "bus and region are both stated; a total is for one bus or for regions", "from_year 2035 is after to_year 2030", "kind is 'sum'; it can be building, connection, total",
        "bus is for kind total only; building takes its carrier from applies_to", "mw is -1; it must be at least 0"]
    assert list(odd) == [7]
    with pytest.raises(ExchangeError, match="row 1: bus X is not in buses"):
        run(place(rows[:1], ("pv", "solar", "N", 100)), step(2030))


# ── the optimised LT and the baselines ─────────────────────────────────────────
@pytest.mark.parametrize("way", [run_yearly, run_whole])
def test_the_optimisations_keep_the_total_and_finance_takes_what_they_decide(way: Any) -> None:
    """Use of 100 MW wants all 50 MW of both projects; the bus has 200 MW of gas and 260 at most, the carrier 40."""
    limits = [most(260, bus="A"), most(40, "new")]
    sheets = system(RAGNAROK_SimProjects=[line("new"), line("other", carrier="other", capex=2_100_000)], **{LIMITS: limits})
    found, state = play(sheets, way, 2030, 2034)
    assert found == pytest.approx({("build", "new", 2030): 40, ("build", "other", 2030): 20})
    assert {a["status"] for a in state["state_assets"]} == {"running"}


def _closing(limit: float, gas: float = 100, old: float = 150) -> Tables:
    """Gas of 100 MW and 150 MW of old oil that costs more to keep than it saves, and closes with a year's notice."""
    sheets = system(RAGNAROK_SimBaseline=settings(retirement="whole", retire_years=1), **{LIMITS: [most(limit)]})
    sheets["generators"][0] |= {"p_nom": gas, "fom_cost": 10}
    sheets["generators"].append({"name": "old", "bus": "A", "carrier": "oil", "owner": "G", "p_nom": old, "marginal_cost": 120, "fom_cost": 10_000})
    return sheets


@pytest.mark.parametrize("way", [run_yearly, run_whole])
def test_a_plant_that_closes_makes_room_for_a_new_one(way: Any) -> None:
    """130 MW may stand. While old stands there is no room; once it is known to close, 30 MW fit beside the gas."""
    found, state = play(_closing(130), way, 2030, 2034)
    assert found == pytest.approx({("retire", "old", 2030): 150, ("build", "new", 2030): 30})
    assert not [a for a in state["state_assets"] if a.get("note")]


def test_the_optimised_lt_builds_nothing_where_more_stands_than_the_limit() -> None:
    sheets = system(**{LIMITS: [most(150)]})
    for way in ("yearly", "whole"):
        found = lt(sheets, lt_step(2030), way)
        assert [r for r in found["decisions"] if r["kind"] == "build"] == []
        assert any("200 MW of all@everywhere stand or are decided in 2030, more than its 150 MW" in n for n in notes.read(found["state_memory"]))


def test_a_limit_that_falls_after_the_solved_year_binds_the_optimisation_too() -> None:
    sheets = system(**{LIMITS: [most(250), most(215, from_year=2040)]})
    assert decide_year(sheets, 2030)[0] == pytest.approx({("build", "new", 2030): 15})


def test_simulated_and_optimised_stay_within_the_same_limit() -> None:
    """Whoever decides, finance never lets more than 230 MW stand, be built or wait."""
    limits = [most(230, bus="A")]
    sheets = system(**{LIMITS: limits})

    def greedy(tables: Tables, now: Row) -> Tables:
        room = [r["value"] for r in tables["seen"] if r["name"] == "buildable_mw"]
        said = [{"step": now["step"], "actor": "E", "kind": "build", "subject": "new", "quantity": min(room[0], 20), "unit": "MW", "reason": "all it can"}] if room and room[0] else []
        return {"decisions": said, "state_memory": []}

    for way, want in ((greedy, {("build", "new", 2030): 20, ("build", "new", 2031): 10}), (run_yearly, {("build", "new", 2030): 30}), (run_whole, {("build", "new", 2030): 30})):
        found, state = play(sheets, way, 2030, 2034)
        assert found == pytest.approx(want)
        assert sum(a["mw"] for a in state["state_assets"] if a["status"] != "retired") == pytest.approx(230)


# ── the sheet: what is shown, and edits ────────────────────────────────────────
def test_the_view_counts_what_a_run_begins_with() -> None:
    sheet, state = plant("coal", 80)
    waits = {"asset": "pv", "component": "generators", "actor": "Sun", "status": "waiting", "mw": 15, "project": "pv", "decided_year": 2029}
    limits = [most(100, bus="N"), most(1, bus="X"), most(50, "solar", from_year=2035), {"kind": "building", "applies_to": "sun", "mw": 5}]
    said = view.limits(place(limits, ("pv", "solar", "N", 100), generators=[sheet], RAGNAROK_Sim_state_assets=[state, waits]), 2030)
    use = [{k: r[k] for k in ("year", "standing", "building", "waiting", "left")} for r in said["rows"]]
    blank = dict.fromkeys(use[0])
    assert use == [{"year": 2030, "standing": 80, "building": 0, "waiting": 15, "left": 5}, blank, {"year": 2035, "standing": 0, "building": 0, "waiting": 15, "left": 35}, blank]
    assert "bus X is not in buses" in said["rows"][1]["wrong"] and "limits nothing" in said["rows"][3]["remark"]
    assert said["regions"] == ["north", "south"] and said["buses"] == ["N", "S", "E"] and "solar" in said["carriers"]


def test_a_limit_is_stated_changed_and_removed() -> None:
    tables = place([most(100, "solar", bus="N", source="grid code")], ("pv", "solar", "N", 100))
    assert edit.state(tables, {"kind": "total", "applies_to": "solar", "bus": "N", "mw": 80})["ops"] == [{"op": "set", "row": 0, "column": "mw", "value": 80}]
    assert edit.state(tables, {"kind": "total", "applies_to": "solar", "bus": "N", "mw": 100})["ops"] == []
    assert edit.state(tables, {"kind": "total", "region": ["south", "north"], "mw": "30", "from_year": 2032})["ops"] == [
        {"op": "addRow", "values": {"kind": "total", "applies_to": "all", "region": "south, north", "from_year": 2032, "mw": 30}}]
    assert edit.state(tables, {"kind": "total", "applies_to": "solar", "bus": "N", "mw": None})["ops"] == [{"op": "deleteRows", "rows": [0]}]
    with pytest.raises(ExchangeError, match="kind is not stated"):
        edit.state(tables, {"applies_to": "solar", "bus": "N", "mw": 80})
    for choice, message in (({"bus": "X", "mw": 1}, "new row: bus X is not in buses"), ({"bus": "N", "region": "north", "mw": 1}, "both stated"), ({"mw": -1}, "at least 0"),
                            ({"bus": "S", "mw": None}, "no such row to remove"), ({"bus": "S"}, "state the MW"), ({"mw": "many"}, "not a number")):
        with pytest.raises(ExchangeError, match=message):
            edit.state(tables, {"kind": "total"} | choice)


def test_the_input_check_names_faults_and_what_is_over() -> None:
    sheets = _example()
    sheets[LIMITS] = [most(1, bus="N")]
    said = check_inputs(sheets, {"fromYear": 2030, "toYear": 2030})
    assert any("more than its 1 MW" in n for n in said["notes"]) and not any(LIMITS in p for p in said["problems"])
    sheets[LIMITS] = [most(1, "sun"), {"kind": "connection", "applies_to": "X", "mw": 1}]
    said = check_inputs(sheets, {"fromYear": 2030, "toYear": 2030})
    assert [p for p in said["problems"] if LIMITS in p] == [f"{LIMITS}, row 1: applies_to sun is no carrier of the plants and projects, and not all"]
    assert [n for n in said["notes"] if LIMITS in n] == [f"{LIMITS}, row 2: applies_to X is no bus, so the row limits nothing"]


def test_the_actors_of_a_run_see_the_room() -> None:
    """Through the clock, whose check of ``seen`` lets the public room pass and a refused decision reach its owner only."""
    sheets = _example()
    now = {**step(2030), "step": 1}
    state = {"state_assets": [{"asset": "pv 2029", "component": "generators", "actor": "Entrant", "status": "retired", "mw": 5, "retire_year": 2029, "note": "never began: full"}]}
    rows = [{"actor": "all", "name": "room_mw", "item": "all@bus:N", "time": 2030, "value": 5, "unit": "MW"},
            {"actor": "Entrant", "name": "not_begun_mw", "item": "pv 2029", "time": 2029, "value": 5, "unit": "MW"}]
    clock_seen.check(sheets | state, now, rows)
    with pytest.raises(ExchangeError, match="only its owner Entrant"):
        clock_seen.check(sheets | state, now, [rows[1] | {"actor": "all"}])


def test_the_routes_and_the_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    sheets = place([most(100, bus="N")], ("pv", "solar", "N", 100), RAGNAROK_Sim_state_assets=[plant("pv", 40)[1]])
    monkeypatch.setattr(routes.model_store, "load_full_model", lambda *a, **k: sheets)
    monkeypatch.setattr(routes.model_store, "get_app_state", lambda *a: {})
    app = FastAPI()
    app.include_router(routes.router)
    http = TestClient(app)
    applied: list[Any] = []

    class Client:
        async def get_capacity_limits(self, year: int | None) -> Any:
            return http.post("/api/market/capacity-limits", json={"year": year}).json()

        async def plan_capacity_limit(self, choice: Row) -> Any:
            return http.post("/api/market/capacity-limits/plan", json={"choice": choice}).json()

        async def patch_sheet(self, sheet: str, ops: Any) -> None:
            applied.append((sheet, ops))

    monkeypatch.setattr(tools, "get_client", Client)
    monkeypatch.setattr(tools, "_needs_confirm", lambda cheap: True)
    assert asyncio.run(tools.get_capacity_limits(2030))["rows"][0]["left"] == 60
    assert "No year is given" in asyncio.run(tools.get_capacity_limits())["notes"][0]
    assert applied == [] and "plan" in asyncio.run(tools.set_capacity_limit(50, kind="total", bus="N")) and applied == []
    assert asyncio.run(tools.set_capacity_limit(50, kind="total", bus="N", confirm=True))["status"] == "applied"
    assert applied == [(LIMITS, [{"op": "set", "row": 0, "column": "mw", "value": 50}])]
    assert http.post("/api/market/capacity-limits/plan", json={"choice": {"kind": "total", "mw": 1, "bus": "X"}}).status_code == 422
