"""Reserve products cleared together with energy in the auction (G10 with G4), and what the auction does with flexible demand, fuel contracts and
pollutant prices: cases worked by hand, and the co-optimised reserve of a PyPSA run."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.component.demand import ev as ev_fleet
from backend.component.demand import flexible as demand_response
from backend.market.market.reserves import products, reserves
from backend.market.market.rules.auction import run_auction
from backend.market.market.rules.auction_inputs import RESERVES
from backend.run.engine.results import run_pypsa
from backend.tests.component.demand import test_ev_fleet
from backend.tests.component.demand.test_demand_response_rows import ELASTIC, SHIFT
from backend.tests.component.demand.test_demand_response_rows import _model as dr_model
from backend.tests.component.demand.test_flex_demand import _model as flex_model
from backend.tests.market.market import test_fuel_contracts
from backend.tests.market.market.test_auction import DAY, at, by_name, cfg, model, network, prices
from backend.tests.market.policy import test_pollutants

ONLY_A = {"enabled": True, "requirementType": "fixed", "requirementMw": 20, "providerSelector": "carrier=a"}


def book(n: pypsa.Network, reserve_rows: Any = (), **sheet: Any) -> dict[str, Any]:
    out = model(n, **sheet)
    out["generators"] = [{"name": g, "carrier": n.generators.at[g, "carrier"]} for g in n.generators.index]
    out["storage_units"] = [{"name": s} for s in n.storage_units.index]
    out[RESERVES] = list(reserve_rows)
    return out


def two(load: float = 90.0) -> pypsa.Network:
    return network([load, load], {"a": (100, 10.0), "b": (100, 50.0)}, weight=2.0)


def reserve_price(r: dict[str, Any], name: str = "Reserve") -> list[float]:
    blocks = {b.get("name", "Reserve"): b for b in (r["reserve"], *r["reserve"].get("products", []))}
    return [x["value"] for x in blocks[name]["priceSeries"]]


# ── by hand ──────────────────────────────────────────────────────────────────

def test_without_reserve_nothing_changes() -> None:
    n = two()
    base, off = run_auction(n, cfg(), book(n)), run_auction(n, cfg(), book(n), {**ONLY_A, "enabled": False})
    assert base == off and base["reserve"] is None and base["auction"]["reserves"] == []


def test_the_reserve_price_is_the_margin_given_up_on_energy() -> None:
    """Load 90. ``a`` (10 per MWh) must keep 20 of its 100 MW, so it makes 80 and ``b`` makes 10 and sets the price: 50. A MW held costs ``a`` the
    margin 50 - 10 = 40, which is the reserve price. Two snapshots of 2 h: 4 h x 20 MW x 40 = 3,200."""
    n = two()
    r = run_auction(n, cfg(), book(n), ONLY_A)
    a = by_name(r["units"])["a"]
    assert prices(r) == pytest.approx([50.0, 50.0]) and reserve_price(r) == pytest.approx([40.0, 40.0])
    assert (a["energyMWh"], a["reserveMWh"], a["reserveRevenue"]) == (320.0, 80.0, 3200.0)
    assert a["profit"] == pytest.approx(4 * (80 * 40 + 20 * 40))  # as if all 100 MW made energy
    s = r["auction"]["settlement"]
    assert (s["loadPayment"], s["reservePayment"]) == (4 * 90 * 50.0, 3200.0) and r["summary"]["totalCost"] == 4 * 90 * 50.0 + 3200.0
    (p,) = r["auction"]["reserves"]
    assert (p["avgPrice"], p["heldMWh"], p["missingMWh"], p["payment"]) == (40.0, 80.0, 0.0, 3200.0) and p["units"] == [{"name": "a", "heldMWh": 80.0, "revenue": 3200.0}]
    assert r["reserve"]["byGenerator"][0]["meanReserveMw"] == 20.0 and list(n.generators_t["r"]["a"]) == [20.0, 20.0]


@pytest.mark.parametrize("pricing", ["uniform", "payAsBid"])
def test_an_offer_is_in_the_price_next_to_the_margin(pricing: str) -> None:
    """``a`` asks 5 for holding: 5 + 40 = 45. ``b`` may hold too, at 60 in the first snapshot: too dear. In the second it asks 30 for 15 MW only."""
    n = two()
    rows = [{"product": "reserve", "unit": "a", "price": 5}, {"product": "Reserve", "unit": "b", "price": 60, "to": at(0)},
            {"product": "Reserve", "unit": "b", "price": 30, "quantity": 15, "from": at(1)}]
    r = run_auction(n, {**cfg(), "pricing": pricing}, book(n, rows), {**ONLY_A, "providerSelector": None})
    # Second snapshot: a makes the whole load of 90 and holds 10 at 5. For the next 10 it would give up energy (45); b asks 30 and sets the price.
    # One more MWh of energy comes from a and moves a MW of reserve from a to b: 10 + (30 - 5) = 35.
    assert reserve_price(r) == pytest.approx([45.0, 30.0]) and prices(r) == pytest.approx([50.0, 35.0])
    got = sum(p["payment"] for p in r["auction"]["reserves"])
    held = {t: n.generators_t["r"].iloc[t].to_dict() for t in (0, 1)}
    assert held[0] == pytest.approx({"a": 20.0, "b": 0.0})
    asked = 2 * (20 * 5) + 2 * (held[1]["a"] * 5 + held[1]["b"] * 30)
    paid = 2 * 20 * 45 + 2 * 20 * reserve_price(r)[1]
    assert got == pytest.approx(asked if pricing == "payAsBid" else paid)
    # The reserve result says the same as the settlement, per unit.
    assert {g["name"]: g["meanReservePriceRevenue"] for g in r["reserve"]["byGenerator"]} == {u["name"]: u["revenue"] for u in r["auction"]["reserves"][0]["units"]}


def test_missing_reserve_costs_its_shortfall_price_and_raises_the_energy_price() -> None:
    """``a`` alone, load 90, 20 MW of reserve: 10 are missing at 500. One more MWh takes a MW of reserve: 10 + 500."""
    n = network([90.0], {"a": (100, 10.0)})
    r = run_auction(n, cfg(), book(n), {**ONLY_A, "shortfallPrice": 500})
    assert prices(r) == pytest.approx([510.0]) and reserve_price(r) == pytest.approx([500.0])
    assert r["auction"]["reserves"][0]["missingMWh"] == 10.0 and r["reserve"]["shortfallCost"] == pytest.approx(5000.0)
    n = network([110.0], {"a": (100, 10.0)})
    with pytest.raises(ValueError, match="Set a shortfall price"):
        run_auction(n, cfg(), book(n), {**ONLY_A, "requirementMw": 101})


def test_a_block_that_runs_for_reserve_counts_what_it_earns_there() -> None:
    """Only ``b`` may hold 20 MW of spinning reserve (least output 50%): it must make 20 MW, which its block of 20 MW at 50 does although the price
    is 10. The reserve price carries the loss: 40 per MWh of output, so the block is not at a loss and is not rejected."""
    n = two()
    m = book(n, blocks=[{"name": "k", "generator": "b", "price": 50, "quantity": 20, "from": at(0), "to": at(1)}], offers=[{"generator": "b", "price": 90, "quantity": 0}])
    spin = {**ONLY_A, "providerSelector": "carrier=b", "spinning": True, "minStableLoad": 0.5}
    for on_loss in ("mark", "drop", "exact"):
        r = run_auction(n, cfg(blockLoss=on_loss), m, spin)
        (k,) = r["auction"]["blocks"]
        assert (k["status"], prices(r)) == ("accepted", [10.0, 10.0]) and reserve_price(r) == pytest.approx([40.0, 40.0], abs=1e-4), on_loss
        assert k["surplus"] == pytest.approx(0.0, abs=0.05) and k["reserveSurplus"] == pytest.approx(3200.0, abs=0.05)
    n = two()
    alone = run_auction(n, cfg(), m)
    assert alone["auction"]["blocks"][0]["status"] == "rejected"


def test_make_whole_counts_reserve_on_both_sides() -> None:
    """``b`` must start (900 per start) to hold 20 MW: energy at the price 10 for 20 MW at least, cost 50."""
    n = two()
    n.generators.loc["b", ["committable", "start_up_cost", "p_min_pu", "up_time_before"]] = [True, 900.0, 0.2, 0]
    r = run_auction(n, cfg(unitCommitment=True, makeWhole=True), book(n), {**ONLY_A, "providerSelector": "carrier=b", "spinning": True, "minStableLoad": 0.5})
    b = by_name(r["units"])["b"]
    assert b["starts"] == 1 and b["reserveMWh"] == 80.0
    assert b["makeWhole"] == pytest.approx(max(0.0, b["cost"] - b["revenue"] - b["reserveRevenue"])) and b["makeWhole"] > 0 and b["profit"] == pytest.approx(0.0)
    assert r["summary"]["totalCost"] == pytest.approx(sum(r["auction"]["settlement"][k] for k in ("loadPayment", "reservePayment", "makeWhole")))


# ── against the co-optimised reserve of PyPSA ────────────────────────────────

def fleet(seed: int, committable: bool = False) -> pypsa.Network:
    rng = np.random.default_rng(seed)
    n = pypsa.Network()
    n.set_snapshots(pd.date_range(DAY, periods=8, freq="h"))
    n.snapshot_weightings.loc[:] = [1.0, 2.0][seed % 2]
    n.add("Bus", "b")
    n.add("Load", "L", bus="b", p_set=np.round(rng.uniform(150, 290, 8), 1))
    for i, c in enumerate("acde"):
        n.add("Carrier", c)
        n.add("Generator", c, bus="b", carrier=c, p_nom=100, marginal_cost=10 + 17 * i + round(float(rng.uniform(0, 9)), 2), p_min_pu=0.15,
              ramp_limit_up=0.4 + 0.1 * i, ramp_limit_down=0.6, **({"committable": True, "start_up_cost": 211.0 + 40 * i} if committable else {}))
    n.add("StorageUnit", "s", bus="b", p_nom=30, max_hours=3, efficiency_store=0.9, efficiency_dispatch=0.95, state_of_charge_initial=20, marginal_cost=0.3)
    return n


SEVERAL = {
    "enabled": True, "name": "spin", "requirementType": "both", "fraction": 0.05, "spinning": True, "minStableLoad": 0.4, "providerSelector": "carrier=a|c|d", "shortfallPrice": 250,
    "products": [
        {"name": "fast", "direction": "up", "requirementMw": 25, "responseMinutes": 10, "includeStorageUnits": True, "reserveDurationHours": 2, "reserveCost": 1.5, "shortfallPrice": 400},
        {"name": "slow", "direction": "up", "requirementMw": 35, "responseMinutes": 30, "shortfallPrice": 90},
        {"name": "down", "direction": "down", "requirementMw": 40, "responseMinutes": 15, "includeStorageUnits": True, "reserveDurationHours": 1, "shortfallPrice": 120},
        {"name": "down2", "direction": "down", "requirementMw": 15, "spinning": True},
    ],
}


def optimum(n: pypsa.Network, rule: dict[str, Any], m: dict[str, Any], **options: Any) -> reserves.SolvedReserve:
    solved = reserves.SolvedReserve()
    status = n.optimize(solver_name="highs", log_to_console=False, extra_functionality=lambda n, sns: reserves.apply_reserve_constraints(n, rule, sns, [], m, solved), **options)
    assert status[0] == "ok"
    solved.collect()
    return solved


@pytest.mark.parametrize("seed", range(6))
def test_reserve_offered_at_cost_gives_the_prices_of_the_optimisation(seed: int) -> None:
    n = fleet(seed)
    m = book(n)
    m["generators"] = [{**g, **({"reserve_max_pu": 0.12} if g["name"] in "ad" else {})} for g in m["generators"]]
    r = run_auction(n, cfg(ramps=True, storage="cleared", hours=0, unitCommitment=True), m, SEVERAL)
    solved = optimum(n, SEVERAL, m)
    served = float((n.get_switchable_as_dense("Load", "p_set").sum(axis=1) * n.snapshot_weightings["objective"]).sum())
    assert r["auction"]["welfare"] == pytest.approx(served * 3000.0 - n.objective, rel=1e-8)
    np.testing.assert_allclose(prices(r), n.buses_t.marginal_price["b"], rtol=1e-5, atol=1e-3)
    w = n.snapshot_weightings["objective"].to_numpy()
    cost, several = n.objective, 0
    for p in products.of(SEVERAL):
        ours, theirs = np.array(reserve_price(r, p.name)), solved.of(p.suffix).prices(n).to_numpy()
        if np.allclose(ours, theirs, rtol=1e-5, atol=1e-3):
            continue
        # More than one price fits: the auction takes the lowest, which is what a slightly smaller requirement would save.
        several += 1
        less = {**SEVERAL, "products": [{**x, "requirementMw": x["requirementMw"] - 1e-3 * (x["name"] == p.name)} for x in SEVERAL["products"]]}
        optimum(n, less, m)
        assert (cost - n.objective) / 1e-3 == pytest.approx(float(ours @ w), rel=1e-3) and ours @ w < theirs @ w, p.name
    assert several <= (seed == 0)


@pytest.mark.parametrize("seed", range(2))
def test_reserve_with_unit_commitment_costs_what_the_optimisation_finds(seed: int) -> None:
    n = fleet(seed, committable=True)
    m = book(n)
    r = run_auction(n, cfg(storage="cleared", hours=0, unitCommitment=True, ramps=True), m, SEVERAL)
    optimum(n, SEVERAL, m, solver_options={"mip_rel_gap": 0.0})
    served = float((n.get_switchable_as_dense("Load", "p_set").sum(axis=1) * n.snapshot_weightings["objective"]).sum())
    assert r["auction"]["welfare"] == pytest.approx(served * 3000.0 - n.objective, rel=1e-6)


# ── refusals of the reserve ──────────────────────────────────────────────────

@pytest.mark.parametrize(("rule", "rows", "reason"), [
    ({}, [{"product": "fast", "unit": "a", "price": 1}], "no reserve product 'fast'. The products are Reserve"),
    ({}, [{"product": "Reserve", "unit": "b", "price": 1}], "b may not hold Reserve"),
    ({}, [{"product": "Reserve", "unit": "x", "price": 1}], "no generator or storage unit 'x'"),
    ({"includeStorageUnits": True, "reserveDurationHours": 1}, [], "storage to 'cleared'"),
    ({"providerSelector": "carrier=peat"}, [], "no generator of this run can hold it"),
    ({"includeFlexDemand": True, "reserveDurationHours": 1, "flexDemandNames": "cut"}, [], "names flexible demand"),
    ({"requirementMw": 0}, [], "needs requirementMw"),
])
def test_a_reserve_that_cannot_be_cleared_says_why(rule: dict[str, Any], rows: list[dict[str, Any]], reason: str) -> None:
    n = two()
    n.add("StorageUnit", "s", bus="b", p_nom=10)
    with pytest.raises(ValueError, match=reason):
        run_auction(n, cfg(), book(n, rows), {**ONLY_A, **rule})


# ── a whole run: results, notes, what is switched off ────────────────────────

SCENARIO = {"carbonPrice": 0.0, "discountRate": 0.0}


def solve(m: dict[str, Any], reserve: dict[str, Any] | None = None, *, scenario: dict[str, Any] | None = None, engine: str = "auction", auction: dict[str, Any] | None = None,
          **options: Any) -> dict[str, Any]:
    market = {"enabled": True, "engine": engine, "voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 0.75, "auction": auction or {}}
    return run_pypsa(m, {**SCENARIO, **(scenario or {})}, {"enableLoadShedding": False, "marketSimConfig": market, **({"reserveConfig": reserve} if reserve else {}), **options})


def plain(**sheet: Any) -> dict[str, Any]:
    return {
        "snapshots": [{"snapshot": f"{DAY}T0{h}:00:00"} for h in range(2)], "buses": [{"name": "b"}], "carriers": [{"name": "a"}, {"name": "b"}],
        "loads": [{"name": "L", "bus": "b", "p_set": 90.0}],
        "generators": [{"name": "a", "bus": "b", "carrier": "a", "p_nom": 100, "marginal_cost": 10.0, "owner": "A"},
                       {"name": "b", "bus": "b", "carrier": "b", "p_nom": 100, "marginal_cost": 50.0, "owner": "B"},
                       {"name": "off", "bus": "b", "carrier": "b", "p_nom": 100, "marginal_cost": 1.0, "active": False}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}], **sheet,
    }


def test_a_run_reports_the_reserve_as_an_optimised_run_does() -> None:
    got, lp = solve(plain(), ONLY_A), run_pypsa(plain(), SCENARIO, {"enableLoadShedding": False, "reserveConfig": ONLY_A})
    assert [r["value"] for r in got["systemPriceSeries"]] == pytest.approx([50.0, 50.0])  # the unit that is switched off offers nothing
    for key in ("priceSeries", "requirementMwSeries", "providedMwSeries"):
        assert [r["value"] for r in got["reserve"][key]] == pytest.approx([r["value"] for r in lp["reserve"][key]]), key
    assert [float(r["a"]) for r in got["outputs"]["series"]["generators-r"]] == [20.0, 20.0]
    assert by_name(got["marketSimulation"]["participants"], "participant")["A"]["revenue"] == pytest.approx(2 * (80 * 50 + 20 * 40))
    assert any("Reserve product Reserve (up): average price" in x for x in got["narrative"])
    stack = solve(plain(), ONLY_A, engine="stack")
    assert "reserve" not in stack and any("holds no operating reserve" in x for x in stack["narrative"])
    assert [r["value"] for r in stack["systemPriceSeries"]] == [10.0, 10.0]
    unread = solve(plain(**{RESERVES: [{"product": "Reserve", "unit": "a", "price": 1}]}))
    assert any("holds no reserve" in x for x in unread["narrative"])


def test_a_wrong_reserve_stops_the_run_before_it_is_built() -> None:
    with pytest.raises(HTTPException) as stop:
        solve(plain(), {**ONLY_A, "requirementMw": -5})
    assert stop.value.status_code == 400 and "requirementMw" in stop.value.detail


# ── flexible demand, fuel contracts, pollutant prices ────────────────────────

@pytest.mark.parametrize("kind", ["reduce", "serve", "shift"])
def test_flexible_demand_resources_are_refused(kind: str) -> None:
    row = {"name": "job", "kind": kind, "load": "L", "bus": "b", "p_max_mw": 10, "energy_mwh": 10, "cost": 60}
    row = {k: v for k, v in row.items() if k in {"reduce": ("name", "kind", "load", "p_max_mw", "cost"), "serve": ("name", "kind", "bus", "p_max_mw", "energy_mwh"),
                                                  "shift": ("name", "kind", "load", "p_max_mw", "energy_mwh")}[kind]}
    with pytest.raises(HTTPException) as stop:
        solve(flex_model(row))
    assert stop.value.status_code == 400 and "flexible demand, which a rule-based market simulation run cannot honour" in stop.value.detail


def test_shiftable_loads_are_refused_unless_they_stand_still() -> None:
    m = demand_response.compute_rows(dr_model(), {**SHIFT, "loads": ["L"]})["model"]
    with pytest.raises(HTTPException) as stop:
        solve(m)
    assert stop.value.status_code == 400 and "can be moved in time (L)" in stop.value.detail
    assert [r["value"] for r in solve(m, flexDemandFixed=True)["systemPriceSeries"]] == [r["value"] for r in solve(dr_model())["systemPriceSeries"]] == [10.0, 100.0]


def test_price_elastic_demand_is_given_up_at_its_price_as_in_the_optimisation() -> None:
    m = demand_response.compute_rows(dr_model(), {**ELASTIC, "wtpMax": 60.0, "loads": ["L"]})["model"]
    got, lp = solve(m), run_pypsa(m, SCENARIO, {"enableLoadShedding": False})
    assert [r["value"] for r in got["systemPriceSeries"]] == pytest.approx([r["value"] for r in lp["systemPriceSeries"]])


def test_an_electric_vehicle_fleet_needs_storage_that_is_cleared() -> None:
    m = ev_fleet.compute_rows(test_ev_fleet._model(), {"fleets": [test_ev_fleet.FLEET]})["model"]
    with pytest.raises(HTTPException) as stop:
        solve(m)
    assert "The price rule cannot charge ev_city" in stop.value.detail
    got = solve(m, auction={"storage": "cleared", "hours": 0})
    n, _ = test_ev_fleet._solved(test_ev_fleet.FLEET)
    assert got["marketSimulation"]["auction"]["welfare"] == pytest.approx(400 * 3000.0 - n.objective)


def test_fuel_contracts_are_refused() -> None:
    with pytest.raises(HTTPException) as stop:
        solve(test_fuel_contracts.two({"price": 15.0, "max_quantity": 100.0}))
    assert stop.value.status_code == 400 and "cannot be kept in market simulation" in stop.value.detail


@pytest.mark.parametrize("engine", ["auction", "stack"])
def test_the_cost_of_a_unit_holds_fuel_carbon_and_pollutant_prices(engine: str) -> None:
    """Coal: 20 + 2 kg/MWh_fuel / 0.4 x price of SOx per t + 0.34 / 0.4 x carbon. Gas burns priced fuel: 25 / 0.5, + 0.5 / 0.5 kg + 0.2 / 0.5 t."""
    sox, carbon = 4000.0, 30.0
    m = test_pollutants.two({"price": sox})
    m["carriers"][1]["fuel_cost_thermal"] = 25.0
    m["loads"][0]["p_set"] = 200.0  # both run
    coal, gas = 20 + 2 / 0.4 * sox / 1000 + 0.34 / 0.4 * carbon, 25 / 0.5 + 1.0 * sox / 1000 + 0.2 / 0.5 * carbon
    got, lp = solve(m, engine=engine, scenario={"carbonPrice": carbon}), run_pypsa(m, {**SCENARIO, "carbonPrice": carbon}, {"enableLoadShedding": False})
    units = by_name(got["marketSimulation"]["units"])
    assert (units["coal"]["marginalCost"], units["gas"]["marginalCost"]) == pytest.approx((coal, gas))
    assert got["systemPriceSeries"][0]["value"] == pytest.approx(max(coal, gas)) == pytest.approx(lp["systemPriceSeries"][0]["value"])
    with pytest.raises(HTTPException) as stop:
        solve(test_pollutants.two({"limit": 1000.0}), engine=engine)
    assert "cannot be kept in market simulation" in stop.value.detail


# ── rows ─────────────────────────────────────────────────────────────────────

def test_reserve_offers_are_changed_one_by_one_and_saved_in_the_project(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path)
    client, sid = TestClient(app), "auction-reserve-api"
    model_store.save_model(sid, plain())

    def post(**body: Any) -> Any:
        return client.post("/api/market/auction-inputs/set", json={"sessionId": sid, **body})

    row = {"product": "Reserve", "unit": "a", "price": 5}
    assert post(reserves=[row, {**row, "unit": "b", "price": 60, "quantity": 10}]).status_code == 200
    assert post(reserves=[{**row, "quantity": 15}]).json()["reserves"][0] == {**row, "quantity": 15}  # same key: the row is changed
    for wrong, reason in (({**row, "unit": "peat"}, "peat"), ({**row, "quantity": -1}, "0 or more"), ({"unit": "a", "price": 1}, "product")):
        refused = post(reserves=[wrong])
        assert refused.status_code == 400 and reason in refused.json()["detail"]
    saved = client.get("/api/project-file", params={"session_id": sid})
    assert client.post("/api/project-file", params={"session_id": f"{sid}-2"}, files={"file": ("x.db", saved.content)}).status_code == 200
    back = client.get("/api/market/auction-inputs", params={"session_id": f"{sid}-2"}).json()
    assert back["problem"] is None and [(r["unit"], r["price"], r["quantity"]) for r in back["reserves"]] == [("a", 5, 15), ("b", 60, 10)]
