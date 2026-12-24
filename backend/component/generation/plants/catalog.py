"""The plant types of generation: ``generator`` (a plain Generator), ``ccgt``, ``ocgt``, ``cofiring_simple`` (one Generator burning a fixed gas / H2 blend),
``cofiring_network`` (gas bus + H2 bus -> fuel bus -> turbine Link, with the blend-share run option) and ``hydro_cascade`` (several dams on one river,
:mod:`.hydro`; its dams are a ``table`` field: a list of rows with their own columns).

The builder is :mod:`backend.app.composites`; ``hooks.py`` registers :data:`TYPES` with it.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.composites.registry import Ctx
from backend.app.composites.types import Spec
from backend.app.hook_registry.table import use

from . import configurations, hydro, results
from .thermal import (
    SUPPLY_ROLES,
    TURBINES,
    build_cofiring_network,
    build_cofiring_simple,
    build_gas_turbine,
)

SIZING = use("composites.SIZING")
bound = use("composites.bound")
common_fields = use("composites.common_fields")
field = use("composites.field")
num = use("composites.num")
opt = use("composites.opt")
merge_spec = use("composites.merge_spec")
PlantError = use("composites.types_PlantError")
PlantType = use("composites.PlantType")

_GAS_PORT = [
    field("gasBus", "Gas bus (fuel in)", "bus", None, port="gas", blank="existing gas bus, else create one with a supplier",
       help="The bus the turbine draws gas from (MW thermal, LHV). Leave blank to reuse a gas bus that already has a supplier, or create one (priced by the gas price)."),
]
_THERMAL = [
    field("committable", "Unit commitment (on/off, minimum load, starts)", "bool", False,
       help="Fixed size only. Makes the solve a MILP; minimum load, ramps, minimum up/down time and start-up cost then take effect."),
    field("gasPrice", "Gas price", "number", None, unit="currency/MWh_th", advanced=True, help="Blank = the data-file price (technology-data)."),
    field("efficiency", "Rated efficiency", "number", None, unit="per unit (LHV)", advanced=True, help="Blank = the data-file value."),
    field("params", "Parameter overrides", "json", {}, advanced=True,
       help="{'ccgt.min_load': 0.35, 'ccgt.start_up_cost': 90, 'fuels.h2_price': 80, ...}; keys in GET /api/build/plant/technologies."),
    # Opt-in unit-commitment refinements (blank = off: the plant keeps the single rated efficiency and the single start cost). Committable, fixed size only.
    field("minLoadEfficiency", "Efficiency at minimum load", "number", None, unit="per unit (LHV)", advanced=True, minimum=0,
       help="Part-load efficiency. With the rated efficiency it gives a two-point heat-rate line (no-load fuel + incremental heat rate); a gas turbine Link gets "
            "PyPSA's piecewise efficiency curve, a co-firing generator a stand_by_cost + marginal_cost. Blank = one efficiency at every load."),
    field("startCostHot", "Hot start cost", "number", None, unit="currency/MW per start", advanced=True, minimum=0,
       help="Blank = the technology start-up cost. It becomes PyPSA's start_up_cost; warm / cold starts add the difference."),
    field("startCostWarm", "Warm start cost", "number", None, unit="currency/MW per start", advanced=True, minimum=0,
       help="Charged when the unit was offline at least 'warm after' hours; needs startWarmAfterHours; at least the hot cost."),
    field("startWarmAfterHours", "Warm start after", "number", None, unit="h offline", advanced=True, minimum=0),
    field("startCostCold", "Cold start cost", "number", None, unit="currency/MW per start", advanced=True, minimum=0,
       help="Charged when the unit was offline at least 'cold after' hours; needs startColdAfterHours; at least the warm cost."),
    field("startColdAfterHours", "Cold start after", "number", None, unit="h offline", advanced=True, minimum=0),
    field("startUpMinutes", "Start-up time to minimum load", "number", None, unit="min", advanced=True, minimum=0,
       help="PyPSA's ramp_limit_start_up as minimum load / minutes per minute (RAGNAROK_TimeUnits). Bounds the start snapshot only; blank = no limit."),
    field("shutDownMinutes", "Shut-down time from minimum load", "number", None, unit="min", advanced=True, minimum=0,
       help="PyPSA's ramp_limit_shut_down, same convention; blank = no limit."),
]
_BLEND_SIMPLE = [
    field("turbine", "Turbine", "select", "ccgt", options=list(TURBINES)),
    field("h2Share", "H2 share of the fuel", "number", 0.3, minimum=0, help="Fixed share in the basis below (0.3 = 30 %)."),
    field("h2ShareUnit", "Share basis", "select", "vol", options=["vol", "energy"], help="vol% is converted with the LHV per Nm3 (30 vol% = 11.4 % of the energy)."),
    field("h2Price", "H2 price", "number", None, unit="currency/MWh_LHV", help="Blank = the data-file assumption."),
]
_BLEND_NETWORK = [
    field("turbine", "Turbine", "select", "ccgt", options=list(TURBINES)),
    field("h2Bus", "H2 bus (hydrogen in)", "bus", None, port="h2", blank="create an H2 bus with a supplier",
       help="An existing hydrogen bus (e.g. a P2X composite's). Blank = a new bus with an H2 supplier at the price below."),
    field("h2Price", "H2 price", "number", None, unit="currency/MWh_LHV", help="Only for the new H2 supplier. Blank = the data-file assumption."),
    field("blendMax", "Maximum H2 share", "number", None, help="Fraction (0.3 = 30 %) in the basis below. Blank = no cap. Enforced in the solve."),
    field("blendMin", "Minimum H2 share", "number", None, help="Fraction; blank = no minimum."),
    field("blendUnit", "Share basis", "select", "vol", options=["vol", "energy"]),
    field("blendScope", "Applies", "select", "hourly", options=["hourly", "period"], help="hourly = every snapshot; period = the weighted total over the run."),
]

_CONFIGURATION = [
    field("name", "Configuration", "text", "", help="Any name, e.g. what runs in it. 'off' is the plant standing still."),
    field("gasTurbines", "Gas turbines running", "number", None, minimum=0, blank="not stated", help="Shown in the results; the solve does not read it."),
    field("steamTurbines", "Steam turbines running", "number", None, minimum=0, blank="not stated", help="Shown in the results; the solve does not read it."),
    field("minMw", "Minimum output", "number", None, unit="MW", minimum=0, help="Lowest net electric output of the whole plant in this configuration."),
    field("maxMw", "Maximum output", "number", None, unit="MW", minimum=0, help="Highest net electric output of the whole plant in this configuration. The largest one is the capacity of the plant."),
    field("efficiency", "Efficiency at maximum output", "number", None, unit="per unit (LHV)", minimum=0, help="Give this or the heat rate, not both."),
    field("heatRateGjPerMwh", "or heat rate at maximum output", "number", None, unit="GJ/MWh (LHV)", minimum=0, help="3.6 / efficiency."),
    field("minLoadEfficiency", "Efficiency at minimum output", "number", None, unit="per unit (LHV)", minimum=0, blank="the same at every load",
       help="With the efficiency at maximum output it gives a straight fuel line (fuel at no load + fuel per MWh). Give this or the heat rate, not both."),
    field("minLoadHeatRateGjPerMwh", "or heat rate at minimum output", "number", None, unit="GJ/MWh (LHV)", minimum=0, blank="the same at every load"),
    field("vom", "Variable O&M", "number", None, unit="currency/MWh", minimum=0, blank="that of the plant", help="Per MWh of electricity. Blank = the plant's variable O&M (technology data, or your VOM table)."),
    field("minUpHours", "Minimum time in it", "number", None, unit="h", minimum=0, blank="0", help="Hours the plant stays in this configuration once it is there. Rounded up to whole snapshots."),
    field("minDownHours", "Minimum time away from it", "number", None, unit="h", minimum=0, blank="0", help="Hours before the plant can return to it. Rounded up to whole snapshots."),
    field("rampMwPerMin", "Ramp", "number", None, unit="MW/min", minimum=0, blank="technology ramp rate x capacity", help="Limits the change of the plant's output between two snapshots, also over a switch."),
]
_TRANSITION = [
    field("from", "From", "row", None, of="configurations", also=[configurations.OFF], blank="choose"),
    field("to", "To", "row", None, of="configurations", also=[configurations.OFF], blank="choose"),
    field("cost", "Cost", "number", None, unit="currency per transition", minimum=0, blank="0", help="Charged when the transition begins, without the fuel below."),
    field("fuelMwhTh", "Fuel", "number", None, unit="MWh_th per transition", minimum=0, blank="0", help="Burned on top of the fuel for the output, spread evenly over the time of the transition."),
    field("hours", "Time", "number", None, unit="h", minimum=0, blank="0: at once", help="Between leaving one configuration and being in the next. Rounded up to whole snapshots."),
    field("outputMw", "Output during it", "number", None, unit="MW", minimum=0, blank="lower of the two minimum outputs; 0 for a start or shutdown",
       help="Constant output while the transition is under way. Needs a time above 0."),
]
_CONFIGURATIONS = [
    field("configurations", "Operating configurations", "table", [], columns=_CONFIGURATION,
       help="One row per way the plant can run, e.g. one gas turbine alone, one with the steam turbine, two with it. At most one is on at a time. None = one plant with one output range, as above. "
            "With configurations the capacity is their largest maximum output, and minimum load, rated efficiency and start-up cost of the plant are not used."),
    field("transitions", "Transitions", "table", [], columns=_TRANSITION, of="configurations", noun="Transition", help="Only the transitions stated here can happen. A start goes from off, a shutdown to off."),
    field("startConfiguration", "Configuration before the start", "row", None, of="configurations", also=[configurations.OFF], blank="free: the solver chooses, without cost",
       help="Where the plant is when the run begins."),
    field("availabilityBasis", "Reduced availability (outage, rating)", "select", configurations.BASES[0], options=list(configurations.BASES), of="configurations",
       help="plant: it limits the output of the plant, and a smaller configuration stays whole. configuration: it scales the maximum output of every configuration."),
    field("configurationReserve", "May hold operating reserve", "bool", False, of="configurations",
       help="Lets the plant hold the reserve products of the run, up to the range of the configuration it is in. Off: it holds none, like other gas turbines modelled as Links."),
]

_DAM = [
    field("name", "Dam", "text", "", help="Letters, digits and underscores; the rows are named <plant>_<dam>_reservoir, _turbine, _spill, _river, _inflow."),
    field("downstream", "Downstream dam", "row", None, blank="last dam (water leaves the system)",
       help="The dam its water flows to. Several dams may name the same one (tributaries joining); the river may not flow in a circle."),
    field("bus", "Electricity bus", "bus", None, port="electricity", blank="the plant's default electricity bus", help="The bus its turbine delivers to."),
    field("turbineMw", "Turbine capacity", "number", None, unit="MW", minimum=0, help="Electric output at full flow."),
    field("reservoirM3", "Reservoir volume", "number", None, unit="m3", minimum=0, blank="0: a run-of-river dam that cannot hold water", help="Usable volume. Blank or 0 = run-of-river."),
    field("energyPerWaterKwhM3", "Energy per unit of water", "number", None, unit="kWh/m3", minimum=0,
       help="Electricity from one m3 through the turbine (1 kWh/m3 = 0.001 MWh/m3). Give this, or head and efficiency; not both."),
    field("headM", "Net head", "number", None, unit="m", minimum=0, help="Constant: the effect of the water level on the head is not modelled. Energy per m3 = density x gravity x head x efficiency."),
    field("efficiency", "Turbine and generator efficiency", "number", None, unit="per unit", minimum=0, help="Only with head. Blank = the data-file value (technology 'hydro')."),
    field("inflowM3s", "Natural inflow", "series", None, unit="m3/s", minimum=0, blank="none: only water from upstream",
       help="Water reaching this dam other than from upstream dams: one number for every snapshot, a list with one value per snapshot, or {'sheet': ..., 'column': ...} "
            "to copy a time-series column in m3/s. A series is stored in generators-p_set (thousand m3/h); {'stored': ...} in a saved spec refers to it."),
    field("travelTimeH", "Travel time to the downstream dam", "number", None, unit="h", minimum=0, blank="0: water arrives at once",
       help="Whole hours. Water released at t arrives at t + travel time (PyPSA's Link delay); needs snapshots of equal length."),
    field("releaseBeforeM3s", "Release before the start", "number", None, unit="m3/s", minimum=0, blank="none: the river below is empty at the start",
       help="What this dam released during one travel time before the run starts: that water is already on its way and arrives in the first hours. Used only with a travel time."),
    field("minReleaseM3s", "Minimum release", "number", None, unit="m3/s", minimum=0, blank="no minimum", help="Turbined plus spilled water, every snapshot (ecological flow, water supply)."),
    field("maxReleaseM3s", "Maximum release", "number", None, unit="m3/s", minimum=0, blank="no maximum", help="Turbined plus spilled water, every snapshot (flood limit downstream)."),
    field("maxSpillM3s", "Spill limit", "number", None, unit="m3/s", minimum=0, blank="no limit", help="Water past the turbine. With a limit, more water than turbine, spillway and reservoir can take makes the run infeasible."),
    field("startVolumeM3", "Volume at the start", "number", None, unit="m3", minimum=0, blank="0: empty", help="Water in the reservoir when the run starts."),
    field("endVolumeM3", "Volume at the end, at least", "number", None, unit="m3", minimum=0, blank="free: the solver may empty it", help="Lower limit at the last snapshot of the run."),
    field("cyclicLevel", "End level = start level", "bool", False, help="The solver chooses the level (PyPSA e_cyclic); leave start and end volume blank. Not possible with a rolling horizon."),
    field("variableCost", "Variable cost", "number", None, unit="currency/MWh", blank="0", help="Per MWh of electricity (water fee, variable O&M)."),
]


def _build_generator(spec: dict[str, Any], ctx: Ctx, bus: str, r: float) -> dict[str, Any]:
    ext = bool(spec.get("extendable"))
    ctx.carrier(str(spec.get("carrier") or ""))
    row: dict[str, Any] = {"name": ctx.nm(), "bus": bus, "marginal_cost": num(spec.get("marginalCost"))}
    if spec.get("carrier"):
        row["carrier"] = str(spec["carrier"])
    if spec.get("efficiency") not in (None, ""):
        row["efficiency"] = num(spec["efficiency"])
        if not 0.0 < row["efficiency"] <= 1.0:
            raise PlantError(f"efficiency must be in (0, 1], got {spec['efficiency']!r}.")
    if ext:
        row.update({"p_nom_extendable": True, "p_nom": 0.0, "overnight_cost": num(spec.get("capitalCost")), "discount_rate": r})
        if bound(spec.get("pNomMax")) is not None:
            row["p_nom_max"] = bound(spec["pNomMax"])
    else:
        row["p_nom"] = num(spec.get("pNom"))
    if opt(spec.get("lifetime")):
        row["lifetime"] = opt(spec["lifetime"])
    if int(num(spec.get("buildYear"))) > 0:
        row["build_year"] = int(num(spec["buildYear"]))
    ctx.add("generators", row, "generator")
    return {"main": {"sheet": "generators", "name": row["name"]}, "capacityMwEl": None if ext else num(spec.get("pNom")),
            "feeders": None, "powerSeries": ["generators", "p"], "fuelSeries": None}


def _with_turbine(build: Callable[..., dict[str, Any]], kind: str | None = None) -> Callable[[Spec, Ctx, str, float], dict[str, Any]]:
    """A builder of :mod:`.thermal` as a type calls it. ``kind``: the turbine; ``None``: the one the spec names."""
    def run(spec: Spec, ctx: Ctx, bus: str, r: float) -> dict[str, Any]:
        turbine = kind or str(spec.get("turbine") or "ccgt").lower()
        if turbine not in TURBINES:
            raise PlantError(f"turbine must be one of {list(TURBINES)}, got {spec.get('turbine')!r}.")
        return {**build(turbine, spec, ctx, bus, r), "turbine": turbine, "technologies": [turbine, "fuels"]}

    return run


def _prepare_configured(spec: Spec, given: Spec) -> str | None:
    """With operating configurations the size is the largest maximum output, which the composites table shows."""
    configurations.drop_unused(spec)
    if not configurations.is_stated(spec):
        return None
    stated, spec["pNom"] = given.get("pNom"), configurations.capacity_of(spec)
    if stated in (None, "") or num(stated) == spec["pNom"]:
        return None
    return f"The capacity is {spec['pNom']:g} MW, the largest maximum output of the configurations; the stated {num(stated):g} MW is not used."


def _merge_configured(stored: Spec, patch: Spec) -> Spec:
    configurations.patch_tables(stored, patch)
    spec = merge_spec(stored, patch)
    if configurations.is_stated(spec) and spec.get("pNom") == stored.get("pNom"):
        spec.pop("pNom", None)                     # the size before this edit, not one the user states against the configurations
    return spec


def _detach_configured(registry: dict[str, Any]) -> str | None:
    if (registry.get("configurations") or {"plain": True})["plain"]:
        return None
    return ("As a plain row the plant loses its configurations and transitions: it runs with the capacity and efficiency of the whole plant, and "
            "without a start-up cost or ramp.")


def _detach_network(registry: dict[str, Any]) -> str | None:
    blend = registry.get("blend") or {}
    lost = [] if blend.get("minShare") is None and blend.get("maxShare") is None else [
        "As plain rows the plant loses its H2 blend limits: they are read from the plant, so the solver may choose any blend."]
    return " ".join([*lost, *filter(None, [_detach_configured(registry)])]) or None


def _merge_cascade(stored: Spec, patch: Spec) -> Spec:
    if "dams" in patch:
        patch["dams"] = hydro.patch_dams(stored.get("dams"), patch["dams"])
    return merge_spec(stored, patch)


def _detach_cascade(_: dict[str, Any]) -> str:
    return ("As plain rows the cascade keeps its travel times, but no longer its end volumes, its release before the start, or the water "
            "under way between the windows of a rolling run: those are read from the plant.")


def _inflow_columns(registry: dict[str, Any]) -> dict[str, list[str]]:
    dams = (registry.get("hydro") or {}).get("dams") or []
    return {hydro.INFLOW_SERIES_SHEET: [str(d["inflow"]) for d in dams if d.get("inflowIsSeries")]}


GENERATOR = PlantType(
    id="generator", part="generation", order=10, label="Generator", technology=None,
    description="A plain generator (wind, solar, gas, ...): a carrier, a capacity and a marginal cost.",
    fields=[
        *common_fields("Electricity bus (output)", "The electricity bus the generator delivers to. Blank = the first electricity bus."),
        field("carrier", "Carrier", "carrier", "", help="Blank = none."),
        field("marginalCost", "Marginal cost", "number", 0.0, unit="currency/MWh"),
        field("capitalCost", "Overnight capital cost", "number", 0.0, unit="currency/MW", advanced=True,
           help="Overnight cost (PyPSA overnight_cost); the discount rate (advanced) and the lifetime annualise it when the solver sizes it."),
        field("efficiency", "Efficiency", "number", None, advanced=True),
    ],
    build=_build_generator,
    read=results.read_generator,
)

CCGT = PlantType(
    id="ccgt", part="generation", order=30, label="CCGT (gas combined cycle)", technology="ccgt",
    description="Gas combined-cycle plant as a gas-to-electricity Link with DEA / technology-data cost and operating characteristics.",
    fields=[*common_fields("Electricity bus (power out)", "The electricity bus the turbine delivers its net output to. Blank = the first electricity bus."), *_GAS_PORT, *_THERMAL, *_CONFIGURATIONS],
    build=_with_turbine(build_gas_turbine, "ccgt"),
    prepare=_prepare_configured,
    merge=_merge_configured,
    detach_note=_detach_configured,
    supply_roles=SUPPLY_ROLES,
    read=results.read_thermal,
)

OCGT = PlantType(
    id="ocgt", part="generation", order=40, label="OCGT (gas peaker)", technology="ocgt",
    description="Open-cycle gas turbine: cheaper, lower efficiency, fast start.",
    fields=[*common_fields("Electricity bus (power out)", "The electricity bus the turbine delivers its net output to. Blank = the first electricity bus."), *_GAS_PORT, *_THERMAL],
    build=_with_turbine(build_gas_turbine, "ocgt"),
    supply_roles=SUPPLY_ROLES,
    read=results.read_thermal,
)

COFIRING_SIMPLE = PlantType(
    id="cofiring_simple", part="generation", order=50, label="Gas + H2 co-firing (simple)", technology="ccgt | ocgt",
    description="One generator burning a fixed gas / H2 blend: cost and CO2 factor follow from the share; H2 is bought at a fixed price.",
    port_note="Gas and hydrogen are bought inside the generator's marginal cost, so there is no gas or H2 bus to connect: only the electricity bus.",
    fields=[*common_fields("Electricity bus (power out)", "The electricity bus the generator delivers to. Blank = the first electricity bus."), *_BLEND_SIMPLE, *_THERMAL],
    build=_with_turbine(build_cofiring_simple),
    supply_roles=SUPPLY_ROLES,
    read=results.read_thermal,
)

COFIRING_NETWORK = PlantType(
    id="cofiring_network", part="generation", order=60, label="Gas + H2 co-firing (fuel network)", technology="ccgt | ocgt",
    description="Gas bus and H2 bus feed a turbine-fuel bus; the solver chooses the blend within the limits (blend-share constraint).",
    fields=[*common_fields("Electricity bus (power out)", "The electricity bus the turbine delivers its net output to. Blank = the first electricity bus."), *_GAS_PORT, *_BLEND_NETWORK, *_THERMAL, *_CONFIGURATIONS],
    build=_with_turbine(build_cofiring_network),
    prepare=_prepare_configured,
    merge=_merge_configured,
    detach_note=_detach_network,
    supply_roles=SUPPLY_ROLES,
    read=results.read_thermal,
)

HYDRO_CASCADE = PlantType(
    id=hydro.TYPE_ID, part="generation", order=80, label="Hydro cascade (dams on one river)", technology="hydro",
    description="Several dams on one river: water turbined or spilled at a dam arrives at the dam below it after the travel time. Fixed size, constant head.",
    fields=[
        field("plantId", "Plant name", "text", "", help="Blank = generated from the type. Also the id every component carries in its `plant` column."),
        field("bus", "Default electricity bus", "bus", None, port="electricity", blank="first electricity bus", help="The bus of every dam that names none."),
        field("dams", "Dams", "table", [], columns=_DAM, help="One row per dam, in any order."),
        *[f for f in SIZING if f["key"] in ("buildYear", "lifetime")],
    ],
    build=hydro.build_cascade,
    not_placeable="A hydro_cascade plant names its own buses per dam, so it cannot be copied onto buses or kept as a template: add another one with its own dams.",
    merge=_merge_cascade,
    series_sheets=lambda spec: hydro.inflow_sheets(spec.get("dams")),
    series_columns=_inflow_columns,
    detach_note=_detach_cascade,
    read=results.read_cascade,
)

TYPES = (GENERATOR, CCGT, OCGT, COFIRING_SIMPLE, COFIRING_NETWORK, HYDRO_CASCADE)
