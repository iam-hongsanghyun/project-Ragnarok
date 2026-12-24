"""What the plant types share: how a field of a spec is described, the fields every type has, and how a value, a bus, a size and a cost are read."""

from __future__ import annotations

import math
from typing import Any

from .registry import Ctx, PlantError

_AC = {"", "ac", "dc", "electricity", "elec", "power"}


def field(key: str, label: str, kind: str, default: Any, *, unit: str | None = None, advanced: bool = False, help: str | None = None,
          options: list[Any] | None = None, minimum: float | None = None, port: str | None = None, blank: str | None = None, columns: list[dict[str, Any]] | None = None,
          of: str | None = None, also: list[str] | None = None, noun: str | None = None) -> dict[str, Any]:
    """A spec field. ``port`` marks a connection: the role of the bus (``electricity`` / ``gas`` / ``h2`` / ``product``) or ``generators`` (a
    list of existing generators); ``blank`` says in words what leaving it empty does (the UI shows it as the empty option); ``columns`` are the fields of one row of a ``table`` field. In a row, ``row`` is the name of
    another row of the table and ``series`` a number or a time series. ``of`` names the table field whose rows a ``row`` field picks from (default its own table),
    ``also`` further values it offers; a field outside a table that has ``of`` belongs to that table and matters only when it has rows.
    ``noun`` is what one row of a table is called when its first column does not say it."""
    out: dict[str, Any] = {"key": key, "label": label, "kind": kind, "default": default, "advanced": advanced}
    for k, v in (("unit", unit), ("help", help), ("options", options), ("min", minimum), ("port", port), ("blank", blank), ("columns", columns), ("of", of), ("also", also), ("noun", noun)):
        if v is not None:
            out[k] = v
    return out


def common_fields(bus_label: str, bus_help: str) -> list[dict[str, Any]]:
    """Fields every type has; the electricity port is worded per type (it delivers, draws, or both)."""
    return [
        field("plantId", "Plant name", "text", "", help="Blank = generated from the type. Also the id every component carries in its `plant` column."),
        field("bus", bus_label, "bus", None, port="electricity", blank="first electricity bus", help=bus_help),
        *SIZING,
    ]


SIZING = [
    field("extendable", "Let the solver size it", "bool", False),
    field("pNom", "Capacity", "number", 100.0, unit="MW", minimum=0, help="Fixed size (net electric output; electrolyser input for P2X). Ignored when the solver sizes it."),
    field("pNomMax", "Maximum size", "number", None, unit="MW", advanced=True, minimum=0, help="Upper bound when the solver sizes it (blank = none)."),
    field("buildYear", "Commissioning year (build_year)", "number", None, unit="year", minimum=0,
          help="Written on EVERY sub-component row of this composite (and the fuel supplies it creates), so one value moves them all. Blank = none."),
    field("lifetime", "Lifetime", "number", None, unit="a", minimum=0,
          help="Written on every sub-component row, replacing each part's own lifetime (the same life for the whole asset). Blank = each part keeps its technology-data lifetime."),
    field("discountRate", "Discount rate", "number", None, unit="1/a", advanced=True,
          help="Written on every cost row as PyPSA's discount_rate (PyPSA annualises overnight_cost with it) and used to restate the BESS inverter at the storage lifetime. The Build view passes the Settings rate; blank = the data-file default."),
]


def num(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def opt(value: Any) -> float | None:
    out = num(value, 0.0)
    return out if out > 0 else None


def bound(value: Any) -> float | None:
    """An upper bound: a stated 0 is a bound of 0; only a blank (or a negative number) is none."""
    out = num(value, -1.0)
    return out if out >= 0 else None


def default_ac_bus(model: dict[str, list[dict[str, Any]]]) -> str | None:
    """First electricity-carrier bus, else the first bus (the Build conversions' rule)."""
    buses = model.get("buses") or []
    elec = next((b for b in buses if str(b.get("carrier") or "").strip().lower() in _AC), None)
    chosen = elec if elec is not None else (buses[0] if buses else None)
    return str(chosen.get("name")) if chosen and chosen.get("name") else None


def find_bus(ctx: Ctx, explicit: Any, carriers: tuple[str, ...]) -> str | None:
    """An explicit bus (must exist) or the first existing bus whose carrier is one of ``carriers`` (case-insensitive); ``None`` for a port the plant has of its own."""
    if explicit:
        if str(explicit) not in ctx.buses:
            raise PlantError(f"Bus {explicit!r} not found in the model.")
        return str(explicit)
    want = {c.lower() for c in carriers}
    if want & ctx.own_ports:
        return None
    for b in ctx.model.get("buses") or []:
        if str(b.get("carrier") or "").strip().lower() in want:
            return str(b.get("name"))
    return None


def size(spec: dict[str, Any]) -> tuple[bool, float, float | None]:
    ext = bool(spec.get("extendable"))
    return ext, num(spec.get("pNom")), bound(spec.get("pNomMax"))


def cost(P: dict[str, float], r: float, per_mw: float) -> dict[str, float]:
    """PyPSA's own cost split for ``per_mw`` overnight EUR per MW: ``overnight_cost``, ``fom_cost`` and ``discount_rate`` ``r`` (the
    scenario / Settings rate the caller passes; PyPSA refuses an ``overnight_cost`` row without one). ``capital_cost`` stays blank;
    ``lifetime`` is set on the row.

    ``fom_cost`` is per MW and year in the workbook; a run multiplies it by its own length (:mod:`backend.app.retirement.fixed_cost`)."""
    return {"overnight_cost": round(per_mw, 6), "fom_cost": round(per_mw * P["fom"] / 100.0, 6), "discount_rate": r}
