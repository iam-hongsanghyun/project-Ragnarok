"""Seed a physical-risk :class:`Portfolio` from a Ragnarok PyPSA model dict.

Pure and testable: no I/O, no store access. One :class:`Asset` per unit of the components asked for (generators and
storage units unless stated), located at its bus ``x`` (lon) / ``y`` (lat); a branch is the line between its two buses. Units whose bus
lacks coordinates are skipped (flagged in the returned notes).
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from .entities import Asset, Portfolio, VulnerabilityClass

# carrier substring -> vulnerability class. First match wins; DEFAULT otherwise.
# Keeps the fuel taxonomy small and obvious — refined by the real library later.
_CARRIER_CLASS_RULES: tuple[tuple[str, str], ...] = (
    ("wind", VulnerabilityClass.RENEWABLE.value),
    ("solar", VulnerabilityClass.RENEWABLE.value),
    ("pv", VulnerabilityClass.RENEWABLE.value),
    ("hydro", VulnerabilityClass.HYDRO.value),
    ("ror", VulnerabilityClass.HYDRO.value),
    ("run_of_river", VulnerabilityClass.HYDRO.value),
    ("coal", VulnerabilityClass.THERMAL.value),
    ("lignite", VulnerabilityClass.THERMAL.value),
    ("gas", VulnerabilityClass.THERMAL.value),
    ("ocgt", VulnerabilityClass.THERMAL.value),
    ("ccgt", VulnerabilityClass.THERMAL.value),
    ("oil", VulnerabilityClass.THERMAL.value),
    ("nuclear", VulnerabilityClass.THERMAL.value),
    ("biomass", VulnerabilityClass.THERMAL.value),
    ("geothermal", VulnerabilityClass.THERMAL.value),
    ("battery", VulnerabilityClass.GRID.value),
    ("storage", VulnerabilityClass.GRID.value),
    ("h2", VulnerabilityClass.GRID.value),
    ("hydrogen", VulnerabilityClass.GRID.value),
)


# Component sheet -> (kind of its assets, size column).
COMPONENTS: dict[str, tuple[str, str]] = {
    "generators": ("generator", "p_nom"),
    "storage_units": ("storage", "p_nom"),
    "stores": ("store", "e_nom"),
    "links": ("link", "p_nom"),
    "lines": ("line", "s_nom"),
    "transformers": ("transformer", "s_nom"),
}
SEEDED = ("generators", "storage_units")
# Where the value of an asset comes from: the column that is read; "" = the value per MW alone, None = the first of the two that is filled.
VALUE_BASES: dict[str, tuple[str, ...]] = {
    "auto": ("overnight_cost", "capital_cost"), "overnight_cost": ("overnight_cost",), "capital_cost": ("capital_cost",), "per_mw": (),
}


def vulnerability_class_for(carrier: str, of_carrier: Mapping[str, str] | None = None) -> str:
    """The class of a carrier: the one stated in ``of_carrier``, else by the words in its name (DEFAULT when unmatched)."""
    if of_carrier and carrier in of_carrier:
        return of_carrier[carrier]
    c = (carrier or "").strip().lower()
    for needle, vclass in _CARRIER_CLASS_RULES:
        if needle in c:
            return vclass
    return VulnerabilityClass.DEFAULT.value


def _num(value: Any) -> float | None:
    """Coerce a cell to a finite float, or None if blank / non-numeric / NaN / inf."""
    if value is None or value == "":
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _bus_coords(model: dict[str, list[dict[str, Any]]]) -> dict[str, tuple[float, float]]:
    """Map bus name -> (lon, lat) for buses carrying valid WGS84 ``x``/``y``.

    Buses whose coordinates fall outside the geographic range (e.g. a projected
    CRS in metres, as some PyPSA-Eur workflows store) are treated as
    unplaceable and dropped here — their units are then skipped and flagged
    downstream, rather than crashing the seed on the ``Asset`` lat/lon bounds.
    """
    coords: dict[str, tuple[float, float]] = {}
    for row in model.get("buses", []) or []:
        name = str(row.get("name", "")).strip()
        if not name:
            continue
        lon = _num(row.get("x"))
        lat = _num(row.get("y"))
        if lon is None or lat is None:
            continue
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            continue
        coords[name] = (lon, lat)
    return coords


def _asset_value(row: dict[str, Any], default_value_per_mw: float, basis: str = "auto", size: str = "p_nom") -> tuple[float, str]:
    """``(value at risk, where it comes from)``.

    With ``auto`` it is ``overnight_cost * p_nom`` (the upfront price, PyPSA's own column) when present and > 0, else
    ``capital_cost * p_nom``, else ``default_value_per_mw * p_nom``. Falls back to 0 when p_nom is missing or
    negative (a negative rating is meaningless for value-at-risk, and a negative
    value would violate ``Asset.value``'s ``ge=0`` bound).
    """
    nominal = max(0.0, _num(row.get(size)) or 0.0)
    if nominal == 0:
        return 0.0, "no size"
    for column in VALUE_BASES[basis]:
        cost = _num(row.get(column))
        if cost is not None and cost > 0:
            return round(cost * nominal, 2), column
    return round(max(0.0, default_value_per_mw) * nominal, 2), "per_mw"


def _assets_from_sheet(
    model: dict[str, list[dict[str, Any]]],
    sheet: str,
    coords: dict[str, tuple[float, float]],
    *,
    default_value_per_mw: float,
    basis: str,
    of_carrier: Mapping[str, str] | None,
    used: Counter[str],
    notes: list[str],
) -> list[Asset]:
    """Build one Asset per row of ``sheet`` that has a resolvable bus location."""
    assets: list[Asset] = []
    kind, size = COMPONENTS[sheet]
    for row in model.get(sheet, []) or []:
        name = str(row.get("name", "")).strip()
        if not name:
            continue
        buses = [str(row.get(c, "")).strip() for c in (("bus",) if "bus" in row or sheet in SEEDED else ("bus0", "bus1"))]
        ends = [coords[b] for b in buses if b in coords]
        if len(ends) < len(buses):
            missing = next(b for b in buses if b not in coords)
            notes.append(f"{kind} '{name}' skipped: bus '{missing}' has no x/y coordinates.")
            continue
        lon, lat = (sum(e[i] for e in ends) / len(ends) for i in (0, 1))
        line = {"type": "LineString", "coordinates": [list(e) for e in ends]} if len(set(ends)) > 1 else None
        carrier = str(row.get("carrier", "")).strip()
        value, source = _asset_value(row, default_value_per_mw, basis, size)
        try:
            asset = Asset(
                name=name,
                kind=kind,
                lat=lat,
                lon=lon,
                value=value,
                vulnerabilityClass=vulnerability_class_for(carrier, of_carrier),
                carrier=carrier,
                geometry=line,
            )
        except ValidationError:
            # Belt-and-suspenders: one malformed row must never 500 the whole
            # seed — skip it and flag, consistent with the missing-coord path.
            notes.append(f"{kind} '{name}' skipped: could not build a valid asset from its row.")
            continue
        assets.append(asset)
        used[source] += 1
    return assets


def portfolio_from_model(
    model: dict[str, list[dict[str, Any]]],
    *,
    default_value_per_mw: float,
    currency: str,
    basis: str = "auto",
    of_carrier: Mapping[str, str] | None = None,
    components: Sequence[str] = SEEDED,
) -> tuple[Portfolio, list[str]]:
    """Map a Ragnarok PyPSA model dict onto a physical-risk :class:`Portfolio`.

    One :class:`Asset` per unit of ``components``. Returns the portfolio plus a list of human-readable notes: what each
    value was read from, and the units that could not be placed.
    """
    if wrong := [c for c in components if c not in COMPONENTS]:
        raise ValueError(f"{', '.join(wrong)} cannot be assets; use {', '.join(COMPONENTS)}")
    if basis not in VALUE_BASES:
        raise ValueError(f"value basis '{basis}' is not one of {', '.join(VALUE_BASES)}")
    coords = _bus_coords(model)
    notes: list[str] = []
    assets: list[Asset] = []
    used: Counter[str] = Counter()
    for sheet in components:
        assets += _assets_from_sheet(
            model, sheet, coords,
            default_value_per_mw=default_value_per_mw, basis=basis, of_carrier=of_carrier, used=used, notes=notes,
        )
    said = {
        "overnight_cost": "overnight_cost x size", "capital_cost": "capital_cost x size, which is a yearly cost and not a value",
        "per_mw": f"{default_value_per_mw:,.0f} {currency} per MW (or MWh of a store)", "no size": "0, because the sheet gives no size",
    }
    notes[:0] = [f"Value of {n} asset(s): {said[source]}." for source, n in used.items()]
    return Portfolio(currency=currency, assets=assets, notes=notes), notes
