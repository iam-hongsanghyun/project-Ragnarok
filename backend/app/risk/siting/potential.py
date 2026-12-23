"""A renewable potential from the user's file: the table or the areas in it, which column means what, and the places that can be used.

Ragnarok makes no potential itself. Every row of the file becomes a :class:`Place` or a problem that names the row and the reason.
"""
from __future__ import annotations

import hashlib
import math
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import shapely
from pydantic import BaseModel, Field

from ..screening import datasets as ds
from . import sphere

TABLES = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls")
MAPS = (".geojson", ".json", ".gpkg", ".zip")
#: What a column can mean, with the names it often has. Only a proposal: the user sees it and can change it.
ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "site", "site_name", "id", "site_id", "location", "fid"),
    "lat": ("lat", "latitude", "y"),
    "lon": ("lon", "lng", "long", "longitude", "x"),
    "carrier": ("carrier", "technology", "tech", "fuel", "type"),
    "mw": ("mw", "potential_mw", "capacity_mw", "max_mw", "p_nom_max", "potential", "capacity"),
    "availability": ("availability", "capacity_factor", "cf", "mean_cf", "p_max_pu"),
    "class": ("class", "grade", "resource_class", "bin"),
    "cost": ("cost", "overnight_cost", "capex"),
    "built": ("built_mw", "built", "existing_mw", "installed_mw"),
    "region": ("region", "zone", "province", "area_name"),
}


class PotentialError(ValueError):
    """The file, the columns or a setting cannot be used; the text says why."""


class Mapping(BaseModel):
    """Which column of the file holds what. Blank = the file has no such column."""

    model_config = {"populate_by_name": True, "extra": "forbid"}

    layer: str = Field("", description="Layer of a GeoPackage or a zip with several files. Blank = the only one.")
    crs: str = Field("", description="Coordinate system of a file that states none, such as EPSG:5179.")
    name: str = ""
    lat: str = Field("", description="Latitude, WGS84 degrees (points in a table).")
    lon: str = Field("", description="Longitude, WGS84 degrees (points in a table).")
    carrier: str = Field("", description="Column with the carrier.")
    carrierValue: str = Field("", description="One carrier for the whole file, where no column has it.")
    mw: str = Field("", description="Column with the greatest capacity (MW).")
    availability: str = Field("", description="Column with the mean availability (0-1), used flat where a place has no hourly series.")
    klass: str = Field("", alias="class", description="Column with the class, for plants by class.")
    cost: str = Field("", description="Column with the overnight cost (currency/MW).")
    built: str = Field("", description="Column with the capacity already built (MW).")
    region: str = ""

    def columns(self) -> dict[str, str]:
        """Meaning -> column, for those that are stated."""
        given = {k: getattr(self, "klass" if k == "class" else k) for k in ALIASES}
        return {k: v for k, v in given.items() if v}


@dataclass(frozen=True)
class Source:
    """What a file holds: a table, with outlines (WGS84) where it is a map."""

    table: pd.DataFrame
    shapes: np.ndarray | None
    layers: list[str]
    layer: str = ""
    crs: str = ""

    @property
    def columns(self) -> list[str]:
        return [str(c) for c in self.table.columns]


@dataclass(frozen=True)
class Place:
    """One usable row: a point, or an area (``shape``) with its centre."""

    row: int
    name: str
    carrier: str
    mw: float
    lat: float
    lon: float
    shape: Any = None
    built: float = 0.0
    availability: float | None = None
    klass: str = ""
    cost: float | None = None
    region: str = ""


@dataclass
class Places:
    """The usable places, the rows that are not, and what was changed to make a row usable."""

    places: list[Place] = field(default_factory=list)
    problems: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _zip_layers(path: Path) -> dict[str, str]:
    """Layer -> address of each map in a zip."""
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if not n.startswith("__MACOSX")]
    except zipfile.BadZipFile as exc:
        raise PotentialError("The zip cannot be opened.") from exc
    maps = [n for n in names if Path(n).suffix.lower() in (".shp", ".geojson", ".gpkg")]
    if not maps:
        raise PotentialError("The zip has no shapefile (.shp), GeoJSON or GeoPackage in it.")
    return {(Path(n).stem if len({Path(m).stem for m in maps}) == len(maps) else n): f"/vsizip/{path.as_posix()}/{n}" for n in maps}


def read(path: Path, filename: str, layer: str = "", crs: str = "") -> Source:
    """The table or the map in a file.

    Args:
        path: Where the file is.
        filename: Its own name; the ending says what it is.
        layer: Layer to read; needed when there are several.
        crs: Coordinate system, only used where the file states none.

    Raises:
        PotentialError: the file cannot be read, or it has several layers and none is chosen (the text names them).
    """
    ending = Path(filename).suffix.lower()
    if ending in TABLES:
        try:
            return Source(ds.read_table(path.read_bytes(), filename), None, [])
        except ds.DatasetError as exc:
            raise PotentialError(str(exc)) from exc
    if ending not in MAPS:
        raise PotentialError(f"{filename}: {ending or 'no ending'} is not read. Use .csv, .xlsx, .geojson, .gpkg or a zipped shapefile.")
    import geopandas
    import pyogrio

    try:
        found: dict[str, Any] = _zip_layers(path) if ending == ".zip" else {str(x[0]): path for x in pyogrio.list_layers(path)}
        layers = list(found)
        if layer and layer not in layers:
            raise PotentialError(f"{filename} has no layer {layer!r}; it has {', '.join(layers)}.")
        chosen = layer or (layers[0] if len(layers) == 1 else "")
        if not chosen:
            return Source(pd.DataFrame(), None, layers)
        frame = geopandas.read_file(found[chosen], **({} if ending == ".zip" else {"layer": chosen}))
    except PotentialError:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever GDAL says is the reason
        raise PotentialError(f"{filename} cannot be read: {exc}") from exc
    if "geometry" not in frame:
        raise PotentialError(f"{filename}: layer {chosen} has no geometry.")
    stated = frame.crs
    if stated is None:
        if not crs:
            return Source(pd.DataFrame(frame.drop(columns="geometry")), np.asarray(frame.geometry), layers, chosen, "")
        try:
            frame = frame.set_crs(crs)
        except Exception as exc:  # noqa: BLE001
            raise PotentialError(f"{crs!r} is no coordinate system. Write it like EPSG:4326.") from exc
        stated = frame.crs
    frame = frame.to_crs(4326)
    return Source(pd.DataFrame(frame.drop(columns="geometry")), np.asarray(frame.geometry), layers, chosen, stated.to_string())


def propose(columns: list[str]) -> dict[str, str]:
    """Meaning -> column, by name. A proposal for the user, never applied unseen."""
    lower = {c.lower().strip().replace(" ", "_"): c for c in reversed(columns)}
    out: dict[str, str] = {}
    for meaning, names in ALIASES.items():
        hit = next((lower[n] for n in names if n in lower and lower[n] not in out.values()), None)
        if hit:
            out[meaning] = hit
    return out


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NaT or str(v).strip() == "" or str(v).strip().lower() in ("nan", "<na>", "none")


class _Row(Exception):
    """Why a row cannot be used."""


def _number(rec: dict[str, Any], column: str, what: str, *, needed: bool = False) -> float | None:
    v = rec.get(column) if column else None
    if _blank(v):
        if needed:
            raise _Row(f"{what} is blank")
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise _Row(f"{what} is {v!r}, not a number") from None
    if not math.isfinite(x):
        raise _Row(f"{what} is not finite")
    return x


def _outline(shape: Any) -> tuple[Any, bool]:
    """``(area, repaired)`` of a map feature; a point stays a point."""
    if shape is None or shape.is_empty:
        raise _Row("it has no geometry")
    shape = shapely.force_2d(shape)
    if shape.geom_type == "MultiPoint" and len(shape.geoms) == 1:
        shape = shape.geoms[0]
    if not np.isfinite(shapely.get_coordinates(shape)).all():
        raise _Row("a coordinate is not finite")
    if shape.geom_type == "Point":
        return shape, False
    if shape.geom_type not in ("Polygon", "MultiPolygon", "GeometryCollection"):
        raise _Row(f"it is a {shape.geom_type}; a point or an area is needed")
    repaired = not shape.is_valid
    if repaired:
        shape = shapely.make_valid(shape)
    if shape.geom_type == "GeometryCollection":
        shape = shapely.union_all([g for g in shape.geoms if g.geom_type in ("Polygon", "MultiPolygon")])
    if shape.is_empty or shape.area <= 0:
        raise _Row("the area has no surface")
    return shape, repaired


def places_of(source: Source, mapping: Mapping) -> Places:
    """Every row of the file as a place, or as a problem with its reason.

    Rows are numbered as the user sees them: a table from 2 (1 is the header), the features of a map from 1.

    Raises:
        PotentialError: a column that is needed is not stated or is not in the file, or the file states no coordinate system.
    """
    if source.layers and not source.layer:
        raise PotentialError(f"The file has {len(source.layers)} layers. Choose one: {', '.join(source.layers)}.")
    columns = mapping.columns()
    if lost := [f"{v} (for {k})" for k, v in columns.items() if v not in source.columns]:
        raise PotentialError(f"The file has no column {', '.join(lost)}. It has {', '.join(source.columns)}.")
    points = source.shapes is None
    need = [n for n, ok in (("the column with the capacity (mw)", mapping.mw), ("the column with the carrier, or one carrier for the file", mapping.carrier or mapping.carrierValue),
                            ("the column with the latitude", not points or mapping.lat), ("the column with the longitude", not points or mapping.lon)) if not ok]
    if need:
        raise PotentialError(f"State {', '.join(need)}.")
    if not points and not source.crs:
        raise PotentialError("The file states no coordinate system. State it (crs), for example EPSG:4326.")
    out, repaired = Places(), 0
    get = columns.get
    for i, rec in enumerate(source.table.to_dict("records")):
        row = i + (2 if points else 1)
        name = "" if not mapping.name or _blank(rec.get(mapping.name)) else str(rec[mapping.name]).strip()
        try:
            carrier = mapping.carrierValue.strip() if not mapping.carrier or _blank(rec.get(mapping.carrier)) else str(rec[mapping.carrier]).strip()
            if not carrier:
                raise _Row("the carrier is blank")
            mw = _number(rec, mapping.mw, "the capacity", needed=True)
            if mw <= 0:
                raise _Row(f"the capacity is {mw:g} MW")
            shape = None
            if points:
                lat, lon = _number(rec, mapping.lat, "the latitude", needed=True), _number(rec, mapping.lon, "the longitude", needed=True)
            else:
                shape, mended = _outline(source.shapes[i])
                repaired += mended
                if shape.geom_type == "Point":
                    lat, lon, shape = shape.y, shape.x, None
                else:
                    x0, y0, x1, y1 = shape.bounds
                    if x0 < -180 or x1 > 180 or y0 < -90 or y1 > 90:
                        raise _Row("a corner is outside latitude -90..90, longitude -180..180")
                    try:
                        where = sphere.lat_lon(sphere.area(shape).centre())
                    except ValueError as exc:
                        raise _Row(str(exc)) from None
                    lat, lon = float(where[0]), float(where[1])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise _Row(f"latitude {lat:g}, longitude {lon:g} is no place in WGS84 degrees")
            availability, built = _number(rec, get("availability", ""), "the availability"), _number(rec, get("built", ""), "the capacity already built")
            cost = _number(rec, get("cost", ""), "the cost")
            if availability is not None and not 0 <= availability <= 1:
                raise _Row(f"the availability is {availability:g}; it must be 0 to 1" + (" (percent? divide by 100)" if 1 < availability <= 100 else ""))
            if (built or 0) < 0:
                raise _Row(f"the capacity already built is {built:g} MW")
            if (cost or 0) < 0:
                raise _Row(f"the cost is {cost:g}")
        except _Row as why:
            out.problems.append({"row": row, "name": name, "reason": str(why)})
            continue
        text = {k: "" if not get(k) or _blank(rec.get(get(k))) else str(rec[get(k)]).strip() for k in ("class", "region")}
        out.places.append(Place(row, name or f"row {row}", carrier, float(mw), float(lat), float(lon), shape, float(built or 0.0), availability, text["class"], cost, text["region"]))
    if repaired:
        out.notes.append(f"{repaired} area(s) had an outline that crosses itself and were repaired.")
    return out


def fingerprint(places: list[Place]) -> str:
    """The same for the same potential, whatever its file is called: carrier, MW and position of every place, in any order."""
    one = sorted(f"{p.carrier}|{p.mw:.6f}|" + (f"{p.lat:.6f}|{p.lon:.6f}" if p.shape is None else shapely.to_wkt(shapely.normalize(p.shape), rounding_precision=6)) for p in places)
    return hashlib.sha256("\n".join(one).encode()).hexdigest()[:16]
