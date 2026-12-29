"""Everything the market has in one run: two companies that choose a technology and policies, and every way of public support, on one small system.

Coal stands in the north, next to a factory; the town is in the south behind a line. ``Sun`` and ``Wind`` may each build a solar plant or a wind farm, together at
most what the northern bus has room for. ``Seller`` buys at the market and sells to the factory and to the homes; ``Wires`` owns the line. A year is one day of four
snapshots. The dispatch, the finance, the ledger and the rules of the companies are the real ones. Skipped without the power pack.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

import pytest

from backend.app.exchange import OUTSIDE, Row, Tables
from backend.app.project_settings import mago_gate
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests._market_dispatch_case import with_words

_installed, _install_reason = mago_gate.mago_installed()
if not _installed:
    pytest.skip(str(_install_reason), allow_module_level=True)

LAST = 2032
CLOCK = ("00:00", "06:00", "12:00", "18:00")
SUN, AIR = (0.0, 0.6, 1.0, 0.0), (0.5, 0.3, 0.3, 0.6)
ACTORS = {"Sun": "entrant", "Wind": "entrant", "Coal": "generator", "Factory": "company", "Homes": "consumer", "Seller": "retail", "Wires": "grid", "State": "state"}
#: Room for new plants at the northern bus, beside the coal that stands there (MW).
COAL, ROOM = 400.0, 150.0


def _policy(instrument: str, value: Any, unit: str, **more: Any) -> Row:
    return {"policy": "K", "instrument": instrument, "applies_to": "all", "value": value, "unit": unit} | more


#: What each part of a policy set adds: rows of the policies, and the blocks of them that a company chooses.
PARTS: dict[str, tuple[list[Row], tuple[str, ...]]] = {
    "interest": ([_policy("interest_support", 0.02, "0-1")], ("interest_support",)),
    "guarantee": ([_policy("guarantee", 0.8, "0-1"), _policy("guarantee_spread", 0.01, "0-1"), _policy("guarantee_dscr", 1.1, "-"), _policy("guarantee_default", 0.01, "0-1"),
                   _policy("guarantee_loss", 0.5, "0-1"), _policy("guarantee_risk_price", 0.005, "0-1"), _policy("guarantee_fee", 0.002, "0-1")], ("guarantee",)),
    "loan": ([_policy("policy_loan_share", 0.5, "0-1"), _policy("policy_loan_rate", 0.02, "0-1"), _policy("policy_loan_tenor", 15, "year"), _policy("policy_loan_lender", "State", "actor")],
             ("policy_loan",)),
    "contract": ([_policy("long_contract", "auction", "contract")], ("long_contract",)),
    "ppa": ([_policy("ppa", "green", "offer")], ("ppa",)),
    "carbon": ([_policy("carbon_price", 20, "currency/t"), _policy("carbon_floor", 30, "currency/t"), _policy("carbon_paid_share", 0.5, "0-1"), _policy("carbon_receiver", "State", "actor")], ()),
    "lines": ([_policy("grid_grant_share", 0.4, "0-1"), _policy("grid_grant_payer", "State", "actor"), _policy("grid_loan_share", 0.3, "0-1"), _policy("grid_loan_rate", 0.01, "0-1"),
               _policy("grid_loan_tenor", 10, "year"), _policy("grid_loan_lender", "State", "actor")], ()),
    "tariff": ([], ()),
    "rps": ([], ()),
}


def example(*parts: str) -> Tables:
    """The system with these parts of a policy set."""
    times = [f"2030-01-10 {c}" for c in CLOCK]
    project = {"actor": "entrant", "max_mw": 100, "fixed_cost": 10_000, "variable_cost": 0, "lead_years": 0, "life_years": 20, "finance": "bank", "debt_energy": 0.9, "co2": 0}
    line = {"line": "ns", "source": "bank", "kind": "loan", "share": 1, "rate": 0.04, "years": 20, "provider": OUTSIDE}
    tables: Tables = {
        "snapshots": [{"snapshot": t, "objective": 6, "stores": 6, "generators": 6} for t in times],
        "carriers": [{"name": "coal", "co2_emissions": 0.36}, {"name": "gas", "co2_emissions": 0.2}, {"name": "solar"}, {"name": "wind"}],
        "buses": [{"name": "N"}, {"name": "S"}],
        "lines": [{"name": "ns", "bus0": "N", "bus1": "S", "x": 0.1, "s_nom": 200, "owner": "Wires"}],
        "generators": [
            {"name": "coal", "bus": "N", "carrier": "coal", "owner": "Coal", "p_nom": COAL, "marginal_cost": 45, "efficiency": 0.4},
            {"name": "gas", "bus": "S", "carrier": "gas", "owner": "Coal", "p_nom": 200, "marginal_cost": 80, "efficiency": 0.5},
            {"name": "sun", "bus": "N", "carrier": "solar", "owner": "Coal", "p_nom": 0}, {"name": "air", "bus": "N", "carrier": "wind", "owner": "Coal", "p_nom": 0}],
        "generators-p_max_pu": [{"snapshot": t, "sun": s, "air": a} for t, s, a in zip(times, SUN, AIR, strict=True)],
        "RAGNAROK_SimActors": [{"actor": a, "type": kind} for a, kind in ACTORS.items()],
        "RAGNAROK_SimShapes": [{"snapshot": t, "flat": 1} for t in times],
        "RAGNAROK_SimSites": [{"site": "works", "actor": "Factory", "bus": "N"}, {"site": "town", "actor": "Homes", "bus": "S"}],
        "RAGNAROK_SimDemands": [{"demand": "work", "site": "works", "use": "industry", "annual_mwh": 50 * 8760, "shape": "flat"},
                                {"demand": "live", "site": "town", "use": "homes", "annual_mwh": 250 * 8760, "shape": "flat"}],
        "RAGNAROK_SimProjects": [project | {"project": "pv", "carrier": "solar", "bus": "N", "capex": 450_000, "availability_like": "sun"},
                                 project | {"project": "wt", "carrier": "wind", "bus": "N", "capex": 550_000, "availability_like": "air"}],
        "RAGNAROK_SimBuildLimits": [{"kind": "total", "applies_to": "all", "bus": "N", "mw": COAL + ROOM}],
        "RAGNAROK_SimFinance": [{"finance": "bank", "base_rate": 0.03, "spread": 0.03, "max_debt_share": 0.6, "dscr": 1.3, "contract_dscr": 1.2, "contract_spread": 0.02, "tenor_years": 10, "equity_return": 0.08, "tax_rate": 0, "terms": "real"}],
        "RAGNAROK_SimOutlooks": [{"applies_to": "all", "price": "stated", "sells": "available", "curtailment": "ignored", "building": "ignored"}],
        "RAGNAROK_SimOutlookValues": [{"applies_to": "all", "year": y, "price": 60} for y in range(2029, LAST + 5)],
        "RAGNAROK_SimContracts": [{"contract": f"tariff_{b.lower()}", "kind": "tariff", "seller": "Seller", "buyer": b, "price": 90, "price_unit": "currency/MWh"} for b in ("Factory", "Homes")],
        "RAGNAROK_SimMarket": [{"name": n, "value": v} for n, v in (
            ("buyer", "Seller"), ("price_rule", "uniform"), ("constrained_on", "cost"), ("constrained_off", "none"), ("offer_rule", "cost"), ("shortage_value", 3000), ("policy_payer", "State"))],
        "RAGNAROK_SimRules": [{"applies_to": a, "stage": "LT", "decision": "apply", "rule": "best_profit_with_policies", "order": k} for k, a in enumerate(("Sun", "Wind"), start=1)],
        "RAGNAROK_SimRuleValues": [{"applies_to": "entrant", "decision": "apply", "name": n, "value": v, "unit": u} for n, v, u in (
            ("projects_a_year", 1, "-"), ("measure", 1, "-"), ("bid_margin_per_mwh", 0, "currency/MWh"), ("bid_margin_per_mw", 0, "currency/MW"), ("bid_margin_per_mw_year", 0, "currency/MW/year"))],
        "RAGNAROK_SimLines": [{"line": "ns", "actor": "Wires", "max_mw": 200, "capex": 100_000, "fixed_cost": 1000, "rate": 0.04, "lead_years": 1, "life_years": 20}],
        "RAGNAROK_SimLinePlan": [{"line": "ns", "year": 2031, "mw": 100}],
        "RAGNAROK_SimGridFinance": [line],
        "RAGNAROK_Sim_state_accounts": [{"actor": a, "account": k, "value": v, "rate": 0} for a in ACTORS for k, v in (("cash", 1e10), ("debt", 0))],
        "RAGNAROK_SimPolicies": [dict(r) for p in parts for r in PARTS[p][0]],
        "RAGNAROK_SimPolicyRules": [{"policy": "K", "block": b, "applies": "chosen"} for p in parts for b in PARTS[p][1]],
    }
    with_words(tables)
    if "contract" in parts:
        tables["RAGNAROK_SimContracts"].append({"contract": "auction", "kind": "cfd", "seller": "entrant", "buyer": "State", "price": 70, "price_unit": "currency/MWh", "years": 15})
    if "ppa" in parts:
        tables["RAGNAROK_SimPpaOffers"] = [{"offer": "green", "seller": "entrant", "buyer": "Factory", "years": 10}]
        tables["RAGNAROK_SimMarket"].append({"name": "ppa_price_rule", "value": "middle"})
    if "rps" in parts:
        tables["RAGNAROK_SimMarket"] += [{"name": "certificate_price_rule", "value": "stated"}, {"name": "certificate_price", "value": 8}]
        tables["RAGNAROK_SimObligations"] = [{"obligation": "rps", "applies_to": "Seller", "share": 0.1, "base": "sales", "penalty_price": 12, "penalty_to": "State"}]
        tables["RAGNAROK_SimCertificates"] = [{"applies_to": c, "weight": 1, "under_ppa": "seller", "under_long_contract": "buyer", "valid_years": 1} for c in ("solar", "wind")]
    if "carbon" in parts:
        tables["RAGNAROK_SimMarket"].append({"name": "carbon_in_offer", "value": "paid"})
    if "tariff" in parts:
        tables["RAGNAROK_SimTariffRules"] = [{"seller": "Seller", "costs": "purchases, grid", "line_owners": "Wires", "margin": 0.02, "energy_share": 0.8, "follow": 1}]
        tables["RAGNAROK_SimRefunds"] = [{"refund": "back", "payer": "Seller", "incomes": "tariff", "share": 0.01, "by": "all", "way": "mwh", "pay": "year_end"}]
    return tables


def settings_of(tables: Tables, **more: Any) -> dict[str, Any]:
    settings = {"fromYear": 2030, "toYear": LAST, "seriesYear": 2030, "days": "periods", "periods": [{"from": "01-10", "to": "01-10", "weight": 365}], "seed": 1, "actors": "mago"}
    return settings | ({"policy": "K"} if tables["RAGNAROK_SimPolicies"] else {}) | more


def problems(tables: Tables, **more: Any) -> list[str]:
    return check_inputs(tables, settings_of(tables, **more))["problems"]


def play(tables: Tables, name: str = "t", checked: bool = True) -> tuple[Simulation, list[Done]]:
    settings = settings_of(tables)
    assert not checked or check_inputs(tables, settings)["problems"] == []
    store = RunStore.create(name, tables, {"title": name, "session": "t", "settings": settings, "steps": 0})
    run, done = Simulation(tables, settings, resolve(tables, "mago"), name, history=store.history), []
    while not run.finished:
        before = run.state
        done.append(run.advance())
        store.save(done[-1], before, run.state, 0.0)
    return run, done


def ledger(done: Iterable[Done]) -> list[Row]:
    return [r for d in done for r in d.results.get("ledger", [])]


def sums(rows: list[Row]) -> Counter[tuple[str, str, str]]:
    out: Counter[tuple[str, str, str]] = Counter()
    for r in rows:
        out[r["reason"], r["payer"], r["receiver"]] += r["amount"]
    return out


def balances(tables: Tables, sheet: str) -> dict[str, float]:
    """Cash less the balance of the account ``debt`` by actor. Loans of projects and lines have tables of their own, and their money is in the ledger."""
    out = dict.fromkeys(ACTORS, 0.0)
    for r in tables[sheet]:
        out[r["actor"]] += r["value"] * {"cash": 1, "debt": -1}[r["account"]]
    return out


def closes(tables: Tables, run: Simulation, done: list[Done]) -> None:
    """Every payment has a payer and a receiver that are known and not the same, no kind of payment is negative, and the accounts moved by the ledger and by nothing else."""
    rows = ledger(done)
    for r in rows:
        assert r["payer"] != r["receiver"] and {r["payer"], r["receiver"]} <= {*ACTORS, OUTSIDE} and r["amount"] > 0, r
    moved = Counter({a: 0.0 for a in (*ACTORS, OUTSIDE)})
    for r in rows:
        moved[r["receiver"]] += r["amount"]
        moved[r["payer"]] -= r["amount"]
    assert sum(moved.values()) == pytest.approx(0, abs=1e-3)
    before, after = balances(tables, "RAGNAROK_Sim_state_accounts"), balances(run.state["tables"], "state_accounts")
    for a in ACTORS:
        assert after[a] - before[a] == pytest.approx(moved[a], abs=1e-2), a


def standing(run: Simulation) -> dict[str, Row]:
    return {a["asset"]: a for a in run.state["tables"]["state_assets"] if a["status"] != "retired" and a["mw"] > 0}


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))


def test_everything_acts_in_one_run() -> None:
    tables = example(*PARTS)
    run, done = play(tables)
    closes(tables, run, done)
    states, rows = run.state["tables"], ledger(done)
    paid = sums(rows)

    # Each company chose a technology and policies; the second found the use of the factory taken and half the room gone.
    plants, awards = standing(run), {(r["actor"], r["project"]): set(r["combination"].split(" + ")) for r in states["state_awards"]}
    assert set(awards) == {("Sun", "wt"), ("Wind", "pv")}
    assert awards["Sun", "wt"] - awards["Wind", "pv"] == {"ppa"} and awards["Wind", "pv"] == {"interest_support", "policy_loan", "guarantee", "long_contract"}
    asked = {r["actor"]: r["quantity"] for d in done if d.entry.year == 2030 for r in d.results.get("decisions", []) if r["kind"] == "apply"}
    assert asked == {"Sun": 100, "Wind": 50}
    # The room at the bus is used up and never exceeded.
    assert plants["wt"]["mw"] + plants["pv"]["mw"] == pytest.approx(ROOM) and sum(a["mw"] for a in plants.values() if a["component"] == "generators") == pytest.approx(COAL + 200 + ROOM)

    # The ppa: what the factory uses of the wind farm, in every hour the lesser of 50 MW and its output.
    (contract,) = [c for c in run.state["books"]["RAGNAROK_SimContracts"] if c["kind"] == "ppa"]
    mwh = [sum(6 * min(50 * 8760 / hours, 100 * x) for x in AIR) for hours in (8760, 8760, 8784)]  # the same yearly use over the hours of a leap year
    assert paid["ppa", "Factory", "Sun"] == pytest.approx(contract["price"] * 365 * sum(mwh), rel=1e-6)
    # The certificates: a tenth of what Seller sells, from Sun, from State which has those of the long contracts, or as a penalty.
    assert min(paid["certificates", "Seller", "Sun"], paid["certificates", "Seller", "State"]) > 0
    # Coal pays the floor of 30 for half of its emissions; gas does too where it runs.
    tonnes = sum(r["mw"] * 6 * 365 * {"coal": 0.9, "gas": 0.4}.get(r["asset"], 0) for d in done for r in d.results.get("dispatch", []))
    assert {k[1:] for k in paid if k[0].startswith("carbon")} == {("Coal", "State")} and paid["carbon", "Coal", "State"] == pytest.approx(0.5 * 30 * tonnes)

    # The line: State gives 40 %, lends 30 %, and the bank the rest. Wires has its yearly cost back from Seller, who has it from its customers.
    built = 100 * 100_000
    assert paid["building", "Wires", OUTSIDE] == pytest.approx(built) and paid["grant", "State", "Wires"] == pytest.approx(0.4 * built)
    assert (paid["loan", "State", "Wires"], paid["loan", OUTSIDE, "Wires"]) == (pytest.approx(0.3 * built), pytest.approx(0.3 * built))
    assert plants["ns"]["mw"] == 300 and any(r["mw"] and r["line"] == "ns" and r["status"] == "added" for r in states["state_grid"])
    fees = {r["year"]: r for r in states["state_grid_years"]}
    assert paid["grid_fee", "Seller", "Wires"] > 0 and set(fees) == {2030, 2031, 2032}
    # The tariff of 2031 follows the cost of 2030, and a part of it is paid for the capacity.
    bills = {y: sum(r["amount"] for r in rows if r["reason"] in ("tariff", "tariff_capacity") and str(r["time"]).startswith(str(y))) for y in (2030, 2031, 2032)}
    assert bills[2031] < bills[2030] and paid["tariff_capacity", "Homes", "Seller"] > 0
    # A hundredth of the income from the tariff goes back in the same year.
    for y in (2030, 2031, 2032):
        back = sum(r["amount"] for r in rows if r["reason"] == "refund" and str(r["time"]).startswith(str(y)))
        assert back == pytest.approx(0.01 * sum(r["amount"] for r in rows if r["reason"] == "tariff" and str(r["time"]).startswith(str(y))))


#: Policy sets of growing scope, with a payment that only they bring; ``None``: they change the rate of the bank loan of ``Sun``.
SETS: dict[str, tuple[tuple[str, ...], tuple[str, str, str] | None]] = {
    "none": ((), None),
    "interest support": (("interest",), None),
    "guarantee": (("interest", "guarantee"), None),
    "policy loan": (("interest", "guarantee", "loan"), ("loan", "State", "Sun")),
    "long contract": (("interest", "guarantee", "loan", "contract"), ("cfd", "State", "Sun")),
    "carbon floor": (("interest", "guarantee", "loan", "contract", "carbon"), ("carbon", "Coal", "State")),
    "public money for lines": (("interest", "guarantee", "loan", "contract", "carbon", "lines"), ("grant", "State", "Wires")),
    "tariff and refund": (("interest", "guarantee", "loan", "contract", "carbon", "lines", "tariff"), ("refund", "Seller", "Homes")),
    "all": (tuple(PARTS), ("ppa", "Factory", "Sun")),
}


@pytest.mark.parametrize("name", SETS)
def test_policy_sets_of_growing_scope_each_finish(name: str) -> None:
    parts = SETS[name][0]
    tables = example(*parts)
    run, done = play(tables)
    closes(tables, run, done)
    assert done[-1].entry.year == LAST
    paid, order = sums(ledger(done)), list(SETS)
    for other, (_, payment) in SETS.items():
        if payment is not None:
            brought = order.index(other) <= order.index(name)
            assert (paid[payment] > 0) == brought, (other, payment)
    # 3 % and a spread of 3 %, or of 1 % with the guarantee and its fee of 0.2 %; less the support of 2 %.
    rate = next(r["rate"] for r in run.state["tables"]["state_loans"] if r["borrower"] == "Sun" and r["lender"] == OUTSIDE)
    assert rate == pytest.approx({"none": 0.06, "interest support": 0.04}.get(name, 0.022))
    awarded = {b for r in run.state["tables"]["state_awards"] for b in r["combination"].split(" + ")}
    chosen = {b for p in parts for b in PARTS[p][1]}
    assert awarded <= {*chosen, "none"} and (not chosen or awarded & chosen)
    assert sum(a["mw"] for a in standing(run).values() if a["asset"].split()[0] in ("pv", "wt")) <= ROOM * (1 + 1e-9)


@pytest.mark.parametrize(("sheet", "column", "parts", "said"), [
    ("RAGNAROK_SimProjects", "debt_energy", (), "debt_energy is blank (the project uses debt)"),
    ("RAGNAROK_SimProjects", "co2", ("carbon",), "co2 is blank (the carbon price of K is for this project)"),
    ("RAGNAROK_SimFinance", "contract_dscr", ("contract",), "contract_dscr is blank (contract auction covers pv)"),
    ("RAGNAROK_SimFinance", "contract_spread", ("contract",), "contract_spread is blank (contract auction covers pv)"),
])
def test_a_blank_that_would_stop_the_run_is_found_before_it_in_the_same_words(sheet: str, column: str, parts: tuple[str, ...], said: str) -> None:
    tables = example(*parts)
    assert problems(tables) == []
    for r in tables[sheet]:
        del r[column]
    found = problems(tables)
    assert found[0] == f"{sheet}, row 1: {said}" and len(found) == len(tables[sheet])
    with pytest.raises(ValueError) as stopped:
        play(tables, checked=False)
    assert found[0] in str(stopped.value)


def test_a_blank_that_nothing_needs_is_no_problem() -> None:
    tables = example("interest", "guarantee", "loan")
    del tables["RAGNAROK_SimFinance"][0]["contract_dscr"], tables["RAGNAROK_SimFinance"][0]["contract_spread"]
    for r in tables["RAGNAROK_SimProjects"]:
        del r["co2"]
    assert problems(tables) == []
    # without a loan nobody asks for its terms, also where a contract covers the project
    tables = example("contract")
    tables["RAGNAROK_SimFinance"][0] |= {"max_debt_share": 0, "contract_dscr": None, "contract_spread": None}
    for r in tables["RAGNAROK_SimProjects"]:
        del r["debt_energy"]
    assert problems(tables) == []


def test_a_ppa_that_may_be_signed_needs_the_loan_terms_of_a_contract() -> None:
    tables = example("ppa")
    del tables["RAGNAROK_SimFinance"][0]["contract_dscr"]
    assert problems(tables) == ["RAGNAROK_SimFinance, row 1: contract_dscr is blank (a ppa by offer green may cover pv)"]
    tables["RAGNAROK_SimPpaOffers"][0]["seller"] = "Coal"  # who builds none of them
    assert not any("contract_dscr" in p for p in problems(tables))


def test_a_later_carbon_price_is_found_and_an_optimised_lt_is_asked_for_what_it_reads() -> None:
    tables = example()
    tables["RAGNAROK_SimPolicies"] = [_policy("carbon_price", 20, "currency/t", from_year=LAST)]
    for r in tables["RAGNAROK_SimProjects"]:
        del r["co2"]
    assert [p[:36] for p in problems(tables)] == ["RAGNAROK_SimProjects, row 1: co2 is ", "RAGNAROK_SimProjects, row 2: co2 is "]
    tables["RAGNAROK_SimBaseline"] = [{"name": "project_cost", "value": "no_policy"}]
    assert not any("co2 is blank" in p for p in problems(tables, stages={"LT": "optimise"}))
    tables["RAGNAROK_SimBaseline"] = [{"name": "project_cost", "value": "policy"}]
    assert any("co2 is blank" in p for p in problems(tables, stages={"LT": "optimise"}))


def test_without_lt_only_a_plant_that_waits_needs_its_loan() -> None:
    tables = example()
    for r in tables["RAGNAROK_SimProjects"]:
        del r["debt_energy"]
    assert not any("debt_energy" in p for p in problems(tables, stages={"LT": "off"}))
    stands = [{"asset": g["name"], "component": "generators", "actor": g["owner"], "status": "running", "mw": g["p_nom"]} for g in tables["generators"]]
    tables["RAGNAROK_Sim_state_assets"] = [*stands, {"asset": "wt", "component": "generators", "actor": "Wind", "status": "waiting", "mw": 50, "project": "wt", "decided_year": 2029}]
    found = [p for p in problems(tables, stages={"LT": "off"}) if "debt_energy" in p]
    assert found == ["RAGNAROK_SimProjects, row 2: debt_energy is blank (the project uses debt)"]
