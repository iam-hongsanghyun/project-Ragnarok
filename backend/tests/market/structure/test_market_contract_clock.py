"""Ppas with periods, a tariff by hour and an RPS obligation through the clock, on the two-region example."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.tests._market_example import sheets
from backend.tests.market.structure.test_market_clock import PARTS, SETTINGS, _deciding, _go, _rows

PPA: Row = {"contract": "p", "kind": "ppa", "seller": "GenA", "buyer": "Compute", "subject": "coal", "price": 60, "price_unit": "currency/MWh", "quantity": 100, "quantity_unit": "MW",
            "quantity_form": "as_produced", "take_or_pay": 0.9, "settlement": "month", "untaken": "seller", "grid_charge": 4, "grid_charge_to": "Kepco"}


def _tables() -> Tables:
    """Compute uses 60 MW in both days: 2880 MWh. The ppa offers 100 MW of coal: 4800 MWh, of which 90% are paid for."""
    tables = sheets()
    tables["RAGNAROK_SimContracts"].append(dict(PPA))
    tables["RAGNAROK_SimMarket"] += [{"name": "certificate_price_rule", "value": "stated"}, {"name": "certificate_price", "value": 7}]
    tables["RAGNAROK_SimObligations"] = [{"obligation": "rps", "applies_to": "Homes", "share": 0.1, "base": "use", "penalty_price": 9, "penalty_to": "outside"}]
    tables["RAGNAROK_SimCertificates"] = [{"applies_to": "gas", "weight": 1}]
    return tables


def test_a_month_of_two_days_is_charged_when_the_year_ends() -> None:
    sim, done = _go(_tables())
    ledger = _rows(done, "ledger")
    amount = {r["reason"]: r["amount"] for r in done[-1].results["ledger"]}
    assert amount["take_or_pay"] == pytest.approx((0.9 * 4800 - 2880) * 60)
    assert sum(r["amount"] for r in ledger if r["reason"] == "grid_charge") == pytest.approx(2880 * 4)
    use = sum(r["mw"] * 12 for r in _rows(done, "demand") if r["demand"] in ("town_use", "city_use"))
    year, = sim.state["tables"]["state_certificate_years"]
    assert year["obliged"] == pytest.approx(0.1 * use) and amount["certificates"] == pytest.approx(7 * year["traded"])
    assert sum(net_payments(ledger).values()) == pytest.approx(0, abs=1e-6)


def test_a_run_that_stops_inside_the_month_goes_on_the_same() -> None:
    whole, done = _go(_tables())
    first = Simulation(_tables(), SETTINGS, PARTS, "t")
    begun = [first.advance() for _ in range(3)]
    second = Simulation(_tables(), SETTINGS, PARTS, "t", json.loads(json.dumps(first.state)))
    while not second.finished:
        begun.append(second.advance())
    assert [d.results for d in begun] == [d.results for d in done] and second.state == whole.state


def test_a_signed_offer_keeps_its_hours_and_its_smallest_size() -> None:
    tables = sheets()
    tables["RAGNAROK_SimContracts"].append({"contract": "cheap", "kind": "tariff", "seller": "Kepco", "buyer": "Compute", "price": 1, "price_unit": "currency/MWh", "status": "offered", "min_mw": None})
    tables["RAGNAROK_SimTariffs"] = [{"contract": "cheap", "hours": "0-11", "price": 2}, {"contract": "cheap", "hours": "12-23", "price": 3}]
    _, done = _go(tables, _deciding({"actor": "Compute", "kind": "sign", "subject": "cheap", "quantity": 10}))
    assert [r["amount"] for r in _rows(done, "ledger") if r["payer"] == "Compute" and r["reason"] == "tariff"] == [pytest.approx(120 * 2 + 120 * 3)] * 2
    tables = sheets()
    tables["RAGNAROK_SimContracts"].append(PPA | {"quantity": None, "quantity_unit": None, "status": "offered", "min_mw": 20})
    with pytest.raises(ExchangeError, match="10 MW, below min_mw of 20"):
        _go(tables, _deciding({"actor": "Compute", "kind": "sign", "subject": "p", "quantity": 10}))


@pytest.mark.parametrize(("change", "said"), [
    (lambda t: t["RAGNAROK_SimContracts"][-1].pop("settlement"), "settlement is blank"),
    (lambda t: t["RAGNAROK_SimContracts"][-1].update(on_site="dc_s"), "coal is at N, not at the site dc_s"),
    (lambda t: t["RAGNAROK_SimMarket"].pop(), "no row named certificate_price"),
    (lambda t: t["RAGNAROK_SimContracts"][-1].update(grid_charge_to="Nobody"), "Nobody"),
    (lambda t: t.update(RAGNAROK_SimTariffs=[{"contract": "homes_tariff", "hours": "0-11", "price": 2}]), "no price of homes_tariff"),
    (lambda t: t.update(RAGNAROK_SimPpaOffers=[{"offer": "o", "seller": "Nobody", "years": 5}]), "RAGNAROK_SimPpaOffers, row 1: seller Nobody"),
])
def test_what_is_wrong_is_said_before_the_run(change: Any, said: str) -> None:
    tables = _tables()
    before = check_inputs(tables, SETTINGS)["problems"]
    change(tables)
    new = [p for p in check_inputs(tables, SETTINGS)["problems"] if p not in before]
    assert new and any(said in p for p in new)
