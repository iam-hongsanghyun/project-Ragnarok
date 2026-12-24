"""Which part of the system owns an asset, and what the parts and the chain give the outage calculation.

A part (network, generation, renewables, storage) registers in ``backend/<part>/outages/hooks.py``: which rows of the workbook are its own and which of them
can fail. It then shows only those (:mod:`.view`). The calculation stands in this folder once and asks here; it imports no part.

An asset has one part or none. None: load shedding, and links and processes that give no electricity, as an electrolyser. What has no part is still
calculated as its columns say, and it is listed with the whole system.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from backend.app.hook_registry import module_hooks as mh
from backend.app.utils.coerce import number
from backend.app.utils.electric import electric_names
from backend.app.utils.shedding import is_shedding

Row = dict[str, Any]
Key = tuple[str, str]  # (sheet, name)

#: When an asset fails at random. DEFAULT: always, with the default rate where its own cell is blank. STATED: only when it states a rate. NEVER.
DEFAULT, STATED, NEVER = "default", "stated", "never"

#: Chain settings (keys of ``ragnarok:chain:settings``) by what they do. Each is one value for the whole system.
SAMPLING = ("outages", "outageSamples", "outagePick", "outageSeed", "defaultRepairHours", "largeUnitWarnPct")
PLACING = ("placeMethod", "placeSeconds", "zeroRunHours", "pasaReserve")


class OutageSettings(Protocol):
    """The values :mod:`.units` and :mod:`.maintenance` read; the settings of the chain have them."""

    @property
    def default_outage_rate(self) -> float: ...
    @property
    def default_repair_hours(self) -> float: ...
    @property
    def large_unit_warn_pct(self) -> float: ...
    @property
    def zero_run_hours(self) -> float: ...
    @property
    def place_method(self) -> str: ...
    @property
    def place_seconds(self) -> float: ...


class Assets:
    """The rows of a workbook and what a link connects, read from the sheets alone."""

    def __init__(self, model: dict[str, Any]) -> None:
        self.model = model
        self.buses = {str(b.get("name")): b for b in self.rows("buses")}
        carriers = {name: str(b.get("carrier") or "") for name, b in self.buses.items()}
        direct = {str(r.get("bus")) for sheet in ("loads", "generators", "storage_units") for r in self.rows(sheet)}
        #: Buses with a store and nothing else than links: the inside of a storage.
        self.inside_store = {str(r.get("bus")) for r in self.rows("stores")} - direct
        self.electric = electric_names(carriers) - self.inside_store

    def rows(self, sheet: str) -> list[Row]:
        return [r for r in self.model.get(sheet) or [] if isinstance(r, dict)]

    def between_electric(self, row: Row) -> bool:
        """A link that carries electricity from one electric bus to another."""
        return str(row.get("bus0")) in self.electric and str(row.get("bus1")) in self.electric

    def of_store(self, row: Row) -> bool:
        """A link that charges or discharges a store."""
        a, b = str(row.get("bus0")), str(row.get("bus1"))
        return (a in self.inside_store and b in self.electric) or (b in self.inside_store and a in self.electric)

    def gives_power(self, sheet: str, row: Row) -> bool:
        """A link or process that gives electricity made from something else."""
        ports = {c: str(v) for c, v in row.items() if c.startswith("bus") and c[3:].isdigit()}
        if sheet == "processes":
            return any(bus in self.electric and number(row.get(f"rate{c[3:]}")) > 0 for c, bus in ports.items())
        return ports.get("bus0") not in self.electric and not self.of_store(row) and any(bus in self.electric for c, bus in ports.items() if c != "bus0")


@dataclass(frozen=True)
class Part:
    """What one part registers.

    Attributes:
        key: name of the part, as its folder.
        sheets: the sheets its assets stand in, in the order they are shown.
        owns: ``(assets, sheet, row)``: whether this asset is its own. Load shedding is never asked for.
        settings: the chain settings that act on its assets.
        note: what a user can and cannot set for them, in one or two sentences.
        fails: ``(assets, sheet, row)``: :data:`DEFAULT`, :data:`STATED` or :data:`NEVER`.
    """

    key: str
    sheets: tuple[str, ...]
    owns: Callable[[Assets, str, Row], bool]
    settings: tuple[str, ...]
    note: str
    fails: Callable[[Assets, str, Row], str] = lambda _assets, _sheet, _row: STATED


_parts: dict[str, Part] = {}


def register(part: Part) -> None:
    if part.key in _parts:
        raise mh.HookConflict(f"outages: the part {part.key!r} is already registered")
    _parts[part.key] = part


def registered() -> list[Part]:
    """Every part, by name."""
    mh.load_modules()
    return [_parts[k] for k in sorted(_parts)]


def get(key: str) -> Part:
    """The part ``key``; a ``ValueError`` that names the parts there are."""
    found = {p.key: p for p in registered()}
    if key not in found:
        raise ValueError(f"no part {key!r}; the parts with outages are {', '.join(found)}.")
    return found[key]


def owner(assets: Assets, sheet: str, row: Row) -> Part | None:
    """The part an asset belongs to."""
    if sheet == "generators" and is_shedding(row.get("name"), row.get("carrier")):
        return None
    return next((p for p in registered() if sheet in p.sheets and p.owns(assets, sheet, row)), None)


def fails(assets: Assets, sheet: str, row: Row) -> str:
    """Whether an asset fails at random: as its part says, else only when it states a rate. Load shedding never does."""
    if sheet == "generators" and is_shedding(row.get("name"), row.get("carrier")):
        return NEVER
    part = owner(assets, sheet, row)
    return STATED if part is None else part.fails(assets, sheet, row)


def members(model: dict[str, Any], key: str) -> dict[Key, Row]:
    """The assets of one part, ``{(sheet, name): row}``, in the order of the workbook."""
    part, assets = get(key), Assets(model)
    return {(s, str(r["name"])): r for s in part.sheets for r in assets.rows(s) if r.get("name") and owner(assets, s, r) is part}


# ── what the chain gives ─────────────────────────────────────────────────────

_readers: dict[str, Callable[..., Any]] = {}


def register_reader(what: str, reader: Callable[..., Any]) -> None:
    """``reserve``: ``(network, model, options, settings) -> Share``, the operating reserve that the placement keeps free. ``settings``:
    ``(app state) -> rows``, the settings of the chain as the screen shows them."""
    _readers[what] = reader


def reader(what: str) -> Callable[..., Any] | None:
    mh.load_modules()
    return _readers.get(what)
