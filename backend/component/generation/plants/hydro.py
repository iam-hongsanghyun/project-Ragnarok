r"""Hydro cascade: several dams on one river, as ordinary PyPSA rows (no solve code here; see :mod:`.hydro_solve`).

Rows per dam ``d`` of plant ``P`` (water counted in thousand m3, flows in thousand m3/h)::

    inflow generator --> [P_d_water] --turbine (bus1 = electricity)--> [P_d_tail] --river (delay)--> [P_<downstream>_water] or [P_outlet]
                          | reservoir    \------------spill-----------/

* ``P_d_water``      water bus of the dam; ``P_d_reservoir`` the Store on it (no row when the volume is 0: a run-of-river dam);
* ``P_d_inflow``     Generator whose ``p_set`` (static or ``generators-p_set``) is the natural inflow: all of it enters;
* ``P_d_turbine``    Link water -> electricity (``efficiency`` = MWh per thousand m3), the used water goes on to ``bus2`` = the tail bus;
* ``P_d_spill``      Link water -> tail bus, past the turbine;
* ``P_d_river``      Link tail bus -> water bus of the downstream dam: ``delay`` = travel time, ``p_min_pu`` / ``p_nom`` = minimum / maximum release;
* ``P_outlet`` and ``P_outflow``  where the water of every dam without a downstream dam leaves the system.

Head is constant per dam, so the energy per unit of water is a constant and the problem stays an LP.

Algorithm (energy per unit of water, when head and efficiency are given):
    $$ k = \rho\, g\, H\, \eta $$
    ASCII: k = rho * g * H * eta
    ``k`` energy per volume (kWh/m3 = MWh per thousand m3), ``rho`` density of water (kg/m3) and ``g`` standard gravity (m/s2), both from
    pint's constants, ``H`` net head (m), ``eta`` efficiency of turbine and generator (per unit).

Algorithm (turbine size and the bound of an unlimited spill):
    $$ \bar q_d = P_d / k_d, \qquad
       B_d = V_d / h + \max_t i_{d,t} + \sum_{u \in U(d)} \bar r_u $$
    ASCII: qmax_d = P_d / k_d;  B_d = V_d/h + max_t i_d,t + sum over upstream u of rmax_u
    ``P`` turbine capacity (MW), ``V`` reservoir volume (thousand m3), ``h`` shortest snapshot (h), ``i`` inflow and ``rmax_u`` the largest release of
    upstream dam ``u`` (thousand m3/h). ``B_d`` is the most water dam ``d`` can ever have to pass in one snapshot, so it never binds; it
    stands in for "no limit" because PyPSA needs a finite ``p_nom``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import pint

from backend.app.composites.registry import Ctx
from backend.app.hook_registry.table import use

PlantError = use("composites.registry_PlantError")
yes_no = use("utils.yes_no")

TYPE_ID = "hydro_cascade"
WATER_CARRIER = "water"
TURBINE_CARRIER = "hydro"
#: ``unit`` of every water bus: power is thousand m3 per hour there and energy thousand m3.
WATER_BUS_UNIT = "1000 m3"
INFLOW_SERIES_SHEET = "generators-p_set"
_DAM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

Model = dict[str, list[dict[str, Any]]]


@lru_cache(maxsize=1)
def units() -> pint.UnitRegistry:
    """The unit registry of this module, with ``thousand_m3`` defined."""
    reg: pint.UnitRegistry = pint.UnitRegistry()
    reg.define("thousand_m3 = 1000 * meter ** 3")
    return reg


def _q(value: float, unit: str) -> pint.Quantity:
    return units().Quantity(value, unit)


def volume_internal(volume: pint.Quantity) -> float:
    """A volume as the number the water rows carry (thousand m3)."""
    return float(volume.to("thousand_m3").magnitude)


def flow_internal(flow: pint.Quantity) -> float:
    """A flow as the number the water rows carry (thousand m3 per hour)."""
    return float(flow.to("thousand_m3 / hour").magnitude)


def flow_factor() -> float:
    """Thousand m3/h per m3/s."""
    return flow_internal(_q(1.0, "m^3/s"))


def volume_factor() -> float:
    """m3 per thousand m3."""
    return float(_q(1.0, "thousand_m3").to("m^3").magnitude)


def energy_per_volume(head: pint.Quantity, efficiency: float) -> pint.Quantity:
    r"""Electric energy per volume of water at a constant head.

    Algorithm:
        $$ k = \rho\, g\, H\, \eta $$
        ASCII: k = rho * g * H * eta (rho: density of water, g: standard gravity, H: net head in m, eta: per unit)

    Args:
        head: net head (length).
        efficiency: turbine and generator efficiency, per unit in (0, 1].

    Returns:
        Energy per volume (kWh/m3).
    """
    u = units()
    return (1.0 * u.conventional_water_density * u.standard_gravity * head * efficiency).to("kWh/m^3")


@dataclass(frozen=True)
class Dam:
    """One dam as entered, every physical input with its unit."""

    name: str
    bus: str
    downstream: str | None
    turbine: pint.Quantity  # MW
    reservoir: pint.Quantity  # m3
    energy_per_water: pint.Quantity  # kWh/m3
    travel_hours: int  # h
    min_release: pint.Quantity  # m3/s
    max_release: pint.Quantity | None  # m3/s
    max_spill: pint.Quantity | None  # m3/s
    start_volume: pint.Quantity  # m3
    end_volume: pint.Quantity | None  # m3
    cyclic: bool
    release_before: pint.Quantity  # m3/s
    variable_cost: float  # currency/MWh


def _number(dam: dict[str, Any], key: str, label: str, *, minimum: float = 0.0) -> float | None:
    """A finite number >= ``minimum`` from a dam row; ``None`` when blank."""
    raw = dam.get(key)
    where = f"Dam {dam.get('name')!r}: {label} ({key})"
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise PlantError(f"{where} must be a number, got {raw!r}.") from exc
    if not math.isfinite(value) or value < minimum:
        raise PlantError(f"{where} must be a number of at least {minimum:g}, got {raw!r}." if math.isfinite(minimum) else f"{where} must be a finite number.")
    return value


def _energy(row: dict[str, Any]) -> pint.Quantity:
    """Energy per unit of water of a dam row; a head without an efficiency has no loss (1)."""
    name = row["name"]
    per_water, head = _number(row, "energyPerWaterKwhM3", "energy per unit of water"), _number(row, "headM", "head")
    if per_water is not None and head is not None:
        raise PlantError(f"Dam {name!r}: give either energyPerWaterKwhM3 or headM (with efficiency), not both.")
    if per_water is not None:
        energy = _q(per_water, "kWh/m^3")
    elif head is not None:
        eta = _number(row, "efficiency", "efficiency")
        if eta is None:
            eta = 1.0
        if not 0.0 < eta <= 1.0:
            raise PlantError(f"Dam {name!r}: efficiency must be in (0, 1], got {eta:g}.")
        energy = energy_per_volume(_q(head, "m"), eta)
    else:
        raise PlantError(f"Dam {name!r}: give energyPerWaterKwhM3 (kWh/m3), or headM (m) with efficiency.")
    if energy.magnitude <= 0:
        raise PlantError(f"Dam {name!r}: the energy per unit of water must be above 0.")
    return energy


def _parse_dam(row: dict[str, Any], names: list[str], default_bus: str, buses: set[str]) -> Dam:
    name = row["name"]
    bus = str(row.get("bus") or default_bus)
    if bus not in buses:
        raise PlantError(f"Dam {name!r}: electricity bus {bus!r} not found in the model.")
    down = str(row.get("downstream") or "").strip() or None
    if down is not None and down not in names:
        raise PlantError(f"Dam {name!r}: downstream dam {down!r} is not a dam of this cascade ({names}).")
    turbine = _number(row, "turbineMw", "turbine capacity")
    if not turbine:
        raise PlantError(f"Dam {name!r}: turbine capacity (turbineMw, MW) is missing or 0.")
    energy = _energy(row)
    travel = _number(row, "travelTimeH", "travel time") or 0.0
    if travel != int(travel):
        raise PlantError(f"Dam {name!r}: travel time must be a whole number of hours (PyPSA's Link delay is an integer), got {travel:g}.")
    reservoir = _number(row, "reservoirM3", "reservoir volume") or 0.0
    try:
        cyclic = yes_no(row.get("cyclicLevel"), f"Dam {name!r}: cyclicLevel")
    except ValueError as exc:
        raise PlantError(str(exc)) from exc
    start, end = _number(row, "startVolumeM3", "start volume"), _number(row, "endVolumeM3", "end volume")
    for label, level in (("start", start), ("end", end)):
        if level is not None and level > reservoir:
            raise PlantError(f"Dam {name!r}: the {label} volume {level:g} m3 is above the reservoir volume {reservoir:g} m3.")
    if cyclic and (start is not None or end is not None):
        raise PlantError(f"Dam {name!r}: with cyclicLevel the solver chooses the level (end = start); leave startVolumeM3 and endVolumeM3 blank.")
    low, high = _number(row, "minReleaseM3s", "minimum release") or 0.0, _number(row, "maxReleaseM3s", "maximum release")
    if high is not None and (low > high or high == 0):
        raise PlantError(f"Dam {name!r}: the maximum release must be above 0 and at least the minimum release ({low:g} m3/s), got {high:g} m3/s.")
    spill = _number(row, "maxSpillM3s", "spill limit")
    return Dam(
        name=name, bus=bus, downstream=down, turbine=_q(turbine, "MW"), reservoir=_q(reservoir, "m^3"), energy_per_water=energy,
        travel_hours=int(travel) if down else 0, min_release=_q(low, "m^3/s"), max_release=None if high is None else _q(high, "m^3/s"),
        max_spill=None if spill is None else _q(spill, "m^3/s"), start_volume=_q(start or 0.0, "m^3"),
        end_volume=None if end is None else _q(end, "m^3"), cyclic=cyclic,
        release_before=_q(_number(row, "releaseBeforeM3s", "release before the start") or 0.0, "m^3/s"),
        variable_cost=_number(row, "variableCost", "variable cost", minimum=-math.inf) or 0.0)


def parse_dams(rows: Any, default_bus: str, buses: set[str]) -> list[Dam]:
    """Validated dams of the ``dams`` table.

    Raises:
        PlantError: no dam, a missing or impossible value, or an unknown bus or downstream dam.
    """
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise PlantError("A hydro cascade needs at least one dam: 'dams' is a list of dam rows (see the fields of the type).")
    names = [str(r.get("name") or "").strip() for r in rows]
    for name in names:
        if not _DAM_NAME.match(name):
            raise PlantError(f"Dam name {name!r} must start with a letter and use letters, digits and underscores only.")
    if len(set(names)) != len(names):
        raise PlantError(f"Dam names must be different from each other: {names}.")
    return [_parse_dam({**row, "name": name}, names, default_bus, buses) for name, row in zip(names, rows)]


def upstream_first(dams: list[Dam]) -> list[Dam]:
    """The dams ordered so that every dam comes after the dams above it.

    Raises:
        PlantError: the downstream links form a circle.
    """
    by_name = {d.name: d for d in dams}
    waiting = {d.name: sum(1 for u in dams if u.downstream == d.name) for d in dams}
    ready = [d for d in dams if waiting[d.name] == 0]
    out: list[Dam] = []
    while ready:
        dam = ready.pop(0)
        out.append(dam)
        if dam.downstream:
            waiting[dam.downstream] -= 1
            if waiting[dam.downstream] == 0:
                ready.append(by_name[dam.downstream])
    if len(out) != len(dams):
        loop = sorted(set(by_name) - {d.name for d in out})
        raise PlantError(f"The river flows in a circle through {loop}: every dam needs a way down to one without a downstream dam.")
    return out


# ── natural inflow ───────────────────────────────────────────────────────────────


def _snapshots(model: Model) -> list[str]:
    return [str(r["snapshot"]) for r in model.get("snapshots") or [] if r.get("snapshot") not in (None, "")]


def _floats(values: list[Any], where: str) -> list[float]:
    try:
        out = [float(v) for v in values]
    except (TypeError, ValueError) as exc:
        raise PlantError(f"{where}: every value must be a number.") from exc
    if any(not math.isfinite(v) or v < 0 for v in out):
        raise PlantError(f"{where}: every value must be a finite number of at least 0.")
    return out


def _column(model: Model, sheet: str, column: str, snapshots: list[str], where: str) -> list[float]:
    """Column ``column`` of time-series sheet ``sheet`` at ``snapshots``."""
    rows = {str(r.get("snapshot")): r for r in model.get(sheet) or []}
    values = [rows.get(s, {}).get(column) for s in snapshots]
    missing = sum(v is None or v == "" for v in values)
    if missing:
        raise PlantError(f"{where}: column {column!r} of sheet {sheet!r} has no value for {missing} of {len(snapshots)} snapshots.")
    return _floats(values, where)


def inflow_flow(raw: Any, model: Model, where: str) -> float | list[float]:
    """A dam's natural inflow in thousand m3/h: one constant or one value per snapshot of the model.

    ``raw`` is blank (none), a number (m3/s), a list (m3/s, one per snapshot), ``{"sheet", "column"}`` (a time-series column in m3/s,
    copied) or ``{"stored": column}`` (the series already written for this dam, kept as it is in the model).
    """
    if raw is None or raw == "" or raw == []:
        return 0.0
    snapshots = _snapshots(model)
    if isinstance(raw, (list, dict)) and (not snapshots or len(set(snapshots)) != len(snapshots)):
        raise PlantError(f"{where}: an inflow series needs snapshots in the model, each appearing once.")
    if isinstance(raw, list):
        if len(raw) != len(snapshots):
            raise PlantError(f"{where}: the inflow series has {len(raw)} values but the model has {len(snapshots)} snapshots.")
        return [v * flow_factor() for v in _floats(raw, where)]
    if isinstance(raw, dict):
        if raw.get("stored"):
            return _column(model, INFLOW_SERIES_SHEET, str(raw["stored"]), snapshots, where)
        if raw.get("sheet") and raw.get("column"):
            return [v * flow_factor() for v in _column(model, str(raw["sheet"]), str(raw["column"]), snapshots, where)]
        raise PlantError(f"{where}: an inflow reference is {{'sheet': ..., 'column': ...}}, got {raw!r}.")
    return _floats([raw], where)[0] * flow_factor()


def inflow_sheets(dams: Any) -> set[str]:
    """The time-series sheets the inflows of a ``dams`` table (rows, or an edit's mapping by dam name) are read from."""
    rows = list(dams.values()) if isinstance(dams, dict) else dams if isinstance(dams, list) else []
    refs = [r["inflowM3s"] for r in rows if isinstance(r, dict) and isinstance(r.get("inflowM3s"), dict)]
    return {INFLOW_SERIES_SHEET if ref.get("stored") else str(ref.get("sheet") or "") for ref in refs} - {""}


def _shortest_step(model: Model) -> float:
    """Shortest snapshot weighting in h, at most 1 (a flow is stated per hour); 1 when the sheet carries none."""
    found = [1.0]
    for row in model.get("snapshots") or []:
        for key in ("stores", "generators"):
            try:
                value = float(row.get(key) or 0.0)
            except (TypeError, ValueError):
                continue
            if value > 0:
                found.append(value)
    return min(found)


# ── builder ──────────────────────────────────────────────────────────────────────


def _water_bus(ctx: Ctx, suffix: str, role: str, like: str) -> str:
    """A water bus ``<plant>_<suffix>`` at the place of electricity bus ``like``."""
    name = ctx.bus(role, WATER_CARRIER, name=ctx.nm(suffix), like=like)
    ctx.buses[name]["unit"] = WATER_BUS_UNIT
    return name


def _warn(ctx: Ctx, d: Dam, row: dict[str, Any]) -> None:
    if d.travel_hours > 0 and d.release_before.magnitude == 0:
        ctx.warnings.append(f"Dam {d.name!r}: no release before the start is given, so the river below it is taken as empty when a run starts: "
                            f"nothing arrives from it in the first {d.travel_hours} h.")
    if d.downstream is None and row.get("travelTimeH"):
        ctx.warnings.append(f"Dam {d.name!r} has no downstream dam, so its travel time is not used.")
    if d.reservoir.magnitude > 0 and not d.cyclic and d.start_volume.magnitude == 0:
        ctx.warnings.append(f"Dam {d.name!r}: no start volume is given, so its reservoir starts empty.")


def build_cascade(spec: dict[str, Any], ctx: Ctx, bus: str, r: float) -> dict[str, Any]:
    """Queue the rows of a cascade (see the module docstring) and return its registry fields.

    Args:
        spec: the flat plant spec; ``spec["dams"]`` is replaced by rows whose series are references, so a series is stored once (``generators-p_set``).
        ctx: row collector.
        bus: electricity bus of every dam that names none.
        r: discount rate (unused: a cascade has a fixed size and no capital cost).
    """
    del r
    dams = parse_dams(spec.get("dams"), bus, set(ctx.buses))
    source = ctx.series_model               # an edit: the model as it was before the old rows left
    spec["dams"] = [dict(x) for x in spec["dams"]]
    row_of = {str(x["name"]).strip(): x for x in spec["dams"]}
    step = _shortest_step(ctx.model)

    ctx.carrier(WATER_CARRIER)
    ctx.carrier(TURBINE_CARRIER)
    order = upstream_first(dams)
    water = {d.name: _water_bus(ctx, f"{d.name}_water", f"water at {d.name}", d.bus) for d in order}
    outlet = _water_bus(ctx, "outlet", "river outlet", order[-1].bus)
    largest_release: dict[str, float] = {}
    series: dict[str, list[float]] = {}
    entries: list[dict[str, Any]] = []
    for d in order:
        tail = _water_bus(ctx, f"{d.name}_tail", f"release of {d.name}", d.bus)
        inflow = inflow_flow(row_of[d.name].get("inflowM3s"), source, f"Dam {d.name!r}: natural inflow (inflowM3s)")
        peak = max(inflow, default=0.0) if isinstance(inflow, list) else inflow
        inflow_name = None
        if peak > 0:
            inflow_name = ctx.nm(f"{d.name}_inflow")
            row: dict[str, Any] = {"name": inflow_name, "bus": water[d.name], "carrier": WATER_CARRIER, "p_nom": peak}
            if isinstance(inflow, list):
                series[inflow_name] = inflow
                row_of[d.name]["inflowM3s"] = {"stored": inflow_name}
            else:
                row["p_set"] = inflow
            ctx.add("generators", row, f"inflow {d.name}", unit="1000 m3/h")
        elif isinstance(inflow, list):
            row_of[d.name]["inflowM3s"] = 0.0  # an all-zero series is no inflow

        volume = volume_internal(d.reservoir)
        store_name = None
        if volume > 0:
            store_name = ctx.nm(f"{d.name}_reservoir")
            store: dict[str, Any] = {"name": store_name, "bus": water[d.name], "carrier": WATER_CARRIER, "e_nom": volume, "e_cyclic": d.cyclic}
            if not d.cyclic:
                store["e_initial"] = volume_internal(d.start_volume)
            ctx.add("stores", store, f"reservoir {d.name}", unit="1000 m3")

        arriving = sum(max(largest_release[u.name], flow_internal(u.release_before)) for u in dams if u.downstream == d.name)
        most = volume / step + peak + arriving
        if most <= 0:
            raise PlantError(f"Dam {d.name!r} never gets water: give it an inflow (inflowM3s), a dam upstream or a reservoir.")
        k = float(d.energy_per_water.to("MWh / thousand_m3").magnitude)
        q_turbine = flow_internal(d.turbine / d.energy_per_water)
        q_spill = most if d.max_spill is None else flow_internal(d.max_spill)
        q_release = q_turbine + q_spill if d.max_release is None else flow_internal(d.max_release)
        q_min = flow_internal(d.min_release)
        if q_min > q_turbine + q_spill:
            raise PlantError(f"Dam {d.name!r}: the minimum release is above what the turbine and the spillway can pass together.")
        largest_release[d.name] = q_release

        turbine: dict[str, Any] = {
            "name": ctx.nm(f"{d.name}_turbine"), "bus0": water[d.name], "bus1": d.bus, "bus2": tail, "carrier": TURBINE_CARRIER,
            "efficiency": k, "efficiency2": 1.0, "p_nom": q_turbine}
        if d.variable_cost:
            turbine["marginal_cost"] = d.variable_cost * k
        ctx.add("links", turbine, f"turbine {d.name}", capacity_mw=float(d.turbine.to("MW").magnitude))
        spill = ctx.add("links", {"name": ctx.nm(f"{d.name}_spill"), "bus0": water[d.name], "bus1": tail, "carrier": WATER_CARRIER,
                                  "efficiency": 1.0, "p_nom": q_spill}, f"spill {d.name}", unit="1000 m3/h")
        river: dict[str, Any] = {"name": ctx.nm(f"{d.name}_river"), "bus0": tail, "bus1": water[d.downstream] if d.downstream else outlet,
                                 "carrier": WATER_CARRIER, "efficiency": 1.0, "p_nom": q_release}
        if q_min > 0:
            river["p_min_pu"] = q_min / q_release
        if d.travel_hours > 0:
            river.update({"delay": d.travel_hours, "cyclic_delay": False})
        ctx.add("links", river, f"river below {d.name}", unit="1000 m3/h", delay_h=d.travel_hours)
        _warn(ctx, d, row_of[d.name])
        entries.append({
            "name": d.name, "bus": d.bus, "downstream": d.downstream, "waterBus": water[d.name], "inflow": inflow_name,
            "inflowIsSeries": inflow_name in series, "reservoir": store_name, "turbine": turbine["name"], "spill": spill["name"], "river": river["name"],
            "turbineMw": float(d.turbine.to("MW").magnitude), "energyPerWaterKwhM3": float(d.energy_per_water.to("kWh/m^3").magnitude),
            "maxTurbineFlowM3s": float((d.turbine / d.energy_per_water).to("m^3/s").magnitude), "reservoirM3": float(d.reservoir.to("m^3").magnitude),
            "travelTimeH": d.travel_hours, "releaseBeforeM3s": float(d.release_before.to("m^3/s").magnitude),
            "endVolumeM3": None if d.end_volume is None else float(d.end_volume.to("m^3").magnitude)})

    roots = sum(largest_release[d.name] for d in dams if d.downstream is None)
    outflow = ctx.nm("outflow")
    ctx.add("generators", {"name": outflow, "bus": outlet, "carrier": WATER_CARRIER, "sign": -1.0, "p_nom": roots}, "river outflow", unit="1000 m3/h")
    if series:
        snapshots = _snapshots(source)
        ctx.sheets[INFLOW_SERIES_SHEET] = [{"snapshot": s, **{c: v[i] for c, v in series.items()}} for i, s in enumerate(snapshots)]
        ctx.extra_fragment["snapshots"] = snapshots
    return {
        "main": {"sheet": "links", "name": entries[0]["turbine"]}, "capacityMwEl": sum(e["turbineMw"] for e in entries), "feeders": None,
        "powerSeries": None, "fuelSeries": None, "hydro": {"waterUnit": WATER_BUS_UNIT, "outlet": outlet, "outflow": outflow, "dams": entries},
    }


def upgrade(reg: dict[str, Any], _: dict[str, Any]) -> dict[str, Any]:
    """The dams of a cascade of version 1 with the efficiency that a head without one took from the technology data, worked back from what was built."""
    built = {d.get("name"): d.get("energyPerWaterKwhM3") for d in (reg.get("hydro") or {}).get("dams") or []}
    for row in (reg.get("spec") or {}).get("dams") or []:
        head, per_water = row.get("headM"), built.get(str(row.get("name") or "").strip())
        if head not in (None, "") and row.get("efficiency") in (None, "") and per_water:
            row["efficiency"] = round(per_water / float(energy_per_volume(_q(float(head), "m"), 1.0).magnitude), 9)
    return {}


def patch_dams(stored: Any, patch: Any) -> Any:
    """``patch`` for the ``dams`` table as a full list: a list replaces it, a mapping ``{dam: {field: value} | None}`` edits, adds or drops by name."""
    if not isinstance(patch, dict):
        return patch
    rows = {str(r.get("name")): dict(r) for r in stored or []}
    for name, change in patch.items():
        if change is None:
            if name not in rows:
                raise PlantError(f"No dam {name!r} to remove; dams: {list(rows)}.")
            del rows[name]
        elif isinstance(change, dict):
            rows[name] = {**rows.get(name, {"name": name}), **change}
        else:
            raise PlantError(f"dams[{name!r}] must be an object of fields to change, or null to remove the dam.")
    return list(rows.values())
