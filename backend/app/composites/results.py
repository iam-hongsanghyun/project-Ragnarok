"""Plant results read from a stored run and aggregated by plant id (a server-side groupby).

Everything is computed from the run's stored model (the ``RAGNAROK_PLANTS`` registry and the ``plant`` column), its
solved series and its options, like the P2X results: the UI and MCP only draw them. What every plant has is here; what only one
type has (fuel, starts, water, cycles, hydrogen) is added by the part that registered the type (:attr:`.types.PlantType.read`).

Algorithm (per plant, over the run window; ``w_t`` snapshot weighting in h, ``p`` in MW):
    $$E_{el}=\\sum_t w_t\\,p^{el}_t,\\qquad CF=\\frac{E_{el}}{P_{el}\\,\\sum_t w_t}$$
    Fixed charge of an extendable component: ``P (k_eff + f)``, ``k_eff`` = PyPSA's effective capital cost per unit over the window (read from
    the rebuilt network), ``f`` = ``fom_cost`` per unit for the run (per year in the workbook, times the years of the run).
    ASCII: E_el = sum w*p_el; CF = E_el/(P_el*sum w).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from . import types
from .registry import plant_ids, plant_rows, registry_map
from .stored_run import StoredRun, StoredRunError, to_float

run_currency = use("utils.currency")


class PlantResultsError(ValueError):
    """The run has no plants, or an unknown plant id was asked for."""


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes") if not isinstance(v, bool) else v


def energy(run: StoredRun, arr: np.ndarray) -> float:
    """Sum over the run of a series in MW, in MWh."""
    return float((arr * run.w).sum())


def series(run: StoredRun, sheet: str, attr: str, name: str) -> np.ndarray:
    """The stored series ``<sheet>-<attr>`` of one component."""
    return run.col(f"{sheet}-{attr}", name)


def _fixed(run: StoredRun, sheet: str, name: str, row: dict[str, Any], capacity: float, extendable: bool) -> float:
    """Capital charge of an extendable component over the window: capacity x PyPSA's effective capital cost (read from the network rebuilt
    from the stored model, never recomputed) + ``fom_cost`` for the run x capacity."""
    if not extendable:
        return 0.0
    return capacity * (run.effective_capital(sheet, name) + run.effective_fom(sheet, name))


def _component(run: StoredRun, comp: dict[str, str]) -> dict[str, Any]:
    """Capacity, throughput and cost of one component (see the module docstring for the cost convention)."""
    sheet, name = comp["sheet"], comp["name"]
    row = run.row(sheet, name)
    out: dict[str, Any] = {"sheet": sheet, "name": name, "role": comp.get("role", "")}
    if sheet in ("generators", "links", "processes", "storage_units"):
        cap = run.capacity(sheet, name)
        out["capacity"], out["capacityUnit"] = cap, "MW"
        if sheet == "generators":
            thr = energy(run, series(run, sheet, "p", name))
        elif sheet == "storage_units":
            thr = energy(run, series(run, sheet, "p_dispatch", name))
        else:
            thr = energy(run, series(run, sheet, "p0", name))
        out["throughputMwh"] = thr
        op = to_float(row.get("marginal_cost")) * thr
        ext = _truthy(row.get("p_nom_extendable"))
        out["operatingCost"], out["fixedCost"], out["extendable"] = op, _fixed(run, sheet, name, row, cap, ext), ext
        stand_by = to_float(row.get("stand_by_cost"))
        status = run.series.get(f"{sheet}-status")
        if stand_by > 0 and status and name in status[0]:        # part-load (Generator route): currency per hour committed x committed hours
            out["standByCost"] = stand_by * energy(run, series(run, sheet, "status", name))
    elif sheet == "stores":
        cap = run.capacity(sheet, name)
        out.update({"capacity": cap, "capacityUnit": "MWh", "throughputMwh": 0.0, "operatingCost": 0.0})
        ext = _truthy(row.get("e_nom_extendable"))
        out["fixedCost"] = _fixed(run, sheet, name, row, cap, ext)
        out["extendable"] = ext
    return out


@dataclass
class PlantRead:
    """One plant of a run while its results are read; a type's ``read`` adds to :attr:`out`.

    Attributes:
        parts: its components with size, throughput and cost, also in ``out``.
        main: the component that stands for the plant (``sheet``, ``name``), if it has a registry row.
        power: net electric output per snapshot in MW.
        price: price at its bus per snapshot.
        capacity, capacity_el: size of the main component, and of its electric output, in MW.
        hours: length of the run in h.
        commitment: cost of starts and of running idle, added to the total.
    """

    run: StoredRun
    plant_id: str
    registry: dict[str, Any]
    include_series: bool
    parts: list[dict[str, Any]]
    out: dict[str, Any]
    main: dict[str, str] | None
    power: np.ndarray
    price: np.ndarray
    efficiency: float
    capacity: float
    capacity_el: float
    hours: float
    commitment: float = 0.0

    def electricity_figures(self) -> None:
        """Capacity factor, full-load hours and revenue of a plant that delivers electricity."""
        out, cap = self.out, self.capacity_el
        out["capacityFactor"] = out["generationMwh"] / (cap * self.hours) if cap > 0 and self.hours > 0 else 0.0
        out["fullLoadHours"] = out["generationMwh"] / cap if cap > 0 else 0.0
        out["revenueAtBusPrice"] = float((self.power * self.price * self.run.w).sum())


def _plant(run: StoredRun, pid: str, reg: dict[str, Any] | None, include_series: bool) -> dict[str, Any]:
    rows = plant_rows(run.model, pid)
    comps = (reg or {}).get("components") or [{"sheet": s, "name": n, "role": ""} for s, ns in rows.items() for n in ns]
    comps = [c for c in comps if c["sheet"] in ("generators", "links", "processes", "storage_units", "stores")
             and c["name"] in run.rows.get(c["sheet"], {})]
    parts = [_component(run, c) for c in comps]
    kind = types.find((reg or {}).get("type"))
    supply_roles = kind.supply_roles if kind is not None else ()
    # A fuel supplier may be shared (a second plant reuses the gas bus the first one created), so its cost is not booked on the
    # plant that happens to own the row: suppliers are listed but excluded from the plant's cost; the fuel each plant burns is
    # valued below at the nodal price of its fuel bus instead.
    for p in parts:
        p["sharedSupply"] = p.get("role") in supply_roles
    own = [p for p in parts if not p["sharedSupply"]]
    out: dict[str, Any] = {
        "plantId": pid, "type": (reg or {}).get("type"), "label": (reg or {}).get("label") or pid, "bus": (reg or {}).get("bus"),
        "components": parts, "operatingCost": sum(p.get("operatingCost", 0.0) for p in own),
        "fixedCost": sum(p.get("fixedCost", 0.0) for p in own), "fuelCost": 0.0, "warnings": [],
    }
    main = (reg or {}).get("main")
    power_series = (reg or {}).get("powerSeries")
    hours = float(run.w.sum())
    raw_eta = (reg or {}).get("efficiency")
    eta = 1.0 if raw_eta is None or raw_eta == "" else float(raw_eta)
    ac_bus = (reg or {}).get("bus")
    price = run.col("buses-marginal_price", ac_bus) if ac_bus else np.zeros(run.n)
    gen = np.zeros(run.n)
    if main and power_series:
        sheet = power_series[0]
        if sheet == "links":
            gen = -run.col("links-p1", main["name"])
        elif sheet == "generators":
            gen = run.col("generators-p", main["name"])
        else:
            gen = run.col("storage_units-p_dispatch", main["name"]) - run.col("storage_units-p_store", main["name"])
    out["generationMwh"] = energy(run, gen)
    cap_main = run.capacity(main["sheet"], main["name"]) if main and main["sheet"] in run.rows else 0.0
    cap_el = cap_main * eta if main and main["sheet"] == "links" else cap_main
    out["capacityMwEl"] = cap_el
    read = PlantRead(run=run, plant_id=pid, registry=reg or {}, include_series=include_series, parts=parts, out=out, main=main, power=gen, price=price,
                     efficiency=eta, capacity=cap_main, capacity_el=cap_el, hours=hours)
    if kind is not None and kind.read is not None:
        kind.read(read)
    # An opted-in plant (part-load stand-by cost, hot / warm / cold start tiers) carries its commitment cost in the total; a plant without
    # them keeps the legacy total (operating + fixed + fuel), which has never included start-up costs. The reader of the type says so in ``totalCostNote`` when the run paid any.
    if read.commitment:
        out["commitmentCost"] = read.commitment
    out["totalCost"] = out["operatingCost"] + out["fixedCost"] + out["fuelCost"] + read.commitment
    return out


def plant_results(bundle: dict[str, Any], *, plant_id: str | None = None, period: int | None = None, include_series: bool = True, part: str | None = None) -> dict[str, Any]:
    """Results of every plant of a stored run (or one), grouped by the ``plant`` id.

    Args:
        bundle: ``open_run(name)`` (model, result with outputs, options, scenario).
        plant_id: only this plant.
        period: investment period of a pathway run (series sliced to it).
        include_series: per-hour series (H2 share, flows) for co-firing plants.
        part: only the plants whose type this part registered.

    Raises:
        PlantError: no part of that name has plant types.
        PlantResultsError: the model has no plant, or none of ``part``, or ``plant_id`` is unknown, or no stored series.
    """
    shown = None if part is None else types.of_part(part)
    try:
        run = StoredRun(bundle, period)
    except StoredRunError as exc:
        raise PlantResultsError(str(exc)) from exc
    ids = plant_ids(run.model)
    if not ids:
        raise PlantResultsError("This run's model has no plants (no `plant` column and no RAGNAROK_PLANTS sheet). Add one from the Composites tab.")
    if plant_id is not None and plant_id not in ids:
        raise PlantResultsError(f"No plant {plant_id!r} in this run. Plants: {ids}.")
    regs = registry_map(run.model)
    if shown is not None:
        ids = [pid for pid in ids if (regs.get(pid) or {}).get("type") in shown]
        if not ids:
            raise PlantResultsError(f"This run's model has no plant of {part!r}.")
        if plant_id is not None and plant_id not in ids:
            raise PlantResultsError(f"Plant {plant_id!r} does not belong to {part!r}. Its plants: {ids}.")
    plants = [_plant(run, pid, regs.get(pid), include_series) for pid in ids if plant_id in (None, pid)]
    keys = ("generationMwh", "operatingCost", "fixedCost", "fuelCost", "totalCost")
    totals: dict[str, float] = {k: float(sum(p.get(k, 0.0) for p in plants)) for k in keys}
    fuel_plants = [p for p in plants if "fuel" in p]
    totals.update({
        "gasMwhTh": float(sum(p["fuel"]["gasMwhTh"] for p in fuel_plants)), "h2MwhTh": float(sum(p["fuel"]["h2MwhTh"] for p in fuel_plants)),
        "emissionsT": float(sum(p["emissions"]["actualT"] for p in fuel_plants)),
        "emissionsAvoidedT": float(sum(p["emissions"]["avoidedT"] for p in fuel_plants)),
        "starts": int(sum(p.get("starts", 0) for p in plants)),
    })
    return {"currency": run_currency.of_run(run.options), "windowYears": run.years, "hoursPerRow": run.row_hours,
            "period": period, "plants": plants, "totals": totals,
            "basis": "Costs in the model currency; fixed charge = capacity x PyPSA's effective capital cost (rebuilt network: PyPSA's periodised cost per horizon) + fom_cost x capacity (per year in the workbook, times the years of the run); extendable components only."}
