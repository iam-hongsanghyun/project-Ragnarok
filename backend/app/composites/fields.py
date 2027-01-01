"""What the plant types share: how a field of a spec is described, the fields every type has, and how a value, a bus, a size and a cost are read."""

from __future__ import annotations

import math
from typing import Any

from backend.app.hook_registry.table import use

from .registry import Ctx, PlantError

yes_no = use("utils.yes_no")

_AC = {"", "ac", "dc", "electricity", "elec", "power"}


def field(key: str, label: str, kind: str, default: Any, *, unit: str | None = None, advanced: bool = False, help: str | None = None,
          options: list[Any] | None = None, minimum: float | None = None, port: str | None = None, blank: str | None = None, columns: list[dict[str, Any]] | None = None,
          of: str | None = None, also: list[str] | None = None, noun: str | None = None, entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A spec field. ``port`` marks a connection: the role of the bus (``electricity`` / ``gas`` / ``h2`` / ``product``) or ``generators`` (a
    list of existing generators); ``blank`` says in words what leaving it empty does (the UI shows it as the empty option); ``columns`` are the fields of one row of a ``table`` field. In a row, ``row`` is the name of
    another row of the table and ``series`` a number or a time series. ``of`` names the table field whose rows a ``row`` field picks from (default its own table),
    ``also`` further values it offers; a field outside a table that has ``of`` belongs to that table and matters only when it has rows.
    ``noun`` is what one row of a table is called when its first column does not say it. ``entries`` are the numbers of a ``params`` field, one input each
    (:func:`.technologies.form_entries`); one with ``when`` (``{field: [values]}``) matters only while the fields it names have one of the values.
    A ``bool`` or ``select`` whose default is ``None`` is a choice the user has to make."""
    out: dict[str, Any] = {"key": key, "label": label, "kind": kind, "default": default, "advanced": advanced}
    for k, v in (("unit", unit), ("help", help), ("options", options), ("min", minimum), ("port", port), ("blank", blank), ("columns", columns), ("of", of), ("also", also), ("noun", noun), ("entries", entries)):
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
    field("pNom", "Capacity", "number", None, unit="MW", minimum=0, blank="must be stated, unless the solver sizes it",
          help="Fixed size (net electric output; electrolyser input for P2X). Ignored when the solver sizes it."),
    field("pNomMax", "Maximum size", "number", None, unit="MW", advanced=True, minimum=0, help="Upper bound when the solver sizes it (blank = none)."),
    field("buildYear", "Commissioning year (build_year)", "number", None, unit="year", minimum=0,
          help="Written on EVERY sub-component row of this composite (and the fuel supplies it creates), so one value moves them all. Blank = none."),
    field("lifetime", "Lifetime", "number", None, unit="a", minimum=0,
          blank="no end of life, or the lifetime stated for each part",
          help="Written on every sub-component row, replacing each part's own lifetime (the same life for the whole asset)."),
    field("discountRate", "Discount rate", "number", None, unit="1/a", advanced=True, blank="the discount rate of Settings",
          help="Written on every cost row as PyPSA's discount_rate (PyPSA annualises overnight_cost with it) and used to restate the BESS inverter at the storage lifetime."),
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


def stated(value: Any) -> bool:
    """Whether the user gave a value (a 0 is one)."""
    return value is not None and value != ""


def choice(spec: dict[str, Any], key: str, options: tuple[Any, ...] | list[Any], what: str) -> Any:
    """The chosen option of ``spec[key]``; there is no default.

    Raises:
        PlantError: nothing chosen, or something else than an option.
    """
    value = spec.get(key)
    if not stated(value):
        raise PlantError(f"State {what} ({key}): one of {', '.join(str(o) for o in options)}. There is no default.")
    if value not in options:
        raise PlantError(f"{key} must be one of {list(options)}, got {value!r}.")
    return value


def read_fields(spec: dict[str, Any], fields: list[dict[str, Any]]) -> None:
    """Read the stated numbers, yes/no values and choices of ``spec`` as their field says, in place; a blank stays blank.

    Raises:
        PlantError: a text where a number belongs, a number below the minimum of its field, a word that is neither yes nor no, or an unknown option.
    """
    for f in fields:
        key, value = f["key"], spec.get(f["key"])
        if not stated(value):
            continue
        if f["kind"] == "bool":
            try:
                spec[key] = yes_no(value, key)
            except ValueError as exc:
                raise PlantError(str(exc)) from exc
        elif f["kind"] == "select":
            choice(spec, key, f["options"], f["label"])
        elif f["kind"] == "number":
            if isinstance(value, bool) or num(value, math.nan) != num(value, math.nan):
                raise PlantError(f"{key} ({f['label']}) must be a number, got {value!r}.")
            if f.get("min") is not None and num(value) < f["min"]:
                raise PlantError(f"{key} ({f['label']}) must be {f['min']:g} or more, got {num(value):g}.")


def rate(r: float | None) -> float:
    """The discount rate a cost needs.

    Raises:
        PlantError: neither the plant nor the project states one.
    """
    if r is None:
        raise PlantError("A cost needs a discount rate: set it in Settings (Discount rate), or state discountRate for this plant.")
    return r


def cost_split(per_mw: float | None, fom_pct: float | None, r: float | None, *, needed: bool, what: str) -> dict[str, float]:
    """PyPSA's own cost split for ``per_mw`` overnight currency per MW, or nothing where no cost is stated and none is ``needed``: ``overnight_cost``, ``fom_cost`` and ``discount_rate`` ``r`` (the
    scenario / Settings rate the caller passes; PyPSA refuses an ``overnight_cost`` row without one). ``capital_cost`` stays blank;
    ``lifetime`` is set on the row.

    ``fom_cost`` is per MW and year in the workbook; a run multiplies it by its own length (:mod:`backend.app.retirement.fixed_cost`).

    Args:
        per_mw: overnight cost per MW of the row, ``None`` when the user states none.
        fom_pct: fixed O&M in percent of it per year, ``None`` for none.
        r: discount rate of the plant or the project.
        needed: the solver sizes the row, so it cannot do without a cost.
        what: the input to name when the cost is missing.

    Raises:
        PlantError: the cost is needed and missing, a fixed O&M has nothing to be a share of, or there is no discount rate.
    """
    if per_mw is None:
        if needed:
            raise PlantError(f"The solver sizes this plant by its cost, and no cost is stated. State {what}; 0 if it costs nothing.")
        if fom_pct:
            raise PlantError(f"The fixed O&M is a share of the overnight cost, and no overnight cost is stated. State {what}.")
        return {}
    out = {"overnight_cost": round(per_mw, 6), "discount_rate": rate(r)}
    if fom_pct is not None:
        out["fom_cost"] = round(per_mw * fom_pct / 100.0, 6)
    return out


def cost(P: dict[str, float], r: float, per_mw: float) -> dict[str, float]:
    """:func:`cost_split` of a row whose cost is stated, with the fixed O&M in ``P["fom"]``: for the conversion templates."""
    return cost_split(per_mw, P["fom"], r, needed=False, what="")
