"""Income from certificates in the daily ledger, solved by hand on the worked example, and the same money in the finance of a project and in what owners see."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from typing import Any

import pytest

from backend.market.market.companies import market_ledger
from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.market.structure.stages.market_clock import seen
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.companies.project_finance.project import describe
from backend.tests._market_example import EXAMPLE, day_step, day_tables
from backend.tests._market_example import sheets as example_sheets
from backend.tests.market.policy.test_market_policies import SETTINGS
from backend.tests.market.market.test_market_project_finance import example

SHEET = "RAGNAROK_SimPolicies"
#: 20 currency/MWh x 1.5
PER_MWH = 30.0
#: coal sells 200 MW in all 24 hours of day 1 (what the grid lets out of 260 and 300 MW), at 40 and 80.
COAL_MWH = 200 * 24
#: Wind takes two years, so it runs in the last one.
BUILT, LAST = "wind_n", 2032


def certificates(whom: str = "all", payer: str | None = "Kepco", **more: Any) -> list[dict[str, Any]]:
    rows = [("rec_price", 20, "currency/MWh"), ("rec_weight", 1.5, "-"), ("rec_payer", payer, "actor")]
    return [{"policy": "p", "instrument": i, "applies_to": whom, "value": v, "unit": u, **more} for i, v, u in rows if v is not None]


def ledger(tables: Tables, policy: str = "p", **step: Any) -> Tables:
    return run_part("market_ledger", market_ledger.run, tables, day_step(1, policy=policy, **step))


def paid(out: Tables) -> dict[str, tuple[str, str, float, float]]:
    return {r["subject"]: (r["payer"], r["receiver"], pytest.approx(r["amount"]), pytest.approx(r["quantity"])) for r in out["ledger"] if r["reason"] == "certificates"}


def contract(**row: Any) -> list[dict[str, Any]]:
    return [*EXAMPLE["sheets"]["RAGNAROK_SimContracts"], {"contract": "c", "seller": "GenA", "buyer": "Kepco", "subject": "coal", "price": 50, "price_unit": "currency/MWh"} | row]


def test_a_plant_that_stands_is_paid_beside_the_market_and_nothing_else_moves() -> None:
    tables = day_tables("uniform", 1)
    before, out = ledger(tables, ""), ledger(tables | {SHEET: certificates("coal")})
    assert paid(out) == {"coal": ("Kepco", "GenA", COAL_MWH * PER_MWH, COAL_MWH)}
    assert [r for r in out["ledger"] if r["reason"] != "certificates"] == before["ledger"]  # to the last digit
    assert sum(net_payments(out["ledger"]).values()) == pytest.approx(0, abs=1e-6)
    # the payer's books carry it: what does not fit in its cash is debt
    debt = {k: next(r["value"] for r in o["state_accounts"] if (r["actor"], r["account"]) == ("Kepco", "debt")) for k, o in (("before", before), ("after", out))}
    assert debt["after"] - debt["before"] == pytest.approx(COAL_MWH * PER_MWH)
    # a day that stands for ten is paid ten times, and a policy without certificates changes nothing at all
    assert paid(ledger(tables | {SHEET: certificates("coal")}, weight=10))["coal"][2] == 10 * COAL_MWH * PER_MWH
    assert ledger(tables | {SHEET: [{"policy": "p", "instrument": "base_rate", "applies_to": "all", "value": 0.02, "unit": "0-1"}]}) == before


def test_only_energy_sold_in_the_market_counts_and_only_of_the_plants_a_row_reaches() -> None:
    tables = day_tables("uniform", 1)
    sold: dict[str, float] = {}
    for r in tables["dispatch"]:
        sold[r["asset"]] = sold.get(r["asset"], 0) + 12 * min(r["mw"], r["market_mw"])
    out = paid(ledger(tables | {SHEET: certificates()}))
    assert {k: v[3] for k, v in out.items()} == {k: pytest.approx(v) for k, v in sold.items() if v} and out["coal"][3] == COAL_MWH
    assert "coal" not in paid(ledger(tables | {SHEET: certificates(leave_out="coal")}))
    assert paid(ledger(tables | {SHEET: certificates("coal", "outside")}))["coal"][0] == "outside"
    assert paid(ledger(tables | {SHEET: certificates("coal", active="no")})) == {}


@pytest.mark.parametrize(("row", "mwh"), [
    ({"kind": "ppa"}, 0),
    ({"kind": "ppa", "quantity": 50, "quantity_unit": "MW"}, 150 * 24),
    ({"kind": "cfd"}, 0),
    ({"kind": "cfd", "quantity": 50, "quantity_unit": "MW"}, 150 * 24),
    ({"kind": "cfd", "quantity": 1000, "quantity_unit": "MWh/year"}, COAL_MWH - 1000),
    ({"kind": "cfd", "subject": None}, 0),  # all of the seller
    ({"kind": "capacity", "price_unit": "currency/MW/year"}, COAL_MWH),  # it takes no energy
])
def test_a_contract_price_is_the_whole_income_of_its_energy(row: dict[str, Any], mwh: float) -> None:
    tables = day_tables("uniform", 1, RAGNAROK_SimContracts=contract(**row))
    out = ledger(tables | {SHEET: certificates("coal")})
    assert paid(out) == ({"coal": ("Kepco", "GenA", mwh * PER_MWH, mwh)} if mwh else {})
    assert [r for r in out["ledger"] if r["reason"] != "certificates"] == ledger(tables, "")["ledger"]


def test_a_built_plant_keeps_the_certificates_of_the_year_it_was_decided() -> None:
    tables = day_tables("uniform", 1)
    tables["RAGNAROK_SimProjects"].append({**tables["RAGNAROK_SimProjects"][0], "project": "coal_project"})
    tables["state_assets"][0].update(project="coal_project", online_year=2029, decided_year=2028)
    want = {"coal": ("Kepco", "GenA", COAL_MWH * PER_MWH, COAL_MWH)}
    assert paid(ledger(tables | {SHEET: certificates("coal_project", to_year=2028)})) == want
    assert paid(ledger(tables | {SHEET: certificates("coal_project", from_year=2029)})) == {}
    # a plant whose decision is not known goes by the year of operation, 2030
    tables["state_assets"][0]["decided_year"] = None
    assert paid(ledger(tables | {SHEET: certificates("coal", from_year=2030)})) == want


def test_without_a_payer_the_check_says_so_and_the_day_stops() -> None:
    def problems(rows: list[dict[str, Any]]) -> str:
        return json.dumps(check_inputs(example_sheets() | {SHEET: rows}, SETTINGS | {"policy": "p"})["problems"])

    said = "row 1 (rec_price): no row of rec_payer goes with it. State who pays for the certificates: an actor, or outside"
    assert problems(certificates(payer=None)).count(said) == 1  # once, not for every plant
    assert "rec_payer 'Nobody' is not in RAGNAROK_SimActors" in problems(certificates(payer="Nobody"))
    assert "rec_p" not in problems(certificates())
    with pytest.raises(ExchangeError, match="no row of rec_payer goes with it"):
        ledger(day_tables("uniform", 1) | {SHEET: certificates(payer=None)})


def test_the_owner_sees_the_income_once_and_the_price_without_it() -> None:
    tables, step = day_tables("uniform", 1), day_step(1, policy="p", weight=1)
    margins, prices = [], []
    for rows in ([], certificates("coal")):
        given = tables | {SHEET: rows}
        past = seen.record_day(seen.empty_past(), given | {"ledger": ledger(given)["ledger"]}, step, 2030)
        coal = past["day"]["assets"]["coal"]
        margins.append((coal["income"] - coal["cost"]) / coal["mwh"])
        prices.append(past["day"]["prices"])
    assert margins[1] - margins[0] == pytest.approx(PER_MWH) and prices[0] == prices[1]


@pytest.mark.parametrize("compensated", [True, False])
def test_the_finance_counts_what_the_ledger_pays(compensated: bool) -> None:
    """The outlook takes the prices of the past day, which hold no certificates, and adds them once, for the energy the grid lets out."""
    tables = example("uniform") | {SHEET: certificates()}
    tables["RAGNAROK_SimOutlooks"][0]["curtailment"] = "bus"
    want = EXAMPLE["answers"]["uniform"]
    tables["dispatch"] = [{"asset": "coal", "snapshot": t, "market_mw": want["market_mw"]["day1"][b]["coal"], "mw": want["mw"]["day1"][b]["coal"], "available_mw": 300}
                          for t, b in (("2030-01-01 00:00", "night"), ("2030-01-01 12:00", "day"))]
    next(r for r in tables["RAGNAROK_SimMarket"] if r["name"] == "constrained_off")["value"] = "lost_margin" if compensated else "none"
    without, with_them = describe(tables, "wind_n", 2031), describe(tables, "wind_n", 2031, "p")
    lost = 160 / 560
    gain = with_them["numbers"]["expected_price"] - without["numbers"]["expected_price"]
    assert gain == pytest.approx(PER_MWH * (1 - lost) if compensated else PER_MWH)
    # per MW and year, either way: the energy that is let out times the certificates, and the needed price is the same
    first = [f["cash_flow_at_expected_price"][0]["revenue"] for f in (without, with_them)]
    let_out = without["numbers"]["energy_per_mw"] * (1 - lost if compensated else 1)
    assert first[1] - first[0] == pytest.approx(PER_MWH * let_out)
    assert with_them["numbers"]["needed_price"] == without["numbers"]["needed_price"] and with_them["outlook"] == without["outlook"]


def test_what_the_ledger_pays_a_day_is_what_the_finance_expects_of_it() -> None:
    """A plant without a contract that sells every hour: the certificates of a day are 1/365 of those of a year."""
    tables = example("uniform") | {SHEET: certificates()}
    year = [describe(tables, "wind_n", 2031, p) for p in ("", "p")]
    per_mw_year = year[1]["cash_flow_at_expected_price"][0]["revenue"] - year[0]["cash_flow_at_expected_price"][0]["revenue"]
    day = ledger(day_tables("uniform", 1) | {SHEET: certificates("coal")})
    per_mwh = next(r["amount"] / r["quantity"] for r in day["ledger"] if r["reason"] == "certificates")
    assert per_mw_year == pytest.approx(per_mwh * year[1]["numbers"]["energy_per_mw"])


def test_certificates_reach_a_plant_that_stands_and_the_one_that_is_built() -> None:
    """A run of three years with the real dispatch, finance and ledger; wind is decided at the start, and nobody else decides anything.

    Only decisions of 2030 get them, so the wind that is decided then is paid in 2032, when it runs; coal, whose decision is not known, only in 2030."""
    tables = example_sheets("uniform")
    tables["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    tables["RAGNAROK_SimPolicies"] = [
        {"policy": "p", "instrument": i, "applies_to": "all", "leave_out": "gas1, gas2", "value": v, "unit": u, "from_year": 2030, "to_year": 2030}
        for i, v, u in (("rec_price", 20, "currency/MWh"), ("rec_weight", 1.5, "-"), ("rec_payer", "Kepco", "actor"))]
    settings = {"fromYear": 2030, "toYear": LAST, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "table", "policy": "p"}

    def actors(_tables: Tables, step: Row) -> Tables:
        build = {"step": step["step"], "actor": "Entrant", "kind": "build", "subject": BUILT, "quantity": 50, "unit": "MW", "reason": "test"}
        return {"decisions": [build] if step["stage"] == "LT" and str(step["start"]).startswith("2030") else []}

    assert check_inputs(tables, settings)["problems"] == []
    done: list[Any] = []

    def history(first: int, last: int) -> Tables:
        days = [d for d in done if d.entry.stage == "ST" and first <= d.entry.year <= last]
        return {t: [r for d in days for r in d.results[t]] for t in ("prices", "dispatch")} | {
            "step": [{"step": d.entry.number, "stage": "ST", "start": d.entry.start, "end": d.entry.end, "weight": d.entry.weight, "run": "c", "seed": 1} for d in days]}

    sim = Simulation(tables, settings, replace(resolve(tables, "table"), actors=actors), "certificates", history=history)
    while not sim.finished:
        done.append(sim.advance())
    paid: dict[tuple[int, str], float] = {}
    sold: Counter[tuple[int, str]] = Counter()
    for day in (d for d in done if d.results.get("dispatch")):
        assert sum(net_payments(day.results["ledger"]).values()) == pytest.approx(0, abs=1e-6)
        for r in day.results["ledger"]:
            if r["reason"] == "certificates":
                assert r["payer"] == "Kepco"
                paid[day.entry.year, r["subject"]] = paid.get((day.entry.year, r["subject"]), 0) + r["amount"]
        for r in day.results["dispatch"]:
            sold[day.entry.year, r["asset"]] += 12 * day.entry.weight * min(r["mw"], r["market_mw"])
    assert set(paid) == {(2030, "coal"), (LAST, BUILT)}
    assert paid == pytest.approx({k: 30 * sold[k] for k in paid})
