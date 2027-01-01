"""Which unit pays which fuel, and the marginal-cost series the module writes for it.

A fuel price (currency/MWh_thermal, a series per carrier) becomes a unit's time-varying ``marginal_cost`` at run
time; the workbook is not rewritten. Carbon is NOT part of it: the carbon-pricing module adds it to the objective.

Algorithm:
    For a Generator :math:`g` of a priced carrier :math:`c` (electric efficiency :math:`\\eta_{g,t}`, fuel price
    :math:`\\pi^{f}_{c,t}`, variable O&M :math:`v_g`)

    $$ mc_{g,t} = \\frac{\\pi^{f}_{c,t}}{\\eta_{g,t}} + v_g \\qquad [\\text{currency}/\\mathrm{MWh_{el}}] $$

    ASCII: mc[g,t] = fuel[c,t] / eta[g,t] + vom[g]

    A Link :math:`l` converts fuel at ``bus0`` (MW_th, ``p0``) into electricity at ``bus1`` (:math:`p_1 = -\\eta_{l,t}\\,p_0`
    in MW_el). PyPSA's Link ``marginal_cost`` is per MW of ``p0``, so the electric cost
    :math:`\\pi^{f}/\\eta + v` is split between the Link and the fuel supply:

    $$ mc^{link}_{l,t} = v_l\\,\\eta_{l,t}, \\quad mc^{supply}_{s,t} = \\pi^{f}_{c,t}
       \\qquad\\text{(a priced supply Generator } s \\text{ on } bus0\\text{)} $$
    $$ mc^{link}_{l,t} = \\pi^{f}_{c,t} + v_l\\,\\eta_{l,t} \\qquad\\text{(no supply Generator on } bus0\\text{)} $$

    ASCII: link mc = vom*eta (+ fuel if bus0 has no priced supply generator); supplier mc = fuel.
    Per MWh_el both are fuel/eta + vom.

    Symbols: :math:`\\pi^{f}` fuel price (currency/MWh_th); :math:`\\eta` electric efficiency (MWh_el per MWh_th,
    dimensionless, > 0); :math:`v` variable O&M (currency/MWh_el); :math:`mc` marginal cost (currency per MWh of the
    unit's own output: MWh_el for a Generator, MWh_th of ``p0`` for a Link).

The Link convention (one home for it):

* A Link is a FUEL CONVERTER when its ``bus0`` carrier is not an electricity carrier
  (``""``, ``ac``, ``dc``, ``electricity``, ``elec``, ``power`` - the plants module's convention). A Link on an
  electricity ``bus0`` (battery charger, interconnector, HVDC) is never priced, only given a VOM when a row names it.
* Its fuel supplier is every Generator on ``bus0`` whose carrier has a price (the composites' ``gas supply`` /
  ``H2 supply`` generators). The Link's fuel carrier is that carrier; with several carriers on ``bus0`` the bus
  carrier decides, else the Link is ambiguous and left as the workbook has it (reported).
* Without a priced supplier the fuel carrier is the carrier of ``bus0`` (else the Link's own carrier) and the fuel
  is priced on the Link itself.
* Multi-output Links (``efficiency2`` ...) keep the VOM on the electric output: ``bus1`` and its efficiency.
* A supplied Link with no ``RAGNAROK_VariableOM`` row keeps its own static ``marginal_cost`` as its VOM
  (``v = mc / eta``, reported as source ``workbook``): its fuel is on the supplier, so that value is non-fuel cost
  (the plants catalogue writes ``vom x eta`` there). A Generator has no such fallback: its static value may hold fuel.
* A Generator on a fuel (non-electricity) bus is a SUPPLIER: priced per MWh_th, efficiency 1 when blank.
* ``carriers.is_electricity`` (true / false) says it for a carrier whose name does not; blank = by the names above.
* A StorageUnit has no fuel: a VOM row is its ``marginal_cost``, which PyPSA charges on discharge.
* An efficiency below 0 is used as stated, with a note. At 0 a Generator has no cost per MWh (fuel / 0); a Link has one, per MWh of its input.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.hook_registry.table import use

from .inputs import (
    FLAT_COLUMN,
    SHEET_PRICES,
    SHEET_VOM,
    PriceSet,
    VomTable,
    electric_carriers,
    flat_prices,
    price_set,
    priced_carriers,
    read_price_scenarios,
    read_price_sheet,
    read_vom,
    scenario_prices,
    stochastic_price_changes,
)

limits = use("project_settings.limits")

#: Bus carriers that mean electricity (mirrors ``backend/component/generation/plants/thermal._AC``).
ELECTRIC_BUS_CARRIERS = frozenset({"", "ac", "dc", "electricity", "elec", "power"})
GENERATOR, LINK, STORAGE = "Generator", "Link", "StorageUnit"
#: Component -> its list in the network.
LISTS = {GENERATOR: "generators", LINK: "links", STORAGE: "storage_units"}
#: Roles of a unit.
ROLE_GENERATOR, ROLE_SUPPLIER = "generator", "supplier"
ROLE_LINK_SUPPLIED, ROLE_LINK_DIRECT, ROLE_VOM_ONLY = "link-supplied", "link-direct", "vom-only"


def _rows(model: dict[str, Any] | None, sheet: str) -> list[dict[str, Any]]:
    return [r for r in ((model or {}).get(sheet) or []) if isinstance(r, dict) and str(r.get("name") or "").strip()]


def _num(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _text(value: Any) -> str:
    return "" if value is None or (isinstance(value, float) and math.isnan(value)) else str(value).strip()


def is_electric_bus_carrier(carrier: str, stated: dict[str, bool] | None = None) -> bool:
    """Whether a bus of ``carrier`` is electricity: as ``stated`` (:func:`.inputs.electric_carriers`), else by its name."""
    if stated and carrier in stated:
        return stated[carrier]
    return carrier.strip().lower() in ELECTRIC_BUS_CARRIERS


@dataclass(frozen=True)
class UnitSpec:
    """One unit the module prices, from the workbook rows (no network needed)."""

    component: str            # "Generator" | "Link" | "StorageUnit"
    name: str
    carrier: str              # the unit's own carrier
    role: str
    fuel_carrier: str | None  # the carrier whose price applies
    suppliers: tuple[str, ...]  # link-supplied: the supply Generators priced for it
    needs_eta: bool           # an efficiency is stated and is looked at on every snapshot
    eta_problem: str | None   # why the stated efficiency is unusable (None = fine)
    vom: float                # currency/MWh_el (0 when no row)
    vom_source: str           # "name" | "carrier" | "workbook" | "none"
    skip: str | None = None   # why the module leaves it as the workbook has it
    blank_eta: bool = False   # no efficiency is stated, so it is 1


def _series_columns(model: dict[str, Any], sheet: str) -> set[str]:
    """Names with at least one value in a series sheet (``generators-efficiency``)."""
    out: set[str] = set()
    for r in (model.get(sheet) or []):
        if not isinstance(r, dict):
            continue
        for k, v in r.items():
            if k != "snapshot" and _num(v) is not None:
                out.add(str(k))
    return out


def _curve_names(model: dict[str, Any], sheet: str) -> set[str]:
    return {str(r.get("name")) for r in (model.get(sheet) or []) if isinstance(r, dict) and r.get("name")}


def resolve_units(model: dict[str, Any], vom: VomTable | None = None, priced: set[str] | None = None) -> list[UnitSpec]:
    """Classify every Generator and Link of the workbook (the module's Link convention is in the module docstring).

    A unit is listed when it has a fuel price to apply or a variable O&M row. Pure on the sheet rows, so the
    ``guard`` hook can run it before any network is built.
    """
    vom = vom if vom is not None else read_vom(model)
    priced = priced if priced is not None else priced_carriers(model)
    bus_carrier = {str(b["name"]): _text(b.get("carrier")) for b in _rows(model, "buses")}
    gen_eta_series = _series_columns(model, "generators-efficiency")
    link_eta_series = _series_columns(model, "links-efficiency")
    pw_gen = _curve_names(model, "generators-marginal_cost-pw")
    pw_link = _curve_names(model, "links-marginal_cost-pw") | _curve_names(model, "links-efficiency-pw")

    electric = electric_carriers(model)

    def is_fuel_bus(bus: str) -> bool:
        return not is_electric_bus_carrier(bus_carrier.get(bus, ""), electric)

    gens = _rows(model, "generators")
    suppliers_at: dict[str, list[tuple[str, str]]] = {}
    for g in gens:
        carrier, bus = _text(g.get("carrier")), _text(g.get("bus"))
        if carrier in priced and is_fuel_bus(bus):
            suppliers_at.setdefault(bus, []).append((str(g["name"]), carrier))

    def eta_check(row: dict[str, Any], series: set[str], *, divides: bool = True) -> tuple[bool, str | None]:
        """``(needs_eta, problem)``: blank is 1, as in PyPSA, and 0 is a problem where the fuel price is divided by it."""
        name = str(row["name"])
        if name in series:
            return True, None
        eta = _num(row.get("efficiency"))
        if eta is None:
            return False, None
        if eta == 0 and divides:
            return True, "efficiency is 0, and fuel price / 0 is no number the solver can take as a cost"
        return True, None

    out: list[UnitSpec] = []
    for g in gens:
        name, carrier, bus = str(g["name"]), _text(g.get("carrier")), _text(g.get("bus"))
        v, vsrc = vom.lookup(GENERATOR, name, carrier)
        is_priced = carrier in priced
        if not is_priced and v is None:
            continue
        skip = None
        if name in pw_gen:
            skip = "piecewise marginal_cost curve (its own cost curve is kept)"
        elif (_num(g.get("stand_by_cost")) or 0.0) > 0:
            skip = "part-load generator (stand_by_cost with an incremental marginal_cost: its fuel price is inside its curve)"
        if is_priced and is_fuel_bus(bus):
            role = ROLE_SUPPLIER
            needs, problem = eta_check(g, gen_eta_series)
        elif is_priced:
            role = ROLE_GENERATOR
            needs, problem = eta_check(g, gen_eta_series)
        else:
            role, needs, problem = ROLE_VOM_ONLY, False, None
        out.append(UnitSpec(GENERATOR, name, carrier, role, carrier if is_priced else None, (), needs, problem,
                            float(v or 0.0), vsrc, skip, blank_eta=role == ROLE_GENERATOR and problem is None and not needs))

    for ln in _rows(model, "links"):
        name, carrier, bus0 = str(ln["name"]), _text(ln.get("carrier")), _text(ln.get("bus0"))
        v, vsrc = vom.lookup(LINK, name, carrier)
        fuel_carrier: str | None = None
        suppliers: tuple[str, ...] = ()
        role = ROLE_VOM_ONLY
        skip = None
        if is_fuel_bus(bus0):
            at_bus = suppliers_at.get(bus0, [])
            carriers_here = sorted({c for _, c in at_bus})
            if carriers_here:
                bus_c = bus_carrier.get(bus0, "")
                if bus_c in carriers_here:
                    fuel_carrier = bus_c
                elif len(carriers_here) == 1:
                    fuel_carrier = carriers_here[0]
                else:
                    skip = f"bus0 {bus0!r} has supply generators of several priced carriers ({', '.join(carriers_here)}): ambiguous fuel"
                if fuel_carrier is not None:
                    role = ROLE_LINK_SUPPLIED
                    suppliers = tuple(n for n, c in at_bus if c == fuel_carrier)
            elif bus_carrier.get(bus0, "") in priced:
                fuel_carrier, role = bus_carrier[bus0], ROLE_LINK_DIRECT
            elif carrier in priced:
                fuel_carrier, role = carrier, ROLE_LINK_DIRECT
        if fuel_carrier is None and v is None and skip is None:
            continue
        if skip is None and name in pw_link:
            skip = "piecewise efficiency / marginal_cost curve (its own cost curve is kept)"
        elif skip is None and (_num(ln.get("stand_by_cost")) or 0.0) > 0:
            skip = "part-load link (stand_by_cost: its fuel price is inside its curve)"
        needs, problem = eta_check(ln, link_eta_series, divides=False)
        if v is None and role == ROLE_LINK_SUPPLIED:
            # The fuel is on the supplier, so the Link's own static marginal_cost is its non-fuel cost per MWh_th
            # (the plants catalogue writes vom x eta there): keep it as the VOM rather than dropping it to 0.
            mc0, eta0 = _num(ln.get("marginal_cost")), _num(ln.get("efficiency"))
            if mc0 and eta0:
                v, vsrc = mc0 / eta0, "workbook"
            elif mc0 and eta0 == 0 and skip is None:
                skip = "its efficiency is 0, so its marginal cost cannot be stated per MWh of output (its own is kept)"
        out.append(UnitSpec(LINK, name, carrier, role, fuel_carrier, suppliers, needs, problem, float(v or 0.0), vsrc, skip,
                            blank_eta=problem is None and not needs))

    pw_storage = _curve_names(model, "storage_units-marginal_cost-pw")
    for su in _rows(model, "storage_units"):
        name, carrier = str(su["name"]), _text(su.get("carrier"))
        v, vsrc = vom.lookup(STORAGE, name, carrier)
        if v is not None:
            skip = "piecewise marginal_cost curve (its own cost curve is kept)" if name in pw_storage else None
            out.append(UnitSpec(STORAGE, name, carrier, ROLE_VOM_ONLY, None, (), False, None, float(v), vsrc, skip))
    return out


def bus_notes(model: dict[str, Any], specs: list[UnitSpec]) -> list[str]:
    """Bus carriers that are read as a fuel though no fuel of a unit there has their name: the user may mean electricity."""
    from .inputs import ELECTRIC_COLUMN

    stated = electric_carriers(model)
    carrier_of = {str(b["name"]): _text(b.get("carrier")) for b in _rows(model, "buses")}
    bus_of = {str(g["name"]): _text(g.get("bus")) for g in _rows(model, "generators")}
    found: dict[str, list[str]] = {}
    for s in specs:
        here = carrier_of.get(bus_of.get(s.name, ""), "") if s.role == ROLE_SUPPLIER else ""
        if here and here not in stated and here != s.carrier:
            found.setdefault(here, []).append(s.name)
    return [f"Fuel costs: a bus of carrier '{c}' is read as a fuel, not as electricity, so {', '.join(names)} there supplies fuel (priced per MWh of fuel, efficiency 1 when "
            f"blank). If it is electricity, set carriers.{ELECTRIC_COLUMN} of '{c}' to true; false keeps it so without this note." for c, names in found.items()]


def unused_notes(model: dict[str, Any], vom: VomTable) -> list[str]:
    """Inputs that reach no unit of the model: an O&M row of an unknown unit or carrier, a price of an unknown carrier, a flat price behind an empty column."""
    out: list[str] = []
    rows = {c: _rows(model, sheet) for c, sheet in LISTS.items()}
    names = {(c, str(r["name"])) for c, found in rows.items() for r in found}
    used = {(c, _text(r.get("carrier"))) for c, found in rows.items() for r in found}
    lost = [f"{c} {n}" for c, n in vom.by_name if (c, n) not in names] + [f"{c} of carrier {k}" for c, k in vom.by_carrier if (c, k) not in used]
    if lost:
        out.append(f"{SHEET_VOM}: the model has no {', no '.join(lost)}, so these rows are not used.")
    sheet = read_price_sheet(model)
    carriers = {_text(r.get("name")) for r in _rows(model, "carriers")} | {c for _, c in used} | {_text(b.get("carrier")) for b in _rows(model, "buses")}
    if unknown := [str(c) for c in sheet.columns if str(c).strip() not in carriers and sheet[c].notna().any()]:
        out.append(f"{SHEET_PRICES}: the model has no carrier {', no '.join(unknown)}, so these prices are not used.")
    flat = flat_prices(model)
    if empty := [str(c) for c in sheet.columns if str(c) in flat and not sheet[c].notna().any()]:
        out.append(f"{SHEET_PRICES}: the column {', '.join(empty)} is empty and goes before carriers.{FLAT_COLUMN}, so the flat price is not used. Remove the column to use it.")
    return out


def efficiency_problems(units: list[UnitSpec]) -> list[str]:
    """Human-readable lines for every unit that is priced (or carries a VOM) with an unusable efficiency.

    Skipped units are not priced, so they are not a problem. A blank efficiency is 1, and the run notes say so. Dividing the fuel price by 0 gives no cost.
    """
    return [f"{u.component} {u.name}: {u.eta_problem}" for u in units if u.eta_problem and u.skip is None]


def raise_on_efficiency_problems(units: list[UnitSpec]) -> None:
    problems = efficiency_problems(units)
    if problems:
        shown = "; ".join(problems)
        raise HTTPException(
            status_code=400,
            detail=(
                f"Fuel costs: {shown}. A priced unit's marginal cost is fuel price / efficiency + VOM. Enter another "
                "efficiency (Generator / Link `efficiency`, or a `<list>-efficiency` series), or leave it blank for 1, or turn the "
                "module off with options.fuelCosts.enabled = false."
            ),
        )


# ── the plan on a network ───────────────────────────────────────────────────────────

@dataclass
class AppliedUnit:
    """A unit with the series the module computed for it."""

    spec: UnitSpec
    eta: pd.Series                   # electric efficiency on the snapshots (1 for a supplier with none stated)
    fuel: pd.Series | None           # fuel price on the snapshots (NaN = none); None when the unit has no fuel carrier
    mc_old: pd.Series                # the workbook's marginal cost on the snapshots (per MWh of the unit's own flow)
    mc_new: pd.Series                # what the module writes
    status: str                      # "applied" | "unpriced" | "skipped"
    reason: str = ""
    unpriced_snapshots: int = 0      # snapshots with a fuel carrier but no price

    @property
    def changed(self) -> bool:
        return self.status == "applied"


@dataclass
class FuelPlan:
    """Everything the module decided for one network."""

    units: list[AppliedUnit]
    prices: PriceSet
    notes: list[str] = field(default_factory=list)

    def get(self, component: str, name: str) -> AppliedUnit | None:
        for u in self.units:
            if u.spec.component == component and u.spec.name == name:
                return u
        return None


#: The :class:`FuelPlan` of a network that has fuel prices.
PLAN_ATTR = "_ragnarok_fuel_plan"


def price_on_link(network: pypsa.Network, name: str) -> pd.Series | None:
    """The fuel price (currency/MWh_th) that is part of the ``marginal_cost`` of Link ``name``; ``None`` when a supplier or nobody carries it."""
    plan = getattr(network, PLAN_ATTR, None)
    unit = None if plan is None else plan.get(LINK, name)
    return unit.fuel.fillna(0.0) if unit is not None and unit.changed and unit.spec.role == ROLE_LINK_DIRECT and unit.fuel is not None else None


def _dense(network: pypsa.Network, component: str, attr: str) -> pd.DataFrame:
    return network.get_switchable_as_dense(component, attr).astype(float)


def _dense_inputs(network: pypsa.Network) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """``(efficiency, marginal cost)`` by component and unit on the snapshots. A StorageUnit has no efficiency here: 1."""
    mc = {c: _dense(network, c, "marginal_cost") for c in LISTS}
    eta = {c: _dense(network, c, "efficiency") for c in (GENERATOR, LINK)}
    return eta | {STORAGE: pd.DataFrame(1.0, index=mc[STORAGE].index, columns=mc[STORAGE].columns)}, mc


def _apply_specs(
    specs: list[UnitSpec],
    snaps: pd.Index,
    prices: pd.DataFrame,
    eta_dense: dict[str, pd.DataFrame],
    mc_dense: dict[str, pd.DataFrame],
    present: dict[str, set[str]],
    scenario: str = "",
) -> tuple[list[AppliedUnit], list[str]]:
    """The per-unit rule on plain (one scenario, or none) frames: ``(units, problems)``."""
    units: list[AppliedUnit] = []
    problems: list[str] = []
    where = f" in scenario '{scenario}'" if scenario else ""
    for s in specs:
        if s.name not in present[s.component]:
            continue
        eta = eta_dense[s.component][s.name]
        mc_old = mc_dense[s.component][s.name]
        fuel = prices[s.fuel_carrier] if s.fuel_carrier is not None and s.fuel_carrier in prices.columns else None
        if s.skip is not None:
            units.append(AppliedUnit(s, eta, fuel, mc_old, mc_old.copy(), "skipped", s.skip))
            continue
        divides = s.role in (ROLE_GENERATOR, ROLE_SUPPLIER)
        if s.needs_eta and not bool((np.isfinite(eta) & ((eta != 0) | (not divides))).all()):
            problems.append(f"{s.component} {s.name}: efficiency is {'0 or ' if divides else ''}blank on a modelled snapshot{where}" + (" (fuel price / 0 is no cost)" if divides else ""))
            continue
        if s.role != ROLE_VOM_ONLY and (fuel is None or fuel.notna().sum() == 0):
            why = f"no price for carrier '{s.fuel_carrier}' on any modelled snapshot" if s.fuel_carrier else "no fuel carrier"
            units.append(AppliedUnit(s, eta, fuel, mc_old, mc_old.copy(), "unpriced", why, len(mc_old)))
            continue
        if s.role in (ROLE_GENERATOR, ROLE_SUPPLIER):
            assert fuel is not None
            mc_new = fuel.div(eta).add(s.vom).where(fuel.notna(), mc_old)
        elif s.role == ROLE_LINK_SUPPLIED:
            mc_new = eta * s.vom                      # the fuel is priced on the supply Generator
        elif s.role == ROLE_LINK_DIRECT:
            assert fuel is not None
            mc_new = fuel.add(eta * s.vom).where(fuel.notna(), mc_old)
        elif s.component != LINK:                     # VOM only: marginal cost = VOM
            mc_new = pd.Series(s.vom, index=snaps, dtype=float)
        else:                                         # VOM only on a Link: per MW of p0
            mc_new = eta * s.vom
        n_unpriced = int(fuel.isna().sum()) if fuel is not None and s.role != ROLE_VOM_ONLY else 0
        units.append(AppliedUnit(s, eta, fuel, mc_old, mc_new.astype(float), "applied", "", n_unpriced))
    return units, problems


def build_plan(network: pypsa.Network, model: dict[str, Any], currency: str, max_rows: int | None = None) -> FuelPlan:
    """Decide every unit's marginal-cost series for a non-stochastic ``network`` (nothing is written; see :func:`apply_plan`).

    Args:
        network: the built network (its snapshots are the run's window).
        model: the workbook sheets (the inputs and the unit rows are read from them).
        currency: symbol for the notes.
        max_rows: most units one note lists (Settings > Limits > Result table rows); ``None`` = all.

    Raises:
        HTTPException: 400 - an unusable efficiency on a priced unit (stated, or a series that is <= 0 / NaN on a
            modelled snapshot); a malformed input sheet; a stochastic network (use :func:`build_stochastic_plans`).
    """
    if getattr(network, "has_scenarios", False):
        raise HTTPException(status_code=500, detail="build_plan is for a deterministic network; use build_stochastic_plans.")
    snaps = network.snapshots
    vom = read_vom(model)
    prices = price_set(model, snaps)
    priced = priced_carriers(model)
    specs = resolve_units(model, vom, priced)
    raise_on_efficiency_problems(specs)

    eta_dense, mc_dense = _dense_inputs(network)
    present = {c: set(getattr(network, attr).index) for c, attr in LISTS.items()}
    units, problems = _apply_specs(specs, snaps, prices.frame, eta_dense, mc_dense, present)
    if problems:
        raise HTTPException(status_code=400, detail="Fuel costs: " + "; ".join(problems))

    plan = FuelPlan(units, prices)
    plan.notes = describe(plan, currency, max_rows=max_rows) + bus_notes(model, specs) + unused_notes(model, vom)
    return plan


def build_stochastic_plans(network: pypsa.Network, model: dict[str, Any], config: Any, currency: str, max_rows: int | None = None) -> dict[str, FuelPlan]:
    """One :class:`FuelPlan` per scenario of a stochastic network, computed AFTER the scenario overrides were applied.

    Scenario ``S`` sees its own fuel prices (the base series, then the ``RAGNAROK_FuelPriceScenarios`` rows of ``S``, then the
    ``carriers.fuel_price`` override rows of ``S``), its own efficiency (static or series, after its overrides) and its own
    workbook marginal cost where the module leaves a unit alone. ``config`` is the parsed ``StochasticConfig``.

    Raises:
        HTTPException: 400 - as :func:`build_plan`, naming the scenario; a ``marginal_cost`` override of a unit the module prices.
    """
    snaps = network.snapshots
    vom = read_vom(model)
    base = price_set(model, snaps)
    priced = priced_carriers(model)
    specs = resolve_units(model, vom, priced)
    raise_on_efficiency_problems(specs)
    raise_on_marginal_cost_overrides(config, specs)
    changes = read_price_scenarios(model) + stochastic_price_changes(config)
    eta_all, mc_all = _dense_inputs(network)
    present = {c: {str(n[-1]) for n in getattr(network, attr).index} for c, attr in LISTS.items()}

    def of_scenario(frames: dict[str, pd.DataFrame], name: str) -> dict[str, pd.DataFrame]:
        # a component with no rows (a model without Links) comes back as an empty frame that has no scenario to select
        return {c: (f.xs(name, level="scenario", axis=1) if isinstance(f.columns, pd.MultiIndex) and len(f.columns) else f) for c, f in frames.items()}

    plans: dict[str, FuelPlan] = {}
    problems: list[str] = []
    for k, sc in enumerate(config.scenarios):
        frame = scenario_prices(base.frame, changes, sc.name)
        source = dict(base.source)
        source.update({c: "scenario" for c in frame.columns if c not in base.frame.columns})
        units, probs = _apply_specs(specs, snaps, frame, of_scenario(eta_all, sc.name), of_scenario(mc_all, sc.name), present, sc.name)
        problems += probs
        plan = FuelPlan(units, PriceSet(frame, source))
        notes = describe(plan, currency, label=sc.name, max_rows=max_rows)
        plan.notes = notes + bus_notes(model, specs) + unused_notes(model, vom) if k == 0 else [n for n in notes if "overrode marginal_cost" in n]
        plans[sc.name] = plan
    if problems:
        raise HTTPException(status_code=400, detail="Fuel costs: " + "; ".join(problems))
    return plans


def marginal_cost_overrides(config: Any, specs: list[UnitSpec]) -> list[str]:
    """Stochastic override rows that set ``marginal_cost`` of a unit the module prices (it writes that value itself)."""
    hits: list[str] = []
    if config is None or not getattr(config, "enabled", False):
        return hits
    kind = {attr: c for c, attr in LISTS.items()}
    for sc in config.scenarios:
        for ov in sc.overrides:
            comp = kind.get(ov.sheet)
            if comp is None or ov.attribute != "marginal_cost":
                continue
            for u in specs:
                if u.component != comp or u.skip is not None:
                    continue
                if (ov.scope_type == "all" or (ov.scope_type == "name" and u.name == ov.scope_value)
                        or (ov.scope_type == "carrier" and u.carrier == ov.scope_value)):
                    scope = "all rows" if ov.scope_type == "all" else f"{ov.scope_type} {ov.scope_value}"
                    hits.append(f"scenario '{sc.name}' overrides {ov.sheet}.marginal_cost ({scope}, {ov.operation} {ov.value:g}), which hits {u.component} {u.name}")
                    break
    return hits


def raise_on_marginal_cost_overrides(config: Any, specs: list[UnitSpec]) -> None:
    hits = marginal_cost_overrides(config, specs)
    if hits:
        raise HTTPException(
            status_code=400,
            detail=(
                "Fuel costs: " + "; ".join(hits) + ". The fuel-costs module writes the marginal cost of those units "
                "(fuel / efficiency + VOM), so a marginal_cost override would scale the VOM too or be overwritten. "
                "Change the fuel price instead (override sheet carriers, attribute fuel_price, or RAGNAROK_FuelPriceScenarios), "
                "or `efficiency` (honoured), or turn the module off with options.fuelCosts.enabled = false."
            ),
        )


def apply_plan(network: pypsa.Network, plan: FuelPlan) -> int:
    """Write the plan's series into ``generators_t.marginal_cost`` / ``links_t.marginal_cost``. Returns the unit count."""
    n = 0
    for u in plan.units:
        if not u.changed:
            continue
        frame = getattr(network, LISTS[u.spec.component] + "_t").marginal_cost
        frame[u.spec.name] = u.mc_new.to_numpy(dtype=float)
        n += 1
    return n


def apply_stochastic_plans(network: pypsa.Network, plans: dict[str, FuelPlan]) -> int:
    """Write every scenario's series as ``(scenario, name)`` columns of ``generators_t`` / ``links_t`` ``marginal_cost``."""
    n = 0
    for scenario, plan in plans.items():
        for u in plan.units:
            if not u.changed:
                continue
            frame = getattr(network, LISTS[u.spec.component] + "_t").marginal_cost
            frame[(scenario, u.spec.name)] = u.mc_new.to_numpy(dtype=float)
            n += 1
    return n


def _mean(s: pd.Series) -> float:
    return float(s.mean()) if len(s) else float("nan")


def describe(plan: FuelPlan, currency: str, label: str = "", max_rows: int | None = None) -> list[str]:
    """The run notes: what was overridden (old -> new mean), what was left alone and why."""
    cur = f" {currency}"
    tag = f"[scenario {label}] " if label else ""
    applied = [u for u in plan.units if u.changed]
    notes: list[str] = []
    if not plan.units:
        return notes
    src = ", ".join(f"{c} ({k})" for c, k in sorted(plan.prices.source.items())) or "none"
    notes.append(
        f"{tag}Fuel costs: marginal cost = fuel price / efficiency + VOM written for {len(applied)} unit(s) at run time "
        f"(carbon is not in it: the carbon-pricing module adds it to the objective). Price sources: {src}."
    )
    lines = [
        f"{u.spec.component} {u.spec.name} [{u.spec.role}]: {_mean(u.mc_old):.4g} -> {_mean(u.mc_new):.4g}{cur}/MWh"
        for u in applied
    ]
    if lines:
        shown, cut = limits.head(lines, max_rows, "limitResultRows", "Units")
        notes.append(f"{tag}Fuel costs overrode marginal_cost (mean, old -> new): " + "; ".join(shown) + "." + (f" {cut}" if cut else ""))
    for u in plan.units:
        if u.status == "skipped" or u.status == "unpriced":
            notes.append(f"{tag}Fuel costs: {u.spec.component} {u.spec.name} left as the workbook has it - {u.reason}.")
        elif u.unpriced_snapshots:
            notes.append(
                f"{tag}Fuel costs: {u.spec.component} {u.spec.name}: no price for '{u.spec.fuel_carrier}' on "
                f"{u.unpriced_snapshots} of {len(u.mc_new)} snapshot(s); the workbook's marginal cost stands there."
            )
    odd = [f"{u.spec.component} {u.spec.name}" for u in applied if u.spec.needs_eta and bool((u.eta <= 0).any())]
    if odd:
        notes.append(f"{tag}Fuel costs: the efficiency of {', '.join(odd)} is 0 or below on some snapshots. It is used as entered, so the cost there can be below 0.")
    blank = [f"{u.spec.component} {u.spec.name}" for u in applied if u.spec.blank_eta]
    if blank:
        names, cut = limits.head(blank, max_rows, "limitResultRows", "Units")
        notes.append(f"{tag}Fuel costs: no efficiency is stated for {', '.join(names)}, so it is 1: the fuel price counts per MWh of output. Enter it in the column efficiency of the sheet." + (f" {cut}" if cut else ""))
    no_vom = [u.spec.name for u in applied if u.spec.vom_source == "none" and u.spec.role not in (ROLE_VOM_ONLY, ROLE_SUPPLIER)]
    if no_vom:
        names, cut = limits.head(no_vom, max_rows, "limitResultRows", "Units")
        notes.append(f"{tag}Fuel costs: no RAGNAROK_VariableOM row for {len(no_vom)} priced unit(s), VOM taken as 0: {', '.join(names)}." + (f" {cut}" if cut else ""))
    return notes
