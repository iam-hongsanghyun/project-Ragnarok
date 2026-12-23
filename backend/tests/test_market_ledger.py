"""The ledger of the market simulation: the worked example's money, and contracts, loans and building costs solved by hand."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from backend.app.market import market_ledger
from backend.app.market.exchange import ExchangeError, run_part
from backend.app.market.market_ledger.book import net_payments
from backend.app.market.market_ledger.statement import groups, statements
from backend.tests._market_example import EXAMPLE, day_step, day_tables

YEAR = {"step": 1, "stage": "LT", "start": "2030-01-01 00:00", "end": "2030-01-02 12:00", "run": "t", "seed": 1}


def _run(tables: dict[str, Any], step: dict[str, Any] | None = None) -> dict[str, Any]:
    return run_part("market_ledger", market_ledger.run, tables, step or day_step(1))


def _pick(out: dict[str, Any], reason: str, subject: str | None = None) -> list[tuple[str, str, float]]:
    return [(r["payer"], r["receiver"], pytest.approx(r["amount"])) for r in out["ledger"] if r["reason"] == reason and subject in (None, r["subject"])]


def _account(out: dict[str, Any], actor: str, account: str) -> float:
    return next(r["value"] for r in out["state_accounts"] if (r["actor"], r["account"]) == (actor, account))


def _contract(**row: Any) -> list[dict[str, Any]]:
    return [*EXAMPLE["sheets"]["RAGNAROK_SimContracts"], {"contract": "c", "price_unit": "currency/MWh"} | row]


@pytest.mark.parametrize(("rule", "day"), [("uniform", 1), ("zonal", 2)])
def test_the_example_day(rule: str, day: int) -> None:
    out = _run(day_tables(rule, day), day_step(day))
    want = EXAMPLE["answers"][rule]
    net = {a: 0.0 for a in want[f"result_day{day}"]} | net_payments(out["ledger"])
    assert net == pytest.approx(want[f"result_day{day}"], abs=1e-6)
    assert sum(net.values()) == pytest.approx(0, abs=1e-6)
    if rule == "uniform":
        key = ("payer", "receiver", "reason", "subject")
        assert {tuple(r[k] for k in key): r["amount"] for r in out["ledger"]} == pytest.approx(
            {tuple(r[k] for k in key): r["amount"] for r in want["ledger_day1"]})
        assert _account(out, "Kepco", "debt") == pytest.approx(want["kepco_debt_after_day1"])
        assert _account(out, "Kepco", "cash") == 0


def test_a_day_that_stands_for_ten_is_paid_ten_times() -> None:
    one, ten = _run(day_tables("uniform", 1)), _run(day_tables("uniform", 1), day_step(1, weight=10))
    assert [r["amount"] for r in ten["ledger"]] == pytest.approx([10 * r["amount"] for r in one["ledger"]])
    assert _account(ten, "Kepco", "debt") == pytest.approx(100000 + 348000)


def test_contract_for_difference_pays_both_ways() -> None:
    # gas1 makes 60 MW at 40 and 110 MW at 80 for 12 h each. Strike 70: +30 x 720 MWh, -10 x 1320 MWh.
    out = _run(day_tables("uniform", 1, RAGNAROK_SimContracts=_contract(kind="cfd", seller="GenB", buyer="Kepco", subject="gas1", price=70)))
    assert _pick(out, "cfd") == [("Kepco", "GenB", 21600 - 13200)]
    # Strike 50: +10 x 720 - 30 x 1320: the seller pays.
    out = _run(day_tables("uniform", 1, RAGNAROK_SimContracts=_contract(kind="cfd", seller="GenB", buyer="Kepco", subject="gas1", price=50)))
    assert _pick(out, "cfd") == [("GenB", "Kepco", 39600 - 7200)]
    # A fixed 10 MW does not follow the output: 120 MWh x (70-40) + 120 x (70-80).
    out = _run(day_tables("uniform", 1, RAGNAROK_SimContracts=_contract(kind="cfd", seller="GenB", buyer="Kepco", subject="gas1", price=70, quantity=10, quantity_unit="MW")))
    assert _pick(out, "cfd") == [("Kepco", "GenB", 3600 - 1200)]


def test_ppa_with_a_consumer_replaces_the_market_on_both_sides() -> None:
    # The service (20 MW) buys from coal at 50; coal sells 200 MW, 20 of it to the service.
    out = _run(day_tables("uniform", 1, RAGNAROK_SimContracts=_contract(kind="ppa", seller="GenA", buyer="Compute", subject="coal", price=50, quantity=20, quantity_unit="MW")))
    assert _pick(out, "ppa") == [("Compute", "GenA", 20 * 24 * 50)]
    assert _pick(out, "energy", "coal") == [("Kepco", "GenA", 288000 - 20 * 12 * 40 - 20 * 12 * 80)]
    left = sum(r["amount"] for r in out["ledger"] if r["payer"] == "Compute" and r["reason"] == "energy")
    assert left == pytest.approx(86400 - 20 * 12 * 40 - 20 * 12 * 80)


def test_a_yearly_quantity_runs_out_and_its_balance_carries_on() -> None:
    contract = _contract(kind="ppa", seller="GenB", buyer="Kepco", subject="gas1", price=100, quantity=1000, quantity_unit="MWh/year")
    tables = day_tables("zonal", 1, RAGNAROK_SimContracts=contract)
    first = _run(tables)  # 720 + 1320 MWh made, 1000 covered
    assert _pick(first, "ppa") == [("Kepco", "GenB", 100000)] and _pick(first, "energy", "gas1") == [("Kepco", "GenB", 1040 * 80)]
    assert first["state_balances"] == [{"contract": "c", "actor": "GenB", "left": pytest.approx(0), "unit": "MWh", "until": "2030-12-31"}]
    again = _run(tables | {"state_balances": first["state_balances"]})
    assert _pick(again, "ppa") == []


def test_capacity_is_paid_for_what_was_available() -> None:
    # 87 600 per MW and year on 200 MW for 24 of 8760 hours.
    out = _run(day_tables("uniform", 1, RAGNAROK_SimContracts=_contract(kind="capacity", seller="GenB", buyer="Kepco", price=87600, price_unit="currency/MW/year")))
    assert _pick(out, "capacity") == [("Kepco", "GenB", 87600 * 200 * 24 / 8760)]


def test_a_sold_reduction_is_paid_and_not_used() -> None:
    tables = day_tables("zonal", 1, RAGNAROK_SimContracts=_contract(kind="reduction", seller="Compute", buyer="Kepco", subject="service", price=90))
    tables["dispatch"].append({"asset": "service", "snapshot": "2030-01-01 12:00", "market_mw": 5, "mw": 5, "available_mw": 5})
    out = _run(tables)
    assert _pick(out, "reduction") == [("Kepco", "Compute", 5 * 12 * 90)]
    assert _pick(out, "energy", "service") == [("Compute", "Kepco", (20 * 24 - 60) * 80)]


def test_a_retailer_that_is_not_the_market_buyer_buys_what_it_sells() -> None:
    tables = day_tables("zonal", 1)
    tables["RAGNAROK_SimActors"].append({"actor": "Shop", "type": "retail"})
    tables["RAGNAROK_SimContracts"][0]["seller"] = "Shop"
    out = _run(tables)
    assert _pick(out, "tariff") == [("Homes", "Shop", 378000)]
    assert _pick(out, "energy", "homes_tariff") == [("Shop", "Kepco", 100 * 24 * 40 + (100 + 150) * 12 * 80)]


def test_the_end_of_a_year_with_a_loan() -> None:
    # wind_n, 50 MW: half of 100 M over two years in 2030; lent 40 M; 5 % of 40 M; 2 M back; Kepco 10 % on 100 000; coal 1000 per MW.
    tables = day_tables("uniform", 1)
    tables["generators"][0]["fom_cost"] = 1000
    tables["RAGNAROK_SimProjects"][0]["building_years"] = 2
    tables["state_assets"].append({"asset": "wind_n", "component": "generators", "actor": "Entrant", "status": "building", "mw": 50, "decided_year": 2030, "online_year": 2032})
    tables["state_loans"] = [{"loan": "l", "borrower": "Entrant", "lender": "Bank", "asset": "wind_n", "balance": 40e6, "rate": 0.05, "end_year": 2045}]
    tables["state_loan_payments"] = [{"loan": "l", "year": y, "drawn": d, "interest": 2e6, "repaid": 2e6, "balance": 0} for y, d in ((2030, 40e6), (2031, 7))]
    tables["RAGNAROK_SimActors"].append({"actor": "Bank", "type": "bank"})
    tables["state_accounts"] += [{"actor": "Entrant", "account": "cash", "value": 5e6}, {"actor": "Entrant", "account": "debt", "value": 0, "rate": 0.2}]
    out = _run(tables, YEAR)
    assert _pick(out, "building") == [("Entrant", "outside", 50e6)]
    assert (_pick(out, "loan"), _pick(out, "interest", "l"), _pick(out, "principal")) == (
        [("Bank", "Entrant", 40e6)], [("Entrant", "Bank", 2e6)], [("Entrant", "Bank", 2e6)])
    assert _pick(out, "interest", "debt") == [("Kepco", "outside", 10000)] and _pick(out, "fixed_cost") == [("GenA", "outside", 300000)]
    # 5 + 40 - 50 - 2 - 2 = -9 M: no cash left, 9 M of debt.
    assert (_account(out, "Entrant", "cash"), _account(out, "Entrant", "debt")) == (0, pytest.approx(9e6))


def test_a_contract_runs_from_the_first_year_of_the_plant_and_only_under_the_policy_that_opens_it() -> None:
    # coal1 comes from project "coal_project" and began in 2029: 200 MW x 24 h at the difference 50 - (40, 80), for 1 or 2 years.
    tables = day_tables("uniform", 1)
    tables["RAGNAROK_SimProjects"].append({**tables["RAGNAROK_SimProjects"][0], "project": "coal_project"})
    tables["state_assets"][0].update(project="coal_project", online_year=2029)
    tables["RAGNAROK_SimContracts"] = _contract(kind="cfd", seller="generator", buyer="Kepco", subject="coal_project", price=50, years=2)
    assert _pick(_run(tables), "cfd") == [("GenA", "Kepco", 200 * 12 * (-10 + 30))]
    tables["RAGNAROK_SimPolicies"] = [{"policy": "p", "instrument": "long_contract", "applies_to": "all", "value": "c", "unit": "contract"}]
    assert _pick(_run(tables), "cfd") == [] and len(_pick(_run(tables, day_step(1, policy="p")), "cfd")) == 1
    tables["RAGNAROK_SimContracts"][-1]["years"] = 1
    assert _pick(_run(tables, day_step(1, policy="p")), "cfd") == []


def test_the_cost_and_start_cost_that_dispatch_states_are_paid() -> None:
    tables = day_tables("uniform", 1)
    for r in tables["dispatch"]:
        if r["asset"] == "coal":
            r.update(cost=45, commitment_cost=100)
    out = _run(tables)
    assert _pick(out, "fuel", "coal") == [("GenA", "outside", 200 * 24 * 45)] and _pick(out, "commitment") == [("GenA", "outside", 200)]


def test_a_statement_matches_the_balances_and_a_parent_leaves_out_its_own_payments() -> None:
    tables = day_tables("uniform", 1)
    tables["state_accounts"] += [{"actor": "GenA", "account": "cash", "value": 10}, {"actor": "GenA", "account": "debt", "value": 0}]
    out = _run(tables)
    found = statements(tables["RAGNAROK_SimActors"], out["ledger"], tables["state_accounts"], out["state_accounts"])
    by_name = {s["actor"]: s for s in found["actors"]}
    assert by_name["GenA"]["closing"]["cash"] == pytest.approx(144010) and by_name["GenA"]["unexplained"] == pytest.approx(0)
    assert by_name["Homes"]["opening"] == {"cash": None, "debt": None} and by_name["Homes"]["net"] == -378000
    group, = found["parents"]
    assert group["members"] == ["Kepco", "GenA"] and group["net"] == pytest.approx(144000 - 34800) and group["unexplained"] == pytest.approx(0)
    assert group["paid"] == pytest.approx({"energy": 9600, "constrained_on": 153600, "fuel": 192000})
    with pytest.raises(ExchangeError, match="its own parent"):
        groups([{"actor": "a", "parent": "b"}, {"actor": "b", "parent": "a"}])


@pytest.mark.parametrize(("change", "step", "message"), [
    (lambda t: t["RAGNAROK_SimMarket"].pop(1), day_step(1), "RAGNAROK_SimMarket: no row named constrained_on"),
    (lambda t: t["prices"].pop(), day_step(1), "prices: no smp price at 2030-01-01 12:00"),
    (lambda t: t["dispatch"][0].update(asset="x"), day_step(1), "dispatch: x is not in state_assets"),
    (lambda t: t["RAGNAROK_SimContracts"][0].update(price_unit="won"), day_step(1), "RAGNAROK_SimContracts, row 1: price_unit"),
    (lambda t: t["state_accounts"][1].pop("rate", None), YEAR, "state_accounts, row 2: rate is blank"),
])
def test_what_is_missing_stops_and_is_named(change: Any, step: dict[str, Any], message: str) -> None:
    tables = copy.deepcopy(day_tables("uniform", 1))
    change(tables)
    with pytest.raises(ExchangeError, match=message):
        _run(tables, step)
