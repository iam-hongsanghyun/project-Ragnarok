"""Policy sets: one list of instruments, a row that is off for every reader, which row holds for a project, and choices as edits of the sheet."""

from __future__ import annotations

import ast
import asyncio
import copy
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.core.session.session_store import _apply_ops
from backend.app.main import app
from backend.app.market.exchange import ExchangeError, Tables, definitions
from backend.app.market.exchange import policy_instruments as listed
from backend.app.market.market_baseline.costs import project_cost
from backend.app.market.market_baseline.system import policy_charge
from backend.app.market.market_clock.inputs import check_inputs
from backend.app.market.market_clock.runner import Simulation
from backend.app.market.market_dispatch import run as dispatch_run
from backend.app.market.market_ledger.contracts import in_force
from backend.app.market.market_policies import edit, view
from backend.app.market.project_finance import compare, describe
from backend.app.market.project_finance.formulas import FORMULAS
from backend.app.market.project_finance.inputs import rows_of
from backend.paths import REPO_ROOT
from backend.tests._market_dispatch_case import case, smp, step_of
from backend.tests._market_example import sheets as example
from backend.tests.test_market_clock import PARTS, SETTINGS
from backend.tests.test_market_finance_risk import RISK
from backend.tests.test_market_project_finance import (
    GUARANTEE,
    LOAN,
    POLICIES,
    rule,
    with_policies,
    world,
)

SHEET = listed.SHEET
MARKET = REPO_ROOT / "backend/app/market"


def choose(tables: Tables, kind: str, **given: Any) -> Tables:
    """The sheets after a choice, edited as the session store does it."""
    plan = edit.KIND[kind](tables, given)
    return tables | {plan["sheet"]: _apply_ops(tables.get(plan["sheet"], []), plan["ops"])}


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

    for path in MARKET.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        finance = path.parent.name == "project_finance"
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
    assert _instruments_read() == set(listed.entries())
    with pytest.raises(LookupError):
        listed.entry("guarante")


def test_the_list_is_whole() -> None:
    groups = {g["group"] for g in listed.listed()["groups"]}
    blocks = {b["block"]: b for b in listed.listed()["blocks"]}
    assert {b["group"] for b in blocks.values()} == groups
    for e in listed.entries().values():
        assert e["block"] in blocks and e["units"] and e["about"] and e["meaning"] and e["kind"] in ("number", "whole", "contract", "actor")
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
    for path in (REPO_ROOT / "frontend/Ragnarok_default/src/features/market/market_policies").glob("*.ts*"):
        if ".test." not in path.name:
            text = path.read_text(encoding="utf-8")
            assert not [n for n in names if n in text], path.name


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


def test_a_plant_is_a_target_of_the_carbon_price_only() -> None:
    tables = world() | {"generators": [{"name": "old", "carrier": "coal"}]}
    made = choose(tables, "values", policy="p", applies_to="old", values={"carbon_price": 30})
    assert view.policies(made, "p", 2030)["rows"][0]["wrong"] is None and view.policies(made, "p", 2030)["rows"][0]["target"] == "plant"
    with pytest.raises(ExchangeError, match="'old' names nothing of the project; there are all, solar, entrant, finance, Sun"):
        edit.values(tables, {"policy": "p", "applies_to": "old", "values": {"base_rate": 0.01}})


# ── choices as edits ──────────────────────────────────────────────────────────


def test_a_set_is_made_changed_and_a_row_removed() -> None:
    tables = world() | {SHEET: [rule("mine", "grid_fee", 3, "통화/MWh", note="kept")]}
    made = choose(tables, "values", policy=" K0 ", values={"investment_subsidy": "0.1", "interest_support": 0.01}, units={"investment_subsidy": "0-1"}, source="law 7", terms="real")
    assert made[SHEET][0] is tables[SHEET][0] or made[SHEET][0] == tables[SHEET][0]
    assert made[SHEET][1:] == [
        {"policy": "K0", "instrument": "investment_subsidy", "applies_to": "all", "value": 0.1, "unit": "0-1", "source": "law 7"},
        {"policy": "K0", "instrument": "interest_support", "applies_to": "all", "value": 0.01, "unit": "0-1", "source": "law 7", "terms": "real"}]
    assert edit.values(made, {"policy": "K0", "values": {"investment_subsidy": 0.1}})["ops"] == []
    assert edit.values(made, {"policy": "K0", "values": {"investment_subsidy": 0.2}})["ops"] == [{"op": "set", "row": 1, "column": "value", "value": 0.2}]
    more = choose(made, "values", policy="K0", applies_to="pv", from_year=2030, to_year=2035, values={"investment_subsidy": 50_000}, units={"investment_subsidy": "통화/MW"})
    assert more[SHEET][3] == {"policy": "K0", "instrument": "investment_subsidy", "applies_to": "pv", "value": 50_000, "unit": "currency/MW", "from_year": 2030, "to_year": 2035}
    gone = choose(more, "values", policy="K0", values={"investment_subsidy": None})
    assert [r["applies_to"] for r in gone[SHEET] if r["instrument"] == "investment_subsidy"] == ["pv"]
    # a row made by hand keeps its spelling, its other columns and its value where they say the same
    by_hand = world() | {SHEET: [rule("K", "investment_subsidy", "50000", "통화/MW", memo="x")]}
    assert edit.values(by_hand, {"policy": "K", "values": {"investment_subsidy": 50_000}, "units": {"investment_subsidy": "currency/MW"}})["ops"] == []


@pytest.mark.parametrize(("given", "said"), [
    ({"values": {"guarantee": 80}}, "must be 0 or more and 1 or less"),
    ({"values": {"guarantee_dscr": 0.9}}, "must be 1 or more"),
    ({"values": {"policy_loan_tenor": 12.5}}, "not a whole number"),
    ({"values": {"investment_subsidy": 5}}, "state its unit in units, one of currency/MW, 0-1"),
    ({"values": {"base_rate": 2}, "units": {"base_rate": "%"}}, "it can be 0-1"),
    ({"values": {"long_contract": "gone"}}, "is not in RAGNAROK_SimContracts; there are auction"),
    ({"values": {"policy_loan_lender": "Nobody"}}, "is not in RAGNAROK_SimActors; there are Sun, Wind, Bank, outside"),
    ({"values": {"equity_return": 0.1}}, "no part reads"),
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
    with pytest.raises(ExchangeError, match="two rows in the same year .the other is row 1."):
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
        self.tables, self.settings = with_policies(), {"policy": "loan", "seed": 1}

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
    from backend.mcp.tools.market import market_policies as tools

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
        (tools.change_policy_set("copy", "loan", "K1", confirm=True), "copy", {"policy": "loan", "new_name": "K1"}),
        (tools.change_policy_set("rename", "loan", "K0", confirm=True), "rename", {"policy": "loan", "new_name": "K0"}),
        (tools.change_policy_set("delete", "K1", confirm=True), "delete", {"policy": "K1"}),
    ):
        done = asyncio.run(call)
        want = choose(want, kind, **choice)
        assert done["status"] == "applied" and client.tables == want
    assert client.settings == {"policy": "K0", "seed": 1}
    shown = asyncio.run(tools.list_policy_sets("K0", 2030))
    assert [h["instrument"] for h in shown["projects"][0]["held"]] == ["base_rate"]
    assert "no project" in asyncio.run(tools.list_policy_sets("K0", 2030, project="x"))["error"]
    assert "no policy set" in asyncio.run(tools.list_policy_sets("K7"))["error"]


def test_the_sheet_has_the_column() -> None:
    column = next(c for c in definitions()[SHEET]["columns"] if c["name"] == "active")
    assert column["need"] == "no"


# ── what the tests of the card are given ──────────────────────────────────────

CARD = REPO_ROOT / "frontend/Ragnarok_default/src/features/market/market_policies/policies.fixture.json"


def card_example() -> dict[str, Any]:
    """Sheets with a set that has a wide and a narrow row, an incomplete guarantee and a row no part reads, and the answer for it."""
    tables = with_policies()
    tables["RAGNAROK_SimFinance"].append({**tables["RAGNAROK_SimFinance"][0], **RISK, "finance": "risky"})
    tables["RAGNAROK_SimProjects"].append({**tables["RAGNAROK_SimProjects"][0], "project": "pv2", "finance": "risky"})
    kept = {k: tables[k] for k in ("RAGNAROK_SimActors", "RAGNAROK_SimProjects", "RAGNAROK_SimFinance", "RAGNAROK_SimContracts")}
    kept[SHEET] = [rule("K0", "investment_subsidy", 0.1, "0-1"), rule("K0", "investment_subsidy", 0.2, "0-1", "pv"), rule("K0", "guarantee", 0.8, "0-1", active="no"),
                   rule("K0", "guarantee_risk_price", 0.01, "0-1"), rule("K0", "grid_fee", 3, "currency/MWh"), rule("K1", "base_rate", 0.02, "0-1")]
    kept["generators"] = [{"name": "old", "carrier": "coal"}]
    return {"sheets": kept, "answer": view.policies(kept, "K0", 2030)}


def test_the_card_is_tested_with_an_answer_of_the_server() -> None:
    assert json.loads(CARD.read_text(encoding="utf-8")) == card_example(), "run `python -m backend.tests.test_market_policies`"


if __name__ == "__main__":
    CARD.write_text(json.dumps(card_example(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
