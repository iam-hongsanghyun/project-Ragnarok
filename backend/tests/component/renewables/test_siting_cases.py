"""Siting in many situations: every case is shared, cut, entered in each of the three ways and, where plants come out, run. The same checks hold for all of them:

attached + left out = given; no plant is above the size; no bus gets more than its total, in any investment year.
"""
from __future__ import annotations

import itertools
from typing import Any

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Polygon, box

from backend.component.renewables.siting import entry
from backend.component.renewables.siting.plan import Plan, Result, Series, compute
from backend.component.renewables.siting.potential import Place, Places

YEARS = [2030, 2040]
PATHWAY = {"enableLoadShedding": False, "pathwayConfig": {"enabled": True, "snapshotMappingMode": "explicit_period_column", "periods": [{"period": y, "objectiveWeight": 1.0, "yearsWeight": 1.0} for y in YEARS]}}
CARRIERS = ("solar", "wind")
TERMS = {c: {"overnightCost": 10, "lifetime": 30, "marginalCost": 0, "fixedCost": 1, "leadYears": 1, "finance": "plain"} for c in CARRIERS}


def model(buses: list[dict[str, Any]], load: float = 1e5, **more: Any) -> dict[str, Any]:
    """A project with two investment periods, far more load than any potential gives, and gas at a price above everything."""
    snapshots = [{"snapshot": f"2030-01-01 0{h}:00", "period": y, "objective": 1, "generators": 1} for y in YEARS for h in (0, 1)]
    names = [b["name"] for b in buses]
    return {"buses": buses, "snapshots": snapshots, "carriers": [{"name": "gas"}],
            "generators": [{"name": f"gas {b}", "bus": b, "carrier": "gas", "p_nom": 2 * load, "marginal_cost": 500, "build_year": 2000, "lifetime": 100} for b in names],
            "loads": [{"name": f"load {b}", "bus": b, "p_set": load / (i + 1)} for i, b in enumerate(names)]} | more


def bus(name: str, x: float, y: float, zone: str = "") -> dict[str, Any]:
    return {"name": name, "x": x, "y": y, "zone": zone}


def point(mw: float, x: float, y: float, **more: Any) -> dict[str, Any]:
    return {"mw": mw, "lon": x, "lat": y} | more


def land(mw: float, shape: Any, **more: Any) -> dict[str, Any]:
    c = shape.centroid
    return {"mw": mw, "lon": c.x, "lat": c.y, "shape": shape} | more


THREE = [bus("A", 127, 37, "n"), bus("B", 128, 37, "n"), bus("C", 129, 36, "s")]
REGION = {"method": "region", "regionColumn": "zone"}
HOUR = pd.date_range("2030-01-01", periods=4, freq="h")

#: name -> buses, places, plan, and (attached, left out) worked out by hand, or None where only the checks hold.
CASES: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], tuple[float, float] | None]] = {
    "one bus": ([THREE[0]], [point(120, 128, 36), land(30, box(120, 30, 121, 31))], {}, (150, 0)),
    "no bus in reach": (THREE, [point(120, 100, 10)], {"sharing": {"method": "nearest", "maxDistanceKm": 50}}, (0, 120)),
    "a bus in reach of one of two": (THREE, [point(120, 127.1, 37), point(80, 140, 37)], {"sharing": {"method": "nearest", "maxDistanceKm": 50}}, (120, 80)),
    "two buses at one place": ([THREE[0], bus("twin", 127, 37), THREE[1]], [point(120, 127, 37), land(60, box(126.5, 36.5, 127.4, 37.5))], {}, (180, 0)),
    "two buses at one place, equally": ([THREE[0], bus("twin", 127, 37, "n")], [point(120, 127, 37, region="n")], {"sharing": REGION | {"within": "equal"}}, (120, 0)),
    "an area across three buses": (THREE, [land(300, box(126.5, 35.5, 129.5, 37.5))], {"cut": {"sizeMw": {"solar": 40}}}, (300, 0)),
    "an area across a border with a hole": (THREE, [land(300, Polygon(box(127, 36.8, 128, 37.2).exterior, [box(127.4, 36.9, 127.9, 37.1).exterior]))], {}, (300, 0)),
    "an area partly in reach": (THREE, [land(300, box(126, 36.9, 130, 37.1))], {"sharing": {"method": "nearest", "maxDistanceKm": 20}}, None),
    "across 180 degrees": ([bus("A", 179, 0), bus("B", -179, 0)], [land(200, box(179.5, -1, 181.5, 1)), point(10, -179.9, 0), point(10, 179.9, 0)], {}, (220, 0)),
    "at the pole": ([bus("A", 0, 88), bus("B", 90, 88), bus("C", 180, 88)], [land(90, box(-50, 85, 50, 89)), point(5, 10, 90)], {}, (95, 0)),
    "overlapping areas": (THREE, [land(100, box(127, 36.8, 127.8, 37)), land(100, box(127, 36.8, 127.8, 37))], {}, (200, 0)),
    "a region without a bus": (THREE, [point(70, 127, 37, region="n"), point(30, 127, 37, region="x"), point(20, 127, 37)], {"sharing": REGION | {"within": "nearest"}}, (70, 50)),
    "a region by load": (THREE, [point(90, 127, 37, region="n")], {"sharing": REGION | {"within": "load"}, "cut": {"sizeMw": {"solar": 25}}}, (90, 0)),
    "a region, equally, one bus too far": (THREE, [point(90, 127, 37, region="n")], {"sharing": REGION | {"within": "equal", "maxDistanceKm": 50}}, (90, 0)),
    "tiny": (THREE, [point(1e-6, 127, 37), point(2e-6, 127, 37)], {"cut": {"sizeMw": {"solar": 1e-6}}}, (3e-6, 0)),
    "very large": (THREE, [point(5e6, 127, 37), point(1, 127, 37)], {"cut": {"sizeMw": {"solar": 1e6}}}, (5_000_001, 0)),
    "a tiny and a very large one": (THREE, [point(1e-3, 127, 37), point(1e4, 127, 37)], {}, (10_000.001, 0)),
    "size above the potential": (THREE, [point(100, 127, 37)], {"cut": {"sizeMw": {"solar": 1000}}}, (100, 0)),
    "size equal to the potential": (THREE, [point(100, 127, 37)], {"cut": {"sizeMw": {"solar": 100}}}, (100, 0)),
    "size far below the potential": (THREE, [point(100, 127, 37)], {"cut": {"sizeMw": {"solar": 0.7}}}, (100, 0)),
    "a size that is no round number": (THREE, [point(0.1, 127, 37), point(0.2, 127, 37)], {"cut": {"sizeMw": {"solar": 0.1}}}, (0.3, 0)),
    "several carriers": (THREE, [point(100, 127, 37), point(70, 127, 37, carrier="wind"), land(60, box(127.2, 36.8, 127.8, 37.2), carrier="wind")], {"cut": {"sizeMw": {"wind": 25}}}, (230, 0)),
    "several classes": (THREE, [point(50, 127, 37, klass=str(k), a=0.1 * k) for k in (1, 2, 3)], {"cut": {"sizeMw": {"solar": 40}, "byClass": True}, "mapping": {"class": "class"}}, (150, 0)),
    "the best class first": (THREE, [point(50, 127, 37, klass=str(k)) for k in (1, 2, 10)], {"cut": {"sizeMw": {"solar": 50}, "bestClass": "highest"}}, (150, 0)),
    "no availability, left out": (THREE, [point(50, 127, 37), point(30, 127, 37, a=None)], {"availability": {"missing": "leave_out"}}, (50, 30)),
    "no availability, flat": (THREE, [point(50, 127, 37), point(30, 127, 37, a=None)], {"availability": {"missing": "flat", "flat": {"solar": 0.15}}}, (80, 0)),
    "hourly for one of two": (THREE, [point(50, 127, 37), point(30, 127, 37, name="h", a=None)], {"cut": {"sizeMw": {"solar": 60}}}, (80, 0)),
    "hourly at another time of day": (THREE, [point(30, 127, 37, name="late", a=None)], {"availability": {"fill": "other_year"}}, (30, 0)),
    "nothing in the file": (THREE, [], {}, (0, 0)),
}


def places(rows: list[dict[str, Any]]) -> list[Place]:
    return [Place(i + 2, r.get("name", f"p{i}"), r.get("carrier", "solar"), r["mw"], r["lat"], r["lon"], r.get("shape"), 0.0, r.get("a", 0.5), r.get("klass", ""), None, r.get("region", "")) for i, r in enumerate(rows)]


SERIES = pd.DataFrame({"h": [0.2, 0.4, 0.2, 0.4]}, index=HOUR)
LATE = pd.DataFrame({"late": [0.3, 0.7]}, index=pd.to_datetime(["2019-01-01 00:00", "2019-01-01 01:00"]))


def series(rows: list[dict[str, Any]]) -> Series:
    names = {r.get("name") for r in rows}
    return Series(own=SERIES if "h" in names else LATE if "late" in names else None)


def stated(more: dict[str, Any], way: str) -> Plan:
    entry_ = {"way": way, "terms": TERMS, "discountRate": 0.05, "years": YEARS if way == "expansion" else []}
    return Plan.model_validate({"sharing": {"method": "nearest"}, "standing": {"mode": "none"}, "entry": entry_} | more)


def checked(out: Result, plan: Plan) -> dict[tuple[str, str], float]:
    """The checks that hold for every case; returns MW by bus and carrier."""
    given, attached = sum(p.mw for p in out.places), sum(p.mw for p in out.pieces)
    assert attached + sum(x["mw"] for x in out.left) == pytest.approx(given, rel=1e-9, abs=1e-15)
    for i, p in enumerate(out.places):
        held = sum(mw for x in out.pieces for s, mw in x.holds if s.key == i)
        assert held <= p.mw * (1 + 1e-9)
    total: dict[tuple[str, str], float] = {}
    for p in out.pieces:
        assert 0 < p.mw <= plan.cut.sizeMw.get(p.carrier, np.inf) * (1 + 1e-6)
        assert sum(mw for _, mw in p.holds) == pytest.approx(p.mw, rel=1e-9)
        total[p.bus, p.carrier] = total.get((p.bus, p.carrier), 0.0) + p.mw
    for (b, c), mw in total.items():
        if (size := plan.cut.sizeMw.get(c)) and not plan.cut.byClass:
            assert sum(p.bus == b and p.carrier == c for p in out.pieces) == int(np.ceil((mw - min(1e-8 * mw, 1e-6 * size)) / size))
        best = [p.mean("availability") for p in out.pieces if (p.bus, p.carrier) == (b, c)]
        if not plan.cut.byClass:
            assert all(x >= y - 1e-9 for x, y in itertools.pairwise(best))
    return total


#: The table of results rounds each size to 0.1 MW.
ROUND = 0.051


def solve(sheets: dict[str, Any]) -> dict[str, float]:
    from backend.app.session.payloads import RunPayload
    from backend.run.engine.results import run_pypsa
    from backend.run.queue import submit

    data = submit._resolve_payload_model(RunPayload(model=sheets, scenario={"carbonPrice": 0.0, "discountRate": 0.05}, options=PATHWAY))
    return {e["name"]: e["p_nom_opt_mw"] for e in run_pypsa(data.model, data.scenario, data.options)["expansionResults"]}


@pytest.mark.parametrize("way", ["expansion", "existing", "market"])
@pytest.mark.parametrize("name", CASES)
def test_case(name: str, way: str) -> None:
    buses, rows, more, want = CASES[name]
    on, plan = model(buses), stated(more, way)
    out = compute(Places(places(rows)), series(rows), on, plan, discount_rate=0.05, periods=YEARS)
    assert out.missing == []
    total = checked(out, plan)
    if want:
        assert (sum(total.values()), sum(x["mw"] for x in out.left)) == pytest.approx(want, rel=1e-9, abs=1e-15)
    made = entry.build(out, plan, on, discount_rate=0.05, potential="sp", name=name)
    after, _ = entry.add(on, made)
    assert sum(a["mw"] for a in entry.applied(after)) == pytest.approx(sum(total.values()), rel=1e-9)
    if out.pieces:
        # The same potential is known again, and a second one takes other names.
        [there] = entry.same(after, "", out.fingerprint)
        twice, _ = entry.add(after, entry.build(out, plan, after, discount_rate=0.05))
        names = [r["name"] for r in twice["generators"]] + [r["project"] for r in twice.get(entry.PROJECTS, [])]
        assert len(names) == len(set(names))
        back, _ = entry.remove(after, [there["application"]])
        assert back["generators"] == on["generators"] and not back.get(entry.PROJECTS) and not back.get(entry.LIMITS)
    if way == "market":
        assert {(r["bus"], r["applies_to"]): r["mw"] for r in after.get(entry.LIMITS, [])} == pytest.approx(total)
        got: dict[tuple[str, str], float] = {}
        for r in after.get(entry.PROJECTS, []):
            got[r["bus"], r["carrier"]] = got.get((r["bus"], r["carrier"]), 0.0) + r["max_mw"]
        assert got == pytest.approx(total)
    if way == "existing":
        assert sum(g["p_nom"] for g in after["generators"] if g["name"].startswith("siting_")) == pytest.approx(sum(total.values()))


#: Cases with a size of plants that a solver can tell apart from its tolerance.
RUNS = [n for n in CASES if n not in ("nothing in the file", "no bus in reach", "tiny", "very large", "at the pole", "size far below the potential")]


@pytest.mark.parametrize("name", RUNS)
def test_a_run_builds_the_potential_once(name: str) -> None:
    """Everything is wanted, in both years: each plant ends at its size, and no bus is above its total in 2030 or 2040."""
    buses, rows, more, _ = CASES[name]
    on, plan = model(buses), stated(more, "expansion")
    out = compute(Places(places(rows)), series(rows), on, plan, discount_rate=0.05, periods=YEARS)
    total = checked(out, plan)
    made = entry.build(out, plan, on, discount_rate=0.05)
    built = solve(entry.add(on, made)[0])
    of = {g["name"]: (g["bus"], g["carrier"], g["build_year"]) for g in made["generators"]}
    for year in YEARS:
        stands: dict[tuple[str, str], float] = {}
        for g, (b, c, since) in of.items():
            if since <= year:
                stands[b, c] = stands.get((b, c), 0.0) + built[g]
        for at, mw in stands.items():
            assert mw <= total[at] + ROUND * sum((b, c) == at for b, c, _ in of.values())
    assert sum(built[g] for g in of) == pytest.approx(sum(total.values()), rel=1e-5, abs=ROUND * len(of))


@pytest.mark.parametrize("name", ["one bus", "several carriers", "hourly for one of two", "an area across three buses"])
def test_existing_plants_run(name: str) -> None:
    buses, rows, more, _ = CASES[name]
    on, plan = model(buses), stated(more, "existing")
    plan.entry.terms.update({c: t.model_copy(update={"lifetime": None}) for c, t in plan.entry.terms.items()})
    after, _ = entry.add(on, entry.build(compute(Places(places(rows)), series(rows), on, plan), plan, on, discount_rate=None))
    assert solve(after) == {}  # it solves, and there is nothing to choose


@pytest.mark.parametrize("seed", range(60))
def test_random_cases(seed: int) -> None:
    """Points and areas anywhere, any rule, size, classes, carriers and standing plants, on 1 to 12 buses."""
    rng = np.random.default_rng(seed)
    x0, y0 = rng.uniform(-180, 178), rng.uniform(-70, 68)
    zones = ["n", "s", ""]
    buses = [bus(f"b{i}", x0 + rng.uniform(0, 2), y0 + rng.uniform(0, 2), zones[rng.integers(2)]) for i in range(rng.integers(1, 13))]
    rows = []
    for _ in range(rng.integers(1, 30)):
        x, y, w = x0 + rng.uniform(0, 2), y0 + rng.uniform(0, 2), rng.uniform(0.01, 1.5)
        facts = {"carrier": CARRIERS[rng.integers(2)], "a": None if rng.random() < 0.2 else rng.random(), "klass": str(rng.integers(1, 4)), "region": zones[rng.integers(3)]}
        mw = float(10 ** rng.uniform(-3, 5))
        turn = np.sort(rng.uniform(0, 2 * np.pi, rng.integers(3, 9)))
        rows.append(point(mw, x, y, **facts) if rng.random() < 0.5 else land(mw, Polygon(np.column_stack([x + w * np.cos(turn), y + w * np.sin(turn)])), **facts))
    share = {"method": "nearest"} if rng.random() < 0.5 else REGION | {"within": ("nearest", "equal", "load")[rng.integers(3)]}
    share |= {"maxDistanceKm": float(rng.uniform(5, 150))} if rng.random() < 0.5 else {}
    size = {c: float(10 ** rng.uniform(2, 5)) for c in CARRIERS if rng.random() < 0.7}
    more = {"sharing": share, "cut": {"sizeMw": size, "byClass": bool(rng.random() < 0.3), "bestClass": ("", "lowest", "highest")[rng.integers(3)]}, "mapping": {"class": "class"},
            "availability": {"missing": "leave_out"} if rng.random() < 0.5 else {"missing": "flat", "flat": dict.fromkeys(CARRIERS, 0.2)},
            "standing": {"mode": "none"} if rng.random() < 0.5 else {"mode": "model", "take": ("best", "share")[rng.integers(2)]}}
    on = model(buses)
    on["generators"] += [{"name": f"old{i}", "bus": b["name"], "carrier": "solar", "p_nom": float(10 ** rng.uniform(0, 4))} for i, b in enumerate(buses) if rng.random() < 0.4]
    for way in ("expansion", "existing", "market"):
        plan = stated(more, way)
        out = compute(Places(places(rows)), Series(), on, plan, discount_rate=0.05, periods=YEARS)
        assert out.missing == []
        total = checked(out, plan)
        after, _ = entry.add(on, entry.build(out, plan, on, discount_rate=0.05))
        for r in after.get(entry.LIMITS, []):
            assert r["mw"] == pytest.approx(total[r["bus"], r["applies_to"]] + out.standing.get((r["bus"], r["applies_to"]), 0.0), rel=1e-9)
        if out.pieces:
            assert entry.remove(after, [entry.applied(after)[0]["application"]])[0]["generators"] == on["generators"]


@pytest.mark.parametrize("seed", range(3))
def test_random_runs(seed: int) -> None:
    rng = np.random.default_rng(100 + seed)
    buses = [bus(f"b{i}", 127 + rng.uniform(0, 2), 36 + rng.uniform(0, 2)) for i in range(4)]
    rows = [land(float(rng.uniform(10, 500)), box(x, y, x + w, y + w), a=float(rng.uniform(0.1, 0.9))) for x, y, w in zip(rng.uniform(127, 128.5, 6), rng.uniform(36, 37.5, 6), rng.uniform(0.1, 1, 6))]
    on, plan = model(buses, load=float(rng.uniform(100, 3000))), stated({"cut": {"sizeMw": {"solar": 150}}}, "expansion")
    out = compute(Places(places(rows)), Series(), on, plan, discount_rate=0.05, periods=YEARS)
    total, made = checked(out, plan), entry.build(out, plan, on, discount_rate=0.05)
    built = solve(entry.add(on, made)[0])
    for (b, c), mw in total.items():
        own = [built[g["name"]] for g in made["generators"] if (g["bus"], g["carrier"]) == (b, c)]
        assert sum(own) <= mw + ROUND * len(own)


@pytest.mark.parametrize(("mw", "size", "stands"), [([50], 30, 0), ([12.5, 7.5, 30], 20, 10), ([80], 200, 5), ([33.3, 33.3], 33.3, 0), ([0.5, 60], 7, 20)])
def test_market_runs(mw: list[float], size: float, stands: float) -> None:
    """Flat use of 100 MW and gas at 100 per MWh, so every project pays: each is built once at its size, and the total at the bus is then used up in every later year."""
    from backend.market.market.companies.build_limits.total_limits import Totals
    from backend.market.structure.stages.market_baseline.ways import run_yearly
    from backend.tests.market.structure.test_market_baseline import play, system

    on = system(buses=[bus("A", 127, 37)], RAGNAROK_SimProjects=[])
    if stands:
        on["generators"].append({"name": "old", "bus": "A", "carrier": "new", "owner": "G", "p_nom": stands, "marginal_cost": 0})
    terms = {"overnightCost": 2_000_000, "fixedCost": 20_000, "marginalCost": 0, "leadYears": 2, "lifetime": 20, "finance": "plain", "owner": "entrant"}
    plan = Plan.model_validate({"sharing": {"method": "nearest"}, "cut": {"sizeMw": {"new": size}}, "standing": {"mode": "none"}, "entry": {"way": "market", "terms": {"new": terms}}})
    out = compute(Places(places([point(x, 127, 37, carrier="new", a=1.0) for x in mw])), Series(), on, plan)
    assert out.missing == []
    total = checked(out, plan)["A", "new"]
    after, _ = entry.add(on, entry.build(out, plan, on, discount_rate=None))
    assert after[entry.LIMITS][0]["mw"] == pytest.approx(total + stands)
    found, state = play(after, run_yearly, 2030, 2034)
    built = {k[1]: x for k, x in found.items() if k[0] == "build"}
    assert built == pytest.approx({r["project"]: r["max_mw"] for r in after[entry.PROJECTS]}) and sum(built.values()) == pytest.approx(sum(mw))
    totals = Totals(after | state)
    for year in (2032, 2033, 2034):
        assert totals.left(totals.standing(state["state_assets"]), year)["new@bus:A"] == pytest.approx(0, abs=1e-6)
