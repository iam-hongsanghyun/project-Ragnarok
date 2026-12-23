r"""Reserve by region: a product with one requirement per region, and a stated amount that regions may hold for each other.

``regionColumn`` of ``reserveConfig``, or of a product in ``reserveConfig.products``, names a column of the sheet ``buses``. Its values are the
regions, the same idea as ``pasaRegionColumn`` of the chain. Blank: one requirement for the whole system, and nothing here is added.

``regions`` states what differs: ``[{region, requirementType, fraction, requirementMw, windError, solarError, shortfallPrice}]``. A blank field has
the value of the product, a region without a row has all of them, and ``requirementType`` ``none`` is a region without a requirement.
``regionSharing`` states who may hold for whom: ``[{to, from, mostMw}]``. ``from`` blank: all other regions together. Blank or 0 MW: nothing.

Algorithm:
    Region :math:`z` has the requirement :math:`R_{z,t}` of :mod:`.reserves`, from the load, the units and the wind and solar at its buses. With
    :math:`H_{z,t} = \sum_{g \in z} r_{g,t}`, the reserve held at its buses, and :math:`x_{y,z,t} \ge 0`, what is held in :math:`y` for :math:`z`:

    $$ H_{z,t} - \sum_{y} x_{z,y,t} + \sum_{y} x_{y,z,t} + s_{z,t} \ge R_{z,t}, \qquad \sum_{y} x_{z,y,t} \le H_{z,t} $$
    $$ x_{y,z,t} \le \overline X_{y,z}, \qquad \sum_{y} x_{y,z,t} \le \overline X_{z} $$
    ASCII: H[z] - sum_y x[z,y] + sum_y x[y,z] + s[z] >= R[z];  sum_y x[z,y] <= H[z];  x[y,z] <= Xmax[y,z];  sum_y x[y,z] <= Xmax[z]

    So a MW is held by one unit and counts for one region. The second row keeps a region from passing on what it received, and from lending what
    is missing. A MW held for a product with regions counts for no other product, one for the whole system included: products share the
    capacity of a unit as they do without regions (:mod:`.products`).

    **Prices** (currency per MW and hour), with :math:`\lambda`, :math:`\mu \ge 0` the duals of the two rows, :math:`w_t \omega_{y(t)}` the weight in the
    objective:

    $$ \pi_{z,t} = \lambda_{z,t} / (w_t\,\omega_{y(t)}), \qquad \pi^{held}_{z,t} = (\lambda_{z,t} + \mu_{z,t}) / (w_t\,\omega_{y(t)}) $$
    ASCII: price[z] = lambda[z]/(w*omega);  held price[z] = (lambda[z] + mu[z])/(w*omega)

    :math:`\pi` is what one more MW of requirement in the region costs, :math:`\pi^{held}` what one more MW held there is worth; units are paid the
    latter. They differ only where a region holds all of its reserve for others. A region without a requirement has the second only.

    Units: :math:`H, x, s, R, \overline X` in MW; :math:`w` in h.

**What is where.** Generators and storage units: their bus. Loads: the bus in the sheet ``loads``, also when flexible demand moved them to a bus of
their own. Flexible demand: the bus it draws from. Plants with operating configurations: the bus they feed. The free capacity of lines between the
regions is not looked at: how a call spreads over a meshed network depends on where the units are and what failed. ``mostMw`` stands for it.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.pypsa.utils.shedding import shedding_names

COLUMN, ROWS, SHARING = "regionColumn", "regions", "regionSharing"
FIELDS = (COLUMN, ROWS, SHARING)
NONE = "none"
ROW_FIELDS = ("region", "requirementType", "fraction", "requirementMw", "windError", "solarError", "shortfallPrice")
SHARING_FIELDS = ("to", "from", "mostMw")
#: The variable of what is held for other regions (MW by snapshot and pair). No dash, so PyPSA does not store it (see :data:`.reserves.SHORTFALL`).
TRADED = "reserve_held_for_others"
LENT_ROW = "reserve_lent_is_held"
_PAIR = "reserve_pair"
_SHEET_OF = {"Generator": "generators", "StorageUnit": "storage_units", "Link": "links"}
#: Carriers of electric buses; the same as those of PASA.
_ELECTRIC = ("ac", "dc", "", "electricity")
_EPS = 1e-6


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or str(value).strip() == ""


def _name(value: Any) -> str:
    """The region a cell names; a number read from a workbook as 1.0 is region 1."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()


def stated(cfg: dict[str, Any] | None) -> bool:
    """Whether a product has regions."""
    return not _blank((cfg or {}).get(COLUMN))


# ── what the settings say ─────────────────────────────────────────────────────


def _of_region(cfg: dict[str, Any], row: dict[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """``(the product as this region has it, whether it asks for reserve)``."""
    from .reserves import PRODUCT_MARK, _number

    own = {k: v for k, v in (row or {}).items() if k != "region" and not _blank(v)}
    if own.get("requirementType") == NONE:
        own, asks = {k: v for k, v in own.items() if k != "requirementType"}, False
    else:
        asks = True
    out = {**{k: v for k, v in cfg.items() if k not in (*FIELDS, "products")}, **own, PRODUCT_MARK: True}
    if asks and out.get("requirementType") == "fixed":
        asks = any(_number(out, key, 0.0) > 0 for key in ("requirementMw", "windError", "solarError"))
    return out, asks


def _rows(cfg: dict[str, Any], key: str, fields: tuple[str, ...]) -> list[dict[str, Any]]:
    rows = cfg.get(key)
    if rows in (None, []):
        return []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"reserveConfig.{key} must be a list of rows with {', '.join(fields)}.")
    for i, r in enumerate(rows, start=1):
        if unknown := sorted(set(r) - set(fields)):
            raise ValueError(f"reserveConfig.{key}, row {i}: unknown field(s) {', '.join(unknown)}. The fields are {', '.join(fields)}.")
    return rows


def _limits(cfg: dict[str, Any]) -> tuple[dict[tuple[str, str], float], dict[str, float]]:
    """``({(from, to): MW}, {to: MW from all others together})`` as stated."""
    pairs: dict[tuple[str, str], float] = {}
    totals: dict[str, float] = {}
    for i, r in enumerate(_rows(cfg, SHARING, SHARING_FIELDS), start=1):
        where = f"reserveConfig.{SHARING}, row {i}"
        if _blank(r.get("to")):
            raise ValueError(f"{where}: state the region that receives the reserve (to).")
        to, source = _name(r["to"]), None if _blank(r.get("from")) else _name(r["from"])
        try:
            most = 0.0 if _blank(r.get("mostMw")) else float(r["mostMw"])
        except (TypeError, ValueError):
            most = math.nan
        if not math.isfinite(most) or most < 0:
            raise ValueError(f"{where}: mostMw must be a finite MW >= 0, got {r.get('mostMw')!r}. Blank or 0 = no sharing.")
        if source == to:
            raise ValueError(f"{where}: {to} cannot receive reserve from itself.")
        if to in totals if source is None else (source, to) in pairs:
            raise ValueError(f"{where}: {to} from {source or 'all others'} is stated twice.")
        if source is None:
            totals[to] = most
        else:
            pairs[source, to] = most
    for (source, to), most in pairs.items():
        if most > 0 and totals.get(to) == 0:
            raise ValueError(f"reserveConfig.{SHARING}: {to} may receive {most:g} MW from {source}, but 0 MW from all others together. Remove one of the two rows.")
    return pairs, totals


def validate(cfg: dict[str, Any]) -> None:
    """Refuse regions that cannot be honoured as written (``ValueError``). What needs the buses is in :func:`check_model`."""
    from .reserves import validate_reserve_config

    if not stated(cfg):
        if set_ := [k for k in (ROWS, SHARING) if cfg.get(k)]:
            raise ValueError(f"reserveConfig.{set_[0]} is stated without reserveConfig.{COLUMN}, the column of the sheet buses that names the region.")
        return
    seen: set[str] = set()
    asks = _of_region(cfg, None)[1]
    for i, r in enumerate(_rows(cfg, ROWS, ROW_FIELDS), start=1):
        if _blank(r.get("region")):
            raise ValueError(f"reserveConfig.{ROWS}, row {i}: name the region.")
        name = _name(r["region"])
        if name in seen:
            raise ValueError(f"reserveConfig.{ROWS}: region {name} is stated twice.")
        seen.add(name)
        for key in ("fraction", "requirementMw", "windError", "solarError"):
            try:
                good = _blank(r.get(key)) or 0 <= float(r[key]) < math.inf
            except (TypeError, ValueError):
                good = False
            if not good:
                raise ValueError(f"region {name}: {key} must be a number of 0 or more, got {r[key]!r}. Blank = the value of the product.")
        merged, here = _of_region(cfg, r)
        asks = asks or here
        if here or not _blank(r.get("requirementType")) and r["requirementType"] != NONE:
            if cfg.get("direction") == "down" and merged.get("requirementType") in ("largestUnit", "both"):
                raise ValueError(f"region {name}: the largest unit is an upward requirement. Use fraction or fixed for a downward product.")
            if merged.get("requirementType") in ("fraction", "both") and "direction" in cfg and _blank(merged.get("fraction")):
                raise ValueError(f"region {name}: requirementType {merged['requirementType']} needs fraction.")
            try:
                validate_reserve_config(merged)
            except ValueError as exc:
                raise ValueError(f"region {name}: {exc}") from None
    if not asks:
        raise ValueError(f"no region asks for reserve: state requirementMw for the product, or a requirement for a region (reserveConfig.{ROWS}).")
    _limits(cfg)


# ── the regions of a model ────────────────────────────────────────────────────


def _sheet(model: dict[str, Any] | None, name: str) -> list[dict[str, Any]]:
    return [r for r in ((model or {}).get(name) or []) if isinstance(r, dict) and not _blank(r.get("name"))]


def _cells(model: dict[str, Any] | None, column: str) -> dict[str, str | None]:
    """Region of every bus of the sheet, ``None`` for a blank cell. Without any value: ``ValueError`` with the columns there are."""
    rows = _sheet(model, "buses")
    cells = {str(r["name"]): None if _blank(r.get(column)) else _name(r[column]) for r in rows}
    if not any(cells.values()):
        known = sorted({k for r in rows for k, v in r.items() if k != "name" and not _blank(v)})
        raise ValueError(f"the sheet buses has no values in a column {column!r} ({COLUMN}). Columns with values: {', '.join(known) or 'none'}.")
    return cells


def _check_names(cfg: dict[str, Any], known: Iterable[str]) -> None:
    pairs, totals = _limits(cfg)
    used = [_name(r["region"]) for r in cfg.get(ROWS) or []] + [x for pair in pairs for x in pair] + list(totals)
    if unknown := sorted(set(used) - set(known)):
        raise ValueError(f"no bus has {', '.join(unknown)} in the column {cfg[COLUMN]!r}. The regions are {', '.join(sorted(set(known)))}.")


def check_model(cfg: dict[str, Any], model: dict[str, Any]) -> None:
    """Refuse regions that the buses do not have, and electric buses without one that carry a load or a unit (``ValueError``)."""
    column = str(cfg[COLUMN]).strip()
    cells = _cells(model, column)
    _check_names(cfg, [r for r in cells.values() if r])
    carriers = {str(r["name"]): "" if _blank(r.get("carrier")) else str(r["carrier"]).strip().lower() for r in _sheet(model, "buses")}
    electric = {b for b, c in carriers.items() if c in _ELECTRIC} or set(carriers)
    used = {str(r.get("bus")) for sheet in ("loads", "generators", "storage_units") for r in _sheet(model, sheet)}
    if lost := [b for b, region in cells.items() if region is None and b in electric and b in used]:
        raise ValueError(f"{len(lost)} electric bus(es) with loads or units have no value in the column {column!r}, so their load would count in no "
                         f"requirement and their units could hold nothing: {', '.join(lost[:10])}{' ...' if len(lost) > 10 else ''}.")


@dataclass(frozen=True)
class Area:
    """What is in one region, by sheet."""

    generators: frozenset[str] = frozenset()
    storage_units: frozenset[str] = frozenset()
    links: frozenset[str] = frozenset()
    loads: frozenset[str] = frozenset()

    def has(self, sheet: str, name: Any) -> bool:
        return str(name) in getattr(self, sheet, frozenset())


@dataclass(frozen=True)
class Region:
    """One region of a product: its settings, whether it asks for reserve, and the suffix of its rows after that of the product."""

    name: str
    cfg: dict[str, Any] = field(compare=False)
    asks: bool
    area: Area
    suffix: str


@dataclass(frozen=True)
class Plan:
    """The regions of a product. ``pairs``: ``(from, to, MW)`` by position; ``totals``: position of a region -> MW from all others together."""

    column: str
    regions: list[Region]
    pairs: list[tuple[int, int, float]]
    totals: dict[int, float]
    outside: tuple[str, ...] = ()  # generators and storage units at buses without a region (of another carrier): they hold nothing

    def lends(self, i: int) -> bool:
        return any(a == i for a, _, _ in self.pairs)

    def used(self) -> list[int]:
        """Regions that ask for reserve or may hold it for another."""
        return [i for i, r in enumerate(self.regions) if r.asks or self.lends(i)]

    def holds(self, sheet: str, name: Any) -> bool:
        return any(self.regions[i].area.has(sheet, name) for i in self.used())


def _places(n: pypsa.Network, cells: dict[str, str | None], model: dict[str, Any] | None) -> dict[str, dict[str, str | None]]:
    """Region of everything that counts: sheet -> name -> region. A bus that a module added has the region of the buses that feed it, when it is one."""
    of = dict(cells)
    added = [str(b) for b in n.buses.index if str(b) not in cells]
    feeds: dict[str, list[str]] = {}
    for b0, b1 in zip(n.links["bus0"].astype(str), n.links["bus1"].astype(str), strict=True):
        feeds.setdefault(b1, []).append(b0)
    for _ in added:  # a chain of added buses is at most this long
        before = dict(of)
        for bus in added:
            found = {of.get(b) for b in feeds.get(bus, [])}
            of[bus] = found.pop() if len(found) == 1 else None
        if of == before:
            break
    home = {str(r["name"]): str(r.get("bus")) for r in _sheet(model, "loads")}
    return {
        "generators": {str(k): of.get(str(b)) for k, b in n.generators["bus"].items()},
        "storage_units": {str(k): of.get(str(b)) for k, b in n.storage_units["bus"].items()},
        # Flexible demand draws from bus0 into a bus of its own; a plant feeds bus1.
        "links": {str(k): of.get(str(a if str(b) in added else b)) for k, a, b in zip(n.links.index, n.links["bus0"], n.links["bus1"], strict=True)},
        "loads": {str(k): of.get(home.get(str(k), str(b))) for k, b in n.loads["bus"].items()},
    }


def plan(n: pypsa.Network, cfg: dict[str, Any], model: dict[str, Any] | None, suffix: str = "") -> Plan | None:
    """The regions of a product on the network ``n``; ``None`` without regions. Raises ``ValueError`` with the reason when they cannot be made."""
    if not stated(cfg):
        return None
    column = str(cfg[COLUMN]).strip()
    cells = _cells(model, column)
    names = sorted({r for r in cells.values() if r})
    _check_names(cfg, names)
    places = _places(n, cells, model)
    rows = {_name(r["region"]): r for r in cfg.get(ROWS) or []}
    regions = []
    for i, name in enumerate(names, start=1):
        own, asks = _of_region(cfg, rows.get(name))
        area = Area(**{sheet: frozenset(k for k, r in of.items() if r == name) for sheet, of in places.items()})
        regions.append(Region(name, own, asks, area, f"{suffix}_z{i}"))
    pairs, totals = _limits(cfg)
    at = {name: i for i, name in enumerate(names)}
    allowed = []
    for to, region in enumerate(regions):
        for source in range(len(regions)):
            most = pairs.get((names[source], region.name), totals.get(region.name, 0.0))
            if source != to and region.asks and most > 0:
                allowed.append((source, to, most))
    shed = shedding_names(n.generators)
    outside = tuple(k for sheet in ("generators", "storage_units") for k, r in places[sheet].items() if r is None and k not in shed)
    return Plan(column, regions, allowed, {at[k]: mw for k, mw in totals.items() if mw > 0 and regions[at[k]].asks}, outside)


# ── in the model ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Traded:
    """Where the solution of one region is in the model: the variable, the positions of what comes in and goes out, and the row of what it lends."""

    variable: str
    into: list[int]
    out: list[int]
    row: str | None


def require(n: pypsa.Network, found: Plan, reserve_cfg: dict[str, Any], snapshots: Any, held: list[Any], eligible: list[str], solved: Any, notes: list[str],
            suffix: str) -> list[str]:
    """The requirement of every region, and what they hold for each other. Arguments and result as :func:`.reserves.require`."""
    import xarray as xr

    from . import reserves as base

    m = n.model
    gen_p = m["Generator-p"]
    per_snapshot = gen_p.labels.isel({next(d for d in gen_p.dims if d != "snapshot"): 0}, drop=True)
    traded = None
    if found.pairs:
        coords = {**per_snapshot.coords, _PAIR: pd.RangeIndex(len(found.pairs), name=_PAIR)}
        shape = (len(snapshots), len(found.pairs))
        most = np.broadcast_to(np.array([p[2] for p in found.pairs], dtype=float), shape)
        traded = m.add_variables(lower=xr.DataArray(np.zeros(shape), coords=coords, dims=["snapshot", _PAIR]),
                                 upper=xr.DataArray(most.copy(), coords=coords, dims=["snapshot", _PAIR]), name=TRADED + suffix)

    def total(at: list[int]) -> Any:
        return traded.isel({_PAIR: at}).sum(_PAIR)  # type: ignore[union-attr]

    def of_region(variable: Any, keep: Any) -> Any | None:
        dim = next(d for d in variable.dims if d != "snapshot")
        sheet = _SHEET_OF[str(variable.name).split("-")[0]]
        names = [x for x in variable.indexes[dim] if keep(sheet, x)]
        return variable.sel({dim: names}) if names else None

    words = []
    used = found.used()
    for i in used:
        region = found.regions[i]
        here = [v for v in (of_region(r, region.area.has) for r in held) if v is not None]
        into, out = ([k for k, p in enumerate(found.pairs) if p[end] == i] for end in (1, 0))
        row = None
        if out:
            row = LENT_ROW + region.suffix
            sums = [r.sum(next(d for d in r.dims if d != "snapshot")) for r in here]
            m.add_constraints(sum((-1.0 * s for s in sums), 1.0 * total(out)) <= 0, name=row)
        if i in found.totals and sum(found.pairs[k][2] for k in into) > found.totals[i]:
            m.add_constraints(total(into) <= found.totals[i], name=f"reserve_most_from_others{region.suffix}")
        where = Traded(TRADED + suffix, into, out, row)
        extra = ([1.0 * total(into)] if into else []) + ([-1.0 * total(out)] if out else [])
        mine = [g for g in eligible if region.area.has("generators", g)]
        try:
            parts = base.require_one(n, region.cfg, snapshots, here, mine, solved, notes, region.suffix, region=region, extra=extra, traded=where, can_receive=bool(into))
        except ValueError as exc:
            raise ValueError(f"region {region.name}: {exc}") from None
        words.append(f"{region.name}: {' + '.join(parts)}" if parts else f"{region.name}: none")
    for r in held:  # what is in no region, or in one that has no use for it, holds nothing
        if (idle := of_region(r, lambda sheet, x: not found.holds(sheet, x))) is not None:
            m.add_constraints(idle <= 0, name=f"reserve_no_region{suffix}_{str(r.name).replace('-', '_')}")
    if solved is not None:
        solved.of(suffix).plan = found
    if found.outside:
        notes.append(f"Operating reserve by region: {len(found.outside)} unit(s) at buses without a value in the column {found.column!r} hold none: "
                     f"{', '.join(found.outside[:10])}{' ...' if len(found.outside) > 10 else ''}.")
    quiet = [r.name for i, r in enumerate(found.regions) if i not in used]
    shared = [f"{found.regions[a].name} for {found.regions[b].name} up to {mw:g} MW" for a, b, mw in found.pairs]
    return [f"by region of the column {found.column!r} ({'; '.join(words)}" + (f"; no requirement in {', '.join(quiet)}" if quiet else "") + ")"
            + (f", with reserve held in {', '.join(shared)}" if shared else ", each region on its own")]
