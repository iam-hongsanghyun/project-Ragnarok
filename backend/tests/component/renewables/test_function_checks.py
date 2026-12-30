"""Function checks of the renewables: the availability of a plant, siting, the weather, and the screening of sites, on one bus and one day.

Siting puts the places of a file on the buses: SITING has a row for each way the plants enter, so a new way is one more row. The routes of the screening
only read: SCREENING has a row for each. What is refused is refused by the preview and by the write alike.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

from backend.app.hook_registry import module_hooks as mh
from backend.component.renewables.siting import weather
from backend.tests._component_checks import (
    COST,
    ENERGY,
    LOAD,
    SID,
    STAMPS,
    YEARS,
    Desk,
    Function,
    Rows,
    annuity,
    check_formula,
    check_required_only,
    cost,
    merged,
    one_day,
    open_desk,
    reason,
    series,
    without,
)

PLACE = 20.0  # MW of the one place
HALF = tuple([0.0] * 12 + [0.5] * 12)  # availability: nothing at night, a half by day
WIND = PLACE * 12 * 0.5  # MWh
BUILD, RATE, LIFE = 1e5, 0.05, 25  # currency per MW, fraction, years


@pytest.fixture()
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return open_desk(tmp_path, monkeypatch)


def on_the_map() -> Rows:
    return one_day(buses=[{"name": "b", "carrier": "AC", "v_nom": 100, "x": 127.0, "y": 37.0}])


def hourly(**columns: tuple[float, ...]) -> bytes:
    rows = [",".join(["time", *columns]), *(",".join([t, *(str(c[h]) for c in columns.values())]) for h, t in enumerate(STAMPS))]
    return "\n".join(rows).encode()


# ── a plant with an availability ─────────────────────────────────────────────


def windy() -> Rows:
    day = one_day()
    day["carriers"].append({"name": "wind"})
    day["generators"].append({"name": "w", "bus": "b", "carrier": "wind", "p_nom": PLACE, "marginal_cost": 0})
    return {**day, "generators-p_max_pu": [{"snapshot": t, "w": a} for t, a in zip(STAMPS, HALF)]}


def _wind_first(result: dict[str, Any]) -> None:
    """The wind takes a_t * P off the load: cost = c * (E - sum_t a_t P)."""
    assert_allclose(series(result, "generators-p", "w"), np.array(HALF) * PLACE, rtol=1e-6)
    assert_allclose(cost(result), COST * (ENERGY - WIND), rtol=1e-6)


def test_1_a_wind_plant_without_any_module(desk: Desk) -> None:
    with mh.isolated(empty=True):
        desk.store(windy())
        _wind_first(desk.solve())


def test_3_and_4_a_wind_plant_runs_and_takes_its_share(desk: Desk) -> None:
    plant = Function(windy, formula=_wind_first)
    check_required_only(desk, plant)
    check_formula(desk, plant)


# ── siting ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Way:
    """How the plants enter the model.

    Attributes:
        plan: the plan with every required value, over ``STATED``.
        required: field of the plan -> words of the refusal.
        formula: what is in the project and in its run after the plan was applied.
    """

    plan: dict[str, Any]
    required: dict[str, tuple[str, ...]] = field(default_factory=dict)
    formula: Callable[[Desk], None] | None = None


STATED = {"sharing": {"method": "nearest"}, "availability": {"missing": "flat", "flat": {"wind": 0.5}}}


def upload(desk: Desk, data: bytes = b"name,lat,lon,carrier,mw\nP,37.1,127.1,wind,20\n") -> dict[str, Any]:
    said = desk.client.post("/api/siting/potentials", files={"file": ("places.csv", data)}, data={"sessionId": SID})
    assert said.status_code == 200, said.text
    return said.json()


def siting(desk: Desk, route: str, potential: dict[str, Any], plan: dict[str, Any] | None = None, **more: Any) -> Any:
    whole = None if plan is None else merged(potential["plan"], merged(STATED, plan))
    return desk.post(f"/api/siting/{route}", potentialId=potential["id"], plan=whole, **more)


def _saved(flat: float = 0.5) -> float:
    """MWh a day that a flat availability of the place takes off the plant g."""
    return PLACE * flat * 24


def _expansion(desk: Desk) -> None:
    """cost = c * (E - a S 24) + K * a(r, n) * 24 / 8760 * S; the place is cheaper than the fuel, so the whole of it is built."""
    assert_allclose(cost(desk.solve()), COST * (ENERGY - _saved()) + BUILD * annuity(RATE, LIFE) * YEARS * PLACE, rtol=1e-6)


def _existing(desk: Desk) -> None:
    """The plant stands, so it has no cost: c * (E - a P 24)."""
    assert_allclose(cost(desk.solve()), COST * (ENERGY - _saved()), rtol=1e-6)


def _market(desk: Desk) -> None:
    """A project of the market simulation is no plant of the run: the project has the MW and the availability of the place."""
    model = desk.model()
    [project], [limit] = model["RAGNAROK_SimProjects"], model["RAGNAROK_SimBuildLimits"]
    assert_allclose((project["max_mw"], limit["mw"]), (PLACE, PLACE), rtol=1e-9)
    assert_allclose(cost(desk.solve()), COST * ENERGY, rtol=1e-6)


BUILT = {"overnightCost": BUILD, "lifetime": LIFE}
SITING: dict[str, Way] = {
    "expansion": Way({"entry": {"way": "expansion", "discountRate": RATE, "terms": {"wind": BUILT}}},
                     {"entry.way": ("way the plants enter", "siting"), "entry.discountRate": ("discount rate", "settings"), "entry.terms.wind.overnightCost": ("overnight cost of wind", "siting"),
                      "entry.terms.wind.lifetime": ("life of wind", "siting"), "sharing.method": ("how the potential is shared", "siting"),
                      "availability.flat.wind": ("flat availability", "wind", "siting")}, _expansion),
    "existing": Way({"entry": {"way": "existing"}}, {"sharing.method": ("how the potential is shared", "siting")}, _existing),
    "market": Way({"entry": {"way": "market", "terms": {"wind": {**BUILT, "fixedCost": 0, "marginalCost": 0, "leadYears": 1, "finance": "plain"}}}},
                  {f"entry.terms.wind.{key}": (word, "siting") for key, word in (
                      ("overnightCost", "overnight cost"), ("lifetime", "life"), ("fixedCost", "fixed cost"), ("marginalCost", "variable cost"),
                      ("leadYears", "lead time"), ("finance", "terms of finance"))}, _market),
}


@pytest.mark.parametrize("name", SITING)
def test_3_and_4_a_way_runs_with_the_required_values_and_has_its_formula(desk: Desk, name: str) -> None:
    desk.store(on_the_map())
    potential = upload(desk)
    seen = siting(desk, "preview", potential, SITING[name].plan).json()
    assert seen["canApply"], seen["missing"]
    assert desk.model()["generators"] == on_the_map()["generators"]
    said = siting(desk, "apply", potential, SITING[name].plan)
    assert said.status_code == 200, said.text
    assert_allclose(said.json()["attachedMw"], PLACE, rtol=1e-9)
    SITING[name].formula(desk)


@pytest.mark.parametrize(("name", "field_name"), [pytest.param(n, f, id=f"{n}-{f}") for n, w in SITING.items() for f in w.required])
def test_2_a_missing_value_stops_the_preview_and_the_apply(desk: Desk, name: str, field_name: str) -> None:
    desk.store(on_the_map())
    potential, whole = upload(desk), merged(STATED, SITING[name].plan)
    _, plan = without(Function(dict, whole), field_name)
    *path, last = field_name.split(".")
    block = plan
    for key in path:
        block = block[key]
    if block[last] is None and last in ("way", "method", "finance"):  # a choice is empty text
        block[last] = ""
    if path[:1] == ["availability"]:
        del block[last]
    asked = {"potentialId": potential["id"], "plan": {**potential["plan"], **plan}}
    seen, said = desk.post("/api/siting/preview", **asked).json(), desk.post("/api/siting/apply", **asked)
    assert not seen["canApply"] and said.status_code == 422
    assert reason(said).startswith("Still missing: " + " ".join(seen["missing"]))
    assert not [w for w in SITING[name].required[field_name] if w not in reason(said).lower()], reason(said)
    assert desk.model()["generators"] == on_the_map()["generators"]


def test_4_an_hourly_series_goes_to_the_plant_of_its_place(desk: Desk) -> None:
    """cost = c * (E - sum_t a_t P)."""
    desk.store(on_the_map())
    potential = upload(desk)
    kept = desk.client.post(f"/api/siting/potentials/{potential['id']}/availability", files={"file": ("a.csv", hourly(P=HALF))}, data={"sessionId": SID, "timezone": "UTC"})
    assert kept.status_code == 200, kept.text
    assert siting(desk, "apply", potential, SITING["existing"].plan).status_code == 200
    assert_allclose(cost(desk.solve()), COST * (ENERGY - WIND), rtol=1e-6)


MIX = {"entry": {"way": "existing"}, "mix": {"on": True, "by": "all", "totalMw": {"wind": 20}, "generationWeight": 1}}
TWO_PLACES = b"name,lat,lon,carrier,mw,cf\nlow,37.1,127.1,wind,20,0.2\nhigh,37.2,127.2,wind,20,0.6\n"


def test_4_the_best_mix_takes_the_best_place_for_the_total(desk: Desk) -> None:
    """20 MW out of 40, for much generation: all of them where the availability is 0.6. cost = c * (E - 0.6 * 20 * 24)."""
    desk.store(on_the_map())
    potential = upload(desk, TWO_PLACES)
    said = siting(desk, "apply", potential, MIX)
    assert said.status_code == 200, said.text
    assert_allclose(cost(desk.solve()), COST * (ENERGY - _saved(0.6)), rtol=1e-6)


@pytest.mark.parametrize(("key", "blank", "words"), [("by", "", "for all buses together or for each region"), ("generationWeight", None, "a weight for generation"),
                                                      ("totalMw", {}, "the total capacity")])
def test_2_the_best_mix_asks_for_its_values(desk: Desk, key: str, blank: Any, words: str) -> None:
    desk.store(on_the_map())
    potential = upload(desk, TWO_PLACES)
    plan = {**potential["plan"], **STATED, **MIX, "mix": {**MIX["mix"], key: blank}}
    said = desk.post("/api/siting/apply", potentialId=potential["id"], plan=plan)
    assert said.status_code == 422 and words in reason(said).lower() and "siting" in reason(said).lower()


# ── the weather ──────────────────────────────────────────────────────────────

RULE = {"source": "nasa", "dateFrom": "2030-06-03", "dateTo": "2030-06-03", "kinds": {"wind": "wind"}, "cutIn": 3, "ratedSpeed": 12, "cutOut": 25}
SUN = {"kinds": {"wind": "solar"}, "performanceRatio": 0.8}
SPEED, LIGHT = [6.0] * 24, [500.0] * 24


@pytest.fixture()
def sky(monkeypatch: pytest.MonkeyPatch) -> None:
    """The weather service, with the same wind and light all day."""
    async def point(*_: Any) -> dict[str, Any]:
        return {"time": list(STAMPS), "wind_ms": SPEED, "ghi": LIGHT}

    monkeypatch.setattr(weather, "fetch_point", point)


def _source() -> str:
    return sorted(weather.SOURCES)[0]


@pytest.mark.usefixtures("sky")
@pytest.mark.parametrize(("rule", "expected"), [({}, (6**3 - 3**3) / (12**3 - 3**3)), (SUN, 500 / 1000 * 0.8)], ids=["wind", "solar"])
def test_4_the_weather_gives_the_availability_of_the_turbine_and_of_the_panel(desk: Desk, rule: dict[str, Any], expected: float) -> None:
    """Wind: (v^3 - v_in^3) / (v_r^3 - v_in^3). Solar: G / 1000 * PR."""
    desk.store(on_the_map())
    potential = upload(desk)
    plan = {**SITING["existing"].plan, "weather": {**RULE, "source": _source(), **rule}}
    said = siting(desk, "weather", potential, plan)
    assert said.status_code == 200, said.text
    assert siting(desk, "apply", potential, plan).status_code == 200
    assert_allclose(cost(desk.solve()), COST * (ENERGY - _saved(expected)), rtol=1e-6)


@pytest.mark.usefixtures("sky")
@pytest.mark.parametrize(("key", "base", "words"), [("source", {}, "weather source"), ("dateFrom", {}, "first day"), ("dateTo", {}, "last day"), ("cutIn", {}, "cut-in wind speed"),
                                                     ("ratedSpeed", {}, "rated wind speed"), ("cutOut", {}, "cut-out wind speed"), ("performanceRatio", SUN, "performance ratio")])
def test_2_the_weather_asks_for_its_values(desk: Desk, key: str, base: dict[str, Any], words: str) -> None:
    desk.store(on_the_map())
    potential = upload(desk)
    rule = {**RULE, "source": _source(), **base}
    said = siting(desk, "weather", potential, {"weather": {**rule, key: "" if isinstance(rule[key], str) else None}})
    assert said.status_code == 422 and words in reason(said) and "Siting" in reason(said)


# ── screening ────────────────────────────────────────────────────────────────

A = (0.0,) * 6 + (0.25,) * 6 + (0.5,) * 6 + (0.75,) * 6
B = tuple(0.8 - x for x in A)  # goes up when A goes down
C = (A[-1], *A[:-1])  # A one hour later
SITES = [{"name": n, "lat": 37 + i, "lon": 127, "region": r, "technology": "wind", "capacity_mw": mw} for i, (n, r, mw) in enumerate((("A", "x", 10), ("B", "x", 30), ("C", "y", 10)))]
TABLE = {"sitesJson": json.dumps(SITES), "timezone": "UTC", "defaultUnit": "cf", "gapPolicy": "drop"}


def _corr(x: tuple[float, ...], y: tuple[float, ...]) -> float:
    return float(np.corrcoef(x, y)[0, 1])


def _matrix(got: dict[str, Any]) -> None:
    """Pearson: cov(x, y) / (s_x s_y)."""
    assert_allclose(got["matrix"], np.corrcoef([A, B, C]), rtol=1e-9)


def _lag(got: dict[str, Any]) -> None:
    """r(k) = corr(A_t, C_t+k) over the hours both have: C is A one hour later, so r(1) = 1, and r(0) is the plain correlation."""
    r = dict(zip(got["lagsHours"], got["series"]["C"]))
    assert_allclose((r[1], r[0]), (1, _corr(A, C)), rtol=1e-9)


def _profiles(got: dict[str, Any]) -> None:
    """One day: the mean of each hour is that hour; the mean of the month is that of the day."""
    assert_allclose(got["diurnal"]["series"]["A"], A, rtol=1e-9)
    assert_allclose(got["monthly"]["series"]["A"], [np.mean(A)], rtol=1e-9)


def _portfolio(got: dict[str, Any]) -> None:
    """y = 0.5 A + 0.5 B = 0.4 in every hour."""
    assert_allclose(got["portfolio"]["meanCf"], 0.4, rtol=1e-9)
    assert_allclose(got["portfolio"]["std"], 0, atol=1e-9)


def _best(got: dict[str, Any]) -> None:
    """A and C, by minimum variance: w_A = (s_C^2 - s_AC) / (s_A^2 + s_C^2 - 2 s_AC) = 0.5, as both have the same spread."""
    assert_allclose((got["weights"]["A"], got["weights"]["C"]), (0.5, 0.5), rtol=1e-4)
    assert_allclose(got["variance"], (1 + _corr(A, C)) / 2 * np.var(A, ddof=1), rtol=1e-6)


def _groups(got: dict[str, Any]) -> None:
    """By 1 - r: A and C (near 0) come together before either joins B (near 2)."""
    assert got["labels"]["A"] == got["labels"]["C"] != got["labels"]["B"]


def _regions(got: dict[str, Any]) -> None:
    """Each site counts by its capacity: x = (10 A + 30 B) / 40."""
    x = next(r for r in got["regions"] if r["name"] == "x")
    assert_allclose(x["meanCf"], (10 * np.mean(A) + 30 * np.mean(B)) / 40, rtol=1e-9)
    assert_allclose(x["capacityMw"], 40, rtol=1e-9)


def _structure(got: dict[str, Any]) -> None:
    """Within x: r(A, B) = -1. Between x and y: the mean of r(A, C) and r(B, C), which are opposite, is 0."""
    assert_allclose(got["summary"]["withinMean"], -1, rtol=1e-9)
    assert_allclose(got["summary"]["betweenMean"], 0, atol=1e-9)


#: route -> what it is sent, what is required (field -> words), and the formula.
SCREENING: dict[str, tuple[dict[str, Any], dict[str, tuple[str, ...]], Callable[[dict[str, Any]], None]]] = {
    "correlation": ({"basis": "hourly"}, {}, _matrix),
    "lagged": ({"site": "A"}, {"site": ("site",)}, _lag),
    "profiles": ({}, {}, _profiles),
    "metrics": ({"weights": {"A": 1, "B": 1}}, {"weights": ("weights",)}, _portfolio),
    "optimise": ({"sites": ["A", "C"]}, {}, _best),
    "cluster": ({"basis": "hourly", "k": 2}, {"k": ("number of clusters", "field clusters")}, _groups),
    "regions": ({"weighting": "capacity"}, {}, _regions),
    "regions/structure": ({"basis": "hourly"}, {}, _structure),
}


def dataset(desk: Desk, table: dict[str, Any] = TABLE, data: bytes | None = None, path: str = "datasets") -> Any:
    files = {"file": ("s.csv", data or hourly(A=A, B=B, C=C))}
    return desk.client.post(f"/api/screening/{path}", files=files, data={"sessionId": SID, **table})


@pytest.mark.parametrize("name", SCREENING)
def test_3_and_4_a_screening_runs_with_the_required_values_and_has_its_formula(desk: Desk, name: str) -> None:
    body, _, formula = SCREENING[name]
    said = desk.post(f"/api/screening/{name}", datasetId=dataset(desk).json()["id"], **body)
    assert said.status_code == 200, said.text
    formula(said.json())


@pytest.mark.parametrize(("name", "field_name"), [(n, f) for n, row in SCREENING.items() for f in row[1]])
def test_2_a_screening_names_what_is_missing(desk: Desk, name: str, field_name: str) -> None:
    body, required, _ = SCREENING[name]
    said = desk.post(f"/api/screening/{name}", datasetId=dataset(desk).json()["id"], **{k: v for k, v in body.items() if k != field_name})
    assert said.status_code == 422 and not [w for w in required[field_name] if w not in reason(said).lower()], said.text


@pytest.mark.parametrize(("key", "words"), [("timezone", "time zone"), ("defaultUnit", "unit"), ("gapPolicy", "gappolicy"), ("sitesJson", "site table")])
def test_2_a_dataset_names_what_is_missing_when_checked_and_when_stored(desk: Desk, key: str, words: str) -> None:
    gap = hourly(A=A, B=B, C=C).replace(b"02:00:00,0.0,", b"02:00:00,,", 1)
    table = {k: v for k, v in TABLE.items() if k != key}
    checked, stored = dataset(desk, table, gap, "validate"), dataset(desk, table, gap)
    assert stored.status_code == 422 and words in stored.text.lower(), stored.text
    assert checked.status_code == 422 or not checked.json()["ok"]
    assert stored.json()["detail"]["message"] in checked.text.replace('\\"', '"')


# ── 5: links ─────────────────────────────────────────────────────────────────


def test_5_the_discount_rate_of_settings_reaches_the_siting_and_its_run(desk: Desk) -> None:
    desk.store(on_the_map())
    potential = upload(desk)
    plan = {"entry": {"way": "expansion", "terms": {"wind": BUILT}}}
    assert "discount rate" in reason(siting(desk, "apply", potential, plan))
    for rate in (0.05, 0.1):
        desk.settings(discountRate=rate)
        assert_allclose(siting(desk, "preview", potential, plan, ifApplied="replace").json()["discountRate"], rate, rtol=1e-12)
        said = siting(desk, "apply", potential, plan, ifApplied="replace")
        assert said.status_code == 200, said.text
        assert_allclose(cost(desk.solve()), COST * (ENERGY - _saved()) + BUILD * annuity(rate, LIFE) * YEARS * PLACE, rtol=1e-6)


def test_5_the_plan_is_kept_in_the_project_and_read_by_the_apply(desk: Desk) -> None:
    desk.store(on_the_map())
    potential = upload(desk)
    plan = merged(potential["plan"], merged(STATED, SITING["existing"].plan))
    plan["availability"]["flat"]["wind"] = 0.25
    kept = desk.client.put(f"/api/siting/potentials/{potential['id']}/plan", params={"session_id": SID}, json=plan)
    assert kept.status_code == 200, kept.text
    assert siting(desk, "apply", potential).status_code == 200
    assert_allclose(cost(desk.solve()), COST * (ENERGY - _saved(0.25)), rtol=1e-6)


def test_5_a_chosen_site_goes_from_the_screening_with_its_series_into_the_run(desk: Desk) -> None:
    """cost = c * (E - sum_t A_t * 10 MW)."""
    desk.store(on_the_map())
    said = desk.post("/api/siting/potentials/from-screening", datasetId=dataset(desk).json()["id"], sites=["A"])
    assert said.status_code == 200, said.text
    assert siting(desk, "apply", said.json(), SITING["existing"].plan).status_code == 200
    assert_allclose(cost(desk.solve()), COST * (sum(LOAD) - 10 * sum(A)), rtol=1e-6)


def test_5_the_numbers_of_the_screening_settings_reach_the_screening(desk: Desk) -> None:
    """Hours of A below 0.3: 0 and 0.25, a half of them; below 0.1 a quarter. The longest lag is that of Settings."""
    desk.store(on_the_map())
    kept = dataset(desk).json()["id"]
    for low, share in ((0.3, 0.5), (0.1, 0.25)):
        desk.settings(sitingScreeningConfig={"lowThreshold": low, "maxLagHours": 3})
        got = desk.post("/api/screening/metrics", datasetId=kept, weights={"A": 1}).json()
        assert_allclose(got["portfolio"]["lowOutputShare"], share, rtol=1e-9)
    assert max(desk.post("/api/screening/lagged", datasetId=kept, site="A").json()["lagsHours"]) == 3


def test_4_the_best_lag_rests_on_the_day_and_not_on_its_last_hours(desk: Desk) -> None:
    """E repeats D an hour later except for two hours, r < 1 over 23 hours; 20 hours apart the last four of one and the first four of the other agree by chance, r = 1."""
    first = (0.1, 0.2, 0.3, 0.4, 0.9, 0.2, 0.7, 0.1, 0.8, 0.3, 0.6, 0.0, 0.5, 0.9, 0.1, 0.4, 0.8, 0.2, 0.6, 0.3, 0.9, 0.1, 0.7, 0.2)
    second = list((first[-1], *first[:-1]))
    second[10], second[15] = 0.5, 0.3
    second[20:] = first[:4]
    desk.store(on_the_map())
    sites = {"sitesJson": json.dumps([{**SITES[0], "name": "D"}, {**SITES[1], "name": "E"}])}
    kept = dataset(desk, {**TABLE, **sites}, hourly(D=first, E=second)).json()["id"]
    got = desk.post("/api/screening/lagged", datasetId=kept, site="D", maxLagHours=21).json()
    by_lag = dict(zip(got["lagsHours"], got["series"]["E"]))
    assert_allclose(by_lag[20], 1, rtol=1e-9)
    assert by_lag[1] < 1
    assert (got["best"]["E"]["lagHours"], got["best"]["E"]["overlapHours"]) == (1, 23)
    assert_allclose(got["best"]["E"]["r"], by_lag[1], rtol=1e-12)


def test_5_the_load_of_the_model_is_the_reference_of_the_screening(desk: Desk) -> None:
    day = on_the_map()
    desk.store(day)
    kept = dataset(desk).json()["id"]
    for load in (LOAD, A):
        desk.store({**day, "loads-p_set": [{"snapshot": t, "l": mw} for t, mw in zip(STAMPS, load)]})
        got = desk.post("/api/screening/correlation", datasetId=kept, basis="hourly", reference={"type": "load"}).json()
        assert_allclose(got["reference"]["correlations"]["A"], _corr(A, load), rtol=1e-9)
