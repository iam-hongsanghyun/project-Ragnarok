"""Tariffs that follow cost, by hand: one plant sells 240 MWh a year at 50, one user buys them at a stated 40."""

from __future__ import annotations

from typing import Any

import pytest

from backend.market.market.companies import market_ledger
from backend.app.exchange import ExchangeError, Row, Tables, run_part
from backend.market.market.contracts.tariff_rules import Found, lacking
from backend.market.structure.stages.market_clock import seen
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.market.companies.market_ledger.book import net_payments
from backend.tests._market_example import sheets
from backend.tests.market.structure.test_market_clock import SETTINGS, _go, _rows

RULE: Row = {"seller": "Seller", "costs": "purchases", "margin": 0, "energy_share": 1, "follow": 1, "recover_years": 1}


def town(*rules: Row, **more: Any) -> Tables:
    return {
        "RAGNAROK_SimActors": [{"actor": "Gen", "type": "producer"}, {"actor": "Seller", "type": "utility"}, {"actor": "Mill", "type": "industry"}, {"actor": "Homes", "type": "home"}],
        "RAGNAROK_SimMarket": [{"name": "price_rule", "value": "uniform"}, {"name": "buyer", "value": "Seller"}, {"name": "constrained_on", "value": "none"}, {"name": "constrained_off", "value": "none"}],
        "buses": [{"name": "N", "v_nom": 154}, {"name": "S", "v_nom": 22.9}], "generators": [{"name": "g", "bus": "N", "owner": "Gen", "carrier": "coal", "p_nom": 100, "marginal_cost": 0}],
        "RAGNAROK_SimSites": [{"site": "mill", "actor": "Mill", "bus": "N"}, {"site": "homes", "actor": "Homes", "bus": "S"}],
        "RAGNAROK_SimDemands": [{"demand": "steel", "site": "mill", "use": "industry"}, {"demand": "town", "site": "homes", "use": "home"}],
        "RAGNAROK_SimContracts": [{"contract": "t", "kind": "tariff", "seller": "Seller", "buyer": "industry", "price": 40, "price_unit": "currency/MWh"},
                                  {"contract": "h", "kind": "tariff", "seller": "Seller", "buyer": "home", "price": 40, "price_unit": "currency/MWh"}],
        "RAGNAROK_SimTariffRules": list(rules), "state_assets": [{"asset": "g", "component": "generators", "actor": "Gen", "status": "running", "mw": 100}],
        "state_accounts": [{"actor": a, "account": k, "value": v} for a in ("Gen", "Seller", "Mill", "Homes") for k, v in (("cash", 1e6), ("debt", 0.0))],
    } | more


def year(tables: Tables, y: int, price: float = 50, steel: float = 10, homes: float = 0, policy: str | None = None, flats: float = 0) -> tuple[Tables, list[Row]]:
    """One day of two halves that stands for the year, and its end. ``steel`` and ``homes`` in MW, ``flats`` where a third site is."""
    times = [f"{y}-01-01 00:00", f"{y}-01-01 12:00"]
    step = {"step": 2, "stage": "ST", "start": times[0], "end": times[1], "run": "t", "seed": 1, "weight": 1, "policy": policy}
    mw = steel + homes + flats
    day = tables | {
        "snapshots": [{"snapshot": t, "generators": 12} for t in times], "decisions": [],
        "dispatch": [{"asset": "g", "snapshot": t, "mw": mw, "market_mw": mw, "available_mw": 100} for t in times], "prices": [{"name": "smp", "snapshot": t, "value": price} for t in times],
        "demand": [{"demand": d, "site": s, "snapshot": t, "mw": x, "base_mw": x} for d, s, x in (("steel", "mill", steel), ("town", "homes", homes), ("flats", "flats", flats))[: len(tables["RAGNAROK_SimSites"])] for t in times]}
    out = run_part("market_ledger", market_ledger.run, day, step)
    ledger = out.pop("ledger")
    tables = tables | out
    out = run_part("market_ledger", market_ledger.run, tables, step | {"step": 1, "stage": "LT", "end": f"{y}-12-31 23:00"})
    ledger += out.pop("ledger")
    assert sum(net_payments(ledger).values()) == pytest.approx(0, abs=1e-9)
    return tables | out, ledger


def paid(ledger: list[Row], reason: str, payer: str) -> float:
    return sum(r["amount"] for r in ledger if r["reason"] == reason and r["payer"] == payer)


@pytest.mark.parametrize(("rule", "prices", "deficits"), [
    ({}, (40, 60, 50), (2400, 0, 0)),  # 50, and the 10 that were missed in the first year
    ({"follow": 0.5}, (40, 50, 55), (2400, 2400, 1200)),  # half of the way to 60 each year; what is still missed is due again
    ({"follow": 0}, (40, 40, 40), (2400, 4800, 7200)),
    ({"follow": 0, "recover_years": None}, (40, 40, 40), (2400, 2400, 2400)),
    ({"recover_years": None}, (40, 50, 50), (2400, 0, 0)),
    ({"recover_years": 2}, (40, 55, 55), (2400, 0, 0)),
    ({"margin": 0.1, "recover_years": None}, (40, 55, 55), (3600, 0, 0)),
    ({"most_change": 0.1, "recover_years": None}, (40, 44, 48.4), (2400, 1440, 384)),
])
def test_three_years_by_hand(rule: Row, prices: tuple[float, ...], deficits: tuple[float, ...]) -> None:
    tables, cash = town(RULE | rule), []
    for i, y in enumerate((2030, 2031, 2032)):
        tables, ledger = year(tables, y)
        assert paid(ledger, "tariff", "Mill") == pytest.approx(240 * prices[i])
        cash.append(next(r["value"] for r in tables["state_accounts"] if (r["actor"], r["account"]) == ("Seller", "cash")))
    assert [r["deficit"] for r in tables["state_tariff_years"]] == pytest.approx(deficits)
    assert cash[-1] == pytest.approx(1e6 + sum(240 * (p - 50) for p in prices))  # what is missed stays with the seller


def test_the_tariff_knows_only_last_year() -> None:
    tables, _ = year(town(RULE), 2030)
    tables, ledger = year(tables, 2031, price=90)
    assert paid(ledger, "tariff", "Mill") == pytest.approx(240 * 60)
    _, ledger = year(tables, 2032)
    assert paid(ledger, "tariff", "Mill") == pytest.approx(240 * (90 + 40))


def test_the_energy_and_the_capacity_part() -> None:
    """14400 to cover: half over 240 MWh = 30, half over 10 MW = 720 per MW."""
    tables, _ = year(town(RULE | {"energy_share": 0.5}), 2030)
    row, = [r for r in tables["state_tariff_prices"] if r["year"] == 2031]
    assert (row["adder"], row["capacity_price"], row["level"]) == pytest.approx((-10, 720, 60))
    tables, ledger = year(tables, 2031)
    assert paid(ledger, "tariff", "Mill") == pytest.approx(7200) and paid(ledger, "tariff_capacity", "Mill") == pytest.approx(7200)


def test_groups_share_the_cost_by_their_weight() -> None:
    """The mill has 240 MWh, homes 240 with twice the weight: 24000 + 4800 missed over 720 weighted MWh = 40 and 80."""
    by = [{"seller": "Seller", "group": "high", "by": "voltage", "value": "154", "weight": 1}, {"seller": "Seller", "group": "low", "by": "use", "value": "home, shop", "weight": 2}]
    tables, _ = year(town(RULE, RAGNAROK_SimTariffGroups=by), 2030, homes=10)
    tables, ledger = year(tables, 2031, homes=10)
    assert paid(ledger, "tariff", "Mill") == pytest.approx(240 * 40) and paid(ledger, "tariff", "Homes") == pytest.approx(240 * 80)
    by[1]["value"] = "shop"
    assert "town at homes is in no group" in lacking(town(RULE, RAGNAROK_SimTariffGroups=by), None)[0][0]
    by[1] |= {"by": "all", "value": None}
    assert "steel at mill is in high, low" in lacking(town(RULE, RAGNAROK_SimTariffGroups=by), None)[0][0]


def test_the_grid_is_paid_to_its_owner_and_what_its_owner_got_already_is_not_paid_twice() -> None:
    """1000 over 5 years at 0 % and 40 a year to run it: 240. A ppa of the mill pays 1 per MWh of its 120 for the grid."""
    more = {
        "RAGNAROK_SimGridFinance": [{"line": "all"}], "state_grid": [{"investment": "net", "line": "net", "actor": "Grid", "status": "standing", "begun": 2030, "online": 2030, "life_years": 5, "cost": 1000, "recovery": 200, "fixed_cost": 40}]}
    tables = town(RULE | {"costs": "purchases, grid", "line_owners": "Grid", "recover_years": None}, **more)
    tables["RAGNAROK_SimActors"].append({"actor": "Grid", "type": "grid"})
    after, ledger = year(tables, 2030)
    assert paid(ledger, "grid_fee", "Seller") == pytest.approx(240) and after["state_tariff_years"][0]["cost"] == pytest.approx(12240)
    tables["RAGNAROK_SimContracts"].insert(0, {"contract": "p", "kind": "ppa", "seller": "Gen", "buyer": "Mill", "price": 45, "price_unit": "currency/MWh", "quantity": 5, "quantity_unit": "MW", "grid_charge": 1, "grid_charge_to": "Grid"})
    after, ledger = year(tables, 2030)
    assert paid(ledger, "grid_fee", "Seller") == pytest.approx(120)
    assert after["state_tariff_prices"][0]["adder"] == pytest.approx((6000 + 120) / 120 - 40)  # half the energy carries all of the rest
    own = town(RULE | {"costs": "purchases, grid, charges", "line_owners": "Seller", "recover_years": None}, **more)
    own["state_grid"] = [own["state_grid"][0] | {"actor": "Seller"}]
    own["RAGNAROK_SimContracts"] = [tables["RAGNAROK_SimContracts"][0] | {"grid_charge_to": "Seller"}, *own["RAGNAROK_SimContracts"]]
    after, ledger = year(own, 2030)
    assert after["state_tariff_years"][0]["cost"] == pytest.approx(6120) and paid(ledger, "grid_fee", "Seller") == 0


def test_a_rule_of_the_policy_set_stands_before_the_common_one() -> None:
    both = town(RULE, RULE | {"policy": "p", "follow": 0})
    for policy, price in ((None, 60), ("p", 40), ("other", 60)):
        tables, _ = year(both, 2030, policy=policy)
        assert paid(year(tables, 2031, policy=policy)[1], "tariff", "Mill") == pytest.approx(240 * price)


def test_a_consumer_sees_its_own_tariff_when_the_year_begins() -> None:
    tables, _ = year(town(RULE | {"energy_share": 0.5}), 2030, homes=10)
    rows = seen._tariffs(tables, 2031)
    assert {(r["actor"], r["name"], r["item"]): r["value"] for r in rows if r["actor"] == "Mill"} == pytest.approx({("Mill", "tariff", "steel"): 30, ("Mill", "tariff_capacity", "steel"): 720})
    assert {r["actor"] for r in rows} == {"Mill", "Homes"}
    assert Found(tables).of("utility", "steel", "mill", 2035) == pytest.approx((-10, 720))


@pytest.mark.parametrize(("change", "said"), [
    ({"costs": None}, "costs is blank"), ({"costs": "grid"}, "line_owners is blank"), ({"costs": "grid", "line_owners": "Seller"}, "RAGNAROK_SimGridFinance has no rows"), ({"margin": None}, "margin is blank"),
    ({"energy_share": None}, "energy_share is blank"), ({"follow": 2}, "follow is 2, not from 0 to 1"), ({"recover_years": 0}, "recover_years is 0"),
])
def test_what_is_missing_is_named(change: Row, said: str) -> None:
    problems, _ = lacking(town(RULE | change), None)
    assert any(said in p for p in problems)
    if change != {"recover_years": 0}:
        with pytest.raises(ExchangeError):
            year(town(RULE | change), 2030)
    assert lacking(town(RULE | {"costs": "purchases, fuel"}), None) == ([], ["RAGNAROK_SimTariffRules, row 1: fuel in costs: no group of costs, so read as a reason of the ledger"])


def test_the_clock_keeps_the_sums_only_where_a_rule_is() -> None:
    plain, done = _go(sheets())
    assert not plain.state["tables"]["state_year_money"] and not plain.state["tables"]["state_year_use"]
    tables = sheets()
    tables["RAGNAROK_SimTariffRules"] = [RULE | {"seller": "Kepco", "follow": 0}]
    assert not [p for p in check_inputs(tables, SETTINGS)["problems"] if "Tariff" in p]
    sim, ruled = _go(tables)
    assert _rows(done, "ledger") == _rows(ruled, "ledger")
    state = sim.state["tables"]
    assert state["state_tariff_prices"][-1]["year"] == 2031 and state["state_tariff_years"][0]["income"] == pytest.approx(
        sum(r["amount"] for r in _rows(done, "ledger") if r["reason"] == "tariff" and r["receiver"] == "Kepco"))


def test_the_most_a_consumer_pays_for_a_ppa_goes_with_its_new_tariff() -> None:
    from backend.market.market.contracts.market_contracts import ranges
    from backend.tests._contract_example import match_tables, offer

    tables = match_tables([offer()])
    seller = next(c["seller"] for c in tables["RAGNAROK_SimContracts"] if c["kind"] == "tariff")
    assert ranges(tables, 2030)[0].highest.price == pytest.approx(100)
    tables["state_tariff_prices"] = [{"year": 2030, "seller": seller, "group": "all", "stated": 100, "adder": -15, "capacity_price": 900, "level": 90, "cost_level": 90}]
    assert ranges(tables, 2030)[0].highest.price == pytest.approx(85)  # the capacity part stays to be paid
    back = {"year": 2029, "refund": "r", "payer": "Retail", "income": 9, "fund": 9, "rest": 0, "way": "mwh", "pay": "next_year", "by": "all", "base": 1, "rate": 4, "paid": 0}
    assert ranges(tables | {"state_refunds": [back]}, 2030)[0].highest.price == pytest.approx(81)  # a MWh under a ppa loses the refund
    assert ranges(tables | {"state_refunds": [back | {"way": "site"}]}, 2030)[0].highest.price == pytest.approx(85)  # a lump sum is paid either way
