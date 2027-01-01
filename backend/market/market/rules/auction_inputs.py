"""The sheets of the auction: offers per generator, block offers and limits between zones. Read, checked, and laid out over the snapshots.

``RAGNAROK_AuctionOffers``
    ``generator``, ``price`` (currency/MWh), ``quantity`` (MW), ``from``, ``to`` (first and last snapshot, blank = always), ``basis``
    (blank = a price, ``cost`` = added to the unit's cost of the hour, ``cost_share`` = a share of that cost added to it: 0.1 is cost + 10 %). Every row that covers a snapshot is one step of the offer.
``RAGNAROK_AuctionBlocks``
    ``name``, ``generator``, ``price``, ``quantity``, ``from``, ``to``, ``repeat`` (blank, ``daily`` or ``weekly``), ``min_accept`` (share 0-1, blank = all or
    nothing), ``parent`` (accepted only when that block is), ``group`` (at most one of a group).
``RAGNAROK_AuctionLimits``
    ``from_zone``, ``to_zone``, ``capacity`` (MW), ``capacity_back`` (MW, blank = the same).
``RAGNAROK_AuctionReserves``
    ``product`` (name of a reserve product of the run), ``unit`` (generator or storage unit), ``price`` (currency per MW and hour), ``quantity``
    (MW, blank = all it can hold), ``from``, ``to``. Every row that covers a snapshot is one step.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

read_time = use("utils.read_time")

OFFERS, BLOCKS, LIMITS = "RAGNAROK_AuctionOffers", "RAGNAROK_AuctionBlocks", "RAGNAROK_AuctionLimits"
RESERVES = "RAGNAROK_AuctionReserves"
#: The columns that name a row, per sheet (one change of a row finds it by these).
KEYS = {OFFERS: ("generator", "from", "to", "price"), BLOCKS: ("name",), LIMITS: ("from_zone", "to_zone"),
        RESERVES: ("product", "unit", "from", "to", "price")}
COLUMNS = {
    OFFERS: ("generator", "price", "quantity", "from", "to", "basis"),
    BLOCKS: ("name", "generator", "price", "quantity", "from", "to", "repeat", "min_accept", "parent", "group"),
    LIMITS: ("from_zone", "to_zone", "capacity", "capacity_back"),
    RESERVES: ("product", "unit", "price", "quantity", "from", "to"),
}


BASES = ("cost", "cost_share")
#: Days between the copies of a block.
EVERY = {"daily": 1, "weekly": 7}


@dataclass(frozen=True)
class OfferRow:
    generator: str
    price: float
    quantity: float
    start: pd.Timestamp | None
    end: pd.Timestamp | None
    basis: str  # one of BASES

    def of(self, cost: np.ndarray) -> np.ndarray:
        """The offered price, with the unit's cost of each hour (currency/MWh)."""
        if self.basis == "cost_share":
            return cost + self.price * np.abs(cost)
        return self.price + (cost if self.basis == "cost" else np.zeros(len(cost)))


@dataclass(frozen=True)
class BlockRow:
    name: str
    generator: str
    price: float
    quantity: float
    start: pd.Timestamp
    end: pd.Timestamp
    repeat: str  # one of EVERY, blank = once
    min_accept: float
    parent: str
    group: str


@dataclass(frozen=True)
class LimitRow:
    start: str
    end: str
    forward: float
    back: float


@dataclass(frozen=True)
class ReserveRow:
    product: str
    unit: str
    price: float
    quantity: float  # inf = all it can hold
    start: pd.Timestamp | None
    end: pd.Timestamp | None


@dataclass(frozen=True)
class AuctionSheets:
    offers: list[OfferRow]
    blocks: list[BlockRow]
    limits: list[LimitRow]
    reserves: list[ReserveRow]


@dataclass(frozen=True)
class PlacedBlock:
    """One block on the snapshots of the run. A row that repeats gives one per day or week."""

    row: BlockRow
    name: str
    hours: np.ndarray
    parent: str
    group: str


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or not str(value).strip()


def _text(value: Any) -> str:
    return "" if _blank(value) else f"{value:g}" if isinstance(value, float) else str(value).strip()


def _number(row: dict[str, Any], column: str, where: str, *, least: float | None = None, default: float | None = None) -> float:
    value = row.get(column)
    if _blank(value):
        if default is None:
            raise ValueError(f"{where}: {column} is missing")
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: {column} must be a number, not {value!r}") from None
    if not math.isfinite(number) or (least is not None and number < least):
        raise ValueError(f"{where}: {column} must be {'a finite number' if least is None else f'{least:g} or more'}, not {value!r}")
    return number


def _time(row: dict[str, Any], column: str, where: str, *, required: bool = False) -> pd.Timestamp | None:
    value = row.get(column)
    if _blank(value):
        if required:
            raise ValueError(f"{where}: {column} is missing (the first and the last snapshot of the block)")
        return None
    try:
        return read_time(value, f"{where}: {column}").tz_localize(None)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: {column} must be a date and time, not {value!r}") from None


def _choice(row: dict[str, Any], column: str, allowed: tuple[str, ...], where: str) -> str:
    value = _text(row.get(column)).lower()
    if value and value not in allowed:
        raise ValueError(f"{where}: {column} must be blank or {' or '.join(allowed)}, not {value!r}")
    return value


def _rows(model: dict[str, Any], sheet: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for i, r in enumerate(model.get(sheet) or [], start=1):
        if isinstance(r, dict) and not all(_blank(v) for v in r.values()):
            if unknown := sorted(set(map(str, r)) - set(COLUMNS[sheet])):
                raise ValueError(f"{sheet}, row {i}: unknown column {', '.join(unknown)}. The columns are {', '.join(COLUMNS[sheet])}")
            out.append((f"{sheet}, row {i}", r))
    return out


def _order(start: pd.Timestamp | None, end: pd.Timestamp | None, where: str) -> None:
    if start is not None and end is not None and end < start:
        raise ValueError(f"{where}: to is before from")


def covered(row: OfferRow | ReserveRow, times: pd.DatetimeIndex) -> np.ndarray:
    """Positions of the snapshots that the row covers."""
    inside = np.ones(len(times), bool)
    if row.start is not None:
        inside &= times >= row.start
    if row.end is not None:
        inside &= times <= row.end
    return np.flatnonzero(inside)


def read(model: dict[str, Any]) -> AuctionSheets:
    """The rows of the four sheets. Raises ``ValueError`` naming the row and what is wrong."""
    names = {_text(r.get("name")) for r in model.get("generators") or [] if isinstance(r, dict)}

    def generator(row: dict[str, Any], where: str) -> str:
        name = _text(row.get("generator"))
        if not name or name not in names:
            raise ValueError(f"{where}: {'generator is missing' if not name else f'the model has no generator {name!r}'}")
        return name

    offers = []
    for where, r in _rows(model, OFFERS):
        start, end = _time(r, "from", where), _time(r, "to", where)
        _order(start, end, where)
        offers.append(OfferRow(generator(r, where), _number(r, "price", where), _number(r, "quantity", where, least=0.0), start, end,
                               _choice(r, "basis", BASES, where)))
    blocks: list[BlockRow] = []
    for where, r in _rows(model, BLOCKS):
        name = _text(r.get("name"))
        if not name or any(b.name == name for b in blocks):
            raise ValueError(f"{where}: {'name is missing' if not name else f'two blocks have the name {name!r}'}")
        start, end = _time(r, "from", where, required=True), _time(r, "to", where, required=True)
        _order(start, end, where)
        share = _number(r, "min_accept", where, least=0.0, default=1.0)
        if share > 1.0:
            raise ValueError(f"{where}: min_accept is a share from 0 to 1, not {share:g}")
        repeat = _choice(r, "repeat", tuple(EVERY), where)
        if repeat and end - start >= pd.Timedelta(days=EVERY[repeat]):  # type: ignore[operator]
            raise ValueError(f"{where}: a {repeat} block must be shorter than a {'day' if repeat == 'daily' else 'week'}, or it would overlap its own copy")
        blocks.append(BlockRow(name, generator(r, where), _number(r, "price", where), _number(r, "quantity", where, least=0.0), start, end,  # type: ignore[arg-type]
                               repeat, share, _text(r.get("parent")), _text(r.get("group"))))
    _check_parents(blocks)
    limits: list[LimitRow] = []
    for where, r in _rows(model, LIMITS):
        a, b = _text(r.get("from_zone")), _text(r.get("to_zone"))
        if not a or not b or a == b:
            raise ValueError(f"{where}: from_zone and to_zone must be two different zones")
        if any({x.start, x.end} == {a, b} for x in limits):
            raise ValueError(f"{where}: the pair {a} - {b} is stated twice. One row holds both directions (capacity, capacity_back)")
        forward = _number(r, "capacity", where, least=0.0)
        limits.append(LimitRow(a, b, forward, _number(r, "capacity_back", where, least=0.0, default=forward)))
    stores = {_text(r.get("name")) for r in model.get("storage_units") or [] if isinstance(r, dict)}
    reserves = []
    for where, r in _rows(model, RESERVES):
        product, unit = _text(r.get("product")), _text(r.get("unit"))
        if not product:
            raise ValueError(f"{where}: product is missing (the name of a reserve product, as the reserve settings state it)")
        if not unit or unit not in names | stores:
            raise ValueError(f"{where}: {'unit is missing' if not unit else f'the model has no generator or storage unit {unit!r}'}")
        if unit in names and unit in stores:
            raise ValueError(f"{where}: a generator and a storage unit are both called {unit!r}. Rename one of them")
        start, end = _time(r, "from", where), _time(r, "to", where)
        _order(start, end, where)
        # The requirement is a least amount, so an offer below 0 is bought in full, also above the requirement (the run says so).
        reserves.append(ReserveRow(product, unit, _number(r, "price", where),
                                   math.inf if _blank(r.get("quantity")) else _number(r, "quantity", where, least=0.0), start, end))
    return AuctionSheets(offers, blocks, limits, reserves)


def _check_parents(blocks: list[BlockRow]) -> None:
    by_name = {b.name: b for b in blocks}
    for group in sorted({b.group for b in blocks if b.group}):
        if len({b.repeat for b in blocks if b.group == group}) > 1:
            raise ValueError(f"{BLOCKS}: the blocks of group {group!r} must have the same repeat")
    for b in blocks:
        if not b.parent:
            continue
        if b.parent not in by_name:
            raise ValueError(f"{BLOCKS}: block {b.name!r} depends on {b.parent!r}, which does not exist")
        if by_name[b.parent].repeat != b.repeat:
            raise ValueError(f"{BLOCKS}: block {b.name!r} and the block it depends on, {b.parent!r}, must have the same repeat")
        seen, up = {b.name}, b.parent
        while up:
            if up in seen:
                raise ValueError(f"{BLOCKS}: the blocks {', '.join(sorted(seen))} depend on each other in a circle")
            seen.add(up)
            up = by_name[up].parent if up in by_name else ""


def place_blocks(blocks: list[BlockRow], times: pd.DatetimeIndex) -> tuple[list[PlacedBlock], list[str]]:
    """The blocks on the snapshots, and the names of those that are not offered because a part of them lies outside the run."""
    placed: list[PlacedBlock] = []
    outside: list[str] = []
    if not len(times):
        return placed, outside
    step = times[1] - times[0] if len(times) > 1 else pd.Timedelta(0)
    first, last = times[0], times[-1]
    starts = {b.name: b.start for b in blocks}
    for b in blocks:
        shifts = [0]
        step_of = pd.Timedelta(days=EVERY.get(b.repeat, 1))
        if b.repeat:
            shifts = list(range(math.floor((first - b.end) / step_of), math.ceil((last - b.start) / step_of) + 1))
        for k in shifts:
            move = k * step_of
            start, end = b.start + move, b.end + move
            hours = np.flatnonzero((times >= start) & (times <= end))
            if not len(hours):
                if not b.repeat:  # the copies of a block that repeats are only made for the run
                    outside.append(b.name)
                continue
            tag = f" {start:%Y-%m-%d}" if b.repeat else ""
            # A block that starts before the run or ends after its last snapshot would be offered only in part.
            if start <= first - max(step, pd.Timedelta(seconds=1)) or end >= last + max(step, pd.Timedelta(seconds=1)):
                outside.append(b.name + tag)
                continue
            parent = f"{b.parent} {starts[b.parent] + move:%Y-%m-%d}" if b.parent and b.repeat else b.parent
            placed.append(PlacedBlock(b, b.name + tag, hours, parent, b.group and b.group + tag))
    known = {p.name for p in placed}
    # A block whose parent is not offered cannot be accepted.
    while missing := [p for p in placed if p.parent and p.parent not in known]:
        gone = {p.name for p in missing}
        outside += sorted(gone)
        placed = [p for p in placed if p.name not in gone]
        known = {p.name for p in placed}
    return placed, outside

