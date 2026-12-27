"""Siting: the same potential gives the same MW at each bus whatever file it comes in. Maps with outlines, rasters, coordinate systems, and files that are not complete.

Rasters need the package rasterio; without it those tests are skipped, and the one that says what is missing runs.
"""
from __future__ import annotations

import builtins
import importlib.util
import json
import shutil
import warnings
import zipfile
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely
from shapely.geometry import MultiPolygon, Point, Polygon, box

from backend.component.renewables.siting import files, sphere
from backend.component.renewables.siting import raster as rasters
from backend.component.renewables.siting.plan import Plan, Series, compute, locate
from backend.component.renewables.siting.potential import Mapping, PotentialError, Source, places_of, read
from backend.component.renewables.siting.share import Sharing

needs_rasterio = pytest.mark.skipif(importlib.util.find_spec("rasterio") is None, reason="rasterio is not installed")

#: Two buses whose border is the meridian 127.5: an area from 127.4 to 127.8 gives 1/4 to the west one.
MODEL: dict[str, Any] = {"buses": [{"name": "west", "x": 127.0, "y": 37.0}, {"name": "east", "x": 128.0, "y": 37.0}]}
AREAS = gpd.GeoDataFrame({"title": ["border", "west", "east"], "carrier": ["solar", "wind", "solar"], "mw": [100.0, 40.0, 7.5]},
                         geometry=[box(127.4, 36.9, 127.8, 37.1), box(126.9, 36.9, 127.1, 37.0), box(128.0, 37.0, 128.2, 37.2)], crs=4326)
MAPPING = {"carrier": "carrier", "mw": "mw", "name": "title"}


def plan(**parts: Any) -> Plan:
    return Plan.model_validate({"sharing": {"method": "nearest"}, "availability": {"missing": "flat", "flat": {"solar": 0.2, "wind": 0.3}}, **parts})


def keep(folder: Path, *names: str) -> tuple[Path, list[str]]:
    """Files as an upload keeps them."""
    into = folder / "kept"
    shutil.rmtree(into, ignore_errors=True)
    into.mkdir()
    out: list[str] = []
    for n in names:
        shutil.copy(folder / n, into / n)
        out += files.unpack(into, n) if n.endswith(".zip") else [n]
    return into, out


def by_bus(source: Source, how: Plan, model: dict[str, Any] = MODEL) -> tuple[dict[str, float], float]:
    """MW attached at each bus, and MW left out; together they are what was given."""
    found = locate(source, model, how)
    out = compute(found, Series(), model, how)
    got: dict[str, float] = {}
    for p in out.pieces:
        got[p.bus] = got.get(p.bus, 0.0) + p.mw
    left = sum(x["mw"] for x in out.left)
    assert sum(got.values()) + left == pytest.approx(sum(p.mw for p in found.places), rel=1e-9)
    return got, left


def zipped(folder: Path, name: str, *members: Path) -> str:
    with zipfile.ZipFile(folder / name, "w") as z:
        for m in members:
            for f in sorted(m.rglob("*")) if m.is_dir() else [m]:
                z.write(f, f.relative_to(folder))
    return name


def write(folder: Path, frame: gpd.GeoDataFrame, kind: str) -> list[str]:
    """The map as one kind of file; returns what a user would choose."""
    driver = {"geojson": "GeoJSON", "json": "GeoJSON", "geojsonl": "GeoJSONSeq", "gpkg": "GPKG", "kml": "LIBKML", "kmz": "LIBKML", "fgb": "FlatGeobuf", "gml": "GML", "gdb.zip": "OpenFileGDB"}.get(kind)
    if kind in ("shp", "shp.zip"):
        frame.to_file(folder / "a.shp")
        parts = sorted(folder.glob("a.*"))
        return [zipped(folder, "b.zip", *parts)] if kind == "shp.zip" else [p.name for p in parts]
    if kind == "parquet":
        frame.to_parquet(folder / "a.parquet")
    elif kind == "topojson":
        arcs, shapes = [], []
        for i, r in enumerate(frame.itertuples()):
            arcs.append([list(c) for c in r.geometry.exterior.coords])
            shapes.append({"type": "Polygon", "arcs": [[i]], "properties": {"title": r.title, "carrier": r.carrier, "mw": r.mw}})
        (folder / "a.topojson").write_text(json.dumps({"type": "Topology", "arcs": arcs, "objects": {"a": {"type": "GeometryCollection", "geometries": shapes}}}))
    elif kind == "gdb.zip":
        frame.to_file(folder / "a.gdb", driver=driver, layer="a")
        return [zipped(folder, "b.zip", folder / "a.gdb")]
    else:
        frame.to_file(folder / f"a.{kind}", driver=driver)
    return [f"a.{kind}"]


KINDS = ["geojson", "json", "geojsonl", "topojson", "gpkg", "shp", "shp.zip", "kml", "kmz", "fgb", "gml", "parquet", "gdb.zip"]


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_of_map_gives_the_same_mw(tmp_path: Path, kind: str) -> None:
    source = read(*keep(tmp_path, *write(tmp_path, AREAS, kind)), crs="EPSG:4326")  # needed for TopoJSON only
    got, left = by_bus(source, plan(mapping=MAPPING))
    assert got == pytest.approx({"west": 25 + 40, "east": 75 + 7.5}, rel=1e-6) and left == 0


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "topojson"])
def test_points_in_every_kind_of_map(tmp_path: Path, kind: str) -> None:
    points = AREAS.set_geometry([Point(127.1, 37), Point(127.2, 36.5), Point(127.9, 37)], crs=4326)
    got, _ = by_bus(read(*keep(tmp_path, *write(tmp_path, points, kind))), plan(mapping=MAPPING))
    assert got == pytest.approx({"west": 140, "east": 7.5})


@pytest.mark.parametrize("epsg", [4326, 4737, 5179, 5186, 32652, 3857, 6933])
@pytest.mark.parametrize("kind", ["gpkg", "shp", "gml", "parquet"])
def test_any_stated_coordinate_system(tmp_path: Path, epsg: int, kind: str) -> None:
    source = read(*keep(tmp_path, *write(tmp_path, AREAS.to_crs(epsg), kind)))
    assert source.crs == f"EPSG:{epsg}"
    assert by_bus(source, plan(mapping=MAPPING))[0] == pytest.approx({"west": 65, "east": 82.5}, rel=1e-4)


@pytest.mark.parametrize("kind", ["shp", "gpkg", "parquet"])
def test_a_map_without_a_coordinate_system_asks_for_it(tmp_path: Path, kind: str) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        names = write(tmp_path, AREAS.to_crs(5179).set_crs(None, allow_override=True), kind)
    kept = keep(tmp_path, *names)
    with pytest.raises(PotentialError, match="states no coordinate system"):
        places_of(read(*kept), Mapping(**MAPPING))
    assert by_bus(read(*kept, crs="EPSG:5179"), plan(mapping={**MAPPING, "crs": "EPSG:5179"}))[0] == pytest.approx({"west": 65, "east": 82.5}, rel=1e-4)
    with pytest.raises(PotentialError, match="is no coordinate system"):
        read(*kept, crs="nowhere")


def test_layers_and_files_beside_a_map(tmp_path: Path) -> None:
    AREAS.to_file(tmp_path / "a.gpkg", layer="now")
    AREAS.iloc[:1].to_file(tmp_path / "a.gpkg", layer="later")
    AREAS.iloc[1:].to_file(tmp_path / "now.geojson", driver="GeoJSON")
    (tmp_path / "readme.txt").write_text("a text, no table")
    kept = keep(tmp_path, zipped(tmp_path, "b.zip", tmp_path / "a.gpkg", tmp_path / "now.geojson", tmp_path / "readme.txt"))
    seen = read(*kept)
    assert seen.layers == ["now", "later", "now.geojson:now"] and not seen.columns
    with pytest.raises(PotentialError, match=r"has 3 layers. Choose one"):
        places_of(seen, Mapping())
    assert [len(read(*kept, layer=x).table) for x in seen.layers] == [3, 1, 2]
    with pytest.raises(PotentialError, match="There is no layer 'x'"):
        read(*kept, layer="x")


@pytest.mark.parametrize(("name", "data", "why"), [
    ("a.shp", b"x", "without its .dbf and .shx"), ("a.dbf", b"x", "belong to a map that is not among the files"), ("a.pdf", b"x", "nothing in it is read"),
    ("a.gpkg", b"no map", "cannot be read"), ("a.kml", b"<kml", "cannot be read"), ("a.zip", b"no zip", "cannot be unpacked"), ("a.parquet", b"PAR1", "cannot be read")])
def test_what_cannot_be_read_says_why(tmp_path: Path, name: str, data: bytes, why: str) -> None:
    (tmp_path / name).write_bytes(data)
    with pytest.raises(PotentialError, match=why):
        read(*keep(tmp_path, name))


def test_a_zip_stays_in_its_folder(tmp_path: Path) -> None:
    into = tmp_path / "in" / "here"
    into.mkdir(parents=True)
    with zipfile.ZipFile(into / "b.zip", "w") as z:
        z.writestr("../../out.geojson", "{}")
    files.unpack(into, "b.zip")
    assert not (tmp_path / "out.geojson").exists() and (into / "out.geojson").exists()


# ── shapes ─────────────────────────────────────────────────────────────────────


def shapes(*areas: Any, crs: Any = 4326) -> Source:
    frame = gpd.GeoDataFrame({"mw": [100.0] * len(areas)}, geometry=list(areas), crs=crs).to_crs(4326)
    return Source(pd.DataFrame(frame.drop(columns="geometry")), np.asarray(frame.geometry), ["a"], "a", "EPSG:4326")


SOLAR = plan(mapping={"mw": "mw", "carrierValue": "solar"})
PACIFIC: dict[str, Any] = {"buses": [{"name": "west", "x": 179.0, "y": 0.0}, {"name": "east", "x": -179.0, "y": 0.0}]}


@pytest.mark.parametrize("area", [
    box(179.5, -1, 181.5, 1), box(-180.5, -1, -178.5, 1), MultiPolygon([box(179.5, -1, 180, 1), box(-180, -1, -178.5, 1)]),
    Polygon([(179.5, -1), (-178.5, -1), (-178.5, 1), (179.5, 1)])], ids=["to 181.5", "from -180.5", "in two parts", "corners that jump"])
def test_an_area_across_180_degrees(area: Any) -> None:
    assert by_bus(shapes(area), SOLAR, PACIFIC)[0] == pytest.approx({"west": 25, "east": 75}, rel=1e-6)


def test_holes_overlaps_and_broken_outlines() -> None:
    # 0.4 wide, 1/4 west of the border; a hole of 0.1 west of it leaves 0 there in that strip.
    hole = Polygon(box(127.4, 36.9, 127.8, 37.1).exterior, [box(127.4001, 36.9001, 127.4999, 37.0999).exterior])
    got, _ = by_bus(shapes(hole), SOLAR)
    assert got["west"] < 0.2 and got["west"] + got["east"] == pytest.approx(100)
    # Overlapping areas are each the user's own MW: nothing is merged or taken twice.
    assert by_bus(shapes(box(127.4, 36.9, 127.8, 37.1), box(127.4, 36.9, 127.8, 37.1)), SOLAR)[0] == pytest.approx({"west": 50, "east": 150}, rel=1e-6)
    bow = Polygon([(127.3, 36.9), (127.7, 37.1), (127.7, 36.9), (127.3, 37.1)])
    found = places_of(shapes(bow, Polygon(), Polygon([(127, 37), (127.1, 37), (127.2, 37)])), Mapping(mw="mw", carrierValue="solar"))
    assert len(found.places) == 1 and "repaired" in found.notes[0]
    assert [p["reason"] for p in found.problems] == ["it has no geometry", "the area has no surface"]
    assert by_bus(shapes(bow), SOLAR)[0] == pytest.approx({"west": 50, "east": 50}, rel=1e-3)


# ── rasters ────────────────────────────────────────────────────────────────────


def raster(folder: Path, values: Any, name: str = "a.tif", transform: Any = None, crs: Any = 4326, **more: Any) -> str:
    """Write a raster; by default 0.1 degree cells from 127.0, 37.1 on: columns 0-4 belong to the west bus, 5-9 to the east one."""
    import rasterio
    import rasterio.shutil
    from rasterio.transform import from_origin

    a = np.atleast_3d(np.asarray(values, more.pop("dtype", "float64")))
    a = a.transpose(2, 0, 1) if np.ndim(values) == 2 else np.asarray(values, a.dtype)
    scales, names = more.pop("scale", None), more.pop("names", None)
    driver = {"tif": "GTiff", "asc": "AAIGrid", "nc": "netCDF", "img": "HFA"}[name.rsplit(".", 1)[1]]
    target = dict(width=a.shape[2], height=a.shape[1], count=a.shape[0], dtype=a.dtype, transform=transform or from_origin(127.0, 37.1, 0.1, 0.1), crs=crs)
    if driver in ("AAIGrid", "netCDF"):  # written as a copy
        with rasterio.MemoryFile() as m:
            with m.open(driver="GTiff", **target, **more) as out:
                out.write(a)
            with m.open() as data:
                rasterio.shutil.copy(data, folder / name, driver=driver)
        return name
    with rasterio.open(folder / name, "w", driver=more.pop("driver", driver), **target, **more) as out:
        out.write(a)
        if scales:
            out.scales, out.offsets = [scales[0]] * a.shape[0], [scales[1]] * a.shape[0]
        for i, d in enumerate(names or [], 1):
            out.set_band_description(i, d)
    return name


def cells(**more: Any) -> Plan:
    return plan(mapping={"carrierValue": "solar", **more.pop("mapping", {})}, raster={"holds": "mw", **more.pop("raster", {})}, **more)


TEN = np.arange(1.0, 21.0).reshape(2, 10)  # 210 MW; columns 0-4: 15 + 65 = 80, columns 5-9: 40 + 90 = 130


@needs_rasterio
@pytest.mark.parametrize(("name", "more"), [
    ("a.tif", {}), ("a.tif", {"tiled": True, "blockxsize": 16, "blockysize": 16, "compress": "deflate"}), ("a.tif", {"driver": "COG"}), ("a.tif", {"dtype": "uint8"}),
    ("a.asc", {}), ("a.nc", {}), ("a.img", {})], ids=["tif", "tiled", "cog", "bytes", "asc", "nc", "img"])
def test_every_kind_of_raster_gives_the_same_mw(tmp_path: Path, name: str, more: dict[str, Any]) -> None:
    source = read(*keep(tmp_path, raster(tmp_path, TEN, name, **more), *(p.name for p in tmp_path.glob("a.prj"))), crs="EPSG:4326")
    got, left = by_bus(source, cells())
    assert got == pytest.approx({"west": 80, "east": 130}, rel=1e-6) and left == 0


@needs_rasterio
def test_a_raster_and_a_map_of_the_same_potential_agree(tmp_path: Path) -> None:
    """A raster of 0.02 degree cells with odd borders against its cells as areas, among many buses and with a greatest distance."""
    from rasterio.transform import from_origin

    rng = np.random.default_rng(3)
    x = np.where(rng.random((24, 30)) < 0.3, 0, rng.uniform(0.1, 9, (24, 30)))
    model = {"buses": [{"name": f"b{i}", "x": a, "y": b} for i, (a, b) in enumerate(zip(rng.uniform(127, 127.6, 14), rng.uniform(36.5, 37, 14)))]}
    source = read(*keep(tmp_path, raster(tmp_path, x, transform=from_origin(127.0, 37.0, 0.02, 0.02))))
    rows, cols = np.nonzero(x)
    areas = gpd.GeoDataFrame({"mw": x[rows, cols]}, geometry=[box(127 + 0.02 * c, 37 - 0.02 * (r + 1), 127 + 0.02 * (c + 1), 37 - 0.02 * r) for r, c in zip(rows, cols)], crs=4326)
    as_map = Source(pd.DataFrame(areas.drop(columns="geometry")), np.asarray(areas.geometry), ["a"], "a", "EPSG:4326")
    for limit in (None, 7.0):
        near = {"method": "nearest", "maxDistanceKm": limit}
        got, left = by_bus(source, cells(sharing=near), model)
        want, out = by_bus(as_map, SOLAR.model_copy(update={"sharing": Sharing(**near)}), model)
        assert got == pytest.approx(want, rel=1e-4, abs=1e-3) and left == pytest.approx(out, rel=1e-3, abs=1e-3)
        assert left > 0 if limit else left == 0


@needs_rasterio
@pytest.mark.parametrize("limit", [None, 25.0])
def test_the_windows_do_not_change_the_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: float | None) -> None:
    source = read(*keep(tmp_path, raster(tmp_path, np.random.default_rng(1).random((37, 41)), transform=raster_transform(0.02))))
    seen = []
    for tile in (512, 16, 7):
        monkeypatch.setattr(rasters, "TILE", tile)
        rasters._shared.cache_clear()
        seen.append(by_bus(source, cells(sharing={"method": "nearest", "maxDistanceKm": limit})))
    for got, left in seen[1:]:
        assert got == pytest.approx(seen[0][0], rel=1e-9) and left == pytest.approx(seen[0][1], rel=1e-9, abs=1e-9)


@needs_rasterio
def test_the_two_ways_to_cut_the_circle_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fine cells on the circle are cut in small parts; the same cells divided like areas give the same."""
    source = read(*keep(tmp_path, raster(tmp_path, np.ones((60, 60)), transform=raster_transform(0.005))))
    how, one = cells(sharing={"method": "nearest", "maxDistanceKm": 9}), {"buses": [{"name": "A", "x": 127.15, "y": 36.95}]}
    fast = by_bus(source, how, one)
    monkeypatch.setattr(rasters, "PARTS", 0)
    rasters._shared.cache_clear()
    slow = by_bus(source, how, one)
    rasters._shared.cache_clear()
    assert 0 < fast[0]["A"] < 3600 and fast[0]["A"] == pytest.approx(slow[0]["A"], rel=1e-6)


def raster_transform(size: float) -> Any:
    from rasterio.transform import from_origin

    return from_origin(127.0, 37.1, size, size)


def band_km2(width: float, south: float, north: float) -> float:
    """Surface of the WGS84 ellipsoid between two parallels, by adding up rings; independent of the formula of the code."""
    a, e2 = 6378.137, 0.0066943799901413165
    phi = np.radians(np.linspace(south, north, 20001))
    mid = (phi[1:] + phi[:-1]) / 2
    w = 1 - e2 * np.sin(mid) ** 2
    return float((a * a * (1 - e2) * np.cos(mid) / w**2 * np.diff(phi)).sum() * np.radians(width))


@needs_rasterio
def test_what_a_cell_holds_and_its_true_surface(tmp_path: Path) -> None:
    ones = raster(tmp_path, np.full((2, 10), 0.5))
    source = read(*keep(tmp_path, ones))
    half = 0.5 * band_km2(0.5, 36.9, 37.1)
    for how, factor in (({"holds": "mw"}, 0.0), ({"holds": "mw_per_km2"}, 1.0), ({"holds": "share", "mwPerKm2": 40}, 40.0), ({"holds": "percent", "mwPerKm2": 40}, 0.4)):
        got, _ = by_bus(source, cells(raster=how))
        want = factor * half if factor else 5.0
        assert got == pytest.approx({"west": want, "east": want}, rel=1e-7), how
    # The surface shrinks to the north, which a square of degrees does not show.
    top, low = (rasters.surface_km2(np.array([[0.0, 1, 1, 0]]), np.array([[y + 1, y + 1, y, y]], float), True)[0] for y in (60, 0))
    assert top / low == pytest.approx(band_km2(1, 60, 61) / band_km2(1, 0, 1), rel=1e-7) and top / low < 0.52


@needs_rasterio
@pytest.mark.parametrize("epsg", [5179, 32652, 6933, 3857])
def test_a_raster_in_metres(tmp_path: Path, epsg: int) -> None:
    """The same 20 MW/km2 square in another coordinate system: the surface is that on the ellipsoid, not that of the plane (Mercator's is 1.6 times as large here)."""
    from pyproj import Geod, Transformer
    from rasterio.transform import from_origin

    x, y = Transformer.from_crs(4326, epsg, always_xy=True).transform(127.0, 37.1)
    transform = from_origin(x, y, 900, 700)
    source = read(*keep(tmp_path, raster(tmp_path, np.full((20, 30), 20.0), transform=transform, crs=epsg)))
    t = np.linspace(0, 1, 200)
    ring = np.concatenate([np.c_[t * 30, 0 * t], np.c_[0 * t + 30, t * 20], np.c_[30 - t * 30, 0 * t + 20], np.c_[0 * t, 20 - t * 20]])
    lon, lat = Transformer.from_crs(epsg, 4326, always_xy=True).transform(x + 900 * ring[:, 0], y - 700 * ring[:, 1])
    want = 20 * abs(Geod(ellps="WGS84").polygon_area_perimeter(lon, lat)[0]) / 1e6
    assert sum(by_bus(source, cells(raster={"holds": "mw_per_km2"}))[0].values()) == pytest.approx(want, rel=1e-5)


@needs_rasterio
def test_turned_and_oblong_cells(tmp_path: Path) -> None:
    from affine import Affine

    turned = Affine.translation(127.5, 37.0) * Affine.rotation(30) * Affine.scale(0.04, -0.02) * Affine.translation(-5, -5)
    source = read(*keep(tmp_path, raster(tmp_path, np.ones((10, 10)), transform=turned)))
    got, _ = by_bus(source, cells())
    assert got == pytest.approx({"west": 50, "east": 50}, rel=1e-3)  # turned about a point of the border: half on each side
    square = Polygon([turned * p for p in ((0, 0), (10, 0), (10, 10), (0, 10))])
    whole = sum(by_bus(source, cells(raster={"holds": "mw_per_km2"}))[0].values())
    from pyproj import Geod
    assert whole == pytest.approx(abs(Geod(ellps="WGS84").geometry_area_perimeter(shapely.segmentize(square, 0.01))[0]) / 1e6, rel=1e-4)


@needs_rasterio
def test_a_raster_with_longitudes_to_360(tmp_path: Path) -> None:
    from rasterio.transform import from_origin

    source = read(*keep(tmp_path, raster(tmp_path, np.ones((2, 8)), transform=from_origin(179.5, 0.5, 0.25, 0.5))))
    assert by_bus(source, cells(), PACIFIC)[0] == pytest.approx({"west": 4, "east": 12})


@needs_rasterio
def test_empty_zero_and_wrong_cells(tmp_path: Path) -> None:
    x = np.array([[5, 0, -9999, 7, -3, np.nan, 2, 1, 1, 1.0]])
    found = locate(read(*keep(tmp_path, raster(tmp_path, x, nodata=-9999))), MODEL, cells())
    assert sum(p.mw for p in found.places) == 17 and found.cells == 6
    assert "6 hold capacity, 1 are 0 and 2 are empty" in found.notes[0]
    assert [(p["name"], p["reason"][:21]) for p in found.problems] == [("1 cell(s)", "the value is below 0.")]
    bare = read(*keep(tmp_path, raster(tmp_path, x)))
    assert locate(bare, MODEL, cells()).problems[0]["name"] == "2 cell(s)"
    assert locate(bare, MODEL, cells(raster={"nodata": -9999})).problems[0]["name"] == "1 cell(s)"
    percent = read(*keep(tmp_path, raster(tmp_path, [[0.4, 60.0]])))
    assert "percent?" in locate(percent, MODEL, cells(raster={"holds": "share", "mwPerKm2": 1})).problems[0]["reason"]
    nothing = compute(locate(read(*keep(tmp_path, raster(tmp_path, np.zeros((3, 3))))), MODEL, cells()), Series(), MODEL, cells())
    assert not nothing.pieces and not nothing.places


@needs_rasterio
def test_scale_and_bands(tmp_path: Path) -> None:
    two = np.stack([TEN, TEN * 2]).astype("int16")
    source = read(*keep(tmp_path, raster(tmp_path, two, dtype="int16", scale=(0.5, 1.0), names=["now", "later"])))
    assert source.raster is not None and source.raster.bands == ("now", "later")
    with pytest.raises(PotentialError, match="State the band with the potential: the raster has 2"):
        locate(source, MODEL, cells())
    assert by_bus(source, cells(raster={"band": 1}))[0] == pytest.approx({"west": 80 / 2 + 10, "east": 130 / 2 + 10})
    assert by_bus(source, cells(raster={"band": 2}))[0] == pytest.approx({"west": 80 + 10, "east": 130 + 10})
    with pytest.raises(PotentialError, match="has 2 band"):
        locate(source, MODEL, cells(raster={"band": 3}))


@needs_rasterio
def test_variables_of_a_netcdf_file(tmp_path: Path) -> None:
    xr = pytest.importorskip("xarray")
    lat, lon = 37.05 - 0.1 * np.arange(2), 127.05 + 0.1 * np.arange(10)
    xr.Dataset({"solar": (("lat", "lon"), TEN), "cf": (("lat", "lon"), TEN / 100)}, {"lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"})}).to_netcdf(tmp_path / "a.nc")
    kept = keep(tmp_path, "a.nc")
    assert read(*kept).layers == ["solar", "cf"]
    source = read(*kept, layer="solar", crs="EPSG:4326")
    assert by_bus(source, cells())[0] == pytest.approx({"west": 80, "east": 130})
    out = compute(locate(source, MODEL, cells(raster={"second": "availability", "secondLayer": "cf"}, cut={"sizeMw": {"solar": 30}})), Series(), MODEL, cells(cut={"sizeMw": {"solar": 30}}))
    best = next(p for p in out.pieces if p.bus == "east" and p.number == 1)
    assert best.mean("availability") == pytest.approx((20 * 0.20 + 10 * 0.19) / 30)


@needs_rasterio
@pytest.mark.parametrize("other", ["same grid", "finer, other system", "coarser"])
def test_a_second_raster_orders_the_pieces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other: str) -> None:
    from rasterio.transform import from_origin

    raster(tmp_path, np.full((2, 10), 10.0))
    # West bus: columns 0-1 have 0.10, columns 2-4 0.30. East bus: 0.20.
    line = np.array([10, 10, 30, 30, 30, 20, 20, 20, 20, 20.0])
    if other == "same grid":
        raster(tmp_path, np.tile(line, (2, 1)), "cf.tif")
    elif other == "coarser":
        raster(tmp_path, np.tile(line, (1, 1)), "cf.tif", transform=from_origin(127, 37.2, 0.1, 0.5))
    else:
        monkeypatch.setattr(rasters, "WINDOW", 500)  # and read in parts
        from pyproj import Transformer
        to, back = Transformer.from_crs(4326, 5179, always_xy=True), Transformer.from_crs(5179, 4326, always_xy=True)
        x0, y0 = to.transform(126.95, 37.2)
        lon = back.transform(*np.meshgrid(x0 + 500 + 1000 * np.arange(110), y0 - 500 - 1000 * np.arange(45)))[0]
        raster(tmp_path, line[np.clip(((lon - 127) / 0.1).astype(int), 0, 9)], "cf.tif", transform=from_origin(x0, y0, 1000, 1000), crs=5179)
    source = read(*keep(tmp_path, "a.tif", "cf.tif"), layer="a")
    how = cells(raster={"second": "availability_percent", "secondLayer": "cf"}, cut={"sizeMw": {"solar": 60}})
    out = compute(locate(source, MODEL, how), Series(), MODEL, how)
    assert [(p.bus, p.mw, round(p.mean("availability"), 6)) for p in out.pieces] == [("west", pytest.approx(60), 0.3), ("west", pytest.approx(40), 0.1), ("east", pytest.approx(60), 0.2), ("east", pytest.approx(40), 0.2)]


@needs_rasterio
def test_classes_from_a_second_band(tmp_path: Path) -> None:
    klass = np.tile([1, 2, 3, 3, 3, 1, 1, 1, 1, 1.0], (2, 1))
    source = read(*keep(tmp_path, raster(tmp_path, np.stack([np.full((2, 10), 10.0), klass]))))
    how = {"raster": {"band": 1, "second": "class", "secondBand": 2}}
    for best, order in (("lowest", ["1", "2", "3"]), ("highest", ["3", "2", "1"])):
        this = cells(**how, cut={"byClass": True, "bestClass": best})
        assert [(p.klass, p.mw) for p in compute(locate(source, MODEL, this), Series(), MODEL, this).pieces if p.bus == "west"] == [(k, {"1": 20, "2": 20, "3": 60}[k]) for k in sorted(order)]
        this = cells(**how, cut={"sizeMw": {"solar": 20}, "bestClass": best})
        assert [p.holds[0][0].klass for p in compute(locate(source, MODEL, this), Series(), MODEL, this).pieces if p.bus == "west"] == ([*order[:2], "3", "3", "3"] if best == "lowest" else ["3", "3", "3", "2", "1"])
    with pytest.raises(PotentialError, match="must be whole numbers"):
        locate(read(*keep(tmp_path, raster(tmp_path, np.stack([klass, klass + 0.5])))), MODEL, cells(**how))


@needs_rasterio
def test_what_a_raster_still_needs(tmp_path: Path) -> None:
    source = read(*keep(tmp_path, raster(tmp_path, TEN)))
    with pytest.raises(PotentialError, match="the carrier of the raster, what a cell holds"):
        locate(source, MODEL, plan())
    with pytest.raises(PotentialError, match="MW per km2 of usable surface"):
        locate(source, MODEL, cells(raster={"holds": "share"}))
    for sharing, why in (({}, "a raster by nearest bus"), ({"method": "region", "within": "equal", "regionColumn": "name"}, "Its cells have no region")):
        out = compute(locate(source, MODEL, cells(sharing=sharing)), Series(), MODEL, cells(sharing=sharing))
        assert why in " ".join(out.missing) and sum(x["mw"] for x in out.left) == 210
    bare = keep(tmp_path, raster(tmp_path, TEN, crs=None))
    with pytest.raises(PotentialError, match="states no coordinate system"):
        locate(read(*bare), MODEL, cells())
    assert by_bus(read(*bare, crs="EPSG:4326"), cells())[0] == pytest.approx({"west": 80, "east": 130})


@needs_rasterio
def test_the_same_raster_in_another_file_is_the_same_potential(tmp_path: Path) -> None:
    one = locate(read(*keep(tmp_path, raster(tmp_path, TEN))), MODEL, cells())
    two = locate(read(*keep(tmp_path, raster(tmp_path, TEN, "b.img"))), {"buses": MODEL["buses"][:1]}, cells())
    assert one.fingerprint() == two.fingerprint() != locate(read(*keep(tmp_path, raster(tmp_path, TEN + 1))), MODEL, cells()).fingerprint()


def test_without_rasterio_only_rasters_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = builtins.__import__

    def none(name: str, *args: Any, **kw: Any) -> Any:
        if name.split(".")[0] == "rasterio":
            raise ImportError("No module named 'rasterio'")
        return real(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", none)
    (tmp_path / "a.tif").write_bytes(b"II*\0")
    with pytest.raises(PotentialError, match=r"needs the Python package rasterio.*pip install rasterio=="):
        read(tmp_path, ["a.tif"])
    AREAS.to_file(tmp_path / "a.gpkg")
    assert len(read(tmp_path, ["a.gpkg"]).table) == 3


def test_a_cell_is_divided_like_an_area() -> None:
    """Random cells against random half-spaces: the part above the line equals the clipped polygon."""
    rng = np.random.default_rng(5)
    corner = np.array([[0, 0], [1, 0], [1, 1], [0, 1.0]])
    line = np.column_stack([rng.normal(size=(300, 2)), rng.normal(size=300) * 0.8])
    got = rasters._above((corner @ line[:, :2].T + line[:, 2]).T)
    want = [sphere.clip(box(0, 0, 1, 1), [(c, a, b)]).area for a, b, c in line]
    np.testing.assert_allclose(got, want, atol=1e-9)



@needs_rasterio
@pytest.mark.parametrize("ending", [".tif", ".asc", ".nc", ".img"])
def test_a_raster_with_letters_outside_the_code_page_in_its_name(tmp_path: Path, ending: str) -> None:
    """The library for NetCDF cannot open such a name on Windows by itself."""
    folder = tmp_path / "\ud55c\uae00"
    folder.mkdir()
    name = "\ud0dc\uc591" + ending
    shutil.copy(tmp_path / raster(tmp_path, TEN, "a" + ending), folder / name)
    source = read(folder, [name], crs="EPSG:4326")
    assert by_bus(source, cells())[0] == pytest.approx({"west": 80, "east": 130}, rel=1e-6)
