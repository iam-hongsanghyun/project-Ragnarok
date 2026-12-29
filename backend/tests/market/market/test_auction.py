"""Auction clearing (G10): against the merit-order stack, all block combinations, hand-solved zones, and the cost optimum of PyPSA."""
from __future__ import annotations

import itertools
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.market.market.rules import auction_engine as engine
from backend.market.market.rules import auction_inputs
from backend.market.market.rules.auction import run_auction
from backend.market.market.rules.auction_inputs import BLOCKS, LIMITS, OFFERS
from backend.market.market.rules.simulation import run_market_simulation
from backend.results.results.analytics.kpis.kpis import compute_kpis
from backend.run.engine.results import run_pypsa
from backend.run.scenarios import presets

DAY = "2030-01-01"


def at(hour: int) -> str:
    return f"{DAY} {hour:02d}:00"


def network(load: list[float], units: dict[str, tuple[float, float]], weight: float = 1.0) -> pypsa.Network:
    """One bus; ``units`` = name -> (MW, cost)."""
    n = pypsa.Network()
    n.set_snapshots(pd.date_range(DAY, periods=len(load), freq="h"))
    n.snapshot_weightings.loc[:] = weight
    n.add("Bus", "b")
    n.add("Load", "L", bus="b", p_set=load)
    for name, (mw, cost) in units.items():
        n.add("Carrier", name)
        n.add("Generator", name, bus="b", carrier=name, p_nom=mw, marginal_cost=cost)
    return n


def model(n: pypsa.Network, **sheet: list[dict[str, Any]]) -> dict[str, Any]:
    return {"generators": [{"name": g} for g in n.generators.index], "buses": [{"name": b} for b in n.buses.index],
            OFFERS: sheet.get("offers", []), BLOCKS: sheet.get("blocks", []), LIMITS: sheet.get("limits", [])}


def cfg(**auction: Any) -> dict[str, Any]:
    return {"voll": 3000.0, "auction": {"mipGap": 0.0, **auction}}


def prices(result: dict[str, Any]) -> list[float]:
    return [r["value"] for r in result["priceSeries"]]


def by_name(rows: list[dict[str, Any]], key: str = "name") -> dict[str, Any]:
    return {r[key]: r for r in rows}


# ── without blocks and zones: the stack ──────────────────────────────────────

@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("pricing", ["uniform", "payAsBid"])
def test_without_blocks_and_zones_the_result_is_that_of_the_stack(seed: int, pricing: str) -> None:
    rng = np.random.default_rng(seed)
    load = np.round(rng.uniform(0, 420, 30), 0)
    load[3], load[5], load[7], load[11] = 0.0, 100.0, 300.0, 500.0  # nothing, exactly one unit, exactly three units, short
    n = network(list(load), {f"g{i}": (100.0, c) for i, c in enumerate([10.0, 20.0, 35.0, 80.0])}, weight=[1.0, 3.0][seed % 2])
    n.generators_t.marginal_cost["g1"] = rng.permutation(np.arange(30.0) + 5.25)
    n.generators_t.p_max_pu["g0"] = np.where(np.isin(np.arange(30), [5, 7]), 1.0, np.round(rng.uniform(0, 1, 30), 2))
    n.add("StorageUnit", "s", bus="b", p_nom=40, max_hours=3, efficiency_store=0.9, efficiency_dispatch=0.9)
    config = {"voll": 3000.0, "chargeQuantile": 0.25, "dischargeQuantile": 0.75, "pricing": pricing, "markups": {"g2": 7.0}, "bids": {"g3": 70.0}, "withheldMw": {"g3": 20.0}, "auction": {"mipGap": 0.0}}
    stack, auction = run_market_simulation(n, config), run_auction(n, config, model(n))
    np.testing.assert_allclose(prices(auction), prices(stack), rtol=1e-7, atol=1e-4)
    for key in ("avgPrice", "peakPrice", "totalLoadMWh", "unservedMWh", "unservedHours"):
        assert auction["summary"][key] == pytest.approx(stack["summary"][key], rel=1e-7, abs=1e-3), key
    a, s = by_name(auction["units"]), by_name(stack["units"])
    for name, unit in s.items():
        for key in ("energyMWh", "revenue", "cost", "profit", "capacityFactor"):
            assert a[name][key] == pytest.approx(unit[key], rel=1e-6, abs=0.05), (name, key)


@pytest.mark.parametrize("wtp", [40.0, 90.0])  # below gas: the step is refused; above it: served whole
def test_elastic_demand_gives_the_price_of_the_stack_when_no_step_is_split(wtp: float) -> None:
    n = network([100.0, 130.0], {"wind": (60, 0.0), "gas": (80, 50.0), "oil": (50, 120.0)})
    config = {**cfg(), "clearingModel": "twoSided", "demandElasticFraction": 0.2, "demandWtp": wtp}
    stack, auction = run_market_simulation(n, config), run_auction(n, config, model(n))
    assert prices(auction) == pytest.approx([50.0, 50.0])
    assert prices(stack) == [50.0, 50.0]
    assert auction["summary"]["curtailedMWh"] == pytest.approx(stack["summary"]["curtailedMWh"])


def test_split_elastic_demand_sets_the_price_at_what_it_would_pay() -> None:
    """20 of 50 MW of elastic demand get energy. The rest is refused although it would pay 60, so 60 is the price; the stack says 20."""
    n = network([130.0], {"a": (100, 20.0), "b": (100, 90.0)})
    config = {**cfg(), "clearingModel": "twoSided", "demandElasticFraction": 50 / 130, "demandWtp": 60.0}
    assert prices(run_auction(n, config, model(n))) == pytest.approx([60.0])
    assert prices(run_market_simulation(n, config)) == pytest.approx([20.0])


def test_the_number_of_hours_cleared_together_does_not_matter_without_links_between_hours() -> None:
    n = network(list(np.linspace(20, 260, 30)), {"a": (100, 20.0), "b": (100, 40.0), "c": (100, 90.0)})
    runs = [run_auction(n, cfg(hours=h), model(n)) for h in (0, 1, 24)]
    assert [r["auction"]["auctions"] for r in runs] == [1, 30, 2]
    for r in runs[1:]:
        assert prices(r) == pytest.approx(prices(runs[0]))


# ── offers ───────────────────────────────────────────────────────────────────

def test_offer_rows_are_steps_for_their_hours_and_the_cost_applies_elsewhere() -> None:
    n = network([90.0, 90.0, 90.0], {"a": (100, 20.0)})
    rows = [{"generator": "a", "price": 25.0, "quantity": 50.0, "from": at(1), "to": at(2)},
            {"generator": "a", "price": 45.0, "quantity": 50.0, "from": at(1), "to": at(1)},
            {"generator": "a", "price": 15.0, "quantity": 70.0, "from": at(2), "to": at(2), "basis": "cost"}]
    r = run_auction(n, cfg(), model(n, offers=rows))
    assert prices(r) == pytest.approx([20.0, 45.0, 35.0])  # cost; second step; 25 for 50 MW, then cost 20 + 15
    unit = r["units"][0]
    assert unit["cost"] == pytest.approx(3 * 90 * 20.0)
    assert unit["revenue"] == pytest.approx(90 * (20 + 45 + 35))


def test_steps_above_the_available_output_are_not_accepted() -> None:
    n = network([90.0], {"a": (60, 20.0), "b": (100, 70.0)})
    r = run_auction(n, cfg(), model(n, offers=[{"generator": "a", "price": 10.0, "quantity": 500.0}]))
    assert by_name(r["units"])["a"]["energyMWh"] == pytest.approx(60.0)
    assert prices(r) == pytest.approx([70.0])


# ── blocks: every combination ────────────────────────────────────────────────

def _best_by_counting(load: np.ndarray, steps: list[tuple[float, float]], blocks: list[dict[str, Any]], voll: float = 3000.0) -> float:
    """Largest welfare over all combinations of all-or-nothing blocks; the hours are then filled from the cheapest step on."""
    best = -np.inf
    for taken in itertools.product([0, 1], repeat=len(blocks)):
        pick = {b["name"]: t for b, t in zip(blocks, taken, strict=True)}
        groups: dict[str, int] = {}
        for b in blocks:
            if b.get("group"):
                groups[b["group"]] = groups.get(b["group"], 0) + pick[b["name"]]
        if any(v > 1 for v in groups.values()) or any(b.get("parent") and pick[b["name"]] > pick[b["parent"]] for b in blocks):
            continue
        cost, possible = 0.0, True
        for t, need in enumerate(load):
            rest = need
            for b in blocks:
                if pick[b["name"]] and b["h"][0] <= t <= b["h"][1]:
                    rest -= b["quantity"]
                    cost += b["quantity"] * b["price"]
            possible &= rest >= -1e-9
            for price, mw in sorted(steps):
                use = min(max(rest, 0.0), mw)
                cost += use * price
                rest -= use
            cost += max(rest, 0.0) * voll
        if possible:
            best = max(best, float(load.sum()) * voll - cost)
    return best


@pytest.mark.parametrize("seed", range(12))
def test_blocks_give_the_welfare_of_the_best_of_all_combinations(seed: int) -> None:
    rng = np.random.default_rng(100 + seed)
    T = 5
    load = np.round(rng.uniform(60, 200, T))
    n = network(list(load), {"base": (80, 30.0), "peak": (60, 90.0), "blocks": (400, 25.0)})
    blocks = []
    for i in range(7):
        first = int(rng.integers(0, T - 1))
        last = int(rng.integers(first, T))
        blocks.append({"name": f"k{i}", "generator": "blocks", "price": float(np.round(rng.uniform(15, 80), 1)), "quantity": float(np.round(rng.uniform(20, 70))),
                       "h": (first, last), "group": "x" if i in (1, 2) else "", "parent": "k3" if i == 4 else ""})
    rows = [{**{k: v for k, v in b.items() if k != "h"}, "from": at(b["h"][0]), "to": at(b["h"][1])} for b in blocks]
    # The unit offers nothing outside its blocks.
    r = run_auction(n, cfg(), model(n, blocks=rows, offers=[{"generator": "blocks", "price": 0.0, "quantity": 0.0}]))
    assert r["auction"]["welfare"] == pytest.approx(_best_by_counting(load, [(30.0, 80.0), (90.0, 60.0)], blocks), rel=1e-9, abs=0.02)


def _random_auction(seed: int) -> engine.Auction:
    rng = np.random.default_rng(seed)
    T = 4
    load = np.round(rng.uniform(60, 160, (T, 1)))
    unit = np.tile([0, 1], T)
    hour = np.repeat(np.arange(T), 2)
    blocks = []
    for i in range(5):
        first = int(rng.integers(0, T - 1))
        blocks.append(engine.Block(f"k{i}", 2, np.arange(first, int(rng.integers(first, T)) + 1), float(np.round(rng.uniform(25, 60), 1)), float(np.round(rng.uniform(20, 60)))))
    return engine.Auction(np.ones(T), np.ones(T), load, 3000.0, np.zeros(3, int), np.tile([70.0, 80.0, 400.0], (T, 1)), unit, hour,
                          np.tile([30.0, 70.0], T), np.tile([70.0, 80.0], T), np.zeros(0, int), np.zeros(0, int), np.zeros(0), np.zeros(0), blocks=blocks)


@pytest.mark.parametrize("seed", range(10))
def test_exact_gives_the_best_combination_in_which_no_block_loses(seed: int) -> None:
    """Every combination is cleared on its own (the others are made impossible) and kept when some set of prices covers all its blocks."""
    a = _random_auction(seed)
    best = -np.inf
    for taken in itertools.product([0, 1], repeat=len(a.blocks)):
        forced = np.zeros(len(a.load))
        for b, t in zip(a.blocks, taken, strict=True):
            forced[b.hours] += t * b.quantity
        rest = a.load[:, 0] - forced
        if (rest < 0).any():
            continue
        cost = sum(t * b.price * b.quantity * len(b.hours) for b, t in zip(a.blocks, taken, strict=True))
        # Prices of the hours: fixed inside a step, a free interval where the rest is exactly at a kink.
        highest = np.zeros(len(rest))
        for t, x in enumerate(rest):
            cost += 30 * min(x, 70) + 70 * min(max(x - 70, 0), 80) + 3000 * max(x - 150, 0)
            highest[t] = 30.0 if x < 70 else 70.0 if x < 150 else 3000.0  # at a kink the next step is the upper end
        if all(not t or highest[b.hours].mean() >= b.price - 1e-9 for b, t in zip(a.blocks, taken, strict=True)):
            best = max(best, float(a.load.sum()) * 3000.0 - cost)
    found = engine.clear(a, on_loss="exact")
    assert not engine.losing_blocks(a, found.price, found.block)
    assert found.welfare == pytest.approx(best, rel=1e-10)
    dropped = engine.clear(a, on_loss="drop")
    assert not engine.losing_blocks(a, dropped.price, dropped.block)
    assert dropped.welfare <= best + 1e-6 <= engine.clear(a).welfare + 2e-6


def test_a_block_that_loses_is_marked_dropped_or_paid() -> None:
    """Load 100 MW, one hour. a: 80 MW at 20, b: 60 MW at 100, block of 50 MW at 40.

    With the block: 50 at 40, 50 of a at 20 -> cost 3000, price 20, the block loses 1000. Without: 80 at 20, 20 at 100 -> cost 3600, price 100."""
    n = network([100.0], {"a": (80, 20.0), "b": (60, 100.0), "c": (50, 40.0)})
    rows = model(n, blocks=[{"name": "k", "generator": "c", "price": 40.0, "quantity": 50.0, "from": at(0), "to": at(0)}])
    marked = run_auction(n, cfg(makeWhole=True), rows)
    block = marked["auction"]["blocks"][0]
    assert (prices(marked), block["status"], block["surplus"]) == ([20.0], "loss", pytest.approx(-1000.0))
    own = run_auction(n, {**cfg(), "pricing": "payAsBid"}, rows)  # paid its own offer: no loss
    assert [(b["status"], b["surplus"]) for b in own["auction"]["blocks"]] == [("accepted", 0.0)]
    assert by_name(own["units"])["c"]["revenue"] == 2000.0
    assert by_name(marked["units"])["c"]["makeWhole"] == pytest.approx(1000.0)
    assert marked["auction"]["settlement"]["makeWholePerMWh"] == pytest.approx(10.0)
    assert marked["summary"]["totalCost"] == pytest.approx(100 * 20 + 1000)
    assert marked["auction"]["welfare"] == pytest.approx(300_000 - 3000)
    for choice, status in (("drop", "dropped"), ("exact", "rejectedInTheMoney")):
        r = run_auction(n, cfg(blockLoss=choice), rows)
        assert (prices(r), r["auction"]["blocks"][0]["status"]) == ([100.0], status)
        assert r["auction"]["welfare"] == pytest.approx(300_000 - 3600)


def test_a_block_that_can_be_split_sets_the_price() -> None:
    """Without the 80 MW step at 20 full, 20 MW are left: the block may be accepted from 30 % on and takes 40 %."""
    n = network([100.0], {"a": (80, 20.0), "b": (60, 100.0), "c": (50, 40.0)})
    row = {"name": "k", "generator": "c", "price": 40.0, "quantity": 50.0, "from": at(0), "to": at(0), "min_accept": 0.3}
    r = run_auction(n, cfg(), model(n, blocks=[row]))
    assert prices(r) == pytest.approx([40.0])
    assert (r["auction"]["blocks"][0]["accepted"], r["auction"]["blocks"][0]["status"]) == (pytest.approx(0.4), "part")


def test_a_dependent_block_can_carry_the_block_it_needs() -> None:
    """Hours of 50 MW, one other unit at 60. parent: hour 0 at 70 (loses 500 alone), child: hour 1 at 30 (earns 1500)."""
    n = network([50.0, 50.0], {"a": (100, 60.0), "c": (50, 1.0)})
    rows = [{"name": "parent", "generator": "c", "price": 70.0, "quantity": 50.0, "from": at(0), "to": at(0)},
            {"name": "child", "generator": "c", "price": 30.0, "quantity": 50.0, "from": at(1), "to": at(1), "parent": "parent"}]
    r = run_auction(n, cfg(blockLoss="exact"), model(n, blocks=rows))
    assert {b["name"]: b["status"] for b in r["auction"]["blocks"]} == {"parent": "accepted", "child": "accepted"}
    assert r["auction"]["welfare"] == pytest.approx(300_000 - 3500 - 1500)


def test_a_daily_block_is_offered_every_day() -> None:
    n = network([100.0] * 72, {"a": (200, 60.0), "c": (50, 1.0)})
    row = {"name": "night", "generator": "c", "price": 30.0, "quantity": 50.0, "from": at(0), "to": at(5), "repeat": "daily"}
    r = run_auction(n, cfg(), model(n, blocks=[row], offers=[{"generator": "c", "price": 0, "quantity": 0}]))
    assert [(b["name"], b["status"]) for b in r["auction"]["blocks"]] == [(f"night 2030-01-0{d}", "accepted") for d in (1, 2, 3)]
    assert by_name(r["units"])["c"]["energyMWh"] == pytest.approx(3 * 6 * 50)


# ── zones ────────────────────────────────────────────────────────────────────

def two_zones(load: tuple[float, float], line: float, hours: int = 1) -> tuple[pypsa.Network, dict[str, Any]]:
    n = pypsa.Network()
    n.set_snapshots(pd.date_range(DAY, periods=hours, freq="h"))
    for bus, need, cost in (("n", load[0], 20.0), ("s", load[1], 50.0)):
        n.add("Bus", bus)
        n.add("Load", f"L{bus}", bus=bus, p_set=need)
        n.add("Generator", f"g{bus}", bus=bus, p_nom=300, marginal_cost=cost)
    n.add("Line", "ns", bus0="n", bus1="s", x=0.1, s_nom=line)
    m = model(n)
    m["buses"] = [{"name": "n", "zone": "North"}, {"name": "s", "zone": "South"}]
    return n, m


def test_a_full_connection_splits_the_price_and_leaves_a_rent() -> None:
    """North 50 MW, South 200 MW, 100 MW between them. North makes 150 at 20, South 100 at 50.

    South pays 200 x 50 = 10,000, North 50 x 20 = 1,000; units get 3,000 + 5,000; the rent is 100 x (50 - 20) = 3,000."""
    n, m = two_zones((50.0, 200.0), 100.0)
    r = run_auction(n, cfg(network="zones"), m)
    zones = by_name(r["auction"]["zones"], "zone")
    assert (zones["North"]["avgPrice"], zones["South"]["avgPrice"]) == (20.0, 50.0)
    assert r["auction"]["settlement"] | {} == {"loadPayment": 11_000.0, "unitRevenue": 8_000.0, "storageRevenue": 0.0, "congestionRent": 3_000.0, "makeWhole": 0.0, "makeWholePerMWh": 0.0, "reservePayment": 0.0}
    line = r["auction"]["connections"][0]
    assert (line["name"], line["forwardMWh"], line["fullHours"], line["rent"]) == ("North - South", 100.0, 1.0, 3000.0)
    assert r["summary"]["avgPrice"] == pytest.approx((50 * 20 + 200 * 50) / 250)


def test_a_connection_with_room_gives_one_price() -> None:
    n, m = two_zones((50.0, 100.0), 150.0)
    r = run_auction(n, cfg(network="zones"), m)
    assert {z["avgPrice"] for z in r["auction"]["zones"]} == {20.0}
    assert r["auction"]["settlement"]["congestionRent"] == 0.0


def test_the_limits_of_the_sheet_replace_the_lines_and_have_a_direction() -> None:
    n, m = two_zones((50.0, 200.0), 100.0)
    m[LIMITS] = [{"from_zone": "South", "to_zone": "North", "capacity": 0.0, "capacity_back": 40.0}]
    r = run_auction(n, cfg(network="zones", zoneLimits="sheet"), m)
    line = r["auction"]["connections"][0]
    assert (line["backMWh"], line["rent"]) == (40.0, 1200.0)
    assert by_name(r["units"])["gs"]["energyMWh"] == 160.0


def test_a_block_can_win_through_a_connection() -> None:
    """The block sits in the North at 30; it beats 50 in the South over the line and not 20 in the North."""
    n, m = two_zones((0.0, 80.0), 100.0)
    n.generators.loc["gn", "p_nom"] = 60.0
    n.add("Generator", "c", bus="n", p_nom=20, marginal_cost=5.0)
    m["generators"].append({"name": "c"})
    m[BLOCKS] = [{"name": "k", "generator": "c", "price": 30.0, "quantity": 20.0, "from": at(0), "to": at(0)}]
    r = run_auction(n, cfg(network="zones", blockLoss="exact"), m)
    assert r["auction"]["blocks"][0]["status"] == "accepted"
    assert by_name(r["units"])["gs"]["energyMWh"] == 0.0


# ── offers at cost: the optimum of PyPSA ─────────────────────────────────────

def mesh() -> pypsa.Network:
    rng = np.random.default_rng(7)
    n = pypsa.Network()
    n.set_snapshots(pd.date_range(DAY, periods=8, freq="h"))
    n.snapshot_weightings.loc[:] = 2.0
    for i, cost in enumerate([21.0, 47.0, 83.0]):
        n.add("Bus", f"b{i}", v_nom=380)
        n.add("Load", f"L{i}", bus=f"b{i}", p_set=np.round(rng.uniform(40, 140, 8), 1))
        n.add("Generator", f"g{i}", bus=f"b{i}", p_nom=260, marginal_cost=cost, ramp_limit_up=0.25, ramp_limit_down=0.3)
    for i, (a, b, x, s) in enumerate([(0, 1, 10, 70), (1, 2, 20, 45), (0, 2, 15, 60)]):
        n.add("Line", f"l{i}", bus0=f"b{a}", bus1=f"b{b}", x=x, r=0.1, s_nom=s)
    n.add("Bus", "h")
    n.add("Load", "Lh", bus="h", p_set=10.0)
    n.add("Link", "to_h", bus0="b1", bus1="h", p_nom=40, efficiency=0.7, marginal_cost=1.0)
    n.add("StorageUnit", "s", bus="b2", p_nom=30, max_hours=4, efficiency_store=0.9, efficiency_dispatch=0.95, state_of_charge_initial=20, standing_loss=0.01, marginal_cost=0.5)
    return n


@pytest.mark.parametrize("hours", [0, 24])
def test_nodes_with_offers_at_cost_give_the_cost_optimum_of_pypsa(hours: int) -> None:
    n = mesh()
    r = run_auction(n, cfg(network="nodes", ramps=True, storage="cleared", hours=hours), model(n))
    n.optimize(solver_name="highs", log_to_console=False)
    served = float((n.get_switchable_as_dense("Load", "p_set").sum(axis=1) * 2.0).sum())
    assert r["auction"]["welfare"] == pytest.approx(served * 3000.0 - n.objective, rel=1e-9)
    found = pd.DataFrame([row["values"] for row in r["auction"]["zonePrices"]])
    np.testing.assert_allclose(found[n.buses.index].to_numpy(), n.buses_t.marginal_price.to_numpy(), rtol=1e-4, atol=1e-3)
    s = r["auction"]["settlement"]
    assert s["loadPayment"] == pytest.approx(s["unitRevenue"] + s["storageRevenue"] + s["congestionRent"], abs=0.05)
    assert s["congestionRent"] == pytest.approx(sum(c["rent"] for c in r["auction"]["connections"]), abs=0.05)


def test_storage_keeps_its_level_and_its_loss_between_auctions() -> None:
    """40 MWh at the start, 10 % loss per hour, not needed on the first day: the first hour has no loss (as in PyPSA), the others do."""
    n = network([0.0] * 24 + [100.0], {"a": (200, 50.0)})
    n.add("StorageUnit", "s", bus="b", p_nom=100, max_hours=1, state_of_charge_initial=40, standing_loss=0.1)
    r = run_auction(n, cfg(storage="cleared"), model(n))
    assert r["auction"]["auctions"] == 2
    assert r["storage"][0]["energyDischargedMWh"] == pytest.approx(40 * 0.9**24, abs=1e-3)
    n.storage_units["max_hours"] = 0.1
    with pytest.raises(ValueError, match="starts with 40 MWh and holds 10 MWh"):
        run_auction(n, cfg(storage="cleared"), model(n))


def commitment_case() -> pypsa.Network:
    n = network([60, 150, 170, 90, 50, 160, 40, 120], {"base": (100, 20.0), "mid": (100, 35.0), "peak": (100, 90.0)})
    n.generators["committable"] = [False, True, True]
    n.generators["p_min_pu"] = [0.0, 0.4, 0.2]
    n.generators["start_up_cost"] = [0.0, 900.0, 100.0]
    n.generators["shut_down_cost"] = [0.0, 50.0, 0.0]
    n.generators["stand_by_cost"] = [0.0, 30.0, 5.0]
    n.generators["min_up_time"] = [0, 3, 1]
    n.generators["min_down_time"] = [0, 2, 1]
    n.generators["ramp_limit_up"] = [np.nan, 0.3, np.nan]
    n.generators["ramp_limit_start_up"] = [1.0, 0.5, 1.0]
    n.generators["ramp_limit_shut_down"] = [1.0, 0.6, 1.0]
    return n


def test_unit_commitment_gives_the_cost_optimum_of_pypsa() -> None:
    n = commitment_case()
    r = run_auction(n, cfg(unitCommitment=True, ramps=True, hours=0, makeWhole=True), model(n))
    n.optimize(solver_name="highs", log_to_console=False, solver_options={"mip_rel_gap": 0.0, "output_flag": False})
    assert r["auction"]["welfare"] == pytest.approx(840 * 3000.0 - n.objective, rel=1e-9)
    units = by_name(r["units"])
    assert all(u["profit"] >= -0.02 for u in units.values())
    assert sum(u["cost"] for u in units.values()) == pytest.approx(n.objective, abs=0.05)


def test_the_start_of_a_unit_is_not_in_the_price_and_the_missing_part_is_paid() -> None:
    """One hour, 100 MW. base 80 MW at 20; peak at 50 with 600 per start, off before. Price 50; peak earns 20 x 50 and spends 1,000 + 600."""
    n = network([100.0], {"base": (80, 20.0), "peak": (50, 50.0)})
    n.generators["committable"] = [False, True]
    n.generators["start_up_cost"] = [0.0, 600.0]
    n.generators["up_time_before"] = [1, 0]
    r = run_auction(n, cfg(unitCommitment=True, makeWhole=True), model(n))
    peak = by_name(r["units"])["peak"]
    assert prices(r) == [50.0]
    assert (peak["starts"], peak["startCost"], peak["makeWhole"], peak["profit"]) == (1, 600.0, 600.0, 0.0)


def test_a_unit_keeps_its_state_from_one_auction_to_the_next() -> None:
    """Started at 23:00 with three hours of minimum up time, it runs at 00:00 and 01:00 of the next auction although base alone would do."""
    load = [50.0] * 23 + [120.0] + [50.0] * 24
    n = network(load, {"base": (100, 20.0), "peak": (50, 50.0)})
    n.generators["committable"] = [False, True]
    n.generators["p_min_pu"] = [0.0, 0.4]
    n.generators["min_up_time"] = [0, 3]
    n.generators["up_time_before"] = [1, 0]
    n.generators["down_time_before"] = [0, 1]
    r = run_auction(n, cfg(unitCommitment=True), model(n))
    peak = [row["values"].get("peak", 0.0) for row in r["dispatchSeries"]]
    assert peak[22:28] == pytest.approx([0.0, 20.0, 20.0, 20.0, 0.0, 0.0])


# ── what cannot be cleared stops with its reason ─────────────────────────────

@pytest.mark.parametrize(("sheet", "row", "reason"), [
    ("offers", {"generator": "x", "price": 1, "quantity": 1}, "no generator 'x'"),
    ("offers", {"generator": "a", "quantity": 1}, "price is missing"),
    ("offers", {"generator": "a", "price": 1, "quantity": -1}, "0 or more"),
    ("offers", {"generator": "a", "price": 1, "quantity": 1, "from": at(1), "to": at(0)}, "to is before from"),
    ("offers", {"generator": "a", "price": 1, "quantity": 1, "hour": 3}, "unknown column hour"),
    ("blocks", {"name": "k", "generator": "a", "price": 1, "quantity": 1, "from": at(0)}, "to is missing"),
    ("blocks", {"name": "k", "generator": "a", "price": 1, "quantity": 1, "from": at(0), "to": at(1), "min_accept": 2}, "share from 0 to 1"),
    ("blocks", {"name": "k", "generator": "a", "price": 1, "quantity": 1, "from": at(0), "to": at(1), "parent": "z"}, "does not exist"),
    ("limits", {"from_zone": "n", "to_zone": "n", "capacity": 1}, "two different zones"),
])
def test_a_wrong_row_is_named(sheet: str, row: dict[str, Any], reason: str) -> None:
    n = network([50.0], {"a": (100, 20.0)})
    with pytest.raises(ValueError, match=reason):
        run_auction(n, cfg(), model(n, **{sheet: [row]}))


def test_other_refusals_say_what_to_change() -> None:
    n = network([50.0] * 48, {"a": (100, 20.0)})
    night = [{"name": "k", "generator": "a", "price": 1, "quantity": 1, "from": at(22), "to": "2030-01-02 03:00"}]
    with pytest.raises(ValueError, match="runs over the end of an auction"):
        run_auction(n, cfg(), model(n, blocks=night))
    assert run_auction(n, cfg(hours=0), model(n, blocks=night))["auction"]["blocks"][0]["accepted"] == 1.0
    with pytest.raises(ValueError, match="no value in the column 'zone'"):
        run_auction(n, cfg(network="zones"), model(n))
    with pytest.raises(ValueError, match="cannot be combined with unit commitment"):
        run_auction(n, cfg(blockLoss="exact", unitCommitment=True), model(n))
    n.generators["p_min_pu"] = 0.8
    with pytest.raises(ValueError, match="units that must run"):
        run_auction(n, cfg(unitCommitment=True), model(n))
    late = [{"name": "k", "generator": "a", "price": 1, "quantity": 1, "from": "2030-01-02 22:00", "to": "2030-01-03 03:00"}]
    r = run_auction(n, cfg(), model(n, blocks=late))
    assert r["auction"]["blocks"] == [] and any("Blocks not offered" in x and "k" in x for x in r["notes"])


# ── the run, the settings and the API ────────────────────────────────────────

SCENARIO = {"carbonPrice": 0.0, "discountRate": 0.0}


def workbook(**sheet: Any) -> dict[str, Any]:
    """Two zones of one bus each, two hours, a 100 MW line. Gas burns priced fuel (25 / 0.5 = 50 per MWh)."""
    return {
        "snapshots": [{"snapshot": f"{DAY}T0{h}:00:00", "objective": 1.0, "generators": 1.0, "stores": 1.0} for h in range(2)],
        "buses": [{"name": "n", "zone": "North"}, {"name": "s", "zone": "South"}],
        "carriers": [{"name": "coal"}, {"name": "gas", "fuel_cost_thermal": 25.0}],
        "loads": [{"name": "Ln", "bus": "n", "p_set": 50.0}, {"name": "Ls", "bus": "s", "p_set": 200.0}],
        "generators": [{"name": "coal", "bus": "n", "carrier": "coal", "p_nom": 300, "marginal_cost": 20.0, "owner": "A"},
                       {"name": "gas", "bus": "s", "carrier": "gas", "p_nom": 300, "efficiency": 0.5, "owner": "B"}],
        "lines": [{"name": "ns", "bus0": "n", "bus1": "s", "x": 0.1, "r": 0.01, "s_nom": 100.0}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}], **sheet,
    }


def solve(m: dict[str, Any], auction: dict[str, Any], **options: Any) -> dict[str, Any]:
    market = {"enabled": True, "engine": "auction", "pricing": "uniform", "voll": 3000, "chargeQuantile": 0.25, "dischargeQuantile": 0.75, "auction": auction, **options.pop("market", {})}
    return run_pypsa(m, dict(SCENARIO), {"enableLoadShedding": False, "marketSimConfig": market, **options})


def test_a_run_clears_the_zones_with_fuel_costs_and_owners() -> None:
    r = solve(workbook(), {"network": "zones"})
    market = r["marketSimulation"]
    assert [z["avgPrice"] for z in market["auction"]["zones"]] == [20.0, 50.0]
    assert market["auction"]["settlement"]["congestionRent"] == 6000.0
    assert by_name(market["participants"], "participant")["A"]["profit"] == 0.0
    assert r["runMeta"]["studyMode"] == "marketSim" and any("2 zones" in n for n in r["narrative"])
    # 150 MW of coal and 100 MW of gas in both hours: the headline figures of the result page
    figures = compute_kpis(r, workbook()["carriers"], None, "$")
    assert {m["label"]: m["value"] for m in r["carrierMix"]} == {"coal": 300.0, "gas": 200.0} == {g["carrier"]: g["value"] for g in r["generatorEnergy"]}
    assert (figures["dispatchMwh"], figures["peakLoadMw"], figures["loadFactor"], round(figures["avgPrice"], 2)) == (500.0, 250.0, 1.0, 44.0)
    stack = solve(workbook(), {}, market={"engine": "stack"})
    assert stack["marketSimulation"]["auction"] is None
    assert stack["marketSimulation"]["summary"]["avgPrice"] == solve(workbook(), {})["marketSimulation"]["summary"]["avgPrice"] == 20.0


@pytest.mark.parametrize("engine", ["stack", "auction"])
def test_load_shedding_of_the_optimisation_is_no_seller(engine: str) -> None:
    """400 MW of load, 300 + 50 MW of units: 50 MW are unserved at the value of lost load, whatever load shedding costs."""
    m = workbook()
    m["loads"][1]["p_set"] = 350.0
    m["generators"][1]["p_nom"] = 50
    result = solve(m, {}, market={"engine": engine}, enableLoadShedding=True, loadSheddingCost=1000)
    market = result["marketSimulation"]
    assert {u["name"]: u["value"] for u in result["dispatchByUnit"]} == {"coal": 600.0, "gas": 100.0, "unserved": 100.0}
    assert sum(sum(row["values"].values()) for row in result["dispatchSeries"]) == 800.0
    assert [u["name"] for u in market["units"]] == ["coal", "gas"]
    assert market["summary"]["unservedMWh"] == 100.0 and market["summary"]["peakPrice"] == 3000.0


def test_the_stack_says_that_it_does_not_read_the_rows() -> None:
    m = workbook(**{BLOCKS: [{"name": "k", "generator": "coal", "price": 1, "quantity": 5, "from": at(0), "to": at(1)}]})
    assert any(f"does not read {BLOCKS}" in n for n in solve(m, {}, market={"engine": "stack"})["narrative"])


@pytest.mark.parametrize(("auction", "options", "reason"), [
    ({"network": "islands"}, {}, "must be one of single, zones, nodes"),
    ({"hours": -1}, {}, "0 or more"),
    ({}, {"market": {"strategic": {"enabled": True, "owner": "A"}}}, "Strategic bidding"),
    ({}, {"rollingConfig": {"enabled": True, "horizonHours": 1, "overlapHours": 0}}, "cannot be combined with rolling horizon"),
    ({"network": "zones", "zoneColumn": "region"}, {}, "no value in the column 'region'"),
])
def test_a_run_that_cannot_be_cleared_stops_with_its_reason(auction: dict[str, Any], options: dict[str, Any], reason: str) -> None:
    with pytest.raises(HTTPException) as stop:
        solve(workbook(), auction, **options)
    assert stop.value.status_code == 400 and reason in stop.value.detail


def test_a_saved_scenario_of_an_older_version_gets_the_auction_settings() -> None:
    preset = presets.build_scenario_preset({"marketSimConfig": {"enabled": True, "auction": {"network": "nodes"}}})["marketSimConfig"]
    assert (preset["engine"], preset["auction"]["network"], preset["auction"]["hours"]) == ("stack", "nodes", 24)


def test_rows_are_read_changed_refused_and_saved_in_the_project(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path)
    client, sid = TestClient(app), "auction-api"
    model_store.save_model(sid, workbook())

    def post(**body: Any) -> Any:
        return client.post("/api/market/auction-inputs/set", json={"sessionId": sid, **body})

    def rows(session: str = sid) -> dict[str, Any]:
        return client.get("/api/market/auction-inputs", params={"session_id": session}).json()

    block = {"name": "k", "generator": "coal", "price": 30, "quantity": 20, "from": at(0), "to": at(1)}
    assert post(blocks=[block], offers=[{"generator": "gas", "price": 55, "quantity": 100}], limits=[{"from_zone": "North", "to_zone": "South", "capacity": 80}]).status_code == 200
    assert post(blocks=[{"name": "k", "price": 35}]).json()["blocks"] == [{**block, "price": 35}]
    got = rows()
    assert got["problem"] is None and got["zones"] == [{"zone": "North", "buses": 1}, {"zone": "South", "buses": 1}] and got["busesWithoutZone"] == []
    for body, reason in (({"blocks": [{"name": "k", "generator": "peat"}]}, "no generator 'peat'"), ({"offers": [{"generator": "gas", "price": 55, "remove": True}], "blocks": [{"name": "z", "remove": True}]}, "to remove")):
        refused = post(**body)
        assert refused.status_code == 400 and reason in refused.json()["detail"]
    assert rows() == got
    saved = client.get("/api/project-file", params={"session_id": sid})
    assert client.post("/api/project-file", params={"session_id": f"{sid}-2"}, files={"file": ("x.db", saved.content)}).status_code == 200
    back = rows(f"{sid}-2")
    assert auction_inputs.read({**workbook(), OFFERS: back["offers"], BLOCKS: back["blocks"], LIMITS: back["limits"]}) == \
        auction_inputs.read({**workbook(), OFFERS: got["offers"], BLOCKS: got["blocks"], LIMITS: got["limits"]})
    assert post(blocks=[], replace=True).json()["blocks"] == [] and len(rows()["offers"]) == 1
