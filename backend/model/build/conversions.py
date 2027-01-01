"""Conversion technologies: the templates (the screen asks for them) and the fragment that adds one to a model. Pure, no I/O.

A template that makes electricity (gas plants, the hydrogen fuel cell) is sized and priced per MW of ELECTRICITY (``capacityBasis``). CCGT and OCGT (``plantType``) are built by the one
composite builder (:mod:`backend.app.composites`) from the template's numbers, so they are plants like those of the Composites view. The others are plain
rows, sized and priced per MW of what goes into them. Rows that stand in a model are never rewritten.
"""

from __future__ import annotations

import math
from typing import Any

from backend.app.hook_registry.table import use
from backend.tools.forge.helpers import Model, Row

catalog = use("composites.catalog")
fields = use("composites.fields")
next_plant_id = use("composites.next_plant_id")
cell_text = use("forge.cell_text")
is_electricity = use("results_engine.is_electricity")
flags_of = use("results_engine.flags_of")

_BUS_PREFIX = {"hydrogen": "H2", "heat": "heat", "gas": "gas"}


def _power() -> dict[str, Any]:
    return {"role": "power"}


def _carrier(name: str, fuel: bool = False) -> dict[str, Any]:
    ep: dict[str, Any] = {"role": "carrier", "carrier": name}
    if fuel:
        ep["fuel"] = True
    return ep


def _tpl(id_: str, label: str, description: str, link_carrier: str, input_: dict, output: dict, **extra: Any) -> dict[str, Any]:
    return {
        "id": id_, "label": label, "description": description, "linkCarrier": link_carrier,
        "input": input_, "output": output, "capacityBasis": "input", **extra,
    }


#: What each technology connects. It holds no numbers: every one is the user's (:func:`with_values`).
CONVERSION_TEMPLATES: list[dict[str, Any]] = [
    _tpl("ccgt", "CCGT (gas → electricity)", "Combined-cycle gas turbine burning gas to make power.",
         "CCGT", _carrier("gas", True), _power(), capacityBasis="electricity", plantType="ccgt"),
    _tpl("ocgt", "OCGT (gas → electricity)", "Open-cycle gas turbine burning gas to make power.",
         "OCGT", _carrier("gas", True), _power(), capacityBasis="electricity", plantType="ocgt"),
    _tpl("chp", "CHP (gas → electricity + heat)", "Gas combined heat & power; co-produces electricity and heat.",
         "CHP", _carrier("gas", True), _power(), output2=_carrier("heat"), capacityBasis="electricity"),
    _tpl("electrolyser", "Electrolyser (electricity → hydrogen)", "Uses power to split water into hydrogen.",
         "electrolysis", _power(), _carrier("hydrogen")),
    _tpl("fuel_cell", "Hydrogen fuel cell (hydrogen → electricity)", "Converts stored hydrogen back into power.",
         "fuel cell", _carrier("hydrogen"), _power(), capacityBasis="electricity"),
    _tpl("heat_pump", "Heat pump (electricity → heat)", "Electric heat pump with a coefficient of performance above 1.",
         "heat pump", _power(), _carrier("heat")),
    _tpl("resistive_heater", "Resistive heater (electricity → heat)", "Direct electric heating (power-to-heat).",
         "resistive heater", _power(), _carrier("heat")),
    _tpl("gas_boiler", "Gas boiler (gas → heat)", "Burns gas to make heat.",
         "gas boiler", _carrier("gas", True), _carrier("heat")),
    _tpl("methanation", "Methanation (hydrogen → gas)", "Sabatier process converting hydrogen to synthetic gas.",
         "methanation", _carrier("hydrogen"), _carrier("gas")),
]


def _norm(value: Any) -> str:
    return cell_text(value).strip().lower()


def _unique_name(base: str, taken: set[str]) -> str:
    if base not in taken:
        taken.add(base)
        return base
    i = 2
    while f"{base}_{i}" in taken:
        i += 1
    out = f"{base}_{i}"
    taken.add(out)
    return out


def default_anchor_bus(model: Model) -> str | None:
    """First electricity-carrier bus (the column ``electricity`` of the carriers sheet, else the name), else the first bus."""
    buses = model.get("buses") or []
    flags = flags_of(model.get("carriers"))
    elec = next((b for b in buses if is_electricity(cell_text(b.get("carrier")), flags)), None)
    chosen = elec if elec is not None else (buses[0] if buses else None)
    name = cell_text(chosen.get("name")) if chosen else ""
    return name or None


def get_template(template_id: str) -> dict[str, Any] | None:
    return next((t for t in CONVERSION_TEMPLATES if t["id"] == template_id), None)


#: The numbers a request states. Blank: efficiency 1 (no loss), lifetime without end, CO2 and running costs 0; what has no such meaning is asked for (:func:`_needed`).
NUMBERS = ("efficiency", "efficiency2", "capitalCost", "lifetime", "fuelCost", "co2", "marginalCost", "fomPct")


def with_values(template: dict[str, Any], values: dict[str, Any] | None) -> dict[str, Any]:
    """``template`` with the numbers of ``values``. Raises ``ValueError`` for a name or value it does not take."""
    stated = {k: v for k, v in (values or {}).items() if v is not None and v != ""}
    if unknown := sorted(set(stated) - set(NUMBERS)):
        raise ValueError(f"values takes {', '.join(NUMBERS)}; not {', '.join(unknown)}.")
    for key, value in stated.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"values.{key} {value!r} is not a number.")
    if "efficiency2" in stated and not template.get("output2"):
        raise ValueError(f"{template['id']} has one output, so it has no efficiency2.")
    if not template["input"].get("fuel") and (idle := [k for k in ("fuelCost", "co2") if k in stated]):
        raise ValueError(f"{template['id']} burns no fuel, so it has no {' and no '.join(idle)}. The price of its input comes from what supplies its input bus.")
    if not stated.get("efficiency", 1.0) > 0 and template["capacityBasis"] == "electricity":
        raise ValueError("values.efficiency must be above 0: the size and the cost are per MW of electricity and are divided by it.")
    return {**template, "efficiency": 1.0, **stated}


def _needed(template: dict[str, Any], asked: dict[str, str]) -> None:
    """Raise ``ValueError`` for each value of ``asked`` (key -> what it is, with its unit) the request leaves empty."""
    if missing := [f"{says} (values.{key})" for key, says in asked.items() if template.get(key) is None]:
        raise ValueError(f"{template['label']}: enter {', '.join(missing)} in Build > Add conversion technology. Ragnarok has no value of its own for it.")


def _composite_plant(template: dict[str, Any], *, anchor_bus: str, p_nom: float, extendable: bool, name: str | None, model: Model,
                     discount_rate: float | None, gas_bus: str | None = None) -> dict[str, Any]:
    """The template's plant from the composite builder: the template states efficiency, cost, life, fuel price and CO2 factor, the builder does the rest."""
    kind = template["plantType"]
    spec = {
        "plantId": next_plant_id((name or "").strip() or template["id"], model), "bus": anchor_bus, "pNom": p_nom, "extendable": extendable,
        "discountRate": discount_rate, "efficiency": template["efficiency"], "gasPrice": template["fuelCost"],
        "params": {f"{kind}.capex": template["capitalCost"] / 1000.0, f"{kind}.fom": template.get("fomPct") or 0.0, f"{kind}.vom": template.get("marginalCost") or 0.0,
                   f"{kind}.lifetime": template.get("lifetime"), "fuels.gas_co2": template.get("co2") or 0.0},    # capex is per kW of electricity in the technology data
    }
    if gas_bus:
        spec["gasBus"] = gas_bus
    return catalog.build_plant(kind, spec, model)


def build_conversion_fragment(
    template: dict[str, Any], *, anchor_bus: str, p_nom: float | None, extendable: bool,
    name: str | None, model: Model, discount_rate: float | None = None, warnings: list[str] | None = None, carrier_buses: dict[str, str] | None = None, fuel_supply: bool = True,
) -> dict[str, Any]:
    """Fragment (``{"sheets": ...}``) adding one conversion technology to ``model``.

    Reuses existing carrier buses / fuel supplies / carriers and emits only
    genuinely-new rows. An extendable conversion carries PyPSA's own cost columns: ``overnight_cost``
    (``capitalCost``), ``fom_cost`` (per year: ``fomPct`` % of it), ``lifetime`` and ``discount_rate``, with ``capital_cost`` left
    blank - PyPSA annuitises it. Raises ``ValueError`` if the anchor bus is unknown, or an extendable
    conversion is asked for without a ``discount_rate`` (PyPSA refuses an overnight_cost without one), or a needed
    number is not stated (:func:`_needed`).

    ``p_nom`` and the template's cost are per MW of the template's ``capacityBasis``. A template with a ``plantType`` becomes a composite plant with its
    register rows; what the builder has to say about it is added to ``warnings``. ``carrier_buses``: ``{carrier: bus}``, the bus to use for a carrier of the
    template (gas, hydrogen, heat); without one it is the first bus of that carrier, or a new one. ``fuel_supply`` false: the fuel comes from somewhere else, so no supply
    of it is added and no fuel price is asked for.

    Algorithm:
        For a basis of electricity, with $P$ the electric size (MW), $K$ the cost (currency per MW of electricity) and $\\eta$ the electric efficiency,
        the Link, whose size PyPSA counts at its input, gets
        $$p_{nom} = P / \\eta, \\quad overnight\\_cost = K \\eta$$
        ASCII: p_nom = P / eta; overnight_cost = K * eta
    """
    if extendable and discount_rate is None:
        raise ValueError(
            "An extendable conversion needs a discount rate: its overnight_cost is annuitised by PyPSA "
            "with the row's own discount_rate. Set Settings -> Discount rate (or pass discount_rate)."
        )
    asked = {"efficiency2": "the efficiency of the second output"} if template.get("output2") else {}
    if extendable:
        asked["capitalCost"] = f"the capital cost (currency per MW of {template['capacityBasis']})"
    elif p_nom is None:
        raise ValueError(f"{template['label']}: enter the capacity (pNom, MW of {template['capacityBasis']}) in Build > Add conversion technology, or let the solver size it.")
    elif p_nom < 0:
        raise ValueError(f"{template['label']}: the capacity (pNom, MW of {template['capacityBasis']}) cannot be below 0, got {p_nom:g}.")
    _needed(template, asked)
    buses = model.get("buses") or []
    anchor = next((b for b in buses if cell_text(b.get("name")) == anchor_bus), None)
    if anchor is None:
        raise ValueError(f'Anchor bus "{anchor_bus}" not found.')
    known = {cell_text(b.get("name")) for b in buses}
    carrier_buses = {c: b for c, b in (carrier_buses or {}).items() if b}
    ends = {ep["carrier"] for ep in (template["input"], template["output"], template.get("output2")) if ep and ep["role"] == "carrier"}
    for carrier, bus in carrier_buses.items():
        if carrier not in ends:
            raise ValueError(f"{template['id']} has no {carrier} side; its carriers are {', '.join(sorted(ends)) or 'none'}.")
        if bus not in known:
            raise ValueError(f"The bus {bus!r} for {carrier} is not in the model.")
    if not fuel_supply and not template["input"].get("fuel"):
        raise ValueError(f"{template['id']} burns no fuel, so fuelSupply does not apply to it.")
    if template.get("plantType"):
        if not fuel_supply:
            raise ValueError(f"{template['label']} is built as a composite plant, which has a fuel price of its own; fuelSupply works for the other conversions.")
        _needed(template, {"capitalCost": "the capital cost (currency per MW of electricity)", "fuelCost": "the fuel price (currency per MWh of fuel)"})
        built = _composite_plant(template, anchor_bus=anchor_bus, p_nom=p_nom, extendable=extendable, name=name, model=model, discount_rate=discount_rate,
                                 gas_bus=carrier_buses.get("gas"))
        if warnings is not None:
            warnings.extend(built["warnings"])
        return built["fragment"]

    taken_bus = {cell_text(b.get("name")) for b in buses}
    new_buses: list[Row] = []

    def resolve_bus(ep: dict[str, Any]) -> str:
        if ep["role"] == "power":
            return anchor_bus
        carrier = ep["carrier"]
        if carrier in carrier_buses:
            return carrier_buses[carrier]
        existing = next((b for b in buses if _norm(b.get("carrier")) == _norm(carrier)), None)
        if existing is not None:
            return cell_text(existing.get("name"))
        created = next((b for b in new_buses if _norm(b.get("carrier")) == _norm(carrier)), None)
        if created is not None:
            return cell_text(created.get("name"))
        bus_name = _unique_name(_BUS_PREFIX.get(carrier, carrier), taken_bus)
        row: Row = {"name": bus_name, "carrier": carrier}
        for key in ("x", "y"):
            if anchor.get(key) not in (None, ""):
                row[key] = anchor[key]
        new_buses.append(row)
        return bus_name

    bus0 = resolve_bus(template["input"])
    bus1 = resolve_bus(template["output"])
    bus2 = resolve_bus(template["output2"]) if template.get("output2") else None

    existing_carriers = {cell_text(c.get("name")) for c in model.get("carriers") or []}
    new_carriers: list[Row] = []

    def ensure_carrier(cname: str, co2: float = 0) -> None:
        if not cname or cname in existing_carriers or any(c["name"] == cname for c in new_carriers):
            return
        row: Row = {"name": cname}
        if co2:
            row["co2_emissions"] = co2
        new_carriers.append(row)

    ensure_carrier(template["linkCarrier"])
    for ep in (template["input"], template["output"], template.get("output2")):
        if ep and ep["role"] == "carrier":
            ensure_carrier(ep["carrier"], (template.get("co2") or 0) if ep.get("fuel") else 0)

    gens = model.get("generators") or []
    taken_gen = {cell_text(g.get("name")) for g in gens}
    new_gens: list[Row] = []
    if template["input"].get("fuel") and fuel_supply:
        fuel_carrier = template["input"]["carrier"]
        has_supply = any(
            cell_text(g.get("bus")) == bus0 and _norm(g.get("carrier")) == _norm(fuel_carrier) for g in gens
        )
        if not has_supply:
            _needed(template, {"fuelCost": f"the price of the {fuel_carrier} (currency per MWh of fuel), as the model has no supply of it"})
            new_gens.append({
                "name": _unique_name(f"{_BUS_PREFIX.get(fuel_carrier, fuel_carrier)}_supply", taken_gen),
                "bus": bus0, "carrier": fuel_carrier, "p_nom_extendable": True,
                "capital_cost": 0, "marginal_cost": template["fuelCost"],
            })

    taken_link = {cell_text(l.get("name")) for l in model.get("links") or []}
    link: Row = {
        "name": _unique_name((name or "").strip() or template["id"], taken_link),
        "bus0": bus0, "bus1": bus1, "carrier": template["linkCarrier"], "efficiency": template["efficiency"],
    }
    per_input = template["efficiency"] if template["capacityBasis"] == "electricity" else 1.0   # MW of the basis per MW at the Link's input
    if bus2:
        link["bus2"] = bus2
        link["efficiency2"] = template["efficiency2"]
    if extendable:
        link["p_nom_extendable"] = True
        link.update(fields.cost({"fom": template.get("fomPct") or 0.0}, float(discount_rate), template["capitalCost"] * per_input))
    else:
        link["p_nom"] = p_nom if per_input == 1.0 else round(p_nom / per_input, 6)
    if template.get("marginalCost"):
        link["marginal_cost"] = template["marginalCost"]
    if template.get("lifetime"):
        link["lifetime"] = template["lifetime"]

    sheets: dict[str, list[Row]] = {"links": [link]}
    if new_carriers:
        sheets["carriers"] = new_carriers
    if new_buses:
        sheets["buses"] = new_buses
    if new_gens:
        sheets["generators"] = new_gens
    return {"sheets": sheets}
