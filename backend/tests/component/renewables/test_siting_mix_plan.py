"""The best mix in a plan: totals, load and standing plants of the model, the ways of entry, and what is missing."""
from __future__ import annotations

import asyncio
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from backend.app.session import model_store
from backend.component.renewables.siting import entry
from backend.component.renewables.siting.mix_plan import Mix, hourly_weights
from backend.component.renewables.siting.plan import NOT_CHOSEN, Plan, Result, Series, compute
from backend.component.renewables.siting.potential import Place, Places
from backend.mcp.tools.renewables import siting as tools
from backend.tests.component.renewables.test_siting import client, mcp_on, post, upload  # noqa: F401

HOURS = pd.DatetimeIndex(["2030-04-01 12:00", "2030-07-01 19:00"])  # a spring noon and a summer evening
BUSES = [{"name": "A", "x": 127, "y": 37, "zone": "n", "carrier": "AC"}, {"name": "B", "x": 129, "y": 36, "zone": "s", "carrier": "AC"}]
TERMS = {c: {"overnightCost": 10, "lifetime": 30, "marginalCost": 0, "fixedCost": 1, "leadYears": 1, "finance": "plain"} for c in ("solar", "wind")}


def model(load: tuple[float, float] = (100, 100), **more: Any) -> dict[str, Any]:
    return {"buses": BUSES, "snapshots": [{"snapshot": str(t)} for t in HOURS], "loads": [{"name": "la", "bus": "A"}], "loads-p_set": [{"snapshot": str(t), "la": x} for t, x in zip(HOURS, load)]} | more


#: At A a place for spring noons (more generation), at B one for summer evenings; 60 MW each. ``c`` is wind at A, flat.
PLACES = [Place(1, "noon", "solar", 60, 37, 127, region="n"), Place(2, "evening", "solar", 60, 36, 129, region="s")]
SERIES = pd.DataFrame({"noon": [0.9, 0.0], "evening": [0.0, 0.8]}, index=HOURS)


def run(mix: dict[str, Any], base: dict[str, Any] | None = None, places: list[Place] | None = None, way: str = "existing", **plan: Any) -> Result:
    stated = Plan.model_validate({"sharing": {"method": "nearest"}, "availability": {"utcOffset": 0}, "entry": {"way": way, "terms": TERMS}, "mix": {"on": True} | mix} | plan)
    return compute(Places(places or PLACES, []), Series(own=SERIES), base or model(), stated, discount_rate=0.05)


def by_place(out: Result) -> dict[str, float]:
    got = {p.name: 0.0 for p in out.places}
    for piece in out.pieces:
        for s, mw in piece.holds:
            got[out.places[s.key].name] += mw
    given, left = sum(p.mw for p in out.places), sum(x["mw"] for x in out.left)
    assert sum(got.values()) + left == pytest.approx(given)
    return got


GENERATION = {"by": "all", "totalMw": {"solar": 60}, "generationWeight": 1}
RESIDUAL = {"by": "all", "totalMw": {"solar": 60}, "residualWeight": 1, "shape": "squares", "scope": "system", "standingCarriers": []}


def table(**cells: float) -> list[list[float | None]]:
    t: list[list[float | None]] = [[None] * 24 for _ in range(12)]
    for k, v in cells.items():
        month, hour = (int(x) for x in k[1:].split("_"))
        t[month - 1][hour] = v
    return t


def test_generation_takes_the_place_that_makes_more() -> None:
    out = run(GENERATION)
    assert not out.missing and by_place(out) == {"noon": 60, "evening": 0}
    assert [(x["name"], x["mw"], x["reason"]) for x in out.left] == [("evening", 60, NOT_CHOSEN)]


def test_a_summer_evening_that_counts_more_flips_the_choice() -> None:
    assert by_place(run(GENERATION | {"generationHours": table(m7_19=2.0)})) == {"noon": 0, "evening": 60}
    assert by_place(run(RESIDUAL | {"shape": "peak"}, model((100, 90)))) == pytest.approx({"noon": (10 + 48) / 1.7, "evening": 60 - 58 / 1.7})  # 100 - .9x = 90 - .8(60 - x)
    assert by_place(run(RESIDUAL | {"shape": "peak", "residualHours": table(m4_12=0.0)})) == {"noon": 0, "evening": 60}


def test_the_residual_load_is_load_less_standing_plants_less_the_mix() -> None:
    """Squares: min (100 - 40 - .9 x)^2 + (100 - .8 (60 - x))^2, 40 MW of standing solar at noon."""
    base = model(generators=[{"name": "old", "bus": "A", "carrier": "solar", "p_nom": 50}, {"name": "gas", "bus": "A", "carrier": "gas", "p_nom": 500}],
                 **{"generators-p_max_pu": [{"snapshot": str(t), "old": x} for t, x in zip(HOURS, (0.8, 0.0))]})
    asked = run(RESIDUAL | {"standingCarriers": None}, base, standing={"mode": "none"})
    assert any("Which plants of the model" in m and "solar" in m and "gas" not in m for m in asked.missing) and asked.mix is None
    out = run(RESIDUAL | {"standingCarriers": ["solar"]}, base, standing={"mode": "none"})
    x = max((0.9 * 60 - 0.8 * 52) / (0.81 + 0.64), 0)
    assert by_place(out) == pytest.approx({"noon": x, "evening": 60 - x}, rel=1e-5)
    seen = out.mix.facts["residual"][0]
    assert seen["before"] == pytest.approx({"peakMw": 100, "aboveZeroMwh": 160, "surplusMwh": 0})
    assert seen["after"]["peakMw"] == pytest.approx(max(60 - 0.9 * x, 100 - 0.8 * (60 - x)))
    assert out.mix.facts["standingMwh"] == pytest.approx(40) and out.mix.facts["loadMwh"] == 200


def test_totals_by_region_and_what_does_not_fit() -> None:
    asked = GENERATION | {"by": "region", "regionColumn": "zone"}
    assert by_place(run(asked | {"regionMw": {"n": {"solar": 10}, "s": {"solar": 25}}})) == {"noon": 10, "evening": 25}
    assert any("solar in s" in m for m in run(asked | {"regionMw": {"n": {"solar": 10}}}).missing)
    out = run(asked | {"regionMw": {"n": {"solar": 80}, "s": {"solar": 25}}})
    assert out.mix is None and any("80 MW of solar in n are 20 MW more than the 60 MW" in m for m in out.missing)
    assert by_place(out) == {"noon": 60, "evening": 60}  # the preview shows the whole potential, and says so
    assert any("No mix is worked out yet" in n for n in out.notes)
    assert any("(no region)" in m for m in run(asked | {"regionMw": {"n": {"solar": 1}}}, model(buses=[BUSES[0], BUSES[1] | {"zone": ""}])).missing)


def test_each_region_on_its_own_and_the_system_differ() -> None:
    """Load only at A: for the system the evening place helps, for its own region B it makes only surplus."""
    peak = RESIDUAL | {"shape": "above_zero", "regionColumn": "zone", "totalMw": {"solar": 60}}
    base = model((10, 100))
    assert by_place(run(peak, base))["evening"] > 40
    out = run(peak | {"scope": "region"}, base)
    assert by_place(out)["noon"] == pytest.approx(60)  # nothing helps B, so generation decides the rest
    assert [r["region"] for r in out.mix.facts["residual"]] == ["", "n", "s"]


def test_a_carrier_without_a_total_enters_whole_and_counts_as_there() -> None:
    places = [*PLACES, Place(3, "steady", "wind", 30, 37, 127, availability=0.5)]
    out = run(RESIDUAL, places=places)
    assert by_place(out)["steady"] == 30 and any("wind: no total is stated" in n for n in out.notes)
    x = (0.9 * 85 - 0.8 * (85 - 48)) / (0.81 + 0.64)
    assert by_place(out)["noon"] == pytest.approx(x, rel=1e-5)
    flat = run(RESIDUAL | {"totalMw": {"solar": 60, "wind": 20}}, places=places)
    assert by_place(flat)["steady"] == pytest.approx(20) and any("same output in every hour" in n for n in flat.notes)


def test_without_snapshots_or_load_only_generation_counts() -> None:
    assert by_place(run(GENERATION, model(snapshots=[])))["noon"] == 60
    assert any("Snapshots" in m for m in run(RESIDUAL, model(snapshots=[])).missing)
    assert any("A load at the buses" in m for m in run(RESIDUAL, model(loads=[])).missing)
    hydrogen = model(buses=[*BUSES, {"name": "H", "carrier": "H2"}], loads=[{"name": "h", "bus": "H", "p_set": 5}])
    assert any("A load at the buses" in m for m in run(RESIDUAL, hydrogen).missing)
    assert any("times" in m for m in run(GENERATION | {"generationHours": table()}, model(snapshots=[{"snapshot": "one"}, {"snapshot": "two"}])).missing)


def test_nothing_is_assumed() -> None:
    out = run({})
    assert len(out.missing) == 2 and out.mix is None
    out = run({"by": "all", "residualWeight": 1})
    assert len(out.missing) == 3  # the totals, what counts of the residual load, whose
    assert any("weight above 0" in m for m in run(GENERATION | {"generationHours": [[0.0] * 24] * 12}).missing)
    for bad in ({"generationWeight": -1}, {"generationHours": [[1.0] * 24]}, {"totalMw": {"solar": float("nan")}}, {"shape": "sum"}):
        with pytest.raises(ValidationError):
            Mix.model_validate(bad)


def test_investment_periods_each_have_their_load_and_their_plants() -> None:
    """One standing plant whose life ends before the second period: 100 - 50, then 100."""
    snapshots = [{"snapshot": str(HOURS[0]), "period": y} for y in (2030, 2040)]
    base = model(snapshots=snapshots, loads=[{"name": "la", "bus": "A", "p_set": 100}], generators=[{"name": "old", "bus": "A", "carrier": "solar", "p_nom": 50, "build_year": 2020, "lifetime": 15}])
    out = run(RESIDUAL | {"standingCarriers": ["solar"]}, base, standing={"mode": "none"})
    assert out.mix.facts["residual"][0]["before"] == {"peakMw": 100, "aboveZeroMwh": 150, "surplusMwh": 0}


@pytest.mark.parametrize("way", ["existing", "market", "expansion"])
def test_the_ways_of_entry(way: str) -> None:
    out = run(GENERATION | {"totalMw": {"solar": 80}}, way=way, cut={"sizeMw": {"solar": 50}})
    assert not out.missing
    made = entry.build(out, Plan.model_validate({"entry": {"way": way, "terms": TERMS}}), model(), discount_rate=0.05)
    if way == "expansion":  # the run chooses there
        assert out.mix is None and sum(r["p_nom_max"] for r in made["generators"]) == 120 and any("not used for expansion" in n for n in out.notes)
    else:
        rows, key = (made["generators"], "p_nom") if way == "existing" else (made["projects"], "max_mw")
        assert sorted(r[key] for r in rows) == [10, 20, 50]


def test_a_series_with_holes_does_not_reach_the_others() -> None:
    places = [*PLACES, Place(3, "holes", "solar", 30, 37, 127)]
    stated = Plan.model_validate({"sharing": {"method": "nearest"}, "availability": {"utcOffset": 0, "missing": "leave_out"}, "entry": {"way": "existing"}, "mix": {"on": True} | RESIDUAL})
    out = compute(Places(places, []), Series(own=SERIES.assign(holes=np.nan)), model(), stated)
    assert by_place(out)["holes"] == 0 and np.isfinite(out.mix.facts["residual"][0]["after"]["peakMw"]) and sum(by_place(out).values()) == pytest.approx(60)


def test_what_stands_is_taken_off_before_the_mix() -> None:
    """20 of the 60 MW at noon stand, so 40 are left there and the rest comes from the evening place."""
    base = model(generators=[{"name": "old", "bus": "A", "carrier": "solar", "p_nom": 20}])
    out = run(GENERATION, base, standing={"mode": "model", "take": "best"})
    assert by_place(out) == {"noon": 40, "evening": 20}
    assert {x["reason"]: x["mw"] for x in out.left} == {"already built (plants in the model)": 20, NOT_CHOSEN: 40}


def test_the_weights_of_an_hour_follow_the_clock_of_the_model() -> None:
    np.testing.assert_array_equal(hourly_weights(table(m4_12=3.0, m7_19=0.0), [str(t) for t in HOURS] + ["2031-01-01T00:00"]), [3, 0, 1])


# ── over HTTP and MCP ──────────────────────────────────────────────────────────

SITES = b"site,lat,lon,carrier,mw\nnoon,37.4,127.0,solar,60\nevening,35.2,129.1,solar,60\n"
STATED = {"sharing": {"method": "nearest"}, "entry": {"way": "existing", "terms": {}}, "mix": {"on": True, "by": "region", "regionColumn": "zone", "regionMw": {"N": {"solar": 60}, "S": {"solar": 20}},
                                                                                           "generationWeight": 1, "residualWeight": 2, "shape": "squares", "scope": "system", "standingCarriers": [], "residualHours": table(m1_0=3.0)}}


def with_series(c: Any) -> dict[str, Any]:
    p = upload(c, SITES)
    rows = "".join(f"2030-01-01 0{h}:00,{0.2 * h},{0.8 - 0.2 * h}\n" for h in range(4))
    assert c.post(f"/api/siting/potentials/{p['id']}/availability", files={"file": ("a.csv", f"time,noon,evening\n{rows}".encode())}, data={"sessionId": "default", "timezone": "UTC"}).status_code == 200
    return p


@pytest.mark.parametrize("way", ["existing", "market"])
def test_a_mix_goes_into_the_model_and_back(client: Any, way: str) -> None:  # noqa: F811
    p = with_series(client)
    plan = p["plan"] | STATED | {"entry": {"way": way, "terms": TERMS}, "availability": {"utcOffset": 0}}
    seen = post(client, "preview", p, plan).json()
    assert seen["canApply"], seen["missing"]
    assert seen["totals"] | {"rows": 0} == seen["totals"] | {"rows": 0, "givenMw": 120, "attachedMw": 80, "leftOutMw": 40}
    assert seen["leftOutByReason"] == [{"reason": NOT_CHOSEN, "carrier": "solar", "mw": 40, "places": 1}]
    assert [x["plantMw"] for x in seen["map"]["points"]] == [60, 20]
    assert set(seen["mix"]["values"]) == {"mix", "generation", "residual"} and seen["mix"]["residual"][0]["before"]["peakMw"] == 100
    before = model_store.load_full_model("default")
    done = post(client, "apply", p, plan).json()
    assert done["attachedMw"] == 80 and done["leftOutMw"] == 40
    after = model_store.load_full_model("default")
    sheet, mw = ("generators", "p_nom") if way == "existing" else (entry.PROJECTS, "max_mw")
    assert sorted(r[mw] for r in after[sheet][len(before.get(sheet) or []):]) == [20, 60]
    # the project holds the plan: a new reading of it gives the same, and replacing works from it alone
    kept = client.get(f"/api/siting/potentials/{p['id']}").json()["plan"]
    assert kept["mix"]["residualHours"][0][0] == 3 and kept["mix"]["regionMw"] == plan["mix"]["regionMw"] and kept["mix"]["standingCarriers"] == []
    again = post(client, "preview", p, None, ifApplied="replace").json()
    assert again["mix"] == seen["mix"]
    second = post(client, "apply", p, None, ifApplied="replace").json()
    assert client.post(f"/api/session/journal/{second['journalEntry']}/undo").status_code == 200
    assert model_store.load_full_model("default")[sheet] == after[sheet]
    assert client.post("/api/siting/remove", json={"applications": [done["applied"]]}).status_code == 200
    now = model_store.load_full_model("default")
    assert (now.get(sheet) or []) == (before.get(sheet) or [])


def test_a_plan_from_before_the_mix_opens_and_enters_whole(client: Any) -> None:  # noqa: F811
    p = with_series(client)
    old = {k: v for k, v in (p["plan"] | STATED).items() if k != "mix"} | {"availability": {"utcOffset": 0}}
    seen = post(client, "preview", p, old).json()
    assert seen["mix"] is None and seen["totals"]["attachedMw"] == 120


def test_an_agent_states_the_mix(mcp_on: Any) -> None:  # noqa: F811
    p = with_series(mcp_on)
    seen = asyncio.run(tools.set_siting_plan(p["id"], STATED | {"availability": {"utcOffset": 0}}))
    assert seen["canApply"] and seen["totals"]["attachedMw"] == 80 and seen["mix"]["gap"] <= 1e-6
    less = asyncio.run(tools.set_siting_plan(p["id"], {"mix": {"regionMw": {"S": {"solar": 70}}}}))
    assert not less["canApply"] and "10 MW more" in " ".join(less["missing"])
    off = asyncio.run(tools.set_siting_plan(p["id"], {"mix": None}))
    assert off["totals"]["attachedMw"] == 120 and off["mix"] is None


def test_time_labels_of_another_form_are_the_same_times() -> None:
    # The screen writes the time axis as 2030-04-01T12:00:00 and leaves the series as they were.
    at = [f"{t:%Y-%m-%d %H:%M}" for t in HOURS]
    base = model(snapshots=[{"snapshot": t.isoformat()} for t in HOURS],
                 generators=[{"name": "old", "bus": "A", "carrier": "solar", "p_nom": 50}],
                 **{"generators-p_max_pu": [{"snapshot": t, "old": x} for t, x in zip(at, (0.8, 0.0))]})
    base["loads-p_set"] = [{"snapshot": t, "la": x} for t, x in zip(at, (100, 90))]
    mix = RESIDUAL | {"standingCarriers": ["solar"]}
    out = run(mix, base)
    assert out.mix.facts["residual"][0]["before"]["peakMw"] == pytest.approx(90)
    plan = Plan.model_validate({"sharing": {"method": "nearest"}, "entry": {"way": "existing"}})
    merged = entry.add(base, entry.build(out, plan, base, discount_rate=None, potential="p", name="p"))[0]
    assert [r["old"] for r in merged["generators-p_max_pu"]] == [0.8, 0.0]  # no second row for a time, and nothing lost
