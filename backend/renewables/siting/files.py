"""The maps in an uploaded set of files: which layers there are, and how each is opened.

A potential is kept as the files the user chose, in one folder. A zip is unpacked there. A layer is what can be read as one map: a layer of a GeoPackage, a shapefile, a variable
of a NetCDF file, a GeoTIFF with its bands.
"""
from __future__ import annotations

import sys
import warnings
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Endings of tables, of maps with outlines, and of rasters.
TABLES = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls")
PARQUET = (".parquet", ".geoparquet")
VECTORS = (".geojson", ".json", ".geojsonl", ".topojson", ".gpkg", ".shp", ".kml", ".kmz", ".fgb", ".gml", ".gdb", *PARQUET)
#: Rasters with the driver that opens them, so a file that points to other files or addresses (VRT) is not read under another ending.
RASTERS = {".tif": "GTiff", ".tiff": "GTiff", ".asc": "AAIGrid", ".nc": "netCDF", ".nc4": "netCDF", ".img": "HFA"}
#: Files that belong to one of the others and are no map alone.
SIDE = (".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx", ".qix", ".qpj", ".xsd", ".gfs", ".tfw", ".tifw", ".wld", ".aux", ".ovr", ".xml", ".msk")
READS = "a table (.csv, .xlsx), a map (.gpkg, .shp with its .dbf, .shx and .prj, .geojson, .kml, .kmz, .fgb, .gml, .parquet, .topojson), a raster (.tif, .asc, .nc, .img), or a zip with them"
RASTERIO = "rasterio==1.5.2"


class FileProblem(ValueError):
    """The files cannot be used; the text says why."""


@dataclass(frozen=True)
class Layer:
    """One map in the files: ``address`` is what the reader opens, ``inner`` the name of the layer in it."""

    name: str
    kind: str  # table, vector or raster
    file: str
    address: str
    inner: str = ""


def unpack(folder: Path, name: str) -> list[str]:
    """Unpack a zip in its folder and remove it; returns the files that were in it."""
    path = folder / name
    try:
        with zipfile.ZipFile(path) as z:
            members = [m for m in z.infolist() if not m.is_dir() and not m.filename.startswith("__MACOSX")]
            made = [Path(z.extract(m, folder)).relative_to(folder).as_posix() for m in members]
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise FileProblem(f"{name} cannot be unpacked: {exc}") from exc
    if name not in made:
        path.unlink()
    return made


def _with_folders(names: list[str]) -> list[str]:
    """The names, with a file geodatabase (a folder ``x.gdb``) as one."""
    out = []
    for n in names:
        folder = next((p for p in reversed(Path(n).parents) if p.suffix.lower() == ".gdb"), None)
        out.append(folder.as_posix() if folder else n)
    return list(dict.fromkeys(out))


def rasterio() -> Any:
    """The package that reads rasters. Raises :class:`FileProblem` where it is not installed; everything else works without it."""
    try:
        import rasterio as package
    except ImportError as exc:
        raise FileProblem(f"A raster needs the Python package rasterio, which this installation does not have ({exc}). Install it with: pip install {RASTERIO}") from exc
    return package


def _plain(path: Path) -> str:
    """The address of a NetCDF file. Its library cannot open a name with letters outside the code page of Windows, so such a file is opened by its short name."""
    address = str(path)
    if sys.platform != "win32" or address.isascii() or RASTERS.get(path.suffix.lower()) != "netCDF":
        return address
    import ctypes

    short = ctypes.create_unicode_buffer(32768)  # the longest path of Windows
    return short.value if ctypes.windll.kernel32.GetShortPathNameW(address, short, len(short)) else address


@contextmanager
def opened(address: str) -> Iterator[Any]:
    """A raster, open for reading in windows."""
    package = rasterio()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", package.errors.NotGeoreferencedWarning)
        try:
            ending = Path(address).suffix.lower()
            data = package.open(address, driver=RASTERS.get(ending, "netCDF"))
        except package.errors.RasterioError as exc:
            rename = "" if address.isascii() or RASTERS.get(ending, "netCDF") != "netCDF" else " A NetCDF file needs a name and a folder with plain letters (a-z): rename it."
            raise FileProblem(f"The raster cannot be read: {exc}.{rename}") from exc
        with data:
            yield data


def _raster_layers(file: str, path: Path) -> list[tuple[str, str]]:
    """``(name, address)`` of the variables of a raster file, or of the file itself."""
    path = Path(_plain(path))
    with opened(str(path)) as data:
        inner = [s for s in data.subdatasets]
        if not inner or data.count:
            return [(Path(file).stem, str(path))]
    found = []
    for address in inner:
        with opened(address) as data:
            if data.transform.is_identity and data.width * data.height == 1:
                continue
        found.append((address.rsplit(":", 1)[-1].strip('"/'), address))
    return found


def layers(folder: Path, names: list[str]) -> list[Layer]:
    """Every map in the files, in the order of the files.

    Raises:
        FileProblem: nothing in them is read, a part is missing, or a file is broken.
    """
    out: list[Layer] = []
    taken: set[str] = set()
    names = _with_folders(names)
    for file in names:
        path, ending = folder / file, Path(file).suffix.lower()
        if ending in TABLES:
            found, kind = [(Path(file).stem, str(path), "")], "table"
        elif ending in PARQUET:
            found, kind = [(Path(file).stem, str(path), "")], "vector"
        elif ending in RASTERS:
            found, kind = [(n, a, "") for n, a in _raster_layers(file, path)], "raster"
        elif ending in VECTORS:
            if ending == ".shp" and (lost := [e for e in (".dbf", ".shx") if not any(p.suffix.lower() == e and p.stem == path.stem for p in path.parent.iterdir())]):
                raise FileProblem(f"{file} comes without its {' and '.join(lost)}. Choose the .shp, .shx, .dbf and .prj together, or a zip with them.")
            import pyogrio

            try:
                found, kind = [(str(x[0]), str(path), str(x[0])) for x in pyogrio.list_layers(path) if x[1] is not None], "vector"
            except Exception as exc:  # noqa: BLE001 - whatever GDAL says is the reason
                raise FileProblem(f"{file} cannot be read: {exc}") from exc
        else:
            continue
        for name, address, inner in found:
            title = name if name not in taken else f"{file}:{name}"
            taken.add(title)
            out.append(Layer(title, kind, file, address, inner))
    if any(x.kind != "table" for x in out):
        # A readme or a table beside a map is not the potential.
        out = [x for x in out if x.kind != "table"]
    if not out:
        if any(Path(n).suffix.lower() in SIDE for n in names):
            raise FileProblem(f"{', '.join(names)}: these belong to a map that is not among the files. Choose the .shp with its .shx, .dbf and .prj, or the raster with them.")
        raise FileProblem(f"{', '.join(names)}: nothing in it is read. Use {READS}.")
    return out
