"""A year whose days are not run, next to the same year when they are.

Nothing changes in the example between 2030 and 2031, so 2031 must end the same whether its days are run or those of 2030 stand for them: what goes on from
year to year (contracts, certificates, balances) is the year's own, and nothing is paid twice or left out.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from backend.app.exchange import Row, Tables
from backend.market.market.companies.market_ledger.allowances import REASONS
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.structure.stages import market_dispatch
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.tests._market_example import sheets
from backend.tests.market.structure.test_market_stages import _run
from backend.tests.market.structure.test_market_timing import NOBODY, _with_days

EVERY_SECOND = {"timing": {"LT": {"every": 2}}}
ONE_FOR_TWO = EVERY_SECOND | {"years": [{"year": 1, "standsFor": 2}]}


@pytest.fixture(autouse=True)
def _own_folder(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))


def tables(use: tuple[float, float], settlement: str = "month") -> Tables:
    """Two days of January and two of February, a ppa that makes up later what was paid for, and an RPS whose certificates last a year.

    ``use``: MW of Compute in the two months. It pays for at least 50 MW.
    """
    out = _with_days(sheets("zonal"), ["2030-01-01", "2030-01-02", "2030-02-01", "2030-02-02"])
    for r in out["RAGNAROK_SimShapes"]:
        r["compute"] = use[str(r["snapshot"])[5:7] == "02"]
    for d in out["RAGNAROK_SimDemands"]:
        if d["site"] == "dc_s":
            d["shape"] = "compute"
    for s in out["RAGNAROK_SimSites"]:
        s.pop("connection_mw", None)
    out["RAGNAROK_SimMoves"] = []
    out["RAGNAROK_SimContracts"].append({
        "contract": "p", "kind": "ppa", "seller": "GenA", "buyer": "Compute", "subject": "coal", "price": 60, "price_unit": "currency/MWh", "quantity": 100, "quantity_unit": "MW",
        "quantity_form": "as_produced", "take_or_pay": 0.5, "settlement": settlement, "untaken": "carry_over"})
    out["RAGNAROK_SimMarket"] += [{"name": "certificate_price_rule", "value": "stated"}, {"name": "certificate_price", "value": 7}]
    out["RAGNAROK_SimObligations"] = [{"obligation": "rps", "applies_to": "Homes", "share": 0.1, "base": "use", "penalty_price": 9, "penalty_to": "outside"}]
    out["RAGNAROK_SimCertificates"] = [{"applies_to": "coal", "weight": 0.2, "valid_years": 1, "under_ppa": "seller"}]
    return out


def ledger_of(done: list[Done], year: str = "") -> list[Row]:
    return [r for d in done for r in d.results.get("ledger", []) if str(r["time"]).startswith(year)]


def sums(rows: list[Row], by: tuple[str, ...] = ("payer", "receiver", "reason", "subject")) -> dict[tuple[str, ...], float]:
    out: dict[tuple[str, ...], float] = {}
    for r in rows:
        key = tuple(str(r[k]) for k in by)
        out[key] = out.get(key, 0.0) + r["amount"]
    return {k: v for k, v in out.items() if abs(v) > 1e-6}


def both(given: Tables) -> tuple[tuple[list[Done], Simulation], tuple[list[Done], Simulation]]:
    """The run with the days of 2031, and the one in which those of 2030 stand for them."""
    (_, run, one), (_, stood, two) = (_run(("LT", "ST"), given, NOBODY, name, **more) for name, more in (("run", EVERY_SECOND), ("stood", ONE_FOR_TWO)))
    assert {d.entry.year for d in run if d.entry.stage == "ST"} == {2030, 2031} and {d.entry.year for d in stood if d.entry.stage == "ST"} == {2030}
    return (run, one), (stood, two)


@pytest.mark.parametrize(("use", "settlement"), [((96, 24), "month"), ((24, 96), "month"), ((24, 96), "hour"), ((96, 24), "year")])
def test_it_ends_as_if_its_days_were_run(use: tuple[float, float], settlement: str) -> None:
    (run, one), (stood, two) = both(tables(use, settlement))
    assert sums(ledger_of(stood, "2031")) == pytest.approx(sums(ledger_of(run, "2031")))
    assert sums(ledger_of(stood, "2030")) == pytest.approx(sums(ledger_of(run, "2030")))
    for name, key in (("state_accounts", ("actor", "account")), ("state_contract_periods", ("contract",)), ("state_certificate_years", ("year",)), ("state_certificates", ("holder", "issued"))):
        states = [{tuple(r.get(k) for k in key): {k: v for k, v in r.items() if isinstance(v, float)} for r in s.state["tables"][name]} for s in (one, two)]
        assert states[0].keys() == states[1].keys() and states[0], name
        for k, row in states[0].items():
            assert states[1][k] == pytest.approx(row, abs=1e-6), (name, k)


def test_energy_paid_for_in_one_year_is_made_up_in_the_next() -> None:
    # January uses 96 MW, February 24 of the 50 that are paid for: 26 MW * 48 h = 1248 MWh are left at the end of 2030, and January 2031 makes them up.
    _, (stood, two) = both(tables((96, 24)))
    moved = {(str(r["time"]), r["reason"]): r["quantity"] for r in ledger_of(stood) if r["subject"] == "p" and r["reason"] in ("take_or_pay", "carry_over")}
    assert moved == pytest.approx({("2030-02", "take_or_pay"): 1248, ("2031-01", "carry_over"): 1248, ("2031-02", "take_or_pay"): 1248})
    credit, = {r["credit"] for r in two.state["tables"]["state_contract_periods"]}
    assert credit == pytest.approx(1248)


def test_hour_by_hour_no_more_is_made_up_than_was_paid_for() -> None:
    # Hour by hour the order of the two years is lost: the credit of 2030 stays open in the books, and is not made up twice.
    _, (stood, two) = both(tables((96, 24), "hour"))
    energy = {k[0]: v for k, v in sums([r | {"amount": r["quantity"]} for r in ledger_of(stood) if r["subject"] == "p"], ("reason",)).items()}
    credit, = {r["credit"] for r in two.state["tables"]["state_contract_periods"]}
    assert credit == pytest.approx(energy["take_or_pay"] - energy.get("carry_over", 0.0)) and credit >= 0


def test_certificates_serve_the_share_of_their_own_year_and_the_notes_say_what_was_counted() -> None:
    given = tables((24, 96))
    given["RAGNAROK_SimObligations"].append(given["RAGNAROK_SimObligations"][0] | {"obligation": "later", "from_year": 2031, "share": 0.05})
    _, (stood, two) = both(given)
    first, second = two.state["tables"]["state_certificate_years"]
    assert second["obliged"] == pytest.approx(first["obliged"]) and first["left"] >= 0
    notes = [n for d in stood for n in d.notes]
    assert any("obligations count the energy and the certificates of 2030" in n for n in notes) and any("later did not hold in 2030" in n for n in notes)


def test_every_payment_is_in_the_accounts_once() -> None:
    _, (stood, two) = both(tables((96, 24)))
    opening = {(r["actor"], r["account"]): r["value"] for r in tables((96, 24))["RAGNAROK_Sim_state_accounts"]}
    now = {(r["actor"], r["account"]): r["value"] for r in two.state["tables"]["state_accounts"]}
    for actor, net in net_payments(ledger_of(stood)).items():
        if (actor, "cash") in now:
            before, after = (a.get((actor, "cash"), 0.0) - a.get((actor, "debt"), 0.0) for a in (opening, now))
            assert after - before == pytest.approx(net), actor


# carbon that is a payment of its own


def _with_carbon(*, later_price: float | None = None) -> tuple[Tables, dict[str, Any]]:
    """Coal emits 0.9 t/MWh, gas 0.4. A tonne costs at least 30: 20 for the allowance and 10 on top; half is bought, and 5 t a MW and year are free."""
    out = tables((24, 96))
    out["carriers"] = [{"name": "coal", "co2_emissions": 0.9}, {"name": "gas", "co2_emissions": 0.4}]
    out["RAGNAROK_SimActors"] = [*out["RAGNAROK_SimActors"], {"actor": "State", "type": "state"}, {"actor": "Fund", "type": "state"}]
    out["RAGNAROK_SimProjects"] = [r | {"co2": 0} for r in out["RAGNAROK_SimProjects"]]
    out["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    last = {"to_year": 2030} if later_price is not None else {}
    parts: list[Row] = [
        {"instrument": "carbon_price", "value": 20, "unit": "currency/t"} | last, {"instrument": "carbon_floor", "value": 30, "unit": "currency/t"},
        {"instrument": "carbon_floor_receiver", "value": "Fund", "unit": "actor"}, {"instrument": "carbon_paid_share", "value": 0.5, "unit": "0-1"},
        {"instrument": "carbon_free_amount", "value": 5, "unit": "t/MW/year"}, {"instrument": "carbon_receiver", "value": "State", "unit": "actor"},
        {"instrument": "carbon_surplus_buyer", "value": "State", "unit": "actor"}]
    if later_price is not None:
        parts.append({"instrument": "carbon_price", "value": later_price, "unit": "currency/t", "from_year": 2031})
    out["RAGNAROK_SimPolicies"] = [{"policy": "C", "applies_to": "all"} | p for p in parts]
    return out, {"policy": "C"}


def _carbon_runs(given: Tables, more: dict[str, Any]) -> list[tuple[list[Done], Simulation]]:
    parts = replace(NOBODY, dispatch=market_dispatch.run)
    out = []
    for name, years in (("run", EVERY_SECOND), ("stood", ONE_FOR_TWO)):
        _, done, sim = _run(("LT", "ST"), given, parts, name, **years, **more)
        out.append((done, sim))
    return out


def test_the_carbon_of_a_year_is_settled_once_with_what_its_end_gives_back() -> None:
    (run, one), (stood, two) = _carbon_runs(*_with_carbon())
    first, later = (sums([r for r in ledger_of(stood, y) if r["reason"] in REASONS]) for y in ("2030", "2031"))
    assert later == pytest.approx(first)
    assert later == pytest.approx(sums([r for r in ledger_of(run, "2031") if r["reason"] in REASONS]))
    assert {k[2] for k in later} == {"carbon", "carbon_floor", "carbon_surplus"}
    assert sums(ledger_of(stood, "2031")) == pytest.approx(sums(ledger_of(run, "2031")))
    costs = [{m[5:]: {a: x["cost"] for a, x in v["assets"].items()} for m, v in s.state["past"]["months"].items() if m[:4] == "2031"} for s in (one, two)]
    assert costs[0] and all(costs[1][m] == pytest.approx(costs[0][m]) for m in costs[0])  # what the owner sees counts the end of the year once
    accounts = [{(r["actor"], r["account"]): r["value"] for r in s.state["tables"]["state_accounts"]} for s in (one, two)]
    assert accounts[1] == pytest.approx(accounts[0])


def test_another_carbon_price_in_a_year_not_run_is_said() -> None:
    given, more = _with_carbon(later_price=80)
    _, (stood, _) = _carbon_runs(given, more)
    assert any(n.startswith("2031: a tonne of CO2 costs what it did in 2030") for d in stood for n in d.notes)


# tariffs that follow cost, the grid and refunds


def _with_grid() -> Tables:
    """Wires owns the line and is not the seller. The tariff covers it, and three refunds hand incomes back: per MWh and per site a year later, by the bill at once."""
    out = tables((24, 96))
    out["RAGNAROK_SimActors"].append({"actor": "Wires", "type": "network"})
    out["lines"][0]["owner"] = "Wires"
    out["RAGNAROK_SimLines"] = [{"line": "ns", "actor": "Wires", "max_mw": 100, "capex": 1000, "fixed_cost": 5, "lead_years": 2, "life_years": 20, "rate": 0.05}]
    out["RAGNAROK_SimLinePlan"] = [{"line": "ns", "year": 2033, "mw": 30}]  # begun in 2031, a year in which LT does not decide
    out["RAGNAROK_SimGridFinance"] = [{"line": "all", "source": "bank", "kind": "loan", "share": 1, "rate": 0.05, "years": 10, "provider": "outside"}]
    out["RAGNAROK_SimGridAssets"] = [{"asset": "ns", "actor": "Wires", "value": 100_000, "value_year": 2030, "life_years": 20, "fixed_cost": 1000}]
    out["RAGNAROK_SimTariffRules"] = [{"seller": "Kepco", "costs": "purchases, grid", "line_owners": "Wires", "margin": 0.05, "energy_share": 0.7, "follow": 0.5, "recover_years": 2}]
    back = {"payer": "Kepco", "incomes": "tariff", "share": 0.02, "by": "all"}
    out["RAGNAROK_SimRefunds"] = [back | {"refund": n, "way": w, "pay": p} for n, w, p in (("unit", "mwh", "next_year"), ("lump", "site", "next_year"), ("bill", "bill", "year_end"))]
    return out


def net_sums(rows: list[Row]) -> dict[tuple[str, ...], float]:
    """Sums where a payment back counts against the payment."""
    out: dict[tuple[str, ...], float] = {}
    for (payer, receiver, reason, subject), amount in sums(rows).items():
        a, b = sorted((payer, receiver))
        out[a, b, reason, subject] = out.get((a, b, reason, subject), 0.0) + (amount if a == payer else -amount)
    return {k: v for k, v in out.items() if abs(v) > 1e-6}


@pytest.mark.parametrize("last", [2031, 2032])
def test_tariffs_grid_and_refunds_go_on_in_years_that_are_not_run(last: int) -> None:
    given, parts = _with_grid(), replace(NOBODY, dispatch=market_dispatch.run)
    given["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})
    more = {"toYear": last, "timing": {"LT": {"every": 3}}}
    (_, run, one), (_, stood, two) = (_run(("LT", "ST"), given, parts, n, **more, **m) for n, m in (("run", {}), ("stood", {"years": [{"year": 1, "standsFor": last - 2029}]})))
    assert {d.entry.year for d in stood if d.entry.stage == "ST"} == {2030}
    exact = {"rel": 1e-6, "abs": 1e-6} if last == 2031 else {"rel": 0.01, "abs": 1}  # 2032 is a leap year: the same yearly use is spread over 24 more hours when it is run
    for year in map(str, range(2030, last + 1)):
        want, got = (net_sums(ledger_of(d, year)) for d in (run, stood))
        assert got == pytest.approx(want, **exact), year
        assert {"tariff", "refund", "grid_fee", "tariff_capacity"} - {k[2] for k in got} == ({"tariff_capacity"} if year == "2030" else set())
        assert {k[3] for k in got if k[2] == "refund"} == ({"bill"} if year == "2030" else {"bill", "unit", "lump"})
    for name, key in (("state_tariff_years", ("year", "seller")), ("state_tariff_prices", ("year", "group")), ("state_refunds", ("year", "refund")), ("state_grid_years", ("year", "actor")),
                      ("state_grid", ("investment",)), ("state_accounts", ("actor", "account"))):
        states = [{tuple(r.get(k) for k in key): {k: v for k, v in r.items() if isinstance(v, float)} for r in s.state["tables"][name]} for s in (one, two)]
        assert states[0].keys() == states[1].keys() and states[0], name
        for k, row in states[0].items() if last == 2031 else ():
            assert states[1][k] == pytest.approx(row, rel=1e-6, abs=1e-5), (name, k)
    assert [(r["investment"], r["begun"], r["online"]) for r in two.state["tables"]["state_grid"] if r["status"] == "added"] == [("ns 2031", 2031, 2033)]
    assert sum(net_payments(ledger_of(stood)).values()) == pytest.approx(0, abs=1e-6)


def test_stated_tariffs_of_other_years_are_said() -> None:
    given = tables((24, 96))
    given["RAGNAROK_SimTariffs"] = [{"contract": "homes_tariff", "to_year": 2030, "price": 70}, {"contract": "homes_tariff", "from_year": 2031, "price": 90}]
    _, (stood, _) = both(given)
    assert any(n.startswith("2031: homes_tariff states other prices than in 2030") for d in stood for n in d.notes)


def test_without_days_the_grid_is_paid_and_no_tariff_follows_it() -> None:
    _, done, sim = _run(("LT",), _with_grid(), NOBODY, "lt", toYear=2031)
    assert {r["reason"] for r in ledger_of(done)} >= {"building", "fixed_cost", "loan", "interest"} and not {"refund", "grid_fee", "tariff"} & {r["reason"] for r in ledger_of(done)}
    assert [r["year"] for r in sim.state["tables"]["state_grid_years"]] == [2030, 2031] and not sim.state["tables"]["state_tariff_years"]
