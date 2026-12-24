"""Conversion technologies: the templates (the screen asks for them) and the fragment that adds one to a model. Pure, no I/O."""

from __future__ import annotations

from typing import Any

from backend.tools.forge.helpers import Model, Row, cell_text

_POWER_CARRIERS = {"", "ac", "dc", "electricity", "elec", "power"}
_BUS_PREFIX = {"hydrogen": "H2", "heat": "heat", "gas": "gas"}


def _power() -> dict[str, Any]:
    return {"role": "power"}


def _carrier(name: str, fuel: bool = False) -> dict[str, Any]:
    ep: dict[str, Any] = {"role": "carrier", "carrier": name}
    if fuel:
        ep["fuel"] = True
    return ep


def _tpl(id_: str, label: str, description: str, link_carrier: str, input_: dict, output: dict,
         efficiency: float, capital_cost: float, lifetime: float, **extra: Any) -> dict[str, Any]:
    return {
        "id": id_, "label": label, "description": description, "linkCarrier": link_carrier,
        "input": input_, "output": output, "efficiency": efficiency,
        "capitalCost": capital_cost, "lifetime": lifetime, **extra,
    }


CONVERSION_TEMPLATES: list[dict[str, Any]] = [
    _tpl("ccgt", "CCGT (gas → electricity)", "Combined-cycle gas turbine burning gas to make power.",
         "CCGT", _carrier("gas", True), _power(), 0.55, 40000, 30, fuelCost=25, co2=0.20),
    _tpl("ocgt", "OCGT (gas → electricity)", "Open-cycle gas turbine — a cheaper, lower-efficiency peaker.",
         "OCGT", _carrier("gas", True), _power(), 0.39, 25000, 30, fuelCost=25, co2=0.20),
    _tpl("chp", "CHP (gas → electricity + heat)", "Gas combined heat & power; co-produces electricity and heat.",
         "CHP", _carrier("gas", True), _power(), 0.40, 60000, 25,
         output2=_carrier("heat"), efficiency2=0.45, fuelCost=25, co2=0.20),
    _tpl("electrolyser", "Electrolyser (electricity → hydrogen)", "Uses power to split water into hydrogen.",
         "electrolysis", _power(), _carrier("hydrogen"), 0.70, 90000, 20),
    _tpl("fuel_cell", "Hydrogen fuel cell (hydrogen → electricity)", "Converts stored hydrogen back into power.",
         "fuel cell", _carrier("hydrogen"), _power(), 0.50, 90000, 20),
    _tpl("heat_pump", "Heat pump (electricity → heat)", "Electric heat pump with a coefficient of performance above 1.",
         "heat pump", _power(), _carrier("heat"), 3.0, 60000, 20),
    _tpl("resistive_heater", "Resistive heater (electricity → heat)", "Direct electric heating (power-to-heat).",
         "resistive heater", _power(), _carrier("heat"), 0.99, 5000, 20),
    _tpl("gas_boiler", "Gas boiler (gas → heat)", "Burns gas to make heat.",
         "gas boiler", _carrier("gas", True), _carrier("heat"), 0.90, 5000, 20, fuelCost=25, co2=0.20),
    _tpl("methanation", "Methanation (hydrogen → gas)", "Sabatier process converting hydrogen to synthetic gas.",
         "methanation", _carrier("hydrogen"), _carrier("gas"), 0.60, 100000, 25),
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
    """First electricity-carrier bus, else the first bus."""
    buses = model.get("buses") or []
    elec = next((b for b in buses if _norm(b.get("carrier")) in _POWER_CARRIERS), None)
    chosen = elec if elec is not None else (buses[0] if buses else None)
    name = cell_text(chosen.get("name")) if chosen else ""
    return name or None


def get_template(template_id: str) -> dict[str, Any] | None:
    return next((t for t in CONVERSION_TEMPLATES if t["id"] == template_id), None)


def build_conversion_fragment(
    template: dict[str, Any], *, anchor_bus: str, p_nom: float, extendable: bool,
    name: str | None, model: Model, discount_rate: float | None = None,
) -> dict[str, Any]:
    """Fragment (``{"sheets": ...}``) adding one conversion technology to ``model``.

    Reuses existing carrier buses / fuel supplies / carriers and emits only
    genuinely-new rows. An extendable conversion carries PyPSA's own cost columns: ``overnight_cost``
    (the template's price), ``fom_cost`` (per modelled horizon: ``fomPct`` % of it per year x the
    workbook's horizon in years), ``lifetime`` and ``discount_rate``, with ``capital_cost`` left
    blank - PyPSA annuitises it. Raises ``ValueError`` if the anchor bus is unknown, or an extendable
    conversion is asked for without a ``discount_rate`` (PyPSA refuses an overnight_cost without one).
    """
    buses = model.get("buses") or []
    anchor = next((b for b in buses if cell_text(b.get("name")) == anchor_bus), None)
    if anchor is None:
        raise ValueError(f'Anchor bus "{anchor_bus}" not found.')

    taken_bus = {cell_text(b.get("name")) for b in buses}
    new_buses: list[Row] = []

    def resolve_bus(ep: dict[str, Any]) -> str:
        if ep["role"] == "power":
            return anchor_bus
        carrier = ep["carrier"]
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
    if template["input"].get("fuel"):
        fuel_carrier = template["input"]["carrier"]
        has_supply = any(
            cell_text(g.get("bus")) == bus0 and _norm(g.get("carrier")) == _norm(fuel_carrier) for g in gens
        )
        if not has_supply:
            new_gens.append({
                "name": _unique_name(f"{_BUS_PREFIX.get(fuel_carrier, fuel_carrier)}_supply", taken_gen),
                "bus": bus0, "carrier": fuel_carrier, "p_nom_extendable": True,
                "capital_cost": 0, "marginal_cost": template.get("fuelCost") or 0,
            })

    taken_link = {cell_text(l.get("name")) for l in model.get("links") or []}
    link: Row = {
        "name": _unique_name((name or "").strip() or template["id"], taken_link),
        "bus0": bus0, "bus1": bus1, "carrier": template["linkCarrier"], "efficiency": template["efficiency"],
    }
    if bus2:
        link["bus2"] = bus2
        link["efficiency2"] = template.get("efficiency2") or 0
    if extendable:
        if discount_rate is None:
            raise ValueError(
                "An extendable conversion needs a discount rate: its overnight_cost is annuitised by PyPSA "
                "with the row's own discount_rate. Set Settings -> Discount rate (or pass discount_rate)."
            )
        from backend.run.engine.network.cost_basis import horizon_years

        link["p_nom_extendable"] = True
        link["overnight_cost"] = template["capitalCost"]
        link["fom_cost"] = round(
            float(template["capitalCost"]) * float(template.get("fomPct") or 0.0) / 100.0 * horizon_years(model), 6
        )
        link["discount_rate"] = float(discount_rate)
    else:
        link["p_nom"] = p_nom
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
