r"""Transmission limits in PASA (setting ``pasaNetwork``): against an optimisation, against one bus, and worked out by hand.

ASCII: V[A] = load - generation of A - what can enter A; shortfall = max(0, max_A V[A])
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from scipy.optimize import linprog

from backend.app.main import app
from backend.app.session import model_store, session_store
from backend.market.structure.stages.chain import adequacy_loop, ranking, report, settings
from backend.results.analysis.reliability.adequacy import StorageFleet, StorageReserve, storage_dispatch
from backend.results.analysis.reliability.region_cuts import RegionCuts, Ties
from backend.results.results.history import run_store
from backend.tests._chain_small import STAMPS, START, _work, store  # noqa: F401 - store is a fixture
from backend.tests.market.structure.test_chain_adequacy import LOOP, _units

HOURS = 6


def _ties(capacity: np.ndarray, steps: int) -> Ties:
    """From a matrix ``(R, R)`` of MW from row to column."""
    pairs = np.argwhere(capacity > 0)
    return Ties(pairs.reshape(-1, 2), np.repeat(capacity[pairs[:, 0], pairs[:, 1]][:, None], steps, axis=1).reshape(len(pairs), steps), {})


def _fleet(**values: Any) -> StorageFleet:
    n = len(values["power"])
    return StorageFleet(
        names=tuple(f"s{i}" for i in range(n)), carriers=("x",) * n, discharge_mw=np.repeat(np.array(values["power"], float)[:, None], values["steps"], axis=1),
        charge_mw=np.array(values["power"], float), energy_mwh=np.array(values["energy"], float), eta_charge=np.array(values.get("eta", [1.0] * n)),
        eta_discharge=np.array(values.get("eta", [1.0] * n)), standing_loss=np.array(values.get("loss", [0.0] * n)), initial_soc_mwh=np.array(values["start"], float),
        inflow_mw=values.get("inflow"))


def _least_shed(load: np.ndarray, power: np.ndarray, capacity: np.ndarray, reserve: float = 0.0, extra: np.ndarray | None = None) -> float:
    """One hour as a linear problem: generation to load or reserve, flows within capacity, storage to load. The reserve comes first."""
    n = len(load)
    extra = np.zeros(n) if extra is None else extra
    # variables: use g[n], reserve h[n], flow f[n*n], storage d[n], shed u[n], missing reserve m
    size = 4 * n + n * n + 1
    cost = np.zeros(size)
    cost[3 * n + n * n:4 * n + n * n], cost[-1] = 1.0, 1000.0
    equal, right = np.zeros((n + 1, size)), np.append(load, reserve)
    for r in range(n):
        equal[r, r] = equal[r, 2 * n + n * n + r] = equal[r, 3 * n + n * n + r] = 1.0
        for a in range(n):
            if a != r:
                equal[r, 2 * n + a * n + r] += 1.0
                equal[r, 2 * n + r * n + a] -= 1.0
    equal[n, n:2 * n], equal[n, -1] = 1.0, 1.0
    limit = np.zeros((n, size))
    limit[np.arange(n), np.arange(n)] = limit[np.arange(n), n + np.arange(n)] = 1.0
    bounds = [(0, None)] * (2 * n) + [(0, c) for c in capacity.ravel()] + [(0, e) for e in extra] + [(0, x) for x in load] + [(0, None)]
    found = linprog(cost, A_ub=limit, b_ub=power, A_eq=equal, b_eq=right, bounds=bounds)
    assert found.status == 0, found.message
    return float(found.x[3 * n + n * n:4 * n + n * n].sum())


@pytest.mark.parametrize("with_reserve", [False, True])
@pytest.mark.parametrize("n", [2, 3])
def test_the_worst_cut_is_the_least_load_that_must_be_shed(n: int, with_reserve: bool) -> None:
    rng = np.random.default_rng([n, with_reserve])
    steps, samples = 6, 2
    load, power = rng.uniform(0, 100, (n, steps)).round(), rng.uniform(0, 110, (samples, n, steps)).round()
    capacity = (rng.uniform(0, 50, (n, n)) * (rng.random((n, n)) < 0.6)).round()
    np.fill_diagonal(capacity, 0)
    reserve = rng.uniform(0, 80 * n, steps).round() if with_reserve else None
    # Storage that starts full with an hour of energy: in the first snapshot its power is what counts.
    fleet, at = _fleet(power=[20, 15], energy=[20, 15], start=[20, 15], steps=1), np.array([0, n - 1])
    extra = np.zeros(n)
    np.add.at(extra, at, [20, 15])
    found = RegionCuts(load, np.ones(steps), _ties(capacity, steps)).measure(power, reserve=reserve, detail=True)
    assert found.by_region is not None and found.cut is not None
    short = np.clip(found.missing, 0, None)
    for s in range(samples):
        for t in range(steps):
            kept = 0.0 if reserve is None else reserve[t]
            assert short[s, t] == pytest.approx(_least_shed(load[:, t], power[s, :, t], capacity, kept), abs=1e-6)
            one = RegionCuts(load[:, [t]], np.ones(1), _ties(capacity, 1)).measure(power[[s]][:, :, [t]], fleet, at, reserve=None if reserve is None else reserve[[t]])
            if kept <= power[s, :, t].sum():  # below that PASA counts all load as lost, on one bus too
                assert max(0.0, one.missing[0, 0]) == pytest.approx(_least_shed(load[:, t], power[s, :, t], capacity, kept, extra), abs=1e-6)
            # The shares of the regions can happen: with that much less load, nothing is missing.
            left = np.clip(load[:, t] - found.by_region[:, s, t], 0, None)
            assert _least_shed(left, power[s, :, t], capacity, 0.0) == pytest.approx(0, abs=1e-6)
    assert found.by_region.sum(axis=0) == pytest.approx(short, abs=1e-6) and (found.by_region <= load[:, None] + 1e-9).all()
    assert ((found.cut > 0) == (short > 1e-6)).all() and short.any()


@pytest.mark.parametrize("reserve", [None, "generation", "storage", "part"])
def test_unlimited_ties_are_one_bus(reserve: str | None) -> None:
    rng = np.random.default_rng(3)
    n, steps, samples = 3, 24, 2
    load, power = rng.uniform(0, 100, (n, steps)), rng.uniform(0, 110, (samples, n, steps))
    fleet = _fleet(power=[40, 25, 30], energy=[160, 50, 300], start=[80, 0, 10], eta=[0.9, 0.8, 0.95], loss=[0.0, 0.01, 0.0], steps=steps,
                   inflow=np.vstack([np.zeros((2, steps)), rng.uniform(0, 10, (1, steps))]))
    asked = None if reserve is None else rng.uniform(0, 60, steps)
    # "part": storage may hold only some of the products, and none in every fourth snapshot
    share = np.where(np.arange(steps) % 4 == 0, 0.0, 0.3) if reserve == "part" else 1.0
    held = StorageReserve(asked * share, np.array([True, False, True]), 2.0) if reserve in ("storage", "part") and asked is not None else None
    hours = np.where(np.arange(steps) % 5 == 0, 2.0, 1.0)
    found = RegionCuts(load, hours, _ties(np.where(np.eye(n) > 0, 0, np.inf), steps)).measure(
        power, fleet, np.array([0, 2, 1]), reserve=asked, held=held, detail=True)
    total, demand = power.sum(axis=1) - (0 if asked is None else asked), load.sum(axis=0)
    today = total + storage_dispatch(total, demand, hours, fleet, held)
    if asked is not None:
        today = np.maximum(today, 0)
    assert demand - found.missing == pytest.approx(today, abs=1e-6)
    assert found.by_region is not None and (demand - today > 1).any()
    part = demand - today <= load.min(axis=0)  # shared by load while no region loses all of its own
    shared = np.clip(demand - today, 0, None)[None] * (load / demand)[:, None]
    assert found.by_region[:, part] == pytest.approx(shared[:, part], abs=1e-6)


def test_a_few_samples_at_a_time_give_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    rng = np.random.default_rng(5)
    load, power = rng.uniform(0, 100, (3, 20)), rng.uniform(0, 110, (9, 3, 20))
    cuts = RegionCuts(load, np.ones(20), _ties(np.where(np.eye(3) > 0, 0, 15.0), 20))
    fleet, at = _fleet(power=[30], energy=[60], start=[60], steps=20), np.array([1])
    whole = cuts.measure(power, fleet, at, detail=True)
    monkeypatch.setattr("backend.results.analysis.reliability.region_cuts._BATCH", 14)
    parts = cuts.measure(power, fleet, at, detail=True)
    for a, b in zip((whole.missing, whole.by_region, whole.cut, whole.helps), (parts.missing, parts.by_region, parts.cut, parts.helps)):
        assert a is not None and b is not None and np.allclose(a, b)


# ── the model ────────────────────────────────────────────────────────────────


def _model(**sheets: Any) -> dict[str, Any]:
    """North: 150 MW that never fails, 50 MW of load. South: 60 MW, out 10 % of the time, 100 MW of load. A link of 80 MW from north to south.

    By hand: south has 80 MW and its unit. Unit up: 140 for 100, nothing is missing. Unit out: 80 for 100, 20 MW are missing 10 % of the time.
    On one bus: 210 or 150 MW for 150 MW of load, never short.
    """
    return {
        "buses": [{"name": "n", "zone": "north"}, {"name": "s", "zone": "south"}], "carriers": [{"name": "gas"}, {"name": "battery"}, {"name": "AC"}],
        "snapshots": [{"snapshot": t.isoformat()} for t in pd.date_range("2030-01-01", periods=HOURS, freq="h")],
        "loads": [{"name": "ln", "bus": "n", "p_set": 50.0}, {"name": "ls", "bus": "s", "p_set": 100.0}],
        "generators": [{"name": "big", "bus": "n", "carrier": "gas", "p_nom": 150.0, "forced_outage_rate": 0.0, "mean_time_to_repair": 5},
                       {"name": "local", "bus": "s", "carrier": "gas", "p_nom": 60.0, "forced_outage_rate": 0.1, "mean_time_to_repair": 5}],
        "links": [{"name": "tie", "bus0": "n", "bus1": "s", "p_nom": 80.0, "efficiency": 1.0}], **sheets,
    }


OUT = np.ones(HOURS)
STATES: list[dict[tuple[str, str], np.ndarray]] = [{}] * 9 + [{("generators", "local"): OUT}]


def _set(**values: Any) -> Any:
    return settings.to_settings(settings.clean({"pasaNetwork": "column", "pasaRegionColumn": "zone", "loleSamples": 300, **values}))


def _system(model: dict[str, Any] | None = None, drawn: Any = STATES, options: dict[str, Any] | None = None, **values: Any) -> adequacy_loop.System:
    return adequacy_loop.System(model or _model(), options or {}, _set(**values), drawn)


def _missing(system: adequacy_loop.System) -> np.ndarray:
    """MW per snapshot in the first sample; below 0 is room."""
    return system.load[0] - system.available[0]


def test_two_regions_by_hand() -> None:
    system = _system()
    assert system.lole()[0] == pytest.approx(876) and _system(pasaNetwork="off").lole()[0] == 0
    assert system.shortfall(0) == pytest.approx(20, abs=1e-3)
    about = system.network_about()
    assert about is not None and about["oneBusLole"] == 0 and about["cuts"] == 3
    assert [(r["name"], r["buses"], r["peakLoadMw"], r["capacityMw"]) for r in about["regions"]] == [("north", ["n"], 50, 150), ("south", ["s"], 100, 60)]
    assert [(r["lole"], r["unservedMwh"]) for r in about["regions"]] == [(0, 0), (pytest.approx(876), pytest.approx(17520))]
    assert about["binding"] == [{"regions": ["south"], "all": False, "lole": pytest.approx(876), "unservedMwh": pytest.approx(17520), "importMw": 80, "assets": ["tie"]}]
    assert about["ties"] == [{"from": "north", "to": "south", "mw": 80, "backMw": 0, "assets": ["tie"]}]
    # 1 MW in the south helps 90 % of the time, 1 MW in the north never, 1 MW of tie always.
    assert [c["credit"] for c in system.credits([("generators", "local"), ("generators", "big"), ("links", "tie")], 20)] == pytest.approx([0.9, 0, 1], abs=2e-3)


def test_three_regions_in_a_row_by_hand() -> None:
    """west (100 MW, no load) - 30 MW - middle (40 MW load, no power) - 50 MW - east (10 MW, 35 MW load).

    {east}: 35 - 10 - 50 < 0. {middle, east}: 75 - 10 - 30 = 35 MW missing: the tie from the west binds. A battery in the east gives 20 of it.
    """
    line = {"efficiency": 1.0, "p_min_pu": -1.0}
    model = _model(
        buses=[{"name": b, "zone": b} for b in ("west", "middle", "east")], loads=[{"name": "m", "bus": "middle", "p_set": 40.0}, {"name": "e", "bus": "east", "p_set": 35.0}],
        generators=[{"name": "w", "bus": "west", "carrier": "gas", "p_nom": 100.0}, {"name": "g", "bus": "east", "carrier": "gas", "p_nom": 10.0}],
        links=[{"name": "wm", "bus0": "west", "bus1": "middle", "p_nom": 30.0, **line}, {"name": "me", "bus0": "middle", "bus1": "east", "p_nom": 50.0, **line}])
    system = _system(model, [{}])
    about = system.network_about()
    assert system.load[0] - system.available[0] == pytest.approx([35] * HOURS)
    assert about is not None and [c["regions"] for c in about["binding"]] == [["east", "middle"]] and about["binding"][0]["assets"] == ["wm"]
    # Shared by load, 40 : 35.
    assert {r["name"]: r["unservedMwh"] for r in about["regions"]} == pytest.approx({"west": 0, "middle": 8760 * 35 * 40 / 75, "east": 8760 * 35 * 35 / 75})
    battery = {"name": "b", "bus": "east", "carrier": "battery", "p_nom": 20.0, "max_hours": 3.0, "state_of_charge_initial": 60.0}
    assert _missing(_system({**model, "storage_units": [battery]}, [{}])) == pytest.approx([15] * 3 + [35] * 3)
    # In the west it cannot help, and in the west it can charge while the others are short.
    west = {**battery, "bus": "west", "state_of_charge_initial": 0.0}
    assert _missing(_system({**model, "storage_units": [west]}, [{}])) == pytest.approx([35] * HOURS)


def test_storage_charges_behind_a_limit_while_others_are_short() -> None:
    """Hour 1: north has 100 MW too much, south lacks 20. The battery in the south cannot charge; the one in the north can, up to what is left after the tie."""
    load, power = np.array([[50.0, 200.0], [100.0, 0.0]]), np.array([[[150.0, 150.0], [0.0, 0.0]]])
    cuts = RegionCuts(load, np.ones(2), _ties(np.array([[0, 80.0], [0, 0]]), 2))
    fleet = _fleet(power=[50], energy=[50], start=[0], steps=2)
    # North: 150 - 50 - 80 sent = 20 MW are left to charge, and in hour 2 it lacks 50.
    assert cuts.measure(power, fleet, np.array([0])).missing[0] == pytest.approx([20, 30])
    assert cuts.measure(power, fleet, np.array([1])).missing[0] == pytest.approx([20, 50])


def test_a_tie_that_fails_and_one_in_maintenance() -> None:
    tie = ("links", "tie")
    model = _model()
    model["links"][0] |= {"forced_outage_rate": 0.3, "mean_time_to_repair": 1}
    system = _system(model, [{}] * 8 + [{tie: OUT * 0.5}, {tie: OUT}])
    # Left: 40 and 0 MW into the south, whose 60 MW serve 100: 0 and 40 MW are missing.
    assert system.lole()[0] == pytest.approx(876) and np.clip(150 - system.available, 0, None).max() == pytest.approx(40)
    model["generators"][1]["forced_outage_rate"] = 0.0
    lole, error = _system(model, None).lole()  # drawn from the rates: within four standard errors
    assert error is not None and 0 < abs(lole - 0.3 * 8760) <= 4 * error
    planned = {**_model(), "RAGNAROK_MaintenanceSchedule": [{"component": "links", "name": "tie", "start": "2030-01-01", "end": "2030-01-01", "share_out": 1, "source": "user"}]}
    assert _system(planned, [{}]).lole()[0] == pytest.approx(8760)


def test_the_reserve_is_held_where_it_does_least_harm() -> None:
    """The north has 20 MW that the tie cannot take: a reserve of 20 MW costs nothing, one of 50 MW takes 30 MW from load."""
    model = _model(generators=[{"name": "big", "bus": "n", "carrier": "gas", "p_nom": 150.0}, {"name": "local", "bus": "s", "carrier": "gas", "p_nom": 20.0}])
    for mw, missing in ((20, 0), (50, 30)):
        system = _system(model, [{}], {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": mw}}, pasaReserve="on")
        assert np.clip(150 - system.available, 0, None) == pytest.approx(np.full((1, HOURS), missing))
    assert _least_shed(np.array([50.0, 100]), np.array([150.0, 20]), np.array([[0, 80.0], [0, 0]]), 50) == pytest.approx(30)


@pytest.mark.parametrize("more", [[], [{"name": "slow", "direction": "up", "requirementType": "fixed", "requirementMw": 10, "includeStorageUnits": False}]])
@pytest.mark.parametrize("extra", [{}, {"pasaReserve": "on"}])
def test_a_wide_tie_gives_what_one_bus_gives(extra: dict[str, Any], more: list[dict[str, Any]]) -> None:
    battery = [{"name": f"b{b}", "bus": b, "carrier": "battery", "p_nom": 10.0, "max_hours": 2.0, "state_of_charge_initial": 10.0, "efficiency_store": 0.9} for b in "ns"]
    model = _model(storage_units=battery, snapshots=[{"snapshot": t.isoformat()} for t in STAMPS])
    model["generators"][0] |= {"p_nom": 120.0, "forced_outage_rate": 0.05, "mean_time_to_repair": 5}
    model["generators"].append({"name": "wind", "bus": "s", "carrier": "wind", "p_nom": 20.0, "p_max_pu": 0.4})
    model["links"][0] |= {"p_nom": 1e6, "p_min_pu": -1.0}
    options = {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 15, "includeStorageUnits": True, "reserveDurationHours": 1, "products": more}}
    one, many = (_system(model, None, options, pasaNetwork=kind, **extra) for kind in ("off", "column"))
    assert one.lole()[0] > 0 and many.lole() == pytest.approx(one.lole()) and many.shortfall(5) == pytest.approx(one.shortfall(5), abs=1e-3)
    assert many.available == pytest.approx(one.available, abs=1e-6) and many.margin() == pytest.approx(one.margin(), abs=1e-6)
    assets = [("generators", "local"), ("generators", "wind"), ("storage_units", "bn"), ("links", "tie")]
    assert [c["credit"] for c in many.credits(assets, 20)] == pytest.approx([c["credit"] for c in one.credits(assets, 20)], abs=1e-6)
    assert many.network_about()["binding"][0]["all"] is True  # type: ignore[index]


def test_ranking_uses_the_regions(monkeypatch: pytest.MonkeyPatch) -> None:
    given = STATES[-2:]
    monkeypatch.setattr("backend.app.outages.samples.shares_out", lambda *_, sample, **__: given[sample - 1])
    unserved, margin, hours, _, network = ranking.measure(_model(), {}, _set(), 2)
    # Up: the south has 40 MW to spare, the whole 60. Out: 20 MW missing.
    assert unserved == pytest.approx([0, 20 * 8760]) and margin == pytest.approx([40, -20]) and hours == pytest.approx([0, 8760])
    assert network is not None and network["regions"][1]["lole"] == pytest.approx(4380)
    assert ranking.measure(_model(), {}, _set(pasaNetwork="off"), 2)[4] is None


# ── regions ──────────────────────────────────────────────────────────────────


def _chain_of(limits: list[float]) -> dict[str, Any]:
    buses = [f"b{i}" for i in range(len(limits) + 1)]
    return _model(
        buses=[{"name": b} for b in buses], links=[], loads=[{"name": b, "bus": b, "p_set": 100.0 + i} for i, b in enumerate(buses)],
        generators=[{"name": b, "bus": b, "carrier": "gas", "p_nom": 100.0} for b in buses],
        lines=[{"name": f"l{i}", "bus0": f"b{i}", "bus1": f"b{i + 1}", "s_nom": mw, "x": 0.1, "r": 0.01} for i, mw in enumerate(limits)])


def test_automatic_regions_are_cut_at_the_weakest_ties() -> None:
    regions = _system(_chain_of([500, 20]), [{}], pasaNetwork="auto", pasaRegions=2).regions
    assert regions is not None
    about = regions.about(1)
    assert [r["buses"] for r in about["regions"]] == [["b0", "b1"], ["b2"]] and [r["name"] for r in about["regions"]] == ["b1", "b2"]
    assert [(t["mw"], t["backMw"]) for t in about["ties"]] == [(20, 20)] and "3 cut(s)" in about["note"]
    assert "e+" not in about["note"] and "e-" not in about["note"] and f"{about['values']:,} values" in about["note"]


def test_regions_that_cannot_be_made() -> None:
    apart = _chain_of([500, 0])
    with pytest.raises(HTTPException, match=r"2 parts with nothing between them.*at least 2"):
        _system(apart, [{}], pasaNetwork="auto", pasaRegions=1)
    with pytest.raises(HTTPException, match="Columns with values: zone"):
        _system(pasaRegionColumn="")
    with pytest.raises(HTTPException, match="no values in a column 'province'"):
        _system(pasaRegionColumn="province")
    model = _model()
    del model["buses"][1]["zone"]
    with pytest.raises(HTTPException, match=r"1 electric bus.*: s"):
        _system(model)


def test_the_number_of_regions_is_not_capped() -> None:
    """No solve: twelve buses, because the check is that there may be so many regions."""
    regions = _system(_chain_of([50] * 11), [{}], pasaNetwork="auto", pasaRegions=12).regions
    assert regions is not None and len(regions) == 12 and regions.cuts == 4095


# ── in a chain, over HTTP and MCP ────────────────────────────────────────────


def _two_zones() -> dict[str, Any]:
    """The model of the reliability loop, its load split: 60 % behind a line of 90 MVA. The loop can size units on both sides."""
    model = _units()
    first = model["buses"][0]["name"]
    model["buses"] = [{**model["buses"][0], "zone": "north"}, {**model["buses"][0], "name": "south", "zone": "south"}]
    model["loads"] = [{**x, "name": f"{x['name']}{i}", "bus": bus} for x in model["loads"] for i, bus in enumerate((first, "south"))]
    series = model.get("loads-p_set") or []
    model["loads-p_set"] = [{k2: v2 for k, v in row.items() for k2, v2 in ({k: v} if k == "snapshot" else {f"{k}0": 0.4 * v, f"{k}1": 0.6 * v}).items()} for row in series]
    model["lines"] = [{"name": "line", "bus0": first, "bus1": "south", "s_nom": 90.0, "x": 0.1, "r": 0.01}]
    model["generators"] += [{**g, "name": f"{g['name']}-south", "bus": "south"} for g in model["generators"] if g.get("p_nom_extendable")]
    return model


def test_a_chain_builds_until_the_target_is_met_behind_the_line(store: Path) -> None:  # noqa: F811
    seen = {}
    for kind in ("off", "column"):
        signal, outcome = _work(store, _two_zones(), chainSettings={**LOOP, "pasaNetwork": kind, "pasaRegionColumn": "zone"})
        assert signal == "ok", outcome
        seen[kind] = report.compare(outcome["runName"], START)["adequacy"], run_store.get_run(outcome["runName"])
    (one, _), (many, stored) = seen["off"], seen["column"]
    assert one["network"] is None and one["met"]
    network = many["network"]
    assert many["met"] and [r["name"] for r in network["regions"]] == ["north", "south"]
    assert many["passes"][0]["lole"] >= one["passes"][0]["lole"] and many["lole"] >= network["oneBusLole"]
    assert sum(c["lole"] for c in network["binding"]) == pytest.approx(many["lole"], abs=0.01)
    assert any(network["note"] in n for n in stored["result"]["narrative"])


def test_regions_over_http_and_mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model_store.save_model("default", _model(), filename="case.xlsx", scenario_name="")
    client = TestClient(app)

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    monkeypatch.setattr(server, "_client", Direct())

    async def go() -> None:
        assert (await chain_tools.get_pasa_regions())["method"] == "off"
        await chain_tools.set_chain_settings({"pasaNetwork": "column", "pasaRegionColumn": " zone "}, confirm=True)
        got = await chain_tools.get_pasa_regions()
        assert [r["name"] for r in got["regions"]] == ["north", "south"] and got["cuts"] == 3 and got["ties"][0]["mw"] == 80
        assert len((await chain_tools.get_pasa_regions({"pasaNetwork": "auto", "pasaRegions": 1}))["regions"]) == 1
        shown = {s["key"]: s["value"] for s in (await chain_tools.get_chain_paths())["settings"]}
        assert (shown["pasaNetwork"], shown["pasaRegionColumn"], shown["pasaRegions"]) == ("column", "zone", 5)

    asyncio.run(go())
    res = client.post("/api/chain/pasa-regions", json={"settings": {"pasaRegionColumn": "province"}})
    assert res.status_code == 400 and "province" in res.json()["detail"]
