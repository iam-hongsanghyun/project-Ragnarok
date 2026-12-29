"""Policy sets: one list of instruments, a row that is off for every reader, which row holds for a project, and choices as edits of the sheet."""

from __future__ import annotations

import ast
import asyncio
import copy
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import ExchangeError, Tables, definitions
from backend.app.exchange.lookups import rows_of
from backend.app.finance.formulas import FORMULAS
from backend.app.main import app
from backend.app.session.session_store import _apply_ops
from backend.market.market.companies import market_ledger
from backend.market.market.companies.market_ledger.contracts import in_force
from backend.market.market.companies.project_finance import compare, describe
from backend.market.market.companies.project_finance.inputs import Case, policy_rows
from backend.market.policy.carbon import carbon
from backend.market.policy.support import policy_instruments as listed
from backend.market.policy.support.market_policies import edit, view
from backend.market.policy.support.policy_instruments import cell
from backend.market.policy.support.policy_reach import Reach, Subject, standing
from backend.market.structure.stages.market_baseline.costs import project_cost
from backend.market.structure.stages.market_baseline.system import charge_of, policy_charge
from backend.market.structure.stages.market_baseline.ways import decide_year
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_dispatch import run as dispatch_run
from backend.paths import REPO_ROOT
from backend.tests._market_dispatch_case import case, smp, step_of
from backend.tests._market_example import day_step, day_tables
from backend.tests._market_example import sheets as example
from backend.tests.market.market.test_market_finance_risk import RISK
from backend.tests.market.market.test_market_project_finance import (
    GUARANTEE,
    LOAN,
    POLICIES,
    rule,
    with_policies,
    world,
)
from backend.tests.market.structure.test_market_baseline import FULL, annuity, path, project, system
from backend.tests.market.structure.test_market_clock import PARTS, SETTINGS

SHEET = listed.SHEET
MARKET = [REPO_ROOT / "backend" / name for name in (
    "app/exchange", "app/expansion", "app/finance", "market/market", "market/policy/carbon", "market/policy/support", "market/structure/stages")]


def choose(tables: Tables, kind: str, **given: Any) -> Tables:
    """The sheets after a choice, edited as the session store does it."""
    plan = edit.KIND[kind](tables, given)
    return tables | {p["sheet"]: _apply_ops(tables.get(p["sheet"], []), p["ops"]) for p in (plan, *plan.get("also", []))}


def switched(tables: Tables, policy: str, active: str = "no") -> Tables:
    """The sheets with every row of a set switched, written by hand."""
    return tables | {SHEET: [r | ({"active": active} if r["policy"] == policy else {}) for r in tables[SHEET]]}


def held(tables: Tables, policy: str, project: str = "pv", year: int = 2030) -> dict[str, tuple[str, int, list[int]]]:
    """Instrument -> place, row and the rows it goes before."""
    one = next(p for p in view.policies(tables, policy, year)["projects"] if p["project"] == project)
    return {h["instrument"]: (h["place"], h["row"], h["over"]) for h in one["held"]}


# ── the one list ──────────────────────────────────────────────────────────────


def _instruments_read() -> set[str]:
    """Every instrument in the code: what is asked of ``value_of``, ``acting`` and the rows of a policy, and what a row's instrument is compared with."""
    found: set[str] = set()

    def put(node: ast.AST | None) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)

    for file in (p for folder in MARKET for p in folder.rglob("*.py")):
        text = file.read_text(encoding="utf-8")
        finance = file.parent.name == "project_finance"
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call):
                name, args = ast.unparse(node.func), node.args
                at = {"value_of": 1, "acting": 2, "listed.acting": 2}.get(name)
                if at is not None and len(args) > at:
                    put(args[at])
                if finance and name in ("rows.get", "theirs.get", "own.get"):
                    put(args[0])
            elif finance and isinstance(node, ast.Subscript) and ast.unparse(node.value) == "rows":
                put(node.slice)
            elif isinstance(node, ast.Compare):
                left = ast.unparse(node.left)
                if left.endswith(("['instrument']", ".get('instrument')")) and "rows" not in left:
                    for c in node.comparators:
                        put(c)
                if finance and ast.unparse(node.comparators[0]) == "rows":
                    put(node.left)
    return found


def test_every_instrument_that_is_read_is_in_the_list_and_every_listed_one_is_read() -> None:
    assert _instruments_read() | set(carbon.READ) == set(listed.entries())
    assert set(carbon.READ) == set(listed.blocks()[carbon.BLOCK])
    with pytest.raises(LookupError):
        listed.entry("guarante")


def test_the_list_is_whole() -> None:
    groups = {g["group"] for g in listed.listed()["groups"]}
    blocks = {b["block"]: b for b in listed.listed()["blocks"]}
    assert {b["group"] for b in blocks.values()} == groups
    for e in listed.entries().values():
        assert e["block"] in blocks and e["units"] and e["about"] and e["meaning"] and e["kind"] in ("number", "whole", "contract", "offer", "actor")
        assert e["formulas"] and set(e["formulas"]) <= set(FORMULAS), e["name"]
        assert e["units"] == [listed.unit_of(u) for u in e["units"]]
        assert (e["need"] == "stated") == ("from_risk" in e) and (e["need"] != "no" or e["unstated"])
    assert all(b["about"] and listed.blocks()[n] for n, b in blocks.items())
    # what is needed together, which the finance refuses without
    assert listed.needed("policy_loan", False) == tuple(i for i, _, _ in LOAN)
    assert listed.needed("guarantee", False) == tuple(i for i, _, _ in GUARANTEE)
    assert listed.needed("guarantee", True) == ("guarantee", "guarantee_risk_price")


def test_the_screen_holds_no_list_of_its_own() -> None:
    names = [n for n in listed.entries() if "_" in n]
    for file in (REPO_ROOT / "frontend/Ragnarok_default/src/market/policy/support/market_policies").glob("*.ts*"):
        if ".test." not in file.name:
            text = file.read_text(encoding="utf-8")
            assert not [n for n in names if n in text], file.name


# ── a row that is off, for every reader ───────────────────────────────────────


@pytest.mark.parametrize("name", POLICIES)
def test_finance_takes_a_set_that_is_off_for_no_policy(name: str) -> None:
    tables = with_policies()
    on, off = describe(tables, "pv", 2030, name), describe(switched(tables, name), "pv", 2030, name)
    none = describe(tables, "pv", 2030)
    assert on["numbers"] != none["numbers"] and off["numbers"] == none["numbers"] and off["public_money"] == none["public_money"]
    assert describe(switched(tables, name, "yes"), "pv", 2030, name) == on
    got = compare(switched(tables, name), ["pv"], [name], 2030)["projects"][0]["policies"][0]
    assert got["alone"] == [] and got["together"]["items"] == []


def test_a_sheet_without_the_column_or_with_a_blank_one_gives_the_same_results() -> None:
    tables = with_policies()
    blank = tables | {SHEET: [r | {"active": None} for r in tables[SHEET]]}
    assert compare(blank, [], [], 2030) == compare(tables, [], [], 2030)


def test_a_narrower_row_that_is_off_leaves_the_place_to_the_wider_one() -> None:
    tables = world()
    tables[SHEET] = [rule("p", "investment_subsidy", 0.1, "0-1"), rule("p", "investment_subsidy", 0.3, "0-1", "pv")]
    assert describe(tables, "pv", 2030, "p")["items"]["net_investment"]["value"] == pytest.approx(700_000)
    tables[SHEET][1]["active"] = "no"
    assert describe(tables, "pv", 2030, "p")["items"]["net_investment"]["value"] == pytest.approx(900_000)


def test_an_instrument_that_is_off_is_neither_refused_nor_said_to_act_elsewhere() -> None:
    tables = world()
    tables[SHEET] = [rule("p", "equity_return", 0.05, "0-1", active="no"), rule("p", "grid_fee", 1, "currency/MWh", active="no"), rule("p", "tariff", 1, "currency/MWh")]
    assert describe(tables, "pv", 2030, "p")["not_used_here"] == ["tariff"]
    tables[SHEET][0]["active"] = "maybe"
    with pytest.raises(ExchangeError, match="row 1: active is 'maybe'; it can be yes or no"):
        describe(tables, "pv", 2030, "p")


def test_the_daily_market_leaves_out_a_carbon_price_that_is_off() -> None:
    tables = case({"A": [80.0] * 2}, [{"name": "base", "p_nom": 100, "marginal_cost": 10, "carrier": "gas"}])
    tables["carriers"] = [{"name": "gas", "co2_emissions": 0.5}]
    tables[SHEET] = [rule("P", "carbon_price", 100, "currency/t"), rule("P", "carbon_price", 40, "currency/t", "base")]
    assert smp(dispatch_run(tables, step_of(0, hours=2, policy="P"))) == [30, 30]
    tables[SHEET][1]["active"] = "no"
    assert smp(dispatch_run(tables, step_of(0, hours=2, policy="P"))) == [60, 60]
    tables[SHEET][0]["active"] = "no"
    assert smp(dispatch_run(tables, step_of(0, hours=2, policy="P"))) == [10, 10]


def test_a_contract_that_only_a_row_that_is_off_opens_stays_closed() -> None:
    tables = with_policies()

    def names(t: Tables, policy: str | None) -> list[str]:
        return sorted({c.name for c in in_force(t, 2030, policy)})

    assert names(tables, "contract") == ["auction"] and names(tables, None) == [] == names(tables, "loan")
    off = switched(tables, "contract")
    assert names(off, "contract") == [] == names(off, None)
    assert describe(off, "pv", 2030, "contract")["contracts"] == [] == describe(off, "pv", 2030)["contracts"]
    assert describe(off, "pv", 2030, "contract")["numbers"] == describe(tables, "pv", 2030)["numbers"]


def test_the_baseline_leaves_out_rows_that_are_off() -> None:
    tables = with_policies()
    tables[SHEET].append(rule("carbon", "carbon_price", 20, "currency/t"))
    assert len(policy_charge(tables, "carbon", 2030)) == 1 and policy_charge(switched(tables, "carbon"), "carbon", 2030) == []
    pv = rows_of(tables, "RAGNAROK_SimProjects")[0]
    plain = project_cost(tables, pv, 2030, "")
    assert project_cost(tables, pv, 2030, "loan") != plain == project_cost(switched(tables, "loan"), pv, 2030, "loan")


def test_the_check_of_a_run_and_what_the_actors_get() -> None:
    tables = example()
    tables[SHEET] = [rule("p", "carbon_price", 5, "currency/t"), rule("p", "tariff", 1, "currency/MWh", active="no")]
    settings = SETTINGS | {"policy": "p"}

    def about(t: Tables) -> str:
        found = check_inputs(t, settings)
        return json.dumps(found, default=str, ensure_ascii=False)

    assert "is off" not in about(tables)
    off = switched(tables, "p")
    assert "every row of p in RAGNAROK_SimPolicies is off" in about(off) and "p is not in RAGNAROK_SimPolicies" not in about(off)
    assert "active is 'maybe'" in about(switched(tables, "p", "maybe"))
    got = Simulation(tables, settings, PARTS, "t")._for_actors(tables | {"seen": []}, {"stage": "LT", "step": 1})
    assert got["buses"] == tables["buses"]  # with the columns that say the region
    assert got[SHEET] == tables[SHEET][:1]


# ── which row holds, and why ──────────────────────────────────────────────────


def test_the_project_goes_before_its_company_the_type_the_carrier_and_all() -> None:
    tables = world()
    wide_to_narrow = ["all", "solar", "entrant", "Sun", "pv"]
    tables[SHEET] = [rule("p", "investment_subsidy", 0.1 * k, "0-1", whom) for k, whom in enumerate(wide_to_narrow, start=1)]
    for k, place in ((5, "project"), (4, "actor"), (3, "type"), (2, "carrier"), (1, "all")):
        assert held(tables, "p") == {"investment_subsidy": (place, k, list(range(k - 1, 0, -1)))}
        # the finance takes the same row
        assert describe(tables, "pv", 2030, "p")["items"]["net_investment"]["value"] == pytest.approx(1_000_000 * (1 - 0.1 * k))
        tables[SHEET][k - 1]["active"] = "no"
    seen = view.policies(tables, "p", 2030)
    assert seen["unreached"] == ["pv"] and seen["sets"] == [{"policy": "p", "rows": 5, "on": 0}]


def test_rows_of_other_years_and_actors_with_different_rows() -> None:
    tables = world()
    tables["RAGNAROK_SimProjects"][0]["actor"] = None
    tables[SHEET] = [rule("p", "base_rate", 0.02, "0-1", to_year=2031), rule("p", "base_rate", 0.01, "0-1", from_year=2032), rule("p", "interest_support", 0.01, "0-1", "Wind")]
    got = view.policies(tables, "p", 2030)["projects"]
    assert [(p["actors"], [h["row"] for h in p["held"]]) for p in got] == [(["Sun", "Bank"], [1]), (["Wind"], [1, 3])]
    assert held(tables, "p", year=2032)["base_rate"][1] == 2
    blank = view.policies(tables, "p")
    assert blank["projects"] == [] and "state the year" in blank["problems"][0]


def test_a_block_with_a_missing_part_says_what_each_project_asks_for() -> None:
    tables = world()
    tables["RAGNAROK_SimFinance"].append({**tables["RAGNAROK_SimFinance"][0], **RISK, "finance": "risky"})
    tables["RAGNAROK_SimProjects"].append({**tables["RAGNAROK_SimProjects"][0], "project": "pv2", "finance": "risky"})
    tables[SHEET] = [rule("p", "guarantee", 0.8, "0-1"), rule("p", "guarantee_spread", 0.01, "0-1"), rule("p", "policy_loan_share", 0.5, "0-1")]
    seen = {p["project"]: p for p in view.policies(tables, "p", 2030)["projects"]}
    assert seen["pv"]["missing"] == {"guarantee": ["guarantee_dscr", "guarantee_default", "guarantee_loss", "guarantee_risk_price"], "policy_loan": ["policy_loan_rate", "policy_loan_tenor"]}
    assert seen["pv2"]["missing"]["guarantee"] == ["guarantee_risk_price"]
    assert [h["instrument"] for h in seen["pv2"]["held"] if h["unused"]] == ["guarantee_spread"]
    asks = {a["loan_terms"]: a for a in view.policies(tables, "p", 2030)["asks"]}
    assert asks["stated"]["projects"] == ["pv"] and asks["from_risk"]["projects"] == ["pv2"]
    assert asks["from_risk"]["blocks"]["guarantee"] == {"needed": ["guarantee", "guarantee_risk_price"], "optional": ["guarantee_dscr", "guarantee_fee"],
                                                        "unused": ["guarantee_spread", "guarantee_default", "guarantee_loss"]}
    with pytest.raises(ExchangeError, match="no row for guarantee_dscr, guarantee_default, guarantee_loss, guarantee_risk_price"):
        describe(tables, "pv", 2030, "p")


def test_rows_no_part_reads_and_rows_that_do_not_fit_are_shown() -> None:
    tables = with_policies()
    tables[SHEET] = [rule("p", "grid_fee", 3, "currency/MWh"), rule("p", "guarantee", 80, "0-1"), rule("p", "long_contract", "gone", "contract"),
                     rule("p", "base_rate", 0.02, "0-1", "wnd"), rule("p", "interest_support", 0.01, "0-1", terms="nominal"), {"policy": "p", "instrument": "rec_price"}]
    seen = view.policies(tables, "p", 2030)
    assert [r["block"] for r in seen["rows"]] == [None, "guarantee", "long_contract", "base_rate", "interest_support", "rec_income"]
    wrong = [r["wrong"] for r in seen["rows"]]
    assert wrong[0] is None and "1 or less" in wrong[1] and "not in RAGNAROK_SimContracts" in wrong[2] and "names nothing" in wrong[3] and wrong[4] is None and wrong[5]
    assert any("terms is nominal" in w for w in seen["projects"][0]["wrong"])
    assert any("applies_to is blank" in p for p in seen["problems"])
    assert view.policies({})["sets"] == [] and view.policies({})["instruments"]


def test_a_plant_is_a_target_only_of_what_acts_on_it() -> None:
    tables = world() | {"generators": [{"name": "old", "carrier": "coal"}]}
    made = choose(tables, "values", policy="p", applies_to="old", values={"carbon_price": 30})
    assert view.policies(made, "p", 2030)["rows"][0]["wrong"] is None and view.policies(made, "p", 2030)["rows"][0]["target"] == "plant"
    with pytest.raises(ExchangeError, match=r"base_rate acts only when something is built or financed, so it does not reach old, which already stands. What can: long_contract, rec_price, rec_weight, rec_payer, carbon_price"):
        edit.values(tables, {"policy": "p", "applies_to": "old", "values": {"base_rate": 0.01}})


# ── target and region together ────────────────────────────────────────────────


def regions() -> Tables:
    """Two solar plants and a gas plant in two regions, and a candidate project beside each solar plant with the same name."""
    tables = case({"N": [30.0] * 2, "S": [30.0] * 2}, [
        {"name": "pv_n", "bus": "N", "carrier": "solar", "p_nom": 10, "marginal_cost": 1, "owner": "Sun"},
        {"name": "pv_s", "bus": "S", "carrier": "solar", "p_nom": 10, "marginal_cost": 1, "owner": "Sun"},
        {"name": "gas", "bus": "N", "carrier": "gas", "p_nom": 100, "marginal_cost": 5, "owner": "Wind"}], links=[{"name": "tie", "bus0": "N", "bus1": "S", "p_nom": 100, "p_min_pu": -1}])
    tables["buses"] = [{"name": "N", "carrier": "AC", "province": "north"}, {"name": "S", "carrier": "AC", "province": "south"}]
    tables["carriers"] = [{"name": c, "co2_emissions": 1.0} for c in ("solar", "gas")]
    tables["RAGNAROK_SimMarket"].append({"name": "pasa_region_column", "value": "province"})
    mine = world()
    tables |= {k: mine[k] for k in ("RAGNAROK_SimActors", "RAGNAROK_SimFinance")}
    tables["RAGNAROK_SimProjects"] = [mine["RAGNAROK_SimProjects"][0] | {"project": f"pv_{b.lower()}", "bus": b, "co2": 1} for b in "NS"]
    return tables


def by_reader(tables: Tables, name: str) -> dict[str, float]:
    """The carbon price that each reader takes for the plant, or the project, of a name."""
    out = {}
    day = dispatch_run(tables, step_of(0, hours=2, policy="p"))
    own = next(g for g in tables["generators"] if g["name"] == name)
    out["dispatch"] = next(r["cost"] for r in day["dispatch"] if r["asset"] == name) - own["marginal_cost"]
    plant = next(s for s, _, _ in standing(tables) if s.name == name)
    out["baseline"] = charge_of(policy_charge(tables, "p", 2030), Reach(tables), plant, 2030)
    project = next(c for c in rows_of(tables, "RAGNAROK_SimProjects") if c.row["project"] == name)
    row = policy_rows(Case(tables, project, "Sun", "entrant", 2030, "p")).get("carbon_price")
    out["finance"] = float(row.row["value"]) if row else 0.0
    seen = view.policies(tables, "p", 2030)
    for kind in ("project", "plant"):
        out[f"view, {kind}"] = next((float(h["value"]) for one in seen[f"{kind}s"] if one[kind] == name for h in one["held"]), 0.0)
    return out


def price(value: float, whom: str = "all", region: str | None = None, leave_out: str | None = None, **more: Any) -> dict[str, Any]:
    return rule("p", "carbon_price", value, "currency/t", whom, region=region, leave_out=leave_out, **more)


@pytest.mark.parametrize(("rows", "north", "south"), [
    # solar in one region only
    ([price(10, "solar", "north")], 10, 0),
    # the same target: a row with a region goes before one without
    ([price(10, "solar"), price(20, "solar", "north")], 20, 10),
    # the target decides before the region: a technology before all in a region, a single project before a technology in its region
    ([price(10, "solar"), price(20, "all", "north")], 10, 10),
    ([price(10, "pv_n"), price(20, "solar", "north, south")], 10, 20),
    ([price(10, "Sun"), price(20, "solar", "north")], 10, 10),
    # one that is left out falls to the next row, or to none
    ([price(10), price(20, "solar", None, "pv_n")], 10, 20),
    ([price(20, "solar", "north, south", "pv_s, gas")], 20, 0),
    # a row for one plant in a region it is not in
    ([price(10, "pv_n", "south")], 0, 0),
])
def test_every_reader_takes_the_same_row(rows: list[dict[str, Any]], north: float, south: float) -> None:
    tables = regions() | {SHEET: rows}
    for name, wanted in (("pv_n", north), ("pv_s", south)):
        got = by_reader(tables, name)
        assert got == pytest.approx(dict.fromkeys(got, wanted)), name


def test_two_rows_that_are_equally_narrow_stop_every_reader() -> None:
    tables = regions() | {SHEET: [price(10, "solar", "north"), price(20, "solar", "south, north")]}
    said = "row 2: says the same as row 1: both are carbon_price for solar in its region, and pv_n is in both in 2030"
    pv = rows_of(tables, "RAGNAROK_SimProjects")[0]
    for ask in (lambda: dispatch_run(tables, step_of(0, hours=2, policy="p")), lambda: policy_rows(Case(tables, pv, "Sun", "entrant", 2030, "p")),
                lambda: charge_of(policy_charge(tables, "p", 2030), Reach(tables), standing(tables)[0][0], 2030)):
        with pytest.raises(ExchangeError, match=said):
            ask()
    seen = view.policies(tables, "p", 2030)
    assert any(said in p for p in seen["problems"]) and any(said in w for w in seen["projects"][0]["wrong"])
    # leaving it out of one row, or other years, settles it
    tables[SHEET][1]["leave_out"] = "pv_n"
    assert by_reader(tables, "pv_n")["dispatch"] == pytest.approx(10) and view.policies(tables, "p", 2030)["problems"] == []


def test_a_region_or_a_name_that_is_not_there_is_said_and_not_passed_over() -> None:
    tables = regions() | {SHEET: [price(10, "all", "nowhere"), price(5, "gas", None, "pv_x"), rule("p", "base_rate", 0.01, "0-1", "gas_2")]}
    with pytest.raises(ExchangeError, match="row 1: region 'nowhere' is no value of province in buses; there are north, south"):
        dispatch_run(tables, step_of(0, hours=2, policy="p"))
    wrong = [r["wrong"] for r in view.policies(tables, "p", 2030)["rows"]]
    assert "region 'nowhere'" in wrong[0] and "leave_out names pv_x, which is no project and no plant" in wrong[1] and "names nothing" in wrong[2]
    tables["generators"].append({"name": "gas_2", "bus": "N", "carrier": "oil", "p_nom": 1, "marginal_cost": 5, "owner": "Wind"})
    assert "does not reach gas_2, which already stands" in view.policies(tables, "p", 2030)["rows"][2]["wrong"]
    checked = json.dumps(check_inputs(example() | {SHEET: [price(10, "all", "nowhere")]}, SETTINGS | {"policy": "p"})["problems"])
    assert "region 'nowhere'" in checked


def test_regions_are_those_of_the_market_and_without_them_the_buses() -> None:
    tables = regions()
    seen = view.policies(tables)
    assert seen["regions"] == [{"name": "north", "buses": 1}, {"name": "south", "buses": 1}] and seen["region_columns"] == ["province"] and seen["region_hint"] is None
    plain = tables | {"RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}]}
    seen = view.policies(plain)
    assert [r["name"] for r in seen["regions"]] == ["N", "S"] and "fill a column of the sheet buses" in seen["region_hint"] and "pasa_region_column" in seen["region_hint"]
    empty = tables | {"buses": [{"name": "N"}, {"name": "S"}]}
    assert view.policies(empty)["regions"] == [] and "has no values in province" in view.policies(empty)["region_hint"]
    # one name for different buses in two columns is no region
    twice = tables | {"buses": [b | {"zone": z} for b, z in zip(tables["buses"], ("south", "x"))], SHEET: [price(1, "all", "south")]}
    twice["RAGNAROK_SimMarket"] = [*tables["RAGNAROK_SimMarket"], {"name": "reserve.regionColumn", "value": "zone"}]
    assert "stands for different buses in province and zone" in view.policies(twice, "p", 2030)["rows"][0]["wrong"]


def test_whom_a_row_reaches_and_which_narrower_row_holds_there() -> None:
    tables = regions() | {SHEET: [price(10, "solar", None, "pv_s"), price(20, "pv_n"), rule("p", "base_rate", 0.01, "0-1", "solar", region="north")]}
    rows = view.policies(tables, "p", 2030)["rows"]
    assert rows[0]["reaches"] == [
        {"name": "pv_n", "kind": "project", "out": False, "by": 2}, {"name": "pv_s", "kind": "project", "out": True, "by": None},
        {"name": "pv_n", "kind": "plant", "out": False, "by": 2}, {"name": "pv_s", "kind": "plant", "out": True, "by": None}]
    # what acts when something is financed reaches no plant that stands
    assert rows[2]["reaches"] == [{"name": "pv_n", "kind": "project", "out": False, "by": None}]
    look = view.policies(tables, "p", 2030, {"instrument": "carbon_price", "applies_to": "all", "region": "north"})["look"]
    assert [(t["kind"], t["name"]) for t in look] == [("project", "pv_n"), ("plant", "pv_n"), ("plant", "gas")]


def test_a_contract_of_a_policy_covers_the_plants_its_row_holds_for() -> None:
    # GenB sells 60 MW at 40 and 110 MW at 80 for 12 h each from gas1, which is at S: a strike of 70 pays 8400.
    tables = day_tables("uniform", 1)
    tables["RAGNAROK_SimContracts"] = [*tables["RAGNAROK_SimContracts"], {"contract": "c", "kind": "cfd", "seller": "GenB", "buyer": "Kepco", "price": 70, "price_unit": "currency/MWh"}]
    bus = next(str(g["bus"]) for g in tables["generators"] if g["name"] == "gas1")
    other = next(str(b["name"]) for b in tables["buses"] if b["name"] != bus)

    def paid(*rows: dict[str, Any]) -> float:
        out = market_ledger.run(tables | {SHEET: list(rows)}, day_step(1, policy="p"))
        return sum(r["amount"] for r in out["ledger"] if r["reason"] == "cfd")

    def opens(whom: str = "all", **more: Any) -> dict[str, Any]:
        return rule("p", "long_contract", "c", "contract", whom, **more)

    full = paid(opens())
    assert full == pytest.approx(21600 - 13200)
    assert paid(opens(region=bus)) == paid(opens("gas1")) == paid(opens("GenB", region=f"{other}, {bus}")) == full
    assert paid(opens(region=other)) == paid(opens(leave_out="gas1")) == paid(opens(active="no")) == paid(opens("GenA")) == 0
    with pytest.raises(ExchangeError, match="both are long_contract for all in its region, and gas1 is in both"):
        paid(opens(region=bus), rule("p", "long_contract", "d", "contract", region=f"{other}, {bus}"))
    # a plant whose decision is known goes by that year, as its finance did; another by the year of operation
    assert paid(opens(from_year=2031)) == 0
    next(a for a in tables["state_assets"] if a["asset"] == "gas1")["decided_year"] = 2028
    assert paid(opens(to_year=2028)) == full and paid(opens(from_year=2029)) == 0
    # a fixed quantity does not follow the output, but it is for a plant all the same
    tables["RAGNAROK_SimContracts"][-1] |= {"quantity": 10, "quantity_unit": "MW"}
    assert paid(opens()) == pytest.approx(3600 - 1200) and paid(opens(leave_out="gas1")) == 0


def test_the_baseline_follows_region_and_leaving_out() -> None:
    """The case of test_market_baseline in which only a carbon price on the gas plant makes the project worth building."""
    capex = (105 * FULL - 20_000) / annuity(0.05, 20)
    tables = system(RAGNAROK_SimProjects=[project("new", capex=capex, co2=0)], carriers=[{"name": "gas", "co2_emissions": 0.5}, {"name": "new", "co2_emissions": 0}],
                    RAGNAROK_SimDemandPath=path((2033, 100, None)))

    def built(**more: Any) -> dict[Any, float]:
        return decide_year(tables | {SHEET: [rule("p", "carbon_price", 20, "currency/t", **more)]}, 2031, "p")[0]

    assert built(region="A") == built() == pytest.approx({("build", "new", 2031): 50})
    assert built(leave_out="gas") == {}


# ── choices as edits ──────────────────────────────────────────────────────────


def test_a_set_is_made_changed_and_a_row_removed() -> None:
    tables = world() | {SHEET: [rule("mine", "grid_fee", 3, "currency/MWh", note="kept")]}
    made = choose(tables, "values", policy=" K0 ", values={"investment_subsidy": "0.1", "interest_support": 0.01}, units={"investment_subsidy": "0-1"}, source="law 7", terms="real")
    assert made[SHEET][0] is tables[SHEET][0] or made[SHEET][0] == tables[SHEET][0]
    assert made[SHEET][1:] == [
        {"policy": "K0", "instrument": "investment_subsidy", "applies_to": "all", "value": 0.1, "unit": "0-1", "source": "law 7"},
        {"policy": "K0", "instrument": "interest_support", "applies_to": "all", "value": 0.01, "unit": "0-1", "source": "law 7", "terms": "real"}]
    assert edit.values(made, {"policy": "K0", "values": {"investment_subsidy": 0.1}})["ops"] == []
    assert edit.values(made, {"policy": "K0", "values": {"investment_subsidy": 0.2}})["ops"] == [{"op": "set", "row": 1, "column": "value", "value": 0.2}]
    more = choose(made, "values", policy="K0", applies_to="pv", from_year=2030, to_year=2035, values={"investment_subsidy": 50_000}, units={"investment_subsidy": "\ud1b5\ud654/MW"})
    assert more[SHEET][3] == {"policy": "K0", "instrument": "investment_subsidy", "applies_to": "pv", "value": 50_000, "unit": "currency/MW", "from_year": 2030, "to_year": 2035}
    gone = choose(more, "values", policy="K0", values={"investment_subsidy": None})
    assert [r["applies_to"] for r in gone[SHEET] if r["instrument"] == "investment_subsidy"] == ["pv"]
    # Korean unit words (the escapes: currency) are read; a row made by hand keeps its spelling, its other columns and its value where they say the same
    by_hand = world() | {SHEET: [rule("K", "investment_subsidy", "50000", "\ud1b5\ud654/MW", memo="x")]}
    assert edit.values(by_hand, {"policy": "K", "values": {"investment_subsidy": 50_000}, "units": {"investment_subsidy": "currency/MW"}})["ops"] == []


@pytest.mark.parametrize(("given", "said"), [
    ({"values": {"guarantee": 80}}, "must be 0 or more and 1 or less"),
    ({"values": {"guarantee_dscr": 0}}, "must be above 0"),
    ({"values": {"policy_loan_tenor": 12.5}}, "not a whole number"),
    ({"values": {"investment_subsidy": 5}}, "state its unit in units, one of currency/MW, 0-1"),
    ({"values": {"base_rate": 2}, "units": {"base_rate": "%"}}, "it can be 0-1"),
    ({"values": {"long_contract": "gone"}}, "is not in RAGNAROK_SimContracts; there are auction"),
    ({"values": {"policy_loan_lender": "Nobody"}}, "is not in RAGNAROK_SimActors; there are Sun, Wind, Bank, outside"),
    ({"values": {"grid_fee": 0.1}}, "no part reads"),
    ({"values": {"base_rate": 0.01}, "applies_to": "moon"}, "names nothing of the project"),
    ({"values": {"base_rate": 0.01}, "from_year": 2035, "to_year": 2030}, "is after to_year"),
    ({"values": {"base_rate": 0.01}, "from_year": 2030.5}, "is not a year"),
    ({"values": {"base_rate": None}}, "no row of base_rate for all to remove"),
    ({"values": {"base_rate": 0.01}, "color": 1}, "unknown field color"),
    ({"values": {"investment_subsidy": 0.1}, "units": {"investment_subsidy": "0-1"}, "terms": "real"}, "only a rate"),
    ({"values": {}}, "at least one instrument"),
    ({"policy": " ", "values": {"base_rate": 0.01}}, "name the policy set"),
])
def test_what_does_not_fit_is_refused(given: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        edit.values(with_policies(), {"policy": "new"} | given)


def test_two_rows_for_the_same_target_in_one_year_are_not_made() -> None:
    tables = world() | {SHEET: [rule("p", "base_rate", 0.02, "0-1", from_year=2030)]}
    with pytest.raises(ExchangeError, match=r"two rows in the same year .the other is row 1."):
        edit.values(tables, {"policy": "p", "from_year": 2035, "values": {"base_rate": 0.01}})
    tables = choose(tables, "move", policy="p", instrument="base_rate", from_year=2030, to={"to_year": 2034})
    tables = choose(tables, "values", policy="p", from_year=2035, values={"base_rate": 0.01})
    assert [held(tables, "p", year=y)["base_rate"][1] for y in (2034, 2035)] == [1, 2]
    with pytest.raises(ExchangeError, match="two rows in the same year"):
        edit.move(tables, {"policy": "p", "instrument": "base_rate", "from_year": 2035, "to": {"from_year": 2033}})
    off = choose(tables, "switch", policy="p", instrument="base_rate", from_year=2035, active=False)
    off = choose(off, "move", policy="p", instrument="base_rate", from_year=2035, to={"from_year": 2033})
    with pytest.raises(ExchangeError, match="two rows in the same year"):
        edit.switch(off, {"policy": "p", "instrument": "base_rate", "active": True})
    # rows that clashed before can still be given another value or switched off
    clash = world() | {SHEET: [rule("p", "base_rate", 0.02, "0-1"), rule("p", "base_rate", 0.01, "0-1", from_year=2030)]}
    assert choose(clash, "values", policy="p", values={"base_rate": 0.03})[SHEET][0]["value"] == 0.03
    assert choose(clash, "switch", policy="p", instrument="base_rate", from_year="", active="no")[SHEET][0]["active"] == "no"


def test_switching_keeps_the_numbers_and_writes_only_what_changes() -> None:
    tables = with_policies()
    off = edit.switch(tables, {"policy": "guarantee", "instrument": "guarantee", "active": False})
    assert {(o["op"], o["column"], o["value"]) for o in off["ops"]} == {("set", "active", "no")} and len(off["ops"]) == len(GUARANTEE)
    after = choose(tables, "switch", policy="guarantee", instrument="guarantee", active=False)
    assert [{k: v for k, v in r.items() if k != "active"} for r in after[SHEET]] == tables[SHEET]
    assert edit.switch(after, {"policy": "guarantee", "instrument": "guarantee", "active": "no"})["ops"] == []
    assert edit.switch(tables, {"policy": "guarantee", "instrument": "guarantee", "active": "yes"})["ops"] == []
    back = choose(after, "switch", policy="guarantee", instrument="guarantee", active=True)
    assert describe(back, "pv", 2030, "guarantee")["numbers"] == describe(tables, "pv", 2030, "guarantee")["numbers"]
    with pytest.raises(ExchangeError, match="loan has no row of guarantee; it has policy_loan_share for all"):
        edit.switch(tables, {"policy": "loan", "instrument": "guarantee", "active": False})


def test_a_block_moves_to_another_target_as_one() -> None:
    tables = choose(with_policies(), "move", policy="loan", instrument="policy_loan", applies_to="all", to={"applies_to": "solar", "from_year": 2030})
    assert {(r["applies_to"], r["from_year"]) for r in tables[SHEET] if r["policy"] == "loan"} == {("solar", 2030)}
    cleared = choose(tables, "move", policy="loan", instrument="policy_loan", to={"from_year": ""})
    assert {r["from_year"] for r in cleared[SHEET] if r["policy"] == "loan"} == {None}


def test_region_and_leaving_out_are_stated_moved_and_cleared() -> None:
    tables = regions() | {SHEET: []}
    tables = choose(tables, "values", policy="p", applies_to="solar", region=["north"], values={"carbon_price": 10}, leave_out="pv_n")
    assert tables[SHEET] == [{"policy": "p", "instrument": "carbon_price", "applies_to": "solar", "region": "north", "leave_out": "pv_n", "value": 10, "unit": "currency/t"}]
    # the region names the row: without it another row is meant
    tables = choose(tables, "values", policy="p", applies_to="solar", values={"carbon_price": 20})
    tables = choose(tables, "values", policy="p", applies_to="solar", region="north", values={"carbon_price": 11})
    assert [(r.get("region"), r["value"]) for r in tables[SHEET]] == [("north", 11), (None, 20)]
    moved = edit.move(tables, {"policy": "p", "instrument": "carbon_price", "applies_to": "solar", "region": "north", "to": {"region": "south, north", "leave_out": ""}})
    assert moved["ops"] == [{"op": "set", "row": 0, "column": "region", "value": "south, north"}, {"op": "set", "row": 0, "column": "leave_out", "value": None}]
    # the same values for another technology too
    both = choose(tables, "move", policy="p", instrument="carbon_price", region="north", to={"applies_to": "gas"}, also=True)
    assert both[SHEET][:2] == tables[SHEET] and both[SHEET][2] == {"policy": "p", "instrument": "carbon_price", "applies_to": "gas", "region": "north", "value": 11, "unit": "currency/t"}
    assert [r.get("active") for r in choose(tables, "switch", policy="p", instrument="carbon_price", region="", active=False)[SHEET]] == [None, "no"]
    assert len(choose(tables, "values", policy="p", applies_to="solar", region="north", values={"carbon_price": None})[SHEET]) == 1


@pytest.mark.parametrize(("given", "said"), [
    ({"region": "moon"}, "region 'moon' is no value of province in buses; there are north, south"),
    ({"leave_out": ["pv_x"]}, "leave_out names pv_x, which is no project and no plant"),
    ({"region": "north, south"}, "two rows in the same year and region .the other is row 1."),
    ({"region": ["a,b"]}, "has a comma"),
])
def test_a_region_or_name_that_does_not_fit_is_refused(given: dict[str, Any], said: str) -> None:
    tables = regions() | {SHEET: [price(10, "solar", "north")]}
    with pytest.raises(ExchangeError, match=said):
        edit.values(tables, {"policy": "p", "applies_to": "solar", "values": {"carbon_price": 5}} | given)


def test_a_return_of_equity_is_stated_like_any_other_and_shown_beside_that_of_the_project() -> None:
    tables = choose(world(), "values", policy="r", values={"equity_return": 1.5}, applies_to="pv", terms="real")
    seen = view.policies(tables, "r", 2030)
    row, one = seen["rows"][0], seen["projects"][0]["held"][0]
    assert row["wrong"] is None and row["block"] == "equity_return" and (one["value"], one["without"]) == (1.5, 0.09) and not seen["projects"][0]["wrong"]
    with pytest.raises(ExchangeError, match="must be above -1"):
        edit.values(tables, {"policy": "r", "applies_to": "pv", "values": {"equity_return": -1}})


def test_a_set_is_copied_renamed_and_deleted_whole() -> None:
    tables = with_policies()
    tables[SHEET] += [rule("contract", "grid_fee", 3, "currency/MWh", active="no", source="s")]
    two = choose(tables, "copy", policy="contract", new_name=" K1 ")
    assert two[SHEET][:len(tables[SHEET])] == tables[SHEET]
    assert two[SHEET][len(tables[SHEET]):] == [r | {"policy": "K1"} for r in tables[SHEET] if r["policy"] == "contract"]
    assert describe(two, "pv", 2030, "K1")["numbers"] == describe(tables, "pv", 2030, "contract")["numbers"]
    named = edit.rename(two, {"policy": "K1", "new_name": "K2"})
    assert named["renamed"] == {"from": "K1", "to": "K2"} and {o["column"] for o in named["ops"]} == {"policy"} and len(named["ops"]) == 2
    for kind in ("copy", "rename"):
        with pytest.raises(ExchangeError, match="there is a policy set loan already"):
            edit.KIND[kind](two, {"policy": "K1", "new_name": "loan"})
        with pytest.raises(ExchangeError, match="name the policy set"):
            edit.KIND[kind](two, {"policy": "K1", "new_name": " "})
    assert choose(two, "delete", policy="K1")[SHEET] == tables[SHEET]
    assert edit.delete(two, {"policy": "K1"})["notes"] == []
    assert "auction, so it is then in force without a policy" in edit.delete(tables, {"policy": "contract"})["notes"][0]
    with pytest.raises(ExchangeError, match="there is no policy set K9; there are subsidy"):
        edit.delete(tables, {"policy": "K9"})


# ── the address and the tools ─────────────────────────────────────────────────


def test_the_address_shows_and_plans_for_the_rows_it_is_given() -> None:
    api = TestClient(app)
    tables = with_policies()
    seen = api.post("/api/market/policies", json={"sessionId": "none", "sheets": tables, "policy": "loan", "year": 2030}).json()
    assert seen == json.loads(json.dumps(view.policies(tables, "loan", 2030))) and seen["projects"][0]["missing"] == {}
    body = {"sessionId": "none", "sheets": tables, "kind": "switch", "choice": {"policy": "loan", "instrument": "policy_loan", "active": False}}
    assert api.post("/api/market/policies/plan", json=body).json() == edit.switch(tables, body["choice"])
    body["choice"]["policy"] = "nothing"
    answer = api.post("/api/market/policies/plan", json=body)
    assert answer.status_code == 422 and "no such set" in answer.json()["detail"]
    assert api.post("/api/market/policies", json={"sessionId": "none"}).json()["sets"] == []


class _Client:
    """The API of a project held here: the plan comes from the backend's own code, and an edit is applied as the session store does it."""

    def __init__(self) -> None:
        self.tables, self.settings = with_policies() | {"buses": [{"name": "N"}]}, {"policy": "loan", "seed": 1}

    async def get_policy_sets(self, policy: str, year: int | None) -> Any:
        return view.policies(self.tables, policy, year)

    async def plan_policy_choice(self, kind: str, choice: dict[str, Any]) -> Any:
        return edit.KIND[kind](self.tables, choice)

    async def patch_sheet(self, name: str, ops: list[dict[str, Any]]) -> Any:
        self.tables[name] = _apply_ops(self.tables.get(name, []), ops)

    async def get_market_settings(self) -> Any:
        return {"settings": self.settings}

    async def set_market_settings(self, settings: dict[str, Any]) -> Any:
        self.settings = self.settings | settings


def test_the_tools_ask_first_and_make_the_same_edits_as_the_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp.tools.policy import market_policies as tools

    client = _Client()
    monkeypatch.setattr(tools, "get_client", lambda: client)
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "manual")
    before = copy.deepcopy(client.tables)
    asked = asyncio.run(tools.switch_policy_instrument("loan", "policy_loan", False))
    assert asked["status"] == "preview" and client.tables == before
    want = before
    for call, kind, choice in (
        (tools.switch_policy_instrument("loan", "policy_loan", False, confirm=True), "switch", {"policy": "loan", "instrument": "policy_loan", "active": False}),
        (tools.set_policy_values("loan", {"base_rate": 0.02}, applies_to="solar", from_year=2030, source="s", confirm=True), "values",
         {"policy": "loan", "values": {"base_rate": 0.02}, "applies_to": "solar", "from_year": 2030, "source": "s"}),
        (tools.move_policy_instrument("loan", "base_rate", to_applies_to="pv", to_to_year=2040, confirm=True), "move",
         {"policy": "loan", "instrument": "base_rate", "to": {"applies_to": "pv", "to_year": 2040}}),
        (tools.set_policy_values("loan", {"interest_support": 0.01}, region=["N"], leave_out=["pv"], confirm=True), "values",
         {"policy": "loan", "values": {"interest_support": 0.01}, "applies_to": "all", "region": "N", "leave_out": "pv"}),
        (tools.move_policy_instrument("loan", "interest_support", region="N", to_applies_to="solar", to_leave_out=[], also=True, confirm=True), "move",
         {"policy": "loan", "instrument": "interest_support", "region": "N", "to": {"applies_to": "solar", "leave_out": []}, "also": True}),
        (tools.switch_policy_instrument("loan", "interest_support", False, region="N", confirm=True), "switch",
         {"policy": "loan", "instrument": "interest_support", "region": "N", "active": False}),
        (tools.set_policy_rules("loan", "policy_loan", applies="chosen", allocation="bids", carry_over="no", confirm=True), "rules",
         {"policy": "loan", "block": "policy_loan", "applies": "chosen", "allocation": "bids", "carry_over": "no"}),
        (tools.set_policy_rules("loan", max_policies=1, confirm=True), "rules", {"policy": "loan", "max_policies": 1}),
        (tools.order_policies("loan", ["policy_loan"], confirm=True), "order", {"policy": "loan", "order": ["policy_loan"]}),
        (tools.set_policy_pair("loan", "policy_loan", "interest_support", False, confirm=True), "pair",
         {"policy": "loan", "first": "policy_loan", "second": "interest_support", "together": "no"}),
        (tools.set_policy_limit("loan", "policy_loan", 2031, mw=50, confirm=True), "limit", {"policy": "loan", "block": "policy_loan", "year": 2031, "mw": 50}),
        (tools.change_policy_set("copy", "loan", "K1", confirm=True), "copy", {"policy": "loan", "new_name": "K1"}),
        (tools.change_policy_set("rename", "loan", "K0", confirm=True), "rename", {"policy": "loan", "new_name": "K0"}),
        (tools.change_policy_set("delete", "K1", confirm=True), "delete", {"policy": "K1"}),
    ):
        done = asyncio.run(call)
        want = choose(want, kind, **choice)
        assert done["status"] == "applied" and client.tables == want
    assert client.settings == {"policy": "K0", "seed": 1}
    client.settings = {"policies": ["", "K0"]}  # a comparison of sets follows too
    asyncio.run(tools.change_policy_set("rename", "K0", "K2", confirm=True))
    assert client.settings == {"policies": ["", "K2"]}
    assert any("The run setting policies still names K2" in n for n in asyncio.run(tools.change_policy_set("delete", "K2"))["plan"]["notes"])
    asyncio.run(tools.change_policy_set("rename", "K2", "K0", confirm=True))
    shown = asyncio.run(tools.list_policy_sets("K0", 2030))
    assert [h["instrument"] for h in shown["projects"][0]["held"]] == ["base_rate"]
    assert "no project" in asyncio.run(tools.list_policy_sets("K0", 2030, project="x"))["error"]
    assert "no policy set" in asyncio.run(tools.list_policy_sets("K7"))["error"]


def test_the_sheet_has_the_column() -> None:
    column = next(c for c in definitions()[SHEET]["columns"] if c["name"] == "active")
    assert column["need"] == "no"


def test_a_priority_goes_before_the_narrower_row_and_settles_a_tie() -> None:
    tables = with_policies()
    tables[SHEET] = [rule("K0", "base_rate", 0.02, "0-1", priority=2), rule("K0", "base_rate", 0.03, "0-1", "pv"), rule("K0", "base_rate", 0.04, "0-1", from_year=2030, priority=1)]
    reach, s = Reach(tables), Subject("", "pv", "Sun", "generator", "solar", "A")
    rows = [(i, r) for i, r in enumerate(tables[SHEET], start=1)]
    assert [reach.first(rows, s, y).number for y in (2029, 2030)] == [1, 3]
    assert reach.first(rows[1:], s, 2029).number == 2


@pytest.mark.parametrize("name, value, unit", [("policy_loan_rate", -0.005, "0-1"), ("interest_support", -0.01, "0-1"), ("guarantee_dscr", 0.9, "-"), ("rec_price", -3, "currency/MWh")])
def test_a_rate_or_a_price_may_be_below_zero(name: str, value: float, unit: str) -> None:
    assert cell(name, value, unit) == value


# ── what the tests of the card are given ──────────────────────────────────────

CARD = REPO_ROOT / "frontend/Ragnarok_default/src/market/policy/support/market_policies/policies.fixture.json"


def card_example() -> dict[str, Any]:
    """Sheets with a set that has a wide and a narrow row, an incomplete guarantee and a row no part reads, and the answer for it."""
    tables = with_policies()
    tables["RAGNAROK_SimFinance"].append({**tables["RAGNAROK_SimFinance"][0], **RISK, "finance": "risky"})
    tables["RAGNAROK_SimProjects"].append({**tables["RAGNAROK_SimProjects"][0], "project": "pv2", "finance": "risky"})
    kept = {k: tables[k] for k in ("RAGNAROK_SimActors", "RAGNAROK_SimProjects", "RAGNAROK_SimFinance", "RAGNAROK_SimContracts")}
    kept[SHEET] = [rule("K0", "investment_subsidy", 0.1, "0-1"), rule("K0", "investment_subsidy", 0.2, "0-1", "pv"), rule("K0", "guarantee", 0.8, "0-1", active="no"),
                   rule("K0", "guarantee_risk_price", 0.01, "0-1"), rule("K0", "grid_fee", 3, "currency/MWh"), rule("K1", "base_rate", 0.02, "0-1"),
                   rule("K0", "carbon_price", 30, "currency/t", region="north", leave_out="old2")]
    kept["RAGNAROK_SimPolicyRules"] = [{"policy": "K0", "block": "investment_subsidy", "applies": "chosen"}, {"policy": "K0", "block": "carbon_price", "applies": "automatic"}]
    kept["RAGNAROK_SimPolicyLimits"] = [{"policy": "K0", "block": "investment_subsidy", "cost": 5e6}]
    kept["RAGNAROK_SimMarket"] = [{"name": "pasa_region_column", "value": "province"}]
    kept["buses"] = [{"name": "N", "province": "north"}, {"name": "S", "province": "south"}]
    kept["generators"] = [{"name": n, "carrier": "coal", "bus": "N", "owner": "Wind"} for n in ("old", "old2")]
    return {"sheets": kept, "answer": view.policies(kept, "K0", 2030)}


def test_the_card_is_tested_with_an_answer_of_the_server() -> None:
    assert json.loads(CARD.read_text(encoding="utf-8")) == card_example(), "run `python -m backend.tests.market.policy.test_market_policies`"


def test_emptied_policy_and_finance_number_fields_clear_to_unset_never_zero() -> None:
    from backend.market.policy.support.market_policies import rules as rule_edits

    sheets = card_example()["sheets"]
    cleared_limit = rule_edits.limit(sheets, {"policy": "K0", "block": "investment_subsidy", "year": None, "cost": None})
    assert cleared_limit["changes"][0]["after"]["cost"] is None
    cleared_bid = rule_edits.apply(
        {**sheets, "RAGNAROK_SimPolicyRules": [{"policy": "K0", "block": "investment_subsidy", "applies": "chosen", "highest_bid": 50000}]},
        {"policy": "K0", "block": "investment_subsidy", "highest_bid": None},
    )
    assert cleared_bid["changes"][0]["after"]["highest_bid"] is None


if __name__ == "__main__":
    CARD.write_text(json.dumps(card_example(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
