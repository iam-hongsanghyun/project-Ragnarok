"""Siting: a renewable potential shared among the buses, cut into plants and put into the model. The numbers are worked out by hand."""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Polygon, box

from backend.component.renewables.siting import entry, files, sphere
from backend.component.renewables.siting.availability import align
from backend.component.renewables.siting.cut import Slice, cut
from backend.component.renewables.siting.plan import Plan, Series, compute
from backend.component.renewables.siting.potential import (
    Mapping,
    Place,
    Places,
    PotentialError,
    Source,
    fingerprint,
    places_of,
    propose,
    read,
)
from backend.component.renewables.siting.share import Bus, Sharing, share

R = 6371.0


def band_km2(width: float, south: float, north: float) -> float:
    """Surface between two parallels and two meridians (km2): R^2 dlon (sin n - sin s)."""
    return R**2 * np.radians(width) * (np.sin(np.radians(north)) - np.sin(np.radians(south)))


def spot(mw: float, lat: float, lon: float, *, a: float | None = 0.3, row: int = 2, carrier: str = "solar", **more: Any) -> Place:
    return Place(row, more.pop("name", f"p{row}"), carrier, mw, lat, lon, availability=a, **more)


def land(mw: float, shape: Any, *, a: float | None = 0.3, row: int = 1, **more: Any) -> Place:
    lat, lon = sphere.lat_lon(sphere.area(shape).centre())
    return Place(row, f"a{row}", "solar", mw, float(lat), float(lon), shape, availability=a, **more)


def model(*buses: tuple[str, float, float], **sheets: Any) -> dict[str, list[dict[str, Any]]]:
    return {"buses": [{"name": n, "y": lat, "x": lon} for n, lat, lon in buses], **sheets}


def plan(**more: Any) -> Plan:
    base = {"sharing": {"method": "nearest"}, "entry": {"way": "expansion", "discountRate": 0.05, "terms": {"solar": {"overnightCost": 1000, "lifetime": 25}}}}
    return Plan.model_validate(base | more)


def run(places: list[Place], on: dict[str, Any], p: Plan, series: Series | None = None, **more: Any) -> Any:
    out = compute(Places(places), series or Series(), on, p, discount_rate=p.entry.discountRate, **more)
    given, attached, left = sum(x.mw for x in places), sum(x.mw for x in out.pieces), sum(x["mw"] for x in out.left)
    assert attached + left == pytest.approx(given, rel=1e-9)  # always: attached + left out = given
    return out


# ── on the sphere ──────────────────────────────────────────────────────────────
def test_surface_and_distance_on_the_sphere() -> None:
    np.testing.assert_allclose(sphere.area(box(10, 60, 12, 61)).surface_km2(), band_km2(2, 60, 61), rtol=1e-6)
    np.testing.assert_allclose(sphere.distance_km(sphere.unit(0, 0), sphere.unit(0, 1)), R * np.radians(1), rtol=1e-12)
    np.testing.assert_allclose(sphere.distance_km(sphere.unit(60, 0), sphere.unit(60, 1)), 2 * R * np.arcsin(np.cos(np.radians(60)) * np.sin(np.radians(0.5))), rtol=1e-9)


def test_an_area_is_split_at_the_middle_between_two_buses() -> None:
    """Buses on the equator at 0 and 4 degrees east: the border is the meridian of 2 degrees. The area runs from 1 to 5: a quarter and three quarters."""
    parts, left = share([land(400, box(1, -1, 5, 1))], [Bus("W", 0, 0), Bus("E", 0, 4)], Sharing(method="nearest"))
    assert not left
    np.testing.assert_allclose([p.share for p in sorted(parts, key=lambda p: p.bus)], [0.25, 0.75], rtol=1e-6)
    np.testing.assert_allclose(parts[0].km, R * np.radians(1.5), rtol=1e-4)  # the centre of 1..2 degrees


def test_the_split_is_by_surface_not_by_degrees() -> None:
    """Buses on one meridian at 58 and 62 degrees north. The border is near 60 degrees; the same degrees hold more surface in the south."""
    parts, _ = share([land(100, box(-0.5, 59, 0.5, 61))], [Bus("S", 58, 0), Bus("N", 62, 0)], Sharing(method="nearest"))
    south = next(p.share for p in parts if p.bus == 0)
    want = band_km2(1, 59, 60) / band_km2(1, 59, 61)
    assert want > 0.507
    np.testing.assert_allclose(south, want, rtol=2e-3)  # the border is a great circle and dips a little below the parallel


def test_many_buses_give_the_same_split_as_each_against_each(monkeypatch: pytest.MonkeyPatch) -> None:
    rng = np.random.default_rng(7)
    buses = [Bus(str(i), *x) for i, x in enumerate(zip(rng.uniform(30, 40, 60), rng.uniform(100, 110, 60)))]
    place = [land(1, Polygon([(101, 31), (109, 32), (107, 39), (103, 35), (102, 39)]))]
    quick = {p.bus: p.share for p in share(place, buses, Sharing(method="nearest"))[0]}
    monkeypatch.setattr(sphere, "ALL_PAIRS", 1000)
    slow = {p.bus: p.share for p in share(place, buses, Sharing(method="nearest"))[0]}
    assert quick.keys() == slow.keys() and len(quick) > 20
    np.testing.assert_allclose([quick[k] for k in slow], list(slow.values()), rtol=1e-9)
    # A throw of points says the same: each belongs to its nearest bus.
    v, at = sphere.unit([b.lat for b in buses], [b.lon for b in buses]), rng.uniform([31, 101], [39, 109], (200_000, 2))
    import shapely
    at = at[shapely.contains_xy(place[0].shape, at[:, 1], at[:, 0])]
    w = np.cos(np.radians(at[:, 0]))
    hit = np.bincount(np.argmax(sphere.unit(at[:, 0], at[:, 1]) @ v.T, axis=1), weights=w, minlength=60) / w.sum()
    np.testing.assert_allclose(hit, [slow.get(i, 0) for i in range(60)], atol=3e-3)


def test_greatest_distance_cuts_a_circle_out_of_an_area() -> None:
    """One bus in the middle of a square, reach 50 km: what is attached is the cap 2 pi R^2 (1 - cos(50 / R))."""
    area = box(-1, -1, 1, 1)
    parts, left = share([land(1000, area)], [Bus("B", 0, 0)], Sharing(method="nearest", maxDistanceKm=50))
    want = 2 * np.pi * R**2 * (1 - np.cos(50 / R)) / band_km2(2, -1, 1)
    np.testing.assert_allclose(parts[0].share, want, rtol=1e-6)
    np.testing.assert_allclose(left[0].share, 1 - want, rtol=1e-6)
    assert left[0].reason == "further than 50 km from its bus"


def test_points_go_to_the_nearest_bus_within_reach() -> None:
    parts, left = share([spot(10, 60, 0.9), spot(20, 0, 9)], [Bus("A", 60, 0), Bus("B", 60.5, 0.9)], Sharing(method="nearest", maxDistanceKm=100))
    assert [(p.place, p.bus) for p in parts] == [(0, 0)]  # 50 km along the parallel against 56 km along the meridian; in degrees B is nearer
    assert [(x.place, x.share) for x in left] == [(1, 1.0)]


def test_an_area_over_the_date_line() -> None:
    from shapely.geometry import MultiPolygon

    both = MultiPolygon([box(179, -1, 180, 1), box(-180, -1, -179, 1)])
    parts, _ = share([land(100, both)], [Bus("W", 0, 178), Bus("E", 0, -178)], Sharing(method="nearest"))
    np.testing.assert_allclose([p.share for p in parts], [0.5, 0.5], rtol=1e-6)


def test_regions_share_equally_by_load_or_by_nearest() -> None:
    buses = [Bus("A", 0, 0, "north", 30), Bus("B", 0, 1, "north", 10), Bus("C", 0, 0.1, "south", 60)]
    here = [spot(100, 0, 0.1, region="north"), spot(50, 0, 0, region="east"), spot(5, 0, 0)]

    def got(**more: Any) -> tuple[dict[str, float], list[str]]:
        parts, left = share(here, buses, Sharing(method="region", regionColumn="zone", **more))
        return {buses[p.bus].name: here[p.place].mw * p.share for p in parts}, [x.reason for x in left]

    lost = ["no bus in region east", "it has no region"]
    assert got(within="equal") == ({"A": 50, "B": 50}, lost)
    assert got(within="load") == ({"A": 75, "B": 25}, lost)
    assert got(within="nearest") == ({"A": 100}, lost)  # C is nearer, and in another region
    assert got(within="equal", maxDistanceKm=50) == ({"A": 100}, lost)  # B is 100 km away
    assert got(within="load", maxDistanceKm=5)[1][0] == "no bus of its region within 5 km"


# ── cutting ────────────────────────────────────────────────────────────────────
def test_950_mw_become_nine_plants_of_100_and_one_of_50() -> None:
    pieces = cut([Slice(0, "B", "solar", "", 950, 0.2, 10, None, 2)], {"solar": 100})
    assert [p.mw for p in pieces] == pytest.approx([100] * 9 + [50]) and [p.number for p in pieces] == list(range(1, 11))
    assert [p.mw for p in cut([Slice(0, "B", "solar", "", 950, 0.2, 10, None, 2)], {})] == [950]
    assert [p.mw for p in cut([Slice(k, "B", "solar", "", 0.1, 0.2, 10, None, k) for k in range(10)], {"solar": 0.1})] == pytest.approx([0.1] * 10)  # rounding makes no eleventh


def test_the_best_places_come_first_and_a_plant_keeps_the_mean_of_what_it_holds() -> None:
    """60 MW at 0.4 and 80 MW at 0.2 in plants of 100: the first holds 60 + 40, the second 40."""
    first, second = cut([Slice(0, "B", "solar", "", 80, 0.2, 30, 500, 2), Slice(1, "B", "solar", "", 60, 0.4, 10, 1000, 3)], {"solar": 100})
    assert first.facts() == pytest.approx({"bus": "B", "carrier": "solar", "class": "", "number": 1, "mw": 100, "availability": 0.32, "distanceKm": 18, "cost": 800, "places": 2})
    assert second.facts() == pytest.approx({"bus": "B", "carrier": "solar", "class": "", "number": 2, "mw": 40, "availability": 0.2, "distanceKm": 30, "cost": 500, "places": 1})


def test_plants_by_class_hold_one_class() -> None:
    parts = [Slice(k, "B", "solar", c, mw, a, 0, None, k) for k, (c, mw, a) in enumerate([("I", 70, 0.3), ("II", 70, 0.2), ("I", 70, 0.25)])]
    assert [(p.klass, p.mw) for p in cut(parts, {"solar": 100}, by_class=True)] == [("I", 100), ("I", 40), ("II", 70)]


# ── availability ───────────────────────────────────────────────────────────────
def hourly(values: dict[str, list[float]], start: str = "2030-01-01") -> pd.DataFrame:
    return pd.DataFrame(values, index=pd.date_range(start, periods=len(next(iter(values.values()))), freq="h"))


SNAPSHOTS = [{"snapshot": f"2030-01-01 0{h}:00", "generators": w} for h, w in enumerate((1, 1, 2))]


def test_a_plant_has_the_hourly_mean_of_its_places_by_mw() -> None:
    """30 MW with 1, 0, 0.5 and 10 MW with 0, 1, 0.5: the plant has 0.75, 0.25, 0.5."""
    out = run([spot(30, 0, 0, a=None, row=2), spot(10, 0, 0, a=None, row=3)], model(("B", 0, 0.1), snapshots=SNAPSHOTS), plan(), Series(own=hourly({"p2": [1, 0, 0.5], "p3": [0, 1, 0.5]})))
    np.testing.assert_allclose(out.series()[:, 0], [0.75, 0.25, 0.5], atol=1e-12)
    np.testing.assert_allclose([out.mean[0], out.mean[1]], [(1 + 0 + 2 * 0.5) / 4, (0 + 1 + 2 * 0.5) / 4])  # snapshot weights 1, 1, 2


def test_hourly_and_flat_places_in_one_plant() -> None:
    out = run([spot(10, 0, 0, a=None, row=2), spot(30, 0, 0, a=0.2, row=3)], model(("B", 0, 0.1), snapshots=SNAPSHOTS), plan(), Series(own=hourly({"p2": [1, 0, 0.6]})))
    np.testing.assert_allclose(out.series()[:, 0], [0.4, 0.15, 0.3], atol=1e-12)


def test_alignment_takes_own_time_then_same_day_then_same_hour() -> None:
    two_days = pd.date_range("2019-01-01", periods=24, freq="2h")
    frame = pd.DataFrame({"a": [i / 100 for i in range(24)]}, index=two_days)
    got = align(frame, 0, ["2019-01-01 06:00", "2030-01-02 04:00", "2030-07-01 04:00"], "other_year")
    np.testing.assert_allclose(got.values[:, 0], [0.03, 0.14, (0.02 + 0.14) / 2])
    assert got.counts == {"exact": 1, "month_day_hour": 1, "hour_of_day": 1, "between": 0} and got.unmatched == 0
    np.testing.assert_allclose(align(frame, 9, ["2019-01-01 15:00"]).values[0], 0.03)  # 06:00 UTC is 15:00 on a clock 9 hours ahead
    gap = align(pd.DataFrame({"a": [np.nan] + [0.1] * 11 + [0.3] + [0.7] * 11}, index=two_days), 0, ["2030-01-01 00:00"], "other_year")
    np.testing.assert_allclose(gap.values[0], 0.3)  # a blank value is no value


def test_a_series_with_the_name_of_places_of_two_carriers_is_not_guessed() -> None:
    here = [spot(1, 0, 0, a=None, name="X", row=2), spot(1, 0, 0, a=None, name="X", carrier="wind", row=3)]
    out = run(here, model(("B", 0, 0), ("C", 0, 1), snapshots=SNAPSHOTS), plan(), Series(own=hourly({"X": [1, 1, 1]})))
    assert "Name the columns like X:solar" in " ".join(out.notes) and not out.pieces
    out = run(here, model(("B", 0, 0.1), snapshots=SNAPSHOTS), plan(availability={"missing": "leave_out"}), Series(own=hourly({"X:wind": [1, 1, 1]})))
    assert [p.carrier for p in out.pieces] == ["wind"] and out.left[0]["reason"] == "no availability"


# ── what stands ────────────────────────────────────────────────────────────────
def test_built_capacity_is_taken_off_as_stated() -> None:
    here = [spot(100, 0, 0, a=0.4, row=2, built=30), spot(100, 0, 0, a=0.2, row=3, built=150)]
    on = model(("B", 0, 0.1), generators=[{"name": "old", "bus": "B", "carrier": "solar", "p_nom": 120}, {"name": "gas", "bus": "B", "carrier": "gas", "p_nom": 500}])

    def got(standing: dict[str, str]) -> Any:
        return run(here, on, plan(mapping={"built": "b"}, standing=standing))

    assert sum(p.mw for p in got({"mode": "none"}).pieces) == 200
    out = got({"mode": "column"})
    assert sum(p.mw for p in out.pieces) == 70 and "1 place(s) have more built" in " ".join(out.notes)
    out = got({"mode": "model", "take": "best"})  # 120 MW off: the whole place at 0.4 and 20 MW of the other
    assert [(p.mw, p.mean("availability")) for p in out.pieces] == [(pytest.approx(80), pytest.approx(0.2))]
    out = got({"mode": "model", "take": "share"})  # 40 % is left of each
    assert [(p.mw, p.mean("availability")) for p in out.pieces] == [(pytest.approx(80), pytest.approx(0.3))]
    assert any("stands already" in m for m in got({}).missing)


# ── reading ────────────────────────────────────────────────────────────────────
def test_every_row_that_cannot_be_used_is_named_with_its_reason(tmp_path: Path) -> None:
    f = tmp_path / "x.csv"
    f.write_text("site,lat,lon,tech,MW,cf\na,37,127,solar,10,0.2\nb,95,127,solar,10,0.2\nc,37,127,,10,0.2\nd,37,127,solar,ten,0.2\ne,37,127,solar,0,0.2\nf,37,127,solar,5,20\ng,,127,solar,5,0.2\n")
    source = read(tmp_path, ["x.csv"])
    guess = propose(source.columns)
    assert guess == {"name": "site", "lat": "lat", "lon": "lon", "carrier": "tech", "mw": "MW", "availability": "cf"}
    out = places_of(source, Mapping(**guess))
    assert [p.name for p in out.places] == ["a"]
    assert [(p["row"], p["reason"]) for p in out.problems] == [
        (3, "latitude 95, longitude 127 is no place in WGS84 degrees"), (4, "the carrier is blank"), (5, "the capacity is 'ten', not a number"), (6, "the capacity is 0 MW"),
        (7, "the availability is 20; it must be 0 to 1 (percent? divide by 100)"), (8, "the latitude is blank")]
    with pytest.raises(PotentialError, match="no column nope"):
        places_of(source, Mapping(**{**guess, "mw": "nope"}))
    with pytest.raises(PotentialError, match="the column with the capacity"):
        places_of(source, Mapping())


def kept(folder: Path, name: str, layer: str = "", crs: str = "") -> Source:
    """A file as an upload keeps it: a zip unpacked."""
    into = folder / f"kept_{name}"
    into.mkdir(exist_ok=True)
    shutil.copy(folder / name, into / name)
    return read(into, files.unpack(into, name) if name.endswith(".zip") else [name], layer, crs)


def test_areas_from_geojson_geopackage_and_zipped_shapefile(tmp_path: Path) -> None:
    import geopandas

    bow = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])  # crosses itself
    frame = geopandas.GeoDataFrame({"id": ["x", "y"], "mw": [10.0, 20.0]}, geometry=[box(127, 36, 128, 37), bow], crs=4326)
    frame.to_file(tmp_path / "a.geojson")
    frame.to_crs(3857).to_file(tmp_path / "a.gpkg", layer="one")
    frame.iloc[:1].to_file(tmp_path / "a.gpkg", layer="two")
    (tmp_path / "shp").mkdir()
    frame.to_file(tmp_path / "shp" / "a.shp")
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        for f in (tmp_path / "shp").iterdir():
            z.write(f, f"inner/{f.name}")
        for f in (tmp_path / "shp").iterdir():
            if f.suffix != ".prj":
                z.write(f, f"bare/b{f.suffix}")
    how = Mapping(name="id", mw="mw", carrierValue="solar")
    seen = [places_of(kept(tmp_path, n, layer), how) for n, layer in (("a.geojson", ""), ("a.gpkg", "one"), ("a.zip", "a"))]
    assert all([p.name for p in s.places] == ["x", "y"] and "1 area(s) had an outline that crosses itself" in s.notes[0] for s in seen)
    np.testing.assert_allclose([sphere.area(s.places[0].shape).surface_km2() for s in seen], band_km2(1, 36, 37), rtol=1e-6)
    assert read(tmp_path, ["a.gpkg"]).layers == ["one", "two"]
    with pytest.raises(PotentialError, match=r"2 layers. Choose one: one, two"):
        places_of(read(tmp_path, ["a.gpkg"]), how)
    with pytest.raises(PotentialError, match="no coordinate system"):
        places_of(kept(tmp_path, "a.zip", "b"), how)
    assert len(places_of(kept(tmp_path, "a.zip", "b", "EPSG:4326"), how).places) == 2
    (tmp_path / "line.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"mw": 1}, "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}},
        {"type": "Feature", "properties": {"mw": 1}, "geometry": {"type": "Point", "coordinates": [3, 4]}}]}))
    out = places_of(read(tmp_path, ["line.geojson"]), Mapping(mw="mw", carrierValue="wind"))
    assert out.problems[0]["reason"].startswith("it is a LineString") and (out.places[0].lat, out.places[0].lon, out.places[0].shape) == (4, 3, None)


def test_the_same_places_are_known_again_whatever_the_order() -> None:
    a, b = spot(1, 2, 3), land(4, box(0, 0, 1, 1))
    assert fingerprint([a, b]) == fingerprint([b, a]) != fingerprint([a])


# ── into the model ─────────────────────────────────────────────────────────────
def test_cost_of_a_plant_with_its_connection_and_one_copy_for_each_year() -> None:
    p = plan(cut={"sizeMw": {"solar": 60}}, entry={"way": "expansion", "years": [2030, 2040], "connectionCostPerMwKm": 2, "terms": {"solar": {"overnightCost": 1000, "lifetime": 25, "fixedCost": 7}}})
    out = run([spot(100, 0, 2)], model(("B", 0, 1)), p)
    made = entry.build(out, p, model(("B", 0, 1)), discount_rate=0.05)
    assert [g["name"] for g in made["generators"]] == ["siting_solar_B_1_2030", "siting_solar_B_1_2040", "siting_solar_B_2_2030", "siting_solar_B_2_2040"]
    one = made["generators"][1]
    np.testing.assert_allclose(one.pop("overnight_cost"), 1000 + 2 * R * np.radians(1), rtol=1e-9)
    assert one == {"name": "siting_solar_B_1_2040", "bus": "B", "carrier": "solar", "p_max_pu": 0.3, "p_nom": 0.0, "p_nom_extendable": True, "p_nom_max": 60, "discount_rate": 0.05, "lifetime": 25,
                   "build_year": 2040, "fom_cost": 7}


def test_what_a_way_needs_is_listed_and_no_number_is_made_up() -> None:
    on = model(("B", 0, 1))
    out = run([spot(100, 0, 0)], on, Plan.model_validate({"sharing": {"method": "nearest"}, "entry": {"way": "expansion"}}))
    assert [m.split(" (")[0].split(":")[0] for m in out.missing] == ["The overnight cost of solar", "The discount rate"]
    out = run([spot(100, 0, 0)], on, Plan.model_validate({"sharing": {"method": "nearest"}, "entry": {"way": "market"}}))
    assert len(out.missing) == 6
    assert run([spot(100, 0, 0)], on, Plan.model_validate({"sharing": {"method": "nearest"}, "entry": {"way": "existing"}})).missing == []
    assert "Choose how the potential is shared" in run([spot(100, 0, 0)], on, Plan()).missing[0]
    assert "is no investment period" in " ".join(run([spot(100, 0, 0)], on, plan(entry={"way": "expansion", "years": [2035]}), periods=[2030, 2040]).notes)


def test_added_and_taken_out_again_the_model_is_as_before() -> None:
    on = model(("B", 0, 0.1), snapshots=SNAPSHOTS, generators=[{"name": "siting_solar_B_1", "bus": "B", "carrier": "x"}], carriers=[{"name": "x"}])
    on["generators-p_max_pu"] = [{"snapshot": s["snapshot"], "siting_solar_B_1": 0.9} for s in SNAPSHOTS[1:]]
    p = plan(entry={"way": "existing"})
    out = run([spot(30, 0, 0, a=None)], on, p, Series(own=hourly({"p2": [1, 0, 0.5]})))
    after, notes = entry.add(on, entry.build(out, p, on, discount_rate=None, potential="sp", name="mine"))
    assert after["generators"][1] == {"name": "siting_solar_B_1_2", "bus": "B", "carrier": "solar", "p_nom": 30, "p_nom_extendable": False} and notes == []
    assert after["generators-p_max_pu"] == [{"snapshot": "2030-01-01 00:00", "siting_solar_B_1_2": 1.0}, {"snapshot": "2030-01-01 01:00", "siting_solar_B_1": 0.9, "siting_solar_B_1_2": 0.0},
                                            {"snapshot": "2030-01-01 02:00", "siting_solar_B_1": 0.9, "siting_solar_B_1_2": 0.5}]
    [there] = entry.same(after, "", out.fingerprint)
    assert (there["name"], there["way"], there["rows"], there["mw"]) == ("mine", "existing", 1, 30)
    back, count = entry.remove(after, [there["application"]])
    assert back["generators"] == on["generators"] and count == {"generators": 1} and back["generators-p_max_pu"][1:] == on["generators-p_max_pu"] and entry.applied(back) == []


def test_columns_go_to_every_investment_period() -> None:
    snapshots = [{"snapshot": f"2030-01-01 0{h}:00", "period": y} for y in (2030, 2040) for h in (0, 1)]
    on = model(("B", 0, 0.1), snapshots=snapshots)
    on["generators-p_max_pu"] = [{"snapshot": s["snapshot"], "period": s["period"], "old": i / 10} for i, s in enumerate(snapshots)]
    p = plan(entry={"way": "existing"})
    after, _ = entry.add(on, entry.build(run([spot(30, 0, 0, a=None)], on, p, Series(own=hourly({"p2": [1, 0.5]}))), p, on, discount_rate=None))
    assert [(r["period"], r["old"], r["siting_solar_B_1"]) for r in after["generators-p_max_pu"]] == [(2030, 0.0, 1), (2030, 0.1, 0.5), (2040, 0.2, 1), (2040, 0.3, 0.5)]


# ── through a run ──────────────────────────────────────────────────────────────
YEARS = [2030, 2040]
PATHWAY = {"enableLoadShedding": False, "pathwayConfig": {"enabled": True, "snapshotMappingMode": "explicit_period_column",
                                                          "periods": [{"period": y, "objectiveWeight": 1.0, "yearsWeight": 1.0} for y in YEARS]}}


def solve(sheets: dict[str, Any], options: dict[str, Any]) -> dict[str, float]:
    """The way of the app: the payload as a client sends it, then the run. Returns the size of each generator that the run could choose."""
    from backend.app.session.payloads import RunPayload
    from backend.run.engine.results import run_pypsa
    from backend.run.queue import submit

    data = submit._resolve_payload_model(RunPayload(model=sheets, scenario={"carbonPrice": 0.0, "discountRate": 0.05}, options=options))
    result = run_pypsa(data.model, data.scenario, data.options)
    return {e["name"]: e["p_nom_opt_mw"] for e in result["expansionResults"]}


def growing(**more: Any) -> dict[str, Any]:
    """Two buses with expensive gas and a load that rises from 60 to 1000 MW, in the investment periods 2030 and 2040."""
    snapshots = [{"snapshot": f"2030-01-01 0{h}:00", "period": y, "objective": 1, "generators": 1} for y in YEARS for h in (0, 1)]
    return model(("A", 0, 1), ("B", 0, 3), snapshots=snapshots, carriers=[{"name": "gas"}, {"name": "solar"}],
                 generators=[{"name": f"gas{b}", "bus": b, "carrier": "gas", "p_nom": 2000, "marginal_cost": 500, "build_year": 2000, "lifetime": 100} for b in "AB"],
                 loads=[{"name": f"L{b}", "bus": b} for b in "AB"],
                 **{"loads-p_set": [{"snapshot": s["snapshot"], "period": s["period"], "LA": mw, "LB": mw} for s in snapshots for mw in (60 if s["period"] == 2030 else 1000,)]}) | more


def test_the_potential_holds_over_two_investment_years() -> None:
    """150 MW at A (100 at 0.5, 50 at 0.4) and 40 MW at B, in plants of 100 MW, buildable in 2030 and 2040. Sun is far cheaper than gas, so everything is wanted.

    In 2030 the load of 60 MW wants 120 MW at 0.5 and more; by 2040 all 150 MW stand, and not 300.
    """
    on = growing()
    here = [spot(100, 0, 1, a=0.5, row=2), spot(50, 0, 1, a=0.4, row=3), spot(40, 0, 3, a=0.5, row=4)]
    p = plan(cut={"sizeMw": {"solar": 100}}, entry={"way": "expansion", "years": YEARS, "discountRate": 0.05, "terms": {"solar": {"overnightCost": 10, "lifetime": 30, "marginalCost": 0}}})
    made = entry.build(run(here, on, p, periods=YEARS), p, on, discount_rate=0.05)
    after, _ = entry.add(on, made)
    built = solve(after, PATHWAY)
    each = {k: built[f"siting_solar_{k}_2030"] + built[f"siting_solar_{k}_2040"] for k in ("A_1", "A_2", "B_1")}
    assert each == pytest.approx({"A_1": 100, "A_2": 50, "B_1": 40}, abs=1e-4)
    # Without the record nothing holds the copies together, and twice the potential is built: this is what the hook is for.
    free = solve({k: v for k, v in after.items() if k != entry.RECORD}, PATHWAY)
    assert sum(v for k, v in free.items() if k.startswith("siting_solar_A")) > 200


def test_a_plant_whose_life_ends_leaves_its_place() -> None:
    """With a life of 10 years the plant of 2030 is gone in 2040, so 100 MW can be built in each year."""
    on = growing()
    p = plan(entry={"way": "expansion", "years": YEARS, "discountRate": 0.05, "terms": {"solar": {"overnightCost": 10, "lifetime": 10}}})
    after, _ = entry.add(on, entry.build(run([spot(100, 0, 1, a=0.5)], on, p), p, on, discount_rate=0.05))
    assert solve(after, PATHWAY) == pytest.approx({"siting_solar_A_1_2030": 100, "siting_solar_A_1_2040": 100}, abs=1e-4)


def test_what_stands_is_taken_off_or_not_as_stated_in_a_run() -> None:
    """A potential of 100 MW where 30 MW stand: 100 more are built, or 70."""
    on = growing()
    on["generators"].append({"name": "old", "bus": "A", "carrier": "solar", "p_nom": 30, "p_max_pu": 0.5, "build_year": 2025, "lifetime": 40})
    for standing, want in (({"mode": "none"}, 100), ({"mode": "model", "take": "best"}, 70)):
        p = plan(standing=standing, entry={"way": "expansion", "years": YEARS, "discountRate": 0.05, "terms": {"solar": {"overnightCost": 10, "lifetime": 30}}})
        after, _ = entry.add(on, entry.build(run([spot(100, 0, 1, a=0.5)], on, p), p, on, discount_rate=0.05))
        assert sum(solve(after, PATHWAY).values()) == pytest.approx(want, abs=1e-4)


def test_whole_units_are_built_whole_or_not() -> None:
    """A load of 60 MW, plants of 40 MW at full availability, a cost that pays for a unit that runs in full only: one unit, the rest is gas."""
    on = model(("A", 0, 1), snapshots=[{"snapshot": "2030-01-01 00:00"}], loads=[{"name": "L", "bus": "A", "p_set": 60}],
               generators=[{"name": "gas", "bus": "A", "carrier": "gas", "p_nom": 100, "marginal_cost": 60}])
    p = plan(cut={"sizeMw": {"solar": 40}, "wholeUnits": True}, entry={"way": "expansion", "discountRate": 0.05, "terms": {"solar": {"overnightCost": 0, "lifetime": 25, "marginalCost": 1}}})
    made = entry.build(run([spot(120, 0, 1, a=1.0)], on, p), p, on, discount_rate=0.05)
    made["generators"] = [g | {"overnight_cost": 0.0, "fom_cost": 40.0 * 8760} for g in made["generators"]]  # 40 a MW in the one hour of the run: the second unit would save 20 MW x 59 and cost 40 x 40
    built = solve(entry.add(on, made)[0], {"enableLoadShedding": False})
    assert sorted(built.values()) == pytest.approx([0, 0, 40], abs=1e-6)


def test_a_study_that_solves_without_the_limit_is_refused() -> None:
    from fastapi import HTTPException

    on = growing()
    p = plan(entry={"way": "expansion", "years": YEARS, "discountRate": 0.05, "terms": {"solar": {"overnightCost": 10, "lifetime": 30}}})
    after, _ = entry.add(on, entry.build(run([spot(100, 0, 1)], on, p), p, on, discount_rate=0.05))
    with pytest.raises(HTTPException, match="share their potential"):
        solve(after, PATHWAY | {"mgaConfig": {"enabled": True, "slack": 0.05}})


def test_the_market_builds_from_the_projects_and_keeps_the_total() -> None:
    """100 MW of flat use, gas at 100 per MWh. The potential of 50 MW in plants of 30 becomes projects of 30 and 20 MW. 10 MW of the carrier stand, so the total is 60 MW.

    A MW costs 180,485 a year and saves 876,000, so both projects are built; the same total then leaves no room.
    """
    from backend.market.market.companies.build_limits.total_limits import Totals
    from backend.market.structure.stages.market_baseline.ways import run_yearly
    from backend.tests.market.structure.test_market_baseline import play, system

    on = system(buses=[{"name": "A", "x": 1, "y": 0}], RAGNAROK_SimProjects=[])
    on["generators"].append({"name": "old", "bus": "A", "carrier": "new", "owner": "G", "p_nom": 10, "marginal_cost": 0})
    p = Plan.model_validate({"sharing": {"method": "nearest"}, "cut": {"sizeMw": {"new": 30}}, "standing": {"mode": "none"}, "entry": {"way": "market", "terms": {"new": {
        "overnightCost": 2_000_000, "fixedCost": 20_000, "marginalCost": 0, "leadYears": 2, "lifetime": 20, "finance": "plain", "owner": "entrant"}}}})
    after, _ = entry.add(on, entry.build(run([spot(50, 0, 1, a=None, carrier="new")], on, p, Series(own=pd.DataFrame({"p2": [1.0, 1.0]}, index=pd.to_datetime(["2030-01-01", "2030-07-01"])))), p, on,
                                         discount_rate=None))
    assert after[entry.LIMITS] == [{"kind": "total", "applies_to": "new", "bus": "A", "mw": 60, "source": "Siting potential"}]
    assert [(r["project"], r["max_mw"], r["availability_like"]) for r in after[entry.PROJECTS]] == [("siting_new_A_1", 30, "siting_new_A_1"), ("siting_new_A_2", 20, "siting_new_A_2")]
    found, state = play(after, run_yearly, 2030, 2033)
    assert found == pytest.approx({("build", "siting_new_A_1", 2030): 30, ("build", "siting_new_A_2", 2030): 20})
    totals = Totals(after | state)
    assert totals.left(totals.standing(state["state_assets"]), 2033) == {"new@bus:A": 0}
    # A second potential at the bus raises the total; taking it out lowers it again, and taking out both removes it.
    made = entry.build(run([spot(5, 0, 1, a=1.0, carrier="new")], after, p), p, after, discount_rate=None)
    more, _ = entry.add(after, made)
    assert more[entry.LIMITS][0]["mw"] == 65
    first, second = [a["application"] for a in entry.applied(more)]
    assert entry.remove(more, [second])[0][entry.LIMITS] == after[entry.LIMITS]
    empty, count = entry.remove(more, [first, second])
    assert empty[entry.LIMITS] == [] and empty[entry.PROJECTS] == [] and count == {entry.PROJECTS: 3, entry.LIMITS: 1}


def test_a_total_that_the_user_stated_stays() -> None:
    on = model(("A", 0, 1), **{entry.LIMITS: [{"kind": "total", "applies_to": "solar", "bus": "A", "mw": 7}]})
    p = plan(entry={"way": "market", "terms": {"solar": {"overnightCost": 1, "lifetime": 1, "fixedCost": 0, "marginalCost": 0, "leadYears": 1, "finance": "f"}}})
    after, notes = entry.add(on, entry.build(run([spot(100, 0, 1)], on, p), p, on, discount_rate=None))
    assert after[entry.LIMITS] == on[entry.LIMITS] and "it stays as it is" in notes[0]
    assert entry.remove(after, [entry.applied(after)[0]["application"]])[0][entry.LIMITS] == on[entry.LIMITS]
