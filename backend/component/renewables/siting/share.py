r"""Sharing the places of a potential among the buses of the model.

Algorithm:
    nearest bus. A point goes to its nearest bus. An area :math:`i` is divided into the parts nearest to each bus and its capacity with their surface:

    $$ P_{i,b} = P_i \frac{A_{i,b}}{\sum_{b'} A_{i,b'}} $$
    ASCII: P[i,b] = P[i] * A[i,b] / sum over b' of A[i,b']

    region, equally or by load. Among the buses :math:`B_i` of the region of the place, at most the greatest distance away:

    $$ P_{i,b} = P_i / |B_i| \qquad \text{or} \qquad P_{i,b} = P_i \frac{L_b}{\sum_{b' \in B_i} L_{b'}} $$
    ASCII: P[i,b] = P[i] / |B[i]|   or   P[i,b] = P[i] * L[b] / sum over b' in B[i] of L[b']

    What lies beyond the greatest distance :math:`D` goes to no bus: for a nearest-bus area, the part outside the circle of radius :math:`D` around the bus.
    :math:`P`: capacity (MW); :math:`A`: surface on the sphere (km2, :mod:`.sphere`); :math:`L`: mean load of the bus (MW).

    Attached and left out add up to what was given: :math:`\sum_b P_{i,b} + P_i^{out} = P_i`.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field
from scipy.spatial import cKDTree

from . import sphere
from .potential import Place, PotentialError

NEAREST, REGION = "nearest", "region"


class Sharing(BaseModel):
    """How the places are shared among the buses."""

    model_config = {"extra": "forbid"}

    method: Literal["", "nearest", "region"] = Field("", description="nearest = the nearest bus takes it; region = only buses of the same region. Blank = not chosen yet.")
    within: Literal["", "nearest", "equal", "load"] = Field("", description="Inside a region: nearest bus, equally, or in proportion to the mean load.")
    regionColumn: str = Field("", description="Column of the buses sheet with the region (method region).")
    maxDistanceKm: float | None = Field(None, gt=0, description="Greatest distance to the bus (km). Blank = none.")


class BusChoice(BaseModel):
    """Which buses take part. Everything blank = every bus with coordinates."""

    model_config = {"extra": "forbid"}

    names: list[str] = []
    carriers: list[str] = []
    minKv: float | None = None
    maxKv: float | None = None


@dataclass(frozen=True)
class Bus:
    """A bus that takes part."""

    name: str
    lat: float
    lon: float
    region: str = ""
    load: float = 0.0


@dataclass(frozen=True)
class Part:
    """What one bus gets of one place."""

    place: int
    bus: int
    share: float
    km: float
    outline: Any = None


@dataclass(frozen=True)
class Left:
    """A share of a place that no bus gets."""

    place: int
    share: float
    reason: str


def _text(v: Any) -> str:
    return "" if v is None or v != v else str(v).strip()


def _float(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if np.isfinite(x) else None


def choose_buses(rows: list[dict[str, Any]], choice: BusChoice, region_column: str, load: dict[str, float]) -> tuple[list[Bus], list[str]]:
    """The buses that take part, and what the user should know about those that do not.

    Raises:
        PotentialError: a stated bus, carrier or region column is not in the model.
    """
    names = {_text(r.get("name")) for r in rows} - {""}
    if unknown := [b for b in choice.names if b not in names]:
        raise PotentialError(f"Not in the buses of the model: {', '.join(unknown)}.")
    if unknown := [c for c in choice.carriers if c not in {_text(r.get("carrier")) for r in rows}]:
        raise PotentialError(f"No bus has the carrier {', '.join(unknown)}.")
    if region_column and not any(region_column in r for r in rows):
        raise PotentialError(f"The buses have no column {region_column}.")
    out, blank, seen, twin, notes = [], [], {}, [], []
    for r in rows:
        name, kv = _text(r.get("name")), _float(r.get("v_nom"))
        if not name or (choice.names and name not in choice.names) or (choice.carriers and _text(r.get("carrier")) not in choice.carriers):
            continue
        if (choice.minKv is not None and (kv is None or kv < choice.minKv)) or (choice.maxKv is not None and (kv is None or kv > choice.maxKv)):
            continue
        lon, lat = _float(r.get("x")), _float(r.get("y"))
        if lat is None or lon is None or (lat == 0 and lon == 0) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            blank.append(name)
            continue
        if (lat, lon) in seen:
            twin.append(f"{name} (as {seen[lat, lon]})")
        seen.setdefault((lat, lon), name)
        out.append(Bus(name, lat, lon, _text(r.get(region_column)) if region_column else "", load.get(name, 0.0)))
    if blank:
        notes.append(f"{len(blank)} bus(es) take no part because they have no usable coordinates (0, 0 is PyPSA's blank): {_few(blank)}.")
    if twin:
        notes.append(f"{len(twin)} bus(es) stand where another one does: {_few(twin)}. By nearest bus the first of them in the sheet takes everything.")
    kinds = {_text(r.get("carrier")) for r in rows if _text(r.get("name")) in {b.name for b in out}}
    if len(kinds) > 1:
        notes.append(f"Buses of several carriers take part: {_few(sorted(k or 'blank' for k in kinds))}.")
    return out, notes


def _few(names: list[str], n: int = 6) -> str:
    return ", ".join(names[:n]) + (f" and {len(names) - n} more" if len(names) > n else "")


def _nearest(places: list[Place], which: list[int], buses: list[Bus], own: list[int], v: np.ndarray, limit: float | None) -> tuple[list[Part], list[Left]]:
    """Places ``which`` by nearest bus among ``own`` (positions in ``buses``)."""
    first: dict[tuple[float, float], int] = {}
    for b in own:
        first.setdefault((buses[b].lat, buses[b].lon), b)
    own = list(first.values())
    tree, parts, left = cKDTree(v[own]), [], []
    beyond = f"further than {limit:g} km from its bus" if limit else ""
    at = sphere.unit([places[i].lat for i in which], [places[i].lon for i in which]).reshape(-1, 3)
    near = tree.query(at)[1]
    for i, u, j in zip(which, at, near):
        p = places[i]
        if p.shape is None:
            b = own[int(j)]
            km = float(sphere.distance_km(u, v[b]))
            if limit and km > limit:
                left.append(Left(i, 1.0, beyond))
            else:
                parts.append(Part(i, b, 1.0, km))
            continue
        whole = sphere.area(p.shape)
        cells = [(own[k], cell, cell.surface_km2()) for k, cell in sphere.nearest_parts(whole, v[own])]
        total, out = sum(a for _, _, a in cells), 0.0
        for b, cell, a in cells:
            kept, inside = cell, a
            if limit:
                kept = cell.within(v[b], limit)
                inside = min(kept.surface_km2(), a)
                # Rounding of the two planes: what is as good as whole is whole, and what is as good as nothing is nothing.
                inside = a if inside > a * (1 - 1e-7) else 0.0 if inside < total * 1e-9 else inside
            out += a - inside
            if inside > 0:
                parts.append(Part(i, b, inside / total, float(sphere.distance_km(kept.centre(), v[b])), kept.outline()))
        if out > 0:
            left.append(Left(i, out / total, beyond))
    return parts, left


def _among(places: list[Place], which: list[int], buses: list[Bus], own: list[int], v: np.ndarray, limit: float | None, by_load: bool) -> tuple[list[Part], list[Left]]:
    """Places ``which`` shared equally or by load among the buses ``own`` of their region."""
    parts, left = [], []
    for i in which:
        p = places[i]
        km = sphere.distance_km(v[own], sphere.unit(p.lat, p.lon))
        near = [(b, float(d)) for b, d in zip(own, km) if not limit or d <= limit]
        if not near:
            left.append(Left(i, 1.0, f"no bus of its region within {limit:g} km"))
            continue
        weight = [max(buses[b].load, 0.0) if by_load else 1.0 for b, _ in near]
        if sum(weight) <= 0:
            left.append(Left(i, 1.0, "no load at the buses of its region" + (f" within {limit:g} km" if limit else "")))
            continue
        parts += [Part(i, b, w / sum(weight), d, p.shape) for (b, d), w in zip(near, weight) if w > 0]
    return parts, left


def share(places: list[Place], buses: list[Bus], rule: Sharing) -> tuple[list[Part], list[Left]]:
    """Every place shared among the buses, see the module text.

    Raises:
        PotentialError: the rule is not complete, or no bus takes part.
    """
    if not rule.method or (rule.method == REGION and not (rule.within and rule.regionColumn)):
        raise PotentialError("Choose how the potential is shared: by nearest bus, or by region with the region column of the buses and the rule within a region.")
    if not places:
        return [], []
    if not buses:
        raise PotentialError("No bus with coordinates takes part.")
    v = sphere.unit([b.lat for b in buses], [b.lon for b in buses])
    if rule.method == NEAREST:
        return _nearest(places, list(range(len(places))), buses, list(range(len(buses))), v, rule.maxDistanceKm)
    by_region, groups = defaultdict(list), defaultdict(list)
    for k, b in enumerate(buses):
        by_region[b.region].append(k)
    for i, p in enumerate(places):
        groups[p.region].append(i)
    parts: list[Part] = []
    left: list[Left] = []
    for region, which in groups.items():
        own = by_region.get(region) if region else None
        if not own:
            left += [Left(i, 1.0, f"no bus in region {region}" if region else "it has no region") for i in which]
            continue
        got = _nearest(places, which, buses, own, v, rule.maxDistanceKm) if rule.within == NEAREST else _among(places, which, buses, own, v, rule.maxDistanceKm, rule.within == "load")
        parts += got[0]
        left += got[1]
    return parts, left
