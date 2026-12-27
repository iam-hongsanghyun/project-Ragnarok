r"""A raster of the potential, shared among the buses cell by cell while it is read.

Algorithm:
    capacity of cell :math:`i`, from what the user says a cell holds

    $$ P_i = x_i \qquad P_i = x_i A_i \qquad P_i = x_i\, \rho\, A_i $$
    ASCII: P[i] = x[i] (MW);  P[i] = x[i] A[i] (MW/km2);  P[i] = x[i] rho A[i] (share of the surface, 0-1)

    its surface on the WGS84 ellipsoid: with the authalic latitude :math:`\beta` the ellipsoid becomes a sphere of the same surface, and

    $$ \sin\beta = \frac{q(\varphi)}{q(90^\circ)}, \quad q = (1 - e^2) \left[ \frac{\sin\varphi}{1 - e^2 \sin^2\varphi} + \frac{\operatorname{artanh}(e \sin\varphi)}{e} \right], \quad
       A = R_q^2\, \Delta\lambda\, |\sin\beta_1 - \sin\beta_2| $$
    ASCII: sin(beta) = q(phi) / q(90 deg);  A = Rq^2 dlon |sin(beta1) - sin(beta2)|

    for a cell between two meridians and two parallels. Any other cell is two spherical triangles with the solid angle
    :math:`\tan(\Omega/2) = \frac{a \cdot (b - a) \times (c - a)}{1 + a \cdot b + b \cdot c + c \cdot a}`, :math:`A = R_q^2 \Omega`.

    sharing: a cell whose four corners are nearest to the same bus belongs to it whole, because the area nearest to a bus is convex. A cell on the line between two buses is divided along
    it: :math:`f(u) = u \cdot (v_1 - v_2)` is linear, so a triangle with :math:`f_p > 0 \ge f_1, f_2` has the part :math:`f_p^2 / ((f_p - f_1)(f_p - f_2))` on the side of bus 1. The circle of the greatest
    distance :math:`D` is cut in the same way with :math:`f(u) = u \cdot v_b - \cos(D/R)` in :math:`k \times k` parts of the cell; a circle is no straight line, and
    :math:`k = \lceil \sqrt{s / (12 D \varepsilon)} \rceil` keeps the error under :math:`\varepsilon` = :data:`CIRCLE` of the cell (:math:`s`: its size, km). Every other cell is divided like an area of the user's (:mod:`.share`).

    :math:`x`: value of the cell; :math:`P`: MW; :math:`A`: km2; :math:`\rho`: capacity density (MW/km2); :math:`\varphi`: latitude; :math:`\lambda`: longitude (rad);
    :math:`e`: eccentricity (-); :math:`R_q` = 6371.0072 km; :math:`a, b, c, u, v`: unit vectors (-); :math:`\Omega`: solid angle (sr).

What a bus gets is kept by class and by availability in steps of :data:`STEP`, so memory does not grow with the raster. The averages are those of the cells; only the order inside one step is lost.
"""
from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from functools import lru_cache
from typing import Any, Literal

import numpy as np
import shapely
from pydantic import BaseModel, Field
from scipy.spatial import cKDTree

from . import files, sphere
from .potential import Place, Places, PotentialError, RasterFile

#: Cells of one side of the window that is read at one time.
TILE = 512
#: Step of availability inside which cells of a bus are one part.
STEP = 0.001
#: Most cells of the second raster that are read at one time.
WINDOW = 1 << 22
#: Greatest error of the part of a cell inside the circle of the greatest distance (-).
CIRCLE = 1e-5
#: Above this many parts a side a cell is divided like an area instead.
PARTS = 16
WGS_A, WGS_E = 6378.137, 0.0818191908426215
_NONE = -1


class Raster(BaseModel):
    """What the cells of a raster hold. Only for a raster; blank = not stated."""

    model_config = {"extra": "forbid"}

    band: int | None = Field(None, ge=1, description="Band with the potential. Blank = the only one.")
    holds: Literal["", "mw", "mw_per_km2", "share", "percent"] = Field("", description="Value of a cell: MW, MW/km2, or the usable part of its surface as share (0-1) or percent (0-100).")
    mwPerKm2: float | None = Field(None, gt=0, description="Capacity density of usable surface (MW/km2), for share and percent.")
    nodata: float | None = Field(None, description="Value that means empty, where the file does not say so itself.")
    second: Literal["", "availability", "availability_percent", "class"] = Field("", description="What a second raster or band holds: mean availability (0-1 or percent) or class.")
    secondLayer: str = Field("", description="Layer of the second raster. Blank = the same as the first.")
    secondBand: int | None = Field(None, ge=1, description="Its band. Blank = the only one.")


def _q(phi: np.ndarray) -> np.ndarray:
    s = np.sin(phi)
    return (1 - WGS_E**2) * (s / (1 - (WGS_E * s) ** 2) + np.arctanh(WGS_E * s) / WGS_E)


_QP = float(_q(np.array(np.pi / 2)))
R_AUTHALIC = WGS_A * math.sqrt(_QP / 2)


def _solid(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    top = np.abs(np.einsum("ij,ij->i", a, np.cross(b - a, c - a)))
    return 2 * np.arctan2(top, 1 + np.einsum("ij,ij->i", a, b) + np.einsum("ij,ij->i", b, c) + np.einsum("ij,ij->i", c, a))


def surface_km2(lon: np.ndarray, lat: np.ndarray, upright: bool) -> np.ndarray:
    """Surface (km2) of cells on the WGS84 ellipsoid from their corners in order, shape ``(n, 4)``, degrees; ``upright``: between meridians and parallels."""
    sin_beta = np.clip(_q(np.radians(lat)) / _QP, -1, 1)
    if upright:
        x = np.radians(lon - lon[:, :1])
        return R_AUTHALIC**2 * 0.5 * np.abs(sum(x[:, i] * sin_beta[:, (i + 1) % 4] - x[:, (i + 1) % 4] * sin_beta[:, i] for i in range(4)))
    cos_beta, lam = np.sqrt(1 - sin_beta**2), np.radians(lon)
    v = np.stack([cos_beta * np.cos(lam), cos_beta * np.sin(lam), sin_beta], axis=-1)
    return R_AUTHALIC**2 * (_solid(v[:, 0], v[:, 1], v[:, 2]) + _solid(v[:, 0], v[:, 2], v[:, 3]))


def _above(f: np.ndarray) -> np.ndarray:
    """Part (0-1) of cells in which a linear function with these values at the corners, shape ``(n, 4)``, is positive."""
    out = np.zeros(len(f))
    for tri in ((0, 1, 2), (0, 2, 3)):
        g = np.sort(f[:, tri], axis=1)
        n = (g > 0).sum(axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            one = g[:, 2] ** 2 / ((g[:, 2] - g[:, 0]) * (g[:, 2] - g[:, 1]))
            two = 1 - g[:, 0] ** 2 / ((g[:, 0] - g[:, 1]) * (g[:, 0] - g[:, 2]))
        out += 0.5 * np.select([n == 3, n == 2, n == 1], [1.0, two, one], 0.0)
    return np.clip(out, 0, 1)


def _inside_circle(u: np.ndarray, bus: np.ndarray, edge: float, k: int) -> np.ndarray:
    """Part (0-1) of cells with the corners ``u``, shape ``(n, 4, 3)``, at most the greatest distance from their bus (``edge``: its cosine)."""
    s = np.linspace(0, 1, k + 1)
    x, y = np.meshgrid(s, s)
    weight = np.stack([(1 - x) * (1 - y), x * (1 - y), x * y, (1 - x) * y])  # the corners in order
    at = np.einsum("nkj,kab->nabj", u, weight)
    f = np.einsum("nabj,nj->nab", at / np.linalg.norm(at, axis=-1, keepdims=True), bus) - edge
    corner = np.stack([f[:, :-1, :-1], f[:, :-1, 1:], f[:, 1:, 1:], f[:, 1:, :-1]], axis=-1)
    return _above(corner.reshape(-1, 4)).reshape(len(u), -1).mean(axis=1)


def _band(data: Any, stated: int | None, what: str) -> int:
    if stated is None and data.count > 1:
        raise PotentialError(f"State the band with {what}: the raster has {data.count}.")
    if (stated or 1) > data.count:
        raise PotentialError(f"The raster has {data.count} band(s), not {stated}.")
    return stated or 1


def _values(data: Any, band: int, window: Any, nodata: float | None) -> np.ndarray:
    """Values of a window with the scale of the band; NaN where it is empty."""
    got = data.read(band, window=window, masked=True)
    out = np.ma.filled(got.astype(float), np.nan)
    if nodata is not None:
        out[np.asarray(got.data) == nodata] = np.nan
    return out * (data.scales[band - 1] or 1.0) + data.offsets[band - 1]


class _Second:
    """The second raster: its value at the middle of a cell of the first one, whatever its own cells and coordinate system are."""

    def __init__(self, data: Any, band: int, wkt: str) -> None:
        from pyproj import CRS, Transformer

        self.data, self.band, self.back = data, band, ~data.transform
        there = data.crs.to_wkt() if data.crs else wkt
        self.turn = None if CRS.from_wkt(there) == CRS.from_wkt(wkt) else Transformer.from_crs(wkt, there, always_xy=True)

    def at(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        if self.turn is not None:
            x, y = self.turn.transform(x, y)
        x, y = np.where(np.isfinite(x), x, 1e30), np.where(np.isfinite(y), y, 1e30)
        # The middle of a cell that falls on the edge of one of the other raster stays on one side, whatever the rounding.
        col, row = np.floor(self.back.a * x + self.back.b * y + self.back.c + 1e-7), np.floor(self.back.d * x + self.back.e * y + self.back.f + 1e-7)
        out = np.full(len(x), np.nan)
        inside = np.flatnonzero((col >= 0) & (row >= 0) & (col < self.data.width) & (row < self.data.height))
        if len(inside):
            self._read(row[inside].astype(int), col[inside].astype(int), inside, out)
        return out

    def _read(self, row: np.ndarray, col: np.ndarray, to: np.ndarray, out: np.ndarray) -> None:
        from rasterio.windows import Window

        r0, c0, h, w = row.min(), col.min(), int(np.ptp(row)) + 1, int(np.ptp(col)) + 1
        if h * w > WINDOW and len(row) > 1:
            by = row if h >= w else col
            half = by <= by.min() + np.ptp(by) // 2
            for some in (half, ~half):
                self._read(row[some], col[some], to[some], out)
            return
        out[to] = _values(self.data, self.band, Window(int(c0), int(r0), w, h), None)[row - r0, col - c0]


def _code(x: float) -> str:
    return "" if math.isnan(x) else f"{x:g}"


@lru_cache(maxsize=8)
def _shared(raster: RasterFile, rule: str, carrier: str, buses: tuple[Any, ...], limit: float | None, why: str) -> Places:
    stated = Raster.model_validate_json(rule)
    from pyproj import CRS, Transformer
    from rasterio.windows import Window

    from .share import Left, Part

    crs = CRS.from_wkt(raster.wkt)
    a, b, c, d, e, f = raster.transform
    upright = crs.is_geographic and b == 0 and d == 0
    turn = None if crs == CRS.from_epsg(4326) else Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True)
    first: dict[tuple[float, float], int] = {}
    for i, bus in enumerate(buses):
        first.setdefault((bus.lat, bus.lon), i)
    own = np.array(list(first.values()), int)
    v = sphere.unit([bus.lat for bus in buses], [bus.lon for bus in buses]).reshape(-1, 3)
    tree = cKDTree(v[own]) if len(own) else None
    # (bus or -1, class, step of availability) -> MW, MW x availability, MW x km, MW x position
    sums: dict[tuple[int, float, int], np.ndarray] = defaultdict(lambda: np.zeros(6))
    problems: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])
    count = {"with": 0, "zero": 0, "empty": 0}
    mark = hashlib.sha256(repr((carrier, crs.to_authority() or crs.name, [round(x, 6) for x in raster.transform], raster.width, raster.height)).encode())

    def lon_lat(col: np.ndarray, row: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        x, y = a * col + b * row + c, d * col + e * row + f
        return (x, y) if turn is None else turn.transform(x, y)

    def keep(bus: np.ndarray, part: np.ndarray, mw: np.ndarray, km: np.ndarray, u: np.ndarray, klass: np.ndarray, quality: np.ndarray) -> None:
        step = np.where(np.isnan(quality), _NONE, np.floor(np.nan_to_num(quality) / STEP + 1e-9)).astype(int)
        grades, grade = np.unique(np.nan_to_num(klass, nan=-math.inf), return_inverse=True)
        # One whole number for bus, class and step: sorting numbers is much faster than sorting rows.
        wide = int(1 / STEP) + 3
        codes, at = np.unique(((bus + 1) * len(grades) + grade) * wide + step + 1, return_inverse=True)
        first_two = codes // wide
        keys = zip(first_two // len(grades) - 1, grades[first_two % len(grades)], codes % wide - 1)
        got = mw * part
        facts = np.column_stack([got, got * np.nan_to_num(quality), got * km, got[:, None] * u])
        table = np.column_stack([np.bincount(at, facts[:, k], len(codes)) for k in range(6)])
        for key, row in zip(keys, table):
            if row[0] > 0:
                sums[int(key[0]), float(key[1]), int(key[2])] += row

    second_address = dict(raster.others).get(stated.secondLayer, raster.address)
    with files.opened(raster.address) as data, files.opened(second_address) as extra:
        band = _band(data, stated.band, "the potential")
        other = _Second(extra, _band(extra, stated.secondBand, "the second value"), raster.wkt) if stated.second else None
        for r0 in range(0, raster.height, TILE):
            for c0 in range(0, raster.width, TILE):
                h, w = min(TILE, raster.height - r0), min(TILE, raster.width - c0)
                x = _values(data, band, Window(c0, r0, w, h), stated.nodata)
                empty, zero = np.isnan(x), x == 0
                count["empty"] += int(empty.sum())
                count["zero"] += int(zero.sum())
                rows, cols = np.nonzero(~empty & ~zero)
                if not len(rows):
                    continue
                x = x[rows, cols]
                # Corners in order; each is worked out once for the cells around it.
                need = np.zeros((h + 1, w + 1), bool)
                ring = ((0, 0), (0, 1), (1, 1), (1, 0))
                for dr, dc in ring:
                    need[rows + dr, cols + dc] = True
                where = np.full(need.shape, -1)
                cr, cc = np.nonzero(need)
                where[cr, cc] = np.arange(len(cr))
                lon, lat = lon_lat(cc + float(c0), cr + float(r0))
                corner = np.column_stack([where[rows + dr, cols + dc] for dr, dc in ring])
                lost = ~(np.isfinite(lon) & np.isfinite(lat) & (np.abs(lat) <= 90 + 1e-9))[corner].all(axis=1)
                clon, clat = np.where(np.isfinite(lon), lon, 0.0)[corner], np.clip(np.where(np.isfinite(lat), lat, 0.0), -90, 90)[corner]
                per = 1.0 if stated.holds == "mw" else surface_km2(clon, clat, upright)
                mw = x * per * ({"share": 1.0, "percent": 0.01}[stated.holds] * float(stated.mwPerKm2 or 0) if stated.holds in ("share", "percent") else 1.0)
                top = {"share": 1.0, "percent": 100.0}.get(stated.holds, math.inf) * (1 + 1e-6)
                klass, quality = np.full(len(x), np.nan), np.full(len(x), np.nan)
                bad = [("a cell has no place on the earth", lost), ("the value is below 0. If it means empty, state it as the empty value", x < 0), ("the value is not finite", np.isinf(x)),
                       ("the share is above 1 (percent?)" if stated.holds == "share" else "the share is above 100 percent", x > top)]
                if other is not None:
                    mid_col, mid_row = cols + c0 + 0.5, rows + r0 + 0.5
                    got = other.at(a * mid_col + b * mid_row + c, d * mid_col + e * mid_row + f)
                    if stated.second == "class":
                        klass = got
                        if (np.nan_to_num(got) % 1 != 0).any():
                            raise PotentialError("The classes of the second raster must be whole numbers.")
                    else:
                        quality = got / (100.0 if stated.second == "availability_percent" else 1.0)
                        bad.append(("the availability is not between 0 and 1" + (" (percent?)" if stated.second == "availability" else ""), (quality < 0) | (quality > 1 + 1e-6)))
                good = np.ones(len(x), bool)
                for reason, which in bad:
                    which = which & good
                    if which.any():
                        problems[reason][0] += int(which.sum())
                        problems[reason][1] += float(mw[which & (mw > 0) & np.isfinite(mw)].sum()) if reason.startswith("the availability") else 0.0
                        good &= ~which
                mark.update(np.column_stack([rows[good] + r0, cols[good] + c0]).astype("<i8").tobytes() + np.round(mw[good], 6).astype("<f8").tobytes())
                rows, cols, mw, corner, clon, clat, klass, quality = (z[good] for z in (rows, cols, mw, corner, clon, clat, klass, quality))
                n = len(mw)
                count["with"] += n
                if not n:
                    continue
                points = sphere.unit(np.clip(np.nan_to_num(lat, posinf=0, neginf=0), -90, 90), np.nan_to_num(lon, posinf=0, neginf=0))
                u = points[corner]
                middle = u.mean(axis=1)
                middle /= np.linalg.norm(middle, axis=1, keepdims=True)

                def give(
                    which: np.ndarray,
                    bus: np.ndarray,
                    part: np.ndarray,
                    _middle: np.ndarray = middle,
                    _mw: np.ndarray = mw,
                    _klass: np.ndarray = klass,
                    _quality: np.ndarray = quality,
                ) -> None:
                    some = part > 0
                    which, bus, part = which[some], bus[some], part[some]
                    if len(which):
                        km = sphere.distance_km(_middle[which], v[bus]) if len(own) else np.zeros(len(which))
                        keep(bus, part, _mw[which], np.where(bus == _NONE, 0.0, km), _middle[which], np.where(bus == _NONE, np.nan, _klass[which]), np.where(bus == _NONE, np.nan, _quality[which]))

                every = np.arange(n)
                if why or tree is None:
                    keep(np.full(n, _NONE), np.ones(n), mw, np.zeros(n), middle, klass, quality)
                    continue
                near = own[tree.query(points)[1]][corner]
                low, high = near.min(axis=1), near.max(axis=1)
                size = sphere.distance_km(u, middle[:, None, :]).max(axis=1)
                two = (low != high) & ((near == low[:, None]) | (near == high[:, None])).all(axis=1)
                if two.any() and len(own) > 2:
                    some = np.flatnonzero(two)
                    gap, who = tree.query(middle[some], k=3)
                    who = own[who]
                    third = np.where((who != low[some, None]) & (who != high[some, None]), gap, np.inf).min(axis=1)
                    third = np.where(np.isinf(third), gap[:, 2], third)
                    two[some] = 2 * sphere.R_KM * np.arcsin(np.minimum(third / 2, 1)) > np.minimum(*(sphere.distance_km(middle[some], v[z[some]]) for z in (low, high))) + 2 * size[some]
                one, slow = low == high, (low != high) & ~two
                if limit:
                    edge = np.cos(limit / sphere.R_KM)
                    inside = np.einsum("nkj,nj->nk", u, v[low]) - edge
                    whole = one & (inside >= 0).all(axis=1)
                    far = sphere.distance_km(middle, v[own[tree.query(middle)[1]]]) - size > limit
                    k = np.ceil(np.sqrt(2 * size / (12 * limit * CIRCLE)))
                    crossed = one & ~whole & ~far & (k <= PARTS)
                    if crossed.any():
                        some = np.flatnonzero(crossed)
                        most = int(k[some].max())
                        part = np.concatenate([_inside_circle(u[x], v[low[x]], edge, most) for x in np.array_split(some, math.ceil(len(some) * most**2 / WINDOW))])
                        give(some, low[some], part)
                        give(some, np.full(len(some), _NONE), 1 - part)
                    give(every[far], np.full(int(far.sum()), _NONE), np.ones(int(far.sum())))
                    split = two & ~far & (inside >= 0).all(axis=1) & (np.einsum("nkj,nj->nk", u, v[high]) >= edge).all(axis=1)
                    slow = ~far & ~whole & ~crossed & ~split
                else:
                    whole, split = one, two
                give(every[whole], low[whole], np.ones(int(whole.sum())))
                if split.any():
                    some = np.flatnonzero(split)
                    part = _above(np.einsum("nkj,nj->nk", u[some], v[low[some]] - v[high[some]]))
                    give(some, low[some], part)
                    give(some, high[some], 1 - part)
                if slow.any():
                    _by_shape(np.flatnonzero(slow), clon, clat, buses, v, limit, give)

    out = Places(cells=count["with"], mark=mark.hexdigest()[:16], missing=[why] if why else [])
    parts, left = [], []
    for row, (key, total) in enumerate(sorted(sums.items(), key=lambda kv: (kv[0][0], kv[0][1], -kv[0][2])), 1):
        bus, klass, step = key
        mw = float(total[0])
        lat, lon = sphere.lat_lon(total[3:])
        out.places.append(Place(row, buses[bus].name if bus != _NONE else "cells of the raster", carrier, mw, float(lat), float(lon), availability=float(total[1] / mw) if step != _NONE else None,
                                klass="" if klass == -math.inf else _code(klass)))
        if bus == _NONE:
            left.append(Left(row - 1, 1.0, "not shared yet" if why else f"further than {limit:g} km from its bus"))
        else:
            parts.append(Part(row - 1, bus, 1.0, float(total[2] / mw)))
    out.shared = (parts, left)
    out.problems = [{"row": None, "name": f"{n:,.0f} cell(s)" + (f", {mw:,.6g} MW" if mw else ""), "reason": reason} for reason, (n, mw) in problems.items()]
    out.notes.append(f"{raster.width:,} x {raster.height:,} cells: {count['with']:,} hold capacity, {count['zero']:,} are 0 and {count['empty']:,} are empty.")
    out.outlines = _outlines(raster, lon_lat, buses, own, v, limit, bool(why))
    return out


def _by_shape(which: np.ndarray, lon: np.ndarray, lat: np.ndarray, buses: tuple[Any, ...], v: np.ndarray, limit: float | None, give: Any) -> None:
    """Cells that meet three buses or more, or a border and the greatest distance at once: divided like areas."""
    from .share import _nearest

    places = []
    for i in which:
        x = lon[i] - 360 * np.round((lon[i] - lon[i][0]) / 360)
        places.append(Place(0, "", "", 1.0, float(lat[i].mean()), float(x.mean()), shapely.Polygon(np.column_stack([x, lat[i]]))))
    parts, left = _nearest(places, list(range(len(places))), list(buses), list(range(len(buses))), v, limit)
    got = [(which[p.place], p.bus, p.share) for p in parts] + [(which[x.place], _NONE, x.share) for x in left]
    give(*(np.array(z) for z in zip(*got)))


def _outlines(raster: RasterFile, lon_lat: Any, buses: tuple[Any, ...], own: np.ndarray, v: np.ndarray, limit: float | None, whole: bool) -> list[tuple[str, Any]]:
    """The area of the raster by the bus that gets it, for the map; empty where it is too wide to draw."""
    t = np.linspace(0, 1, 33)[:-1]
    col = np.concatenate([t, np.ones(32), 1 - t, np.zeros(32)]) * raster.width
    row = np.concatenate([np.zeros(32), t, np.ones(32), 1 - t]) * raster.height
    lon, lat = lon_lat(col, row)
    if not (np.isfinite(lon).all() and np.isfinite(lat).all()):
        return []
    lon = np.degrees(np.unwrap(np.radians(lon)))
    shape = shapely.make_valid(shapely.Polygon(np.column_stack([lon, np.clip(lat, -90, 90)])))
    try:
        area = sphere.area(shape)
    except ValueError:
        return []
    out = [("", shape)] if limit or whole else []
    if whole or not len(own):
        return out
    for k, cell in sphere.nearest_parts(area, v[own]):
        cell = cell.within(v[own[k]], limit) if limit else cell
        if not cell.shape.is_empty:
            out.append((buses[own[k]].name, cell.outline()))
    return out


def places(raster: RasterFile, rule: Raster, carrier: str, buses: list[Any], limit: float | None, why: str) -> Places:
    """The cells of a raster as parts of the buses.

    Args:
        raster: The first raster.
        rule: What the cells hold.
        carrier: Carrier of the whole raster.
        buses: Buses that take part (:class:`.share.Bus`).
        limit: Greatest distance (km).
        why: Why nothing is shared yet; the MW are then given but left out.

    Raises:
        PotentialError: something about the raster is not stated, or does not fit it.
    """
    need = [x for x, ok in (("the carrier of the raster", carrier), ("what a cell holds (MW, MW/km2, or share of the surface)", rule.holds),
                            ("the MW per km2 of usable surface", rule.mwPerKm2 or rule.holds not in ("share", "percent"))) if not ok]
    if need:
        raise PotentialError(f"State {', '.join(need)}.")
    if not raster.wkt:
        raise PotentialError("The raster states no coordinate system. State it (crs), for example EPSG:4326.")
    if rule.secondLayer and rule.secondLayer not in dict(raster.others):
        raise PotentialError(f"There is no raster {rule.secondLayer!r}; there is {', '.join(dict(raster.others))}.")
    found = _shared(raster, rule.model_dump_json(), carrier, tuple(buses), limit, why)
    return Places(list(found.places), list(found.problems), list(found.notes), (list(found.shared[0]), list(found.shared[1])) if found.shared else None, list(found.missing), found.outlines, found.cells, found.mark)
