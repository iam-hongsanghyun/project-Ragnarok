"""A ppa among the policies a company chooses from, by hand (``_contract_example``: 100 MW give 960 MWh a day, 600 of them in hours and MW the factory uses).

Two projects ``pv`` and ``pv2`` are alike. At a market price of 50 and an investment of 500 000 currency/MW both pay in the market.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.market.companies import market_ledger
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.companies.project_finance import run as finance
from backend.market.policy.support.policy_choice import describe, problems, settle
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.tests._contract_example import match_tables, offer, step

DAYS = 365
#: Worth on the start-up day of 1 currency a year over 20 years at 10%.
ANNUITY = (1 - 1.1**-20) / 0.1
CFD: Row = {"contract": "auction", "kind": "cfd", "seller": "entrant", "buyer": "Pool", "price": 60, "price_unit": "currency/MWh", "years": 20}


def policy(instrument: str, value: Any, unit: str, **more: Any) -> Row:
    return {"policy": "K", "instrument": instrument, "applies_to": "all", "value": value, "unit": unit} | more


def case(*offers: Row, chosen: tuple[str, ...] = ("ppa", "long_contract"), pairs: tuple[tuple[str, str], ...] = (("ppa", "long_contract"),), rules: tuple[Row, ...] = (),
         limits: tuple[Row, ...] = (), policies: tuple[Row, ...] = (), **more: Any) -> Tables:
    tables = match_tables(list(offers) or [offer(seller="entrant")], contracts=[dict(CFD)], **more)
    first = tables["RAGNAROK_SimProjects"][0]
    has = {r["block"] for r in rules}
    return tables | {
        "RAGNAROK_SimProjects": [first, first | {"project": "pv2"}],
        "RAGNAROK_SimPolicies": [policy("ppa", "o", "offer"), policy("long_contract", "auction", "contract"), *policies],
        "RAGNAROK_SimPolicyRules": [*({"policy": "K", "block": b, "applies": "chosen"} for b in chosen if b not in has), *({"policy": "K"} | r for r in rules)],
        "RAGNAROK_SimPolicyPairs": [{"policy": "K", "first": a, "second": b} for a, b in pairs], "RAGNAROK_SimPolicyLimits": [{"policy": "K"} | r for r in limits],
    }


def options(tables: Tables, project: str = "pv") -> dict[str, Row]:
    return {r["combination"]: r for r in describe(tables, project, 2030, "K")["options"]}


def ask(project: str, combination: str, rank: int = 1, mw: float = 100, **more: Any) -> Row:
    return {"step": 1, "actor": "Sun", "kind": "apply", "subject": project, "quantity": mw, "unit": "MW", "combination": combination, "rank": rank} | more


def shared(tables: Tables, *decisions: Row) -> tuple[Any, dict[str, list[Row]]]:
    out = settle(tables, step("2030-01-01", "LT") | {"policy": "K"}, list(decisions))
    said: dict[str, list[Row]] = {}
    for r in out.tables["policy_requests"]:
        said.setdefault(r["project"], []).append(r)
    return out, said


def test_the_ppa_beats_the_long_contract_and_a_higher_grid_charge_turns_it_round() -> None:
    found = options(case())
    assert set(found) == {"none", "long_contract", "ppa"}  # the pair is not allowed
    # The auction pays 60 for all 9.6 MWh a day, 10 more than the market; so the ppa has to bring 6 h x p + 3.6 x 50 = 9.6 x 60.
    lowest = (9.6 * 60 - 3.6 * 50) / 6
    ppa = found["ppa"]
    assert (ppa["lowest_price"], ppa["highest_price"]) == (pytest.approx(lowest), pytest.approx(100))
    assert (ppa["buyer"], ppa["contract_price"], ppa["contract_mw"]) == ("Factory", pytest.approx((lowest + 100) / 2), pytest.approx(50))
    assert ppa["contract_mwh"] == pytest.approx(600 * DAYS)
    gain = (100 - lowest) / 2 * 6 * DAYS * ANNUITY
    assert ppa["equity_profit"] - found["long_contract"]["equity_profit"] == pytest.approx(gain)
    # With 40 for the grid the factory pays 60 at most, and the seller would rather have the auction.
    dear = options(case(offer(seller="entrant", grid_charge=40, grid_charge_to="Grid")))
    assert dear["ppa"]["available"] == "no" and "is above the highest of Factory, 60" in dear["ppa"]["why"]
    assert max((r for r in dear.values() if r["available"] == "yes"), key=lambda r: r["equity_profit"])["combination"] == "long_contract"


def test_two_projects_and_a_buyer_with_use_for_one() -> None:
    tables = case()
    assert all(options(tables, p)["ppa"]["available"] == "yes" for p in ("pv", "pv2"))  # the first look: each alone
    out, said = shared(tables, ask("pv", "ppa"), ask("pv", "long_contract", 2), ask("pv2", "ppa"), ask("pv2", "long_contract", 2))
    assert [r["outcome"] for r in said["pv"]] == ["selected", "not_used"]
    assert [r["outcome"] for r in said["pv2"]] == ["refused", "selected"] and "larger gain signed first" in said["pv2"][0]["why"]
    contract, = out.contracts
    assert (contract["subject"], contract["quantity"], contract["years"]) == ("pv", pytest.approx(50), 20)
    assert {a["project"]: a["combination"] for a in out.tables["state_awards"]} == {"pv": "ppa", "pv2": "long_contract"}
    assert contract["price"] == pytest.approx(said["pv"][0]["contract_price"]) == pytest.approx(options(tables)["ppa"]["contract_price"])


def test_the_last_choice_refused_builds_nothing() -> None:
    out, said = shared(case(), ask("pv", "ppa"), ask("pv2", "ppa"))
    assert [d["subject"] for d in out.decisions] == ["pv"] and said["pv2"][0]["outcome"] == "refused"


@pytest.mark.parametrize(("least", "built"), [(None, "long_contract"), (20, "ppa"), (21, "long_contract")])
def test_less_energy_than_alone_goes_to_the_next_choice_unless_it_is_accepted(least: float | None, built: str) -> None:
    # The factory uses 80 MW. pv sells 60 and 80 of it, so 20 MW are left in the morning and none at noon; pv2 of 60 MW alone would sell 36 and 60.
    out, said = shared(case(use=80.0), ask("pv", "ppa"), ask("pv2", "ppa", mw=60, least_mw=least), ask("pv2", "long_contract", 2, mw=60))
    assert said["pv"][0]["contract_mwh"] == pytest.approx((60 + 80) * 6 * DAYS)
    got = next(r for r in said["pv2"] if r["outcome"] == "selected")
    assert got["combination"] == built
    if built == "ppa":
        assert (got["contract_mw"], got["contract_mwh"]) == (pytest.approx(20), pytest.approx(20 * 6 * DAYS)) and len(out.contracts) == 2
    else:
        assert f"{120 * DAYS:.6g} of the {96 * 6 * DAYS:.6g} MWh" in said["pv2"][0]["why"]


def test_a_limit_and_the_buyers_are_shared_out_together() -> None:
    """Only 100 MW may sell under a ppa. Who has them by priority finds no partner, so they are free for the other."""
    offers = (offer(seller="entrant", subject="pv2"),)
    tables = case(*offers, rules=({"block": "ppa", "applies": "chosen", "allocation": "priority", "carry_over": "no"},), limits=({"block": "ppa", "mw": 100},))
    for p, place in zip(tables["RAGNAROK_SimProjects"], (1, 2), strict=True):
        p["priority"] = place
    _, said = shared(tables, ask("pv", "ppa"), ask("pv", "none", 2), ask("pv2", "ppa"))
    assert [r["outcome"] for r in said["pv"]] == ["refused", "selected"] and "no offer is for this project" in said["pv"][0]["why"]
    assert said["pv2"][0]["outcome"] == "selected"


def test_a_pair_that_is_allowed_splits_the_energy_and_one_that_is_not_is_no_choice() -> None:
    with pytest.raises(ExchangeError, match="long_contract"):
        shared(case(), ask("pv", "ppa + long_contract"))
    found = options(case(pairs=()))
    both = found["long_contract + ppa"] if "long_contract + ppa" in found else found["ppa + long_contract"]
    # The auction pays 60 for what the factory does not take, so the seller signs from 60 on; 80 is the middle. Each MWh is sold once.
    assert both["contract_price"] == pytest.approx(80)
    assert both["expected_price"] == pytest.approx((6 * 80 + 3.6 * 60) / 9.6)


@pytest.mark.parametrize("who", ["seller", "buyer"])
def test_certificates_of_ppa_energy_follow_the_setting_and_the_price_used_is_said(who: str) -> None:
    tables = case()
    tables["RAGNAROK_SimMarket"] += [{"name": "certificate_price_rule", "value": "stated"}, {"name": "certificate_price", "value": 7}]
    tables["RAGNAROK_SimObligations"] = [{"obligation": "rps", "applies_to": "Retail", "share": 0.1, "base": "use", "penalty_price": 9, "penalty_to": "outside"}]
    tables["RAGNAROK_SimCertificates"] = [{"applies_to": "solar", "weight": 1, "under_ppa": who, "under_long_contract": "buyer"}]
    found = options(tables)
    assert found["none"]["expected_price"] == pytest.approx(57) and found["none"]["certificate_price"] == 7
    assert found["long_contract"]["expected_price"] == pytest.approx(60) and found["long_contract"].get("certificate_price") is None
    ppa = found["ppa"]
    assert ppa["expected_price"] == pytest.approx((6 * (ppa["contract_price"] + (7 if who == "seller" else 0)) + 3.6 * 57) / 9.6)


def test_what_the_policy_leaves_open_is_named_before_a_run() -> None:
    assert problems(case(), "K", [2030])[0] == []
    mandatory = case(chosen=("long_contract",))
    assert any("ppa of K is mandatory" in p for p in problems(mandatory, "K", [2030])[0])
    unknown = case()
    unknown["RAGNAROK_SimPolicies"][0]["value"] = "o, x"
    assert any("x is not in RAGNAROK_SimPpaOffers" in p for p in problems(unknown, "K", [2030])[0])
    no_rule = case()
    no_rule["RAGNAROK_SimMarket"].pop()
    assert any("ppa_price_rule" in p for p in problems(no_rule, "K", [2030])[0])


# ── through the clock, with the real dispatch and ledger ──────────────────────
YEARS = {"fromYear": 2030, "toYear": 2032, "seriesYear": 2030, "days": "all", "seed": 1, "actors": "table", "policy": "K"}


def model(**more: Any) -> Tables:
    """The case with a coal plant that stands, as sheets of a project: one day stands for a year."""
    tables = case(**more)
    for name in ("state_assets", "state_accounts", "state_balances", "dispatch", "prices", "demand"):
        tables.pop(name, None)
    tables["generators"][0]["owner"] = "Coal"  # gives the hours of the sun only
    tables["generators"].append({"name": "coal", "bus": "N", "carrier": "coal", "owner": "Coal", "marginal_cost": 50, "p_nom": 500})
    tables["RAGNAROK_SimSites"].append({"site": "town", "actor": "Retail", "bus": "N"})  # takes what the solar plants give besides
    tables["RAGNAROK_SimDemands"].append({"demand": "homes", "site": "town", "use": "base", "annual_mwh": 300 * 8760, "shape": "flat"})
    tables["lines"] = [{"name": "wire", "bus0": "N", "bus1": "S", "x": 0.1, "s_nom": 1000}]
    tables["RAGNAROK_SimMarket"] += [{"name": "offer_rule", "value": "cost"}, {"name": "price_setting", "value": "units"}, {"name": "shortage_value", "value": 3000, "unit": "currency/MWh"}]
    tables["RAGNAROK_SimOutlookValues"].insert(0, {"applies_to": "all", "year": 2029, "price": 50})
    tables["RAGNAROK_Sim_state_accounts"] = [{"actor": a["actor"], "account": k, "value": v, "rate": 0} for a in tables["RAGNAROK_SimActors"] for k, v in (("cash", 1e12), ("debt", 0))]
    return tables


def go(tables: Tables, wishes: dict[int, list[Row]], finance_part: Any = finance) -> tuple[Simulation, dict[int, Tables]]:
    def decide(_tables: Tables, now: Row) -> Tables:
        mine = wishes.get(int(now["start"][:4]), []) if now["stage"] == "LT" else []
        return {"decisions": [r | {"step": now["step"]} for r in mine]}

    assert check_inputs(tables, YEARS)["problems"] == []
    sim = Simulation(tables, YEARS, Parts(decide, market_dispatch.run, market_ledger.run, finance_part), "t")
    out: dict[int, Tables] = {}
    while not sim.finished:
        done = sim.advance()
        for name, rows in done.results.items():
            out.setdefault(done.entry.year, {}).setdefault(name, []).extend(rows)
    return sim, out


def signed(sim: Simulation) -> list[Row]:
    return [c for c in sim.state["books"]["RAGNAROK_SimContracts"] if c["kind"] == "ppa"]


def test_three_years_with_the_real_dispatch_and_ledger() -> None:
    both = [ask("pv2", "ppa"), ask("pv2", "long_contract", 2)]
    sim, out = go(model(), {2030: [ask("pv", "ppa")], 2031: both})
    contract, = signed(sim)
    first, = out[2030]["policy_requests"]
    assert contract["subject"] == "pv" and contract["price"] == pytest.approx(first["contract_price"])
    # A year later the use of the factory is covered, so pv2 has the auction.
    assert [r["outcome"] for r in out[2031]["policy_requests"]] == ["refused", "selected"]
    ledger = [r for y in out for r in out[y]["ledger"]]
    assert sum(net_payments(ledger).values()) == pytest.approx(0, abs=1e-3)
    assert first["contract_mwh"] == pytest.approx(600 * DAYS)
    for y in out:  # the energy of the day and the price the decision was made with are what is paid in every year
        ppa = [r for r in out[y]["ledger"] if r["reason"] == "ppa"]
        assert {(r["payer"], r["receiver"]) for r in ppa} == {("Factory", "Sun")}
        use = 600 * (365 / 366 if y == 2032 else 1)  # the factory uses as much in a leap year, over one day more
        assert sum(r["amount"] for r in ppa) == pytest.approx(use * contract["price"], rel=1e-6)


def test_a_project_that_is_not_built_leaves_no_contract_and_its_buyer_is_free() -> None:
    def lost(tables: Tables, now: Row) -> Tables:
        found = finance(tables, now)
        if now["start"].startswith("2030"):
            found["state_assets"] = [a for a in found["state_assets"] if a["asset"] != "pv"]
        return found

    sim, out = go(model(), {2030: [ask("pv", "ppa")], 2031: [ask("pv2", "ppa")]}, lost)
    assert out[2030]["policy_requests"][0]["outcome"] == "selected" and not any(r["reason"] == "ppa" for r in out[2030]["ledger"])
    assert [c["subject"] for c in signed(sim)] == ["pv2"] and any(r["reason"] == "ppa" for r in out[2031]["ledger"])


def test_a_ppa_the_user_stated_stays_and_covers_the_buyer() -> None:
    tables = model()
    tables["RAGNAROK_SimContracts"].append({"contract": "mine", "kind": "ppa", "seller": "Coal", "buyer": "Factory", "subject": "coal", "price": 70,
                                            "price_unit": "currency/MWh", "quantity": 50, "quantity_unit": "MW"})
    sim, out = go(tables, {2030: [ask("pv", "ppa"), ask("pv", "long_contract", 2)]})
    assert [c["contract"] for c in signed(sim)] == ["mine"]
    assert [r["outcome"] for r in out[2030]["policy_requests"]] == ["refused", "selected"]


def test_projects_without_the_policy_are_as_before() -> None:
    with_it, without = case(), case(chosen=("long_contract",))
    without["RAGNAROK_SimPolicies"].pop(0)
    without["RAGNAROK_SimPpaOffers"] = []
    a, b = options(with_it), options(without)
    assert set(b) == {"none", "long_contract"} and all(a[k] == b[k] for k in b)
    one, other = (shared(t, ask("pv", "long_contract"))[0] for t in (with_it, without))
    assert one.decisions == other.decisions and one.contracts == other.contracts == []
    assert [r for r in one.tables.pop("policy_years") if r["block"] != "ppa"] == other.tables.pop("policy_years") and one.tables == other.tables


def test_an_automatic_ppa_is_left_out_where_nobody_signs() -> None:
    """A company that only says build has the ppa where there is a partner, and is built without it where there is none."""
    tables = case(rules=({"block": "ppa", "applies": "automatic"},))
    out, said = shared(tables, *({k: v for k, v in ask(p, "").items() if k not in ("combination", "rank")} | {"kind": "build"} for p in ("pv", "pv2")))
    assert {d["subject"] for d in out.decisions} == {"pv", "pv2"} and [c["subject"] for c in out.contracts] == ["pv"]
    assert [(r["combination"], r["outcome"]) for r in said["pv2"]] == [("ppa", "refused"), ("none", "selected")]
