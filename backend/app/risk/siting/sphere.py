r"""Distances, surfaces and nearest-bus areas on the sphere.

Nothing here is measured in degrees. A place is a unit vector :math:`v`; an area is handled in the gnomonic projection around its own centre, in which every
great circle is a straight line. The points as far from bus :math:`i` as from bus :math:`j` are a great circle, so the area nearest to a bus is cut out
exactly by straight lines.

Algorithm:
    $$ d(u, v) = 2 R \arcsin \tfrac{|u - v|}{2}, \qquad
       p \text{ is nearer to } i \text{ than to } j \iff (b_i - b_j) \cdot p > 0, \qquad
       A = \text{area of } (\rho_L \cos\theta, \rho_L \sin\theta),\ \rho_L = R \sqrt{2 (1 - \cos c)} $$
    ASCII: d(u, v) = 2 R asin(|u - v| / 2);  p is nearer to i than to j  <=>  (b_i - b_j) . p > 0;
           A = plane area in the Lambert azimuthal equal-area projection, radius rho_L = R sqrt(2 (1 - cos c))

    :math:`R` = 6371 km (mean radius of the earth); :math:`u, v, b, p`: unit vectors (-); :math:`c`: angle from the centre of the projection (rad);
    :math:`d`: distance (km); :math:`A`: surface (km2).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import shapely
from scipy.spatial import ConvexHull, QhullError
from shapely.geometry import Polygon

R_KM = 6371.0
#: Longest edge of an outline (degrees) before it is projected. An edge is straight in longitude and latitude, as in GeoJSON; at 0.1 degrees the
#: straight line that takes its place is at most about 1.2 m away from it.
EDGE_DEG = 0.1
#: The same for the lines in the plane of the projection (about 6 km), before a surface is taken.
EDGE_PLANE = 1e-3
#: Corners of the polygon that stands for the circle of a greatest distance. Its area is that of the circle.
CIRCLE_CORNERS = 720
#: An area that reaches further than this from its centre (radians, 60 degrees) is not one place any more.
WIDEST = np.pi / 3
#: Up to this many buses each is compared with each; above it only neighbours are.
ALL_PAIRS = 12


def unit(lat: Any, lon: Any) -> np.ndarray:
    """Unit vectors of places given in degrees; shape ``(..., 3)``."""
    phi, lam = np.radians(np.asarray(lat, float)), np.radians(np.asarray(lon, float))
    return np.stack([np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)], axis=-1)


def lat_lon(v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Latitude and longitude (degrees) of vectors of any length."""
    v = np.asarray(v, float)
    return np.degrees(np.arctan2(v[..., 2], np.hypot(v[..., 0], v[..., 1]))), np.degrees(np.arctan2(v[..., 1], v[..., 0]))


def distance_km(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Great-circle distance (km) between unit vectors, see the module text."""
    return 2 * R_KM * np.arcsin(np.clip(np.linalg.norm(np.asarray(u) - np.asarray(v), axis=-1) / 2, 0, 1))


@dataclass(frozen=True)
class Plane:
    """The gnomonic projection around ``c`` with the axes ``e`` (east) and ``n`` (north)."""

    c: np.ndarray
    e: np.ndarray
    n: np.ndarray

    @classmethod
    def at(cls, c: np.ndarray) -> Plane:
        c = c / np.linalg.norm(c)
        east = np.cross([0.0, 0.0, 1.0], c)
        size = np.linalg.norm(east)
        east = east / size if size > 1e-12 else np.array([0.0, 1.0, 0.0])
        return cls(c, east, np.cross(c, east))

    def to(self, v: np.ndarray) -> np.ndarray:
        """Plane coordinates (-) of vectors in front of the plane."""
        w = v @ self.c
        return np.stack([v @ self.e / w, v @ self.n / w], axis=-1)

    def back(self, xy: np.ndarray) -> np.ndarray:
        """Unit vectors of plane coordinates."""
        v = self.c + xy[..., :1] * self.e + xy[..., 1:2] * self.n
        return v / np.linalg.norm(v, axis=-1, keepdims=True)

    def line(self, normal: np.ndarray) -> tuple[float, float, float]:
        """``(a, b, c)`` of ``a + b x + c y``, which has the sign of ``normal . v``."""
        return float(normal @ self.c), float(normal @ self.e), float(normal @ self.n)


def _equal_area(xy: np.ndarray) -> np.ndarray:
    """Gnomonic to Lambert azimuthal equal-area coordinates (km), same centre."""
    rho = np.hypot(xy[:, 0], xy[:, 1])
    with np.errstate(invalid="ignore", divide="ignore"):
        scale = np.where(rho > 1e-9, np.sqrt(2 * (1 - 1 / np.sqrt(1 + rho**2))) / rho, 1.0)
    return xy * (R_KM * scale)[:, None]


def _unequal(xy: np.ndarray) -> np.ndarray:
    """Lambert azimuthal equal-area (km) to gnomonic coordinates."""
    rho = np.hypot(xy[..., 0], xy[..., 1]) / R_KM
    angle = 2 * np.arcsin(np.clip(rho / 2, 0, 1))
    scale = np.where(rho > 1e-12, np.tan(angle) / np.where(rho > 1e-12, rho, 1.0), 1.0) / R_KM
    return xy * np.asarray(scale)[..., None]


@dataclass(frozen=True)
class Part:
    """A piece of an area in the plane of its projection."""

    plane: Plane
    shape: Any

    def _flat(self) -> Any:
        return shapely.transform(shapely.segmentize(self.shape, EDGE_PLANE), _equal_area)

    def surface_km2(self) -> float:
        """Surface (km2) on the sphere."""
        return float(self._flat().area) if not self.shape.is_empty else 0.0

    def centre(self) -> np.ndarray:
        """Unit vector of the centre of the surface."""
        c = self._flat().centroid
        return self.plane.back(_unequal(np.array([[c.x, c.y]])))[0]

    def outline(self) -> Any:
        """The piece in longitude and latitude (degrees). Longitudes run on over 180 where the piece crosses it."""
        middle = float(lat_lon(self.plane.c)[1])

        def turn(xy: np.ndarray) -> np.ndarray:
            lat, lon = lat_lon(self.plane.back(xy))
            return np.column_stack([middle + (lon - middle + 180) % 360 - 180, lat])

        return shapely.transform(self.shape, turn)

    def within(self, bus: np.ndarray, km: float) -> Part:
        """What lies at most ``km`` from a bus: cut by the circle around it, which is exact in the plane around the bus."""
        front = clip(self.shape, [self.plane.line(bus)], margin=1e-3)
        own = Plane.at(bus)
        angle = km / R_KM
        if front.is_empty or angle >= np.pi / 2 - 1e-3:
            return Part(self.plane, front if angle < np.pi / 2 - 1e-3 else self.shape)
        there = shapely.transform(shapely.segmentize(front, EDGE_PLANE), lambda xy: own.to(self.plane.back(xy)))
        step = 2 * np.pi / CIRCLE_CORNERS
        turn = np.arange(CIRCLE_CORNERS) * step
        rho = np.tan(angle) * np.sqrt(step / np.sin(step))
        return Part(own, shapely.intersection(shapely.make_valid(there), Polygon(np.column_stack([rho * np.cos(turn), rho * np.sin(turn)]))))


def _cut(corners: np.ndarray, line: tuple[float, float, float], margin: float) -> np.ndarray:
    """A convex polygon without the side on which ``a + b x + c y < margin``."""
    side = line[0] + corners @ np.array(line[1:]) - margin
    if (side >= 0).all():
        return corners
    out = []
    for i in range(len(corners)):
        j = (i + 1) % len(corners)
        if side[i] >= 0:
            out.append(corners[i])
        if (side[i] >= 0) != (side[j] >= 0):
            out.append(corners[i] + (corners[j] - corners[i]) * side[i] / (side[i] - side[j]))
    return np.array(out).reshape(-1, 2)


def clip(shape: Any, lines: list[tuple[float, float, float]], margin: float = 0.0) -> Any:
    """``shape`` where every ``a + b x + c y`` is at least ``margin``."""
    x0, y0, x1, y1 = shape.bounds
    pad = max(x1 - x0, y1 - y0, 1e-9)
    box = np.array([[x0 - pad, y0 - pad], [x1 + pad, y0 - pad], [x1 + pad, y1 + pad], [x0 - pad, y1 + pad]])
    for line in lines:
        box = _cut(box, line, margin)
        if len(box) < 3:
            return Polygon()
    return shapely.intersection(shape, Polygon(box))


def area(shape: Any) -> Part:
    """An outline in longitude and latitude (degrees) as a :class:`Part`.

    Raises:
        ValueError: it reaches further than 60 degrees from its centre.
    """
    dense = shapely.segmentize(shape, EDGE_DEG)
    points = shapely.get_coordinates(dense)
    v = unit(points[:, 1], points[:, 0])
    middle = v.mean(axis=0)
    if np.linalg.norm(middle) < 0.1:
        raise ValueError("the area spans more than a third of the globe")
    plane = Plane.at(middle)
    if float((v @ plane.c).min()) < np.cos(WIDEST):
        raise ValueError("the area reaches further than 60 degrees from its centre")
    return Part(plane, shapely.transform(dense, lambda xy: plane.to(unit(xy[:, 1], xy[:, 0]))))


def _neighbours(v: np.ndarray) -> list[np.ndarray] | None:
    """For each bus the buses whose areas can touch its own (edges of the convex hull of the unit vectors); ``None``: not found out."""
    try:
        hull = ConvexHull(v)
    except (QhullError, ValueError):
        return None
    if len(hull.vertices) < len(v):
        return None
    near: list[set[int]] = [set() for _ in v]
    for a, b, c in hull.simplices:
        near[a] |= {b, c}
        near[b] |= {a, c}
        near[c] |= {a, b}
    return [np.array(sorted(x)) for x in near]


def nearest_parts(whole: Part, buses: np.ndarray) -> list[tuple[int, Part]]:
    """An area divided by nearest bus: ``(index of the bus, its part)`` for each bus that gets some.

    Args:
        whole: The area.
        buses: Unit vectors of buses at different places; shape ``(n, 3)``.

    Only buses at most ``d0 + 2 r`` from the centre can be nearest somewhere in the area (``d0``: distance of the bus nearest to the centre, ``r``: radius of the area).
    """
    corners = whole.plane.back(shapely.get_coordinates(whole.shape))
    r = float(distance_km(corners, whole.plane.c).max())
    d = distance_km(buses, whole.plane.c)
    chosen = np.flatnonzero(d <= d.min() + 2 * r + 1e-9)
    if len(chosen) == 1:
        return [(int(chosen[0]), whole)]
    v = buses[chosen]
    everyone = [np.delete(np.arange(len(v)), i) for i in range(len(v))]
    near = _neighbours(v) if len(v) > ALL_PAIRS else None

    def divide(others: list[np.ndarray]) -> list[tuple[int, Part]]:
        out = []
        for i, b in enumerate(v):
            # Nearest rivals first: most cells are then found to be empty after a few cuts.
            rivals = others[i][np.argsort(-(v[others[i]] @ b))]
            shape = clip(whole.shape, [whole.plane.line(b - v[j]) for j in rivals])
            if shape.area > 0:
                out.append((int(chosen[i]), Part(whole.plane, shape)))
        return out

    if near is not None:
        parts = divide(near)
        # The cells must fill the area once. If rounding lost a neighbour, compare each with each.
        if abs(sum(p.shape.area for _, p in parts) - whole.shape.area) <= 1e-9 * whole.shape.area:
            return parts
    return divide(everyone)
