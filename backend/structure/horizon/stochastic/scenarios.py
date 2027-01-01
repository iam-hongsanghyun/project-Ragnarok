"""Two-stage stochastic planning support.

Ragnarok wraps PyPSA's ``network.set_scenarios()`` API in a small config
object so the GUI can author probability-weighted scenarios alongside
the existing deterministic options. Each scenario carries a name, a
probability weight, and a load-multiplier that scales every ``loads.p_set``
value in that scenario.

The shape of a stochastic solve:

  1. ``build_network`` constructs the deterministic network normally.
  2. If stochastic mode is enabled, this module calls
     ``network.set_scenarios({name: weight})`` *after* deterministic setup
     so all per-component frames expand to ``(scenario, name)`` MultiIndex.
  3. For each scenario, ``loads.p_set`` rows are multiplied by the
     scenario's load multiplier.
  4. ``network.optimize()`` runs as usual; first-stage decisions
     (capacities) are shared across scenarios, second-stage (dispatch) is
     per scenario.

After the solve, ``run_pypsa`` collapses the scenario-indexed frames to
a single representative scenario (the highest-weighted) so the existing
deterministic result-extraction pipeline keeps working unchanged. A
separate ``stochasticResult`` payload exposes per-scenario totals.
"""
from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.run.engine.stochastic_config import (  # the reader of the settings belongs to the engine
    ScenarioOverride,
    StochasticConfig,
    StochasticScenario,
)

emission_charges = use("emission_charges.package")
is_scenario_invariant = use("engine.is_scenario_invariant")
parse_stochastic_config = use("engine.parse_stochastic_config")
fixed_cost = use("retirement_app.fixed_cost")
is_shedding = use("utils.is_shedding")

_log = logging.getLogger(__name__)


def apply_scenarios(network: pypsa.Network, config: StochasticConfig, notes: list[str] | None = None) -> None:
    """Expand ``network`` to a stochastic shape and apply per-scenario overrides.

    Every variation lives in ``scenario.overrides``: a list of
    ``ScenarioOverride`` rows applied in row order. There are no special
    multiplier shortcuts — the override editor is the single mechanism.
    Common patterns:

      - **Load × 0.8** in this scenario:
        ``{sheet: loads, attribute: p_set, scope: all, op: multiply, value: 0.8}``
      - **Fuel price × 2** for gas (the fuel term only, not the VOM):
        ``{sheet: carriers, attribute: fuel_price, scope: name, scope_value: gas, op: multiply, value: 2}`` - read by the
        fuel-costs module (``backend/market/market/fuel``), which writes each scenario's ``fuel / efficiency + VOM``. Without that
        module's inputs a plain generator cost is scaled instead:
        ``{sheet: generators, attribute: marginal_cost, scope: carrier, scope_value: gas, op: multiply, value: 2}``
        (refused, HTTP 400, for a unit the fuel-costs module prices: it writes that cost itself).
      - **Drought year on a specific hydro plant**:
        ``{sheet: generators, attribute: p_max_pu, scope: name, scope_value: hydro_a, op: multiply, value: 0.4}``
    """
    if not config.enabled:
        return
    notes = notes if notes is not None else []
    weights = {s.name: s.weight for s in config.scenarios}
    network.set_scenarios(weights)

    for scenario in config.scenarios:
        for override in scenario.overrides:
            _apply_advanced_override(network, scenario, override, notes)
    _refuse_no_efficiency(network)


def _resolve_override_targets(
    network: pypsa.Network,
    scenario: StochasticScenario,
    override: ScenarioOverride,
) -> pd.Index:
    """Return the static-frame rows the override should touch."""
    try:
        comp = network.components[override.sheet]
    except KeyError:
        return pd.Index([])
    static = comp.static
    if not isinstance(static.index, pd.MultiIndex):
        return pd.Index([])
    scenario_mask = static.index.get_level_values("scenario") == scenario.name
    if override.scope_type == "all":
        return static.index[scenario_mask]
    if override.scope_type == "name":
        name_mask = static.index.get_level_values("name") == override.scope_value
        return static.index[scenario_mask & name_mask]
    if override.scope_type == "carrier":
        if "carrier" not in static.columns:
            return pd.Index([])
        carrier_mask = static["carrier"] == override.scope_value
        return static.index[scenario_mask & carrier_mask]
    return pd.Index([])


def _apply_advanced_override(
    network: pypsa.Network,
    scenario: StochasticScenario,
    override: ScenarioOverride,
    notes: list[str],
) -> None:
    """Apply a single user-authored override to this scenario and say in ``notes`` what it changed.

    Writes to both the static frame and (if present) the corresponding
    ``<list>_t.<attribute>`` time-varying frame so per-snapshot precision
    survives whether the user supplied the attribute as a scalar or as a
    time series.
    """
    if override.sheet == "carriers" and override.attribute == "fuel_price":
        return  # not a PyPSA attribute: the fuel-costs module reads these rows (fuel_costs.stochastic_price_changes)
    where = f"Stochastic scenario '{scenario.name}': override of '{override.sheet}.{override.attribute}'"
    try:
        comp = network.components[override.sheet]
    except KeyError:
        raise HTTPException(status_code=400, detail=f"{where}: there is no component sheet '{override.sheet}'.") from None
    if override.attribute not in comp.static.columns and override.attribute not in (comp.dynamic or {}):
        raise HTTPException(status_code=400, detail=f"{where}: '{override.sheet}' has no attribute '{override.attribute}'.")
    targets = _resolve_override_targets(network, scenario, override)
    rows = "all rows" if override.scope_type == "all" else f"{override.scope_type} '{override.scope_value}'"
    if len(targets) == 0:
        notes.append(f"{where} changed nothing: no row matches {rows}.")
        return
    notes.append(f"{where}: {'set to' if override.operation == 'set' else 'multiplied by'} {override.value:g} on {len(targets)} row(s), {rows}.")

    target_names = [target[1] if isinstance(target, tuple) else target for target in targets]

    # ── Static frame ────────────────────────────────────────────────────────
    static = comp.static
    if override.attribute in static.columns:
        if override.operation == "set":
            per_year = override.attribute == fixed_cost.FOM_COLUMN  # typed per year, as in the workbook; the network holds it for the run
            comp.static.loc[targets, override.attribute] = override.value * fixed_cost.run_years(network) if per_year else override.value
        else:  # multiply
            comp.static.loc[targets, override.attribute] = (
                comp.static.loc[targets, override.attribute] * override.value
            )

    # ── Dynamic frame (if any) ──────────────────────────────────────────────
    dynamic = getattr(comp, "dynamic", None)
    if dynamic is None or override.attribute not in dynamic:
        return
    df = dynamic[override.attribute]
    if df is None or df.empty:
        return
    if not isinstance(df.columns, pd.MultiIndex):
        return
    scenario_cols = [
        col for col in df.columns
        if col[0] == scenario.name and col[1] in target_names
    ]
    if not scenario_cols:
        return
    if override.operation == "set":
        df.loc[:, scenario_cols] = override.value
    else:  # multiply
        df.loc[:, scenario_cols] = df.loc[:, scenario_cols] * override.value


def _refuse_no_efficiency(network: pypsa.Network) -> None:
    """HTTP 400 when a scenario leaves a generator that burns fuel with a CO2 factor without an efficiency above 0: it has no emissions per MWh."""
    gens = network.generators
    factors = emission_charges.carrier_emission_factors(network)
    burns = gens["carrier"].map(lambda c: bool(factors.get(str(c)))).astype(bool)
    eta = pd.to_numeric(gens["efficiency"], errors="coerce")
    wrong = [f"{name} in scenario '{scenario}' ({eta[(scenario, name)]:g})" for scenario, name in gens.index[burns & ~(eta > 0)]]
    if wrong:
        raise HTTPException(status_code=400, detail=(
            f"Stochastic scenarios: the efficiency is not above 0 for {', '.join(wrong)}. Emissions are co2_emissions / efficiency, so they cannot be counted."))


def per_scenario_summaries(
    network: pypsa.Network,
    config: StochasticConfig,
    emissions_factors: dict[str, float],
    currency_symbol: str,
) -> list[dict[str, Any]]:
    """One summary row per scenario of a solved stochastic network, read from ``n.statistics``.

    PyPSA keeps the ``scenario`` level in its statistics, unweighted by probability:
    ``totalOperatingCost`` is ``n.statistics.opex`` (every component's marginal, start-up,
    stand-by ... cost) plus the carbon-pricing module's declared terms (carbon and other pollutants) evaluated per scenario;
    ``totalEnergyMwh`` and ``loadShedEnergyMwh`` are ``n.statistics.supply`` of the generators
    (shedding backstops split out by name). Emissions are the carrier ``co2_emissions`` x
    ``supply / efficiency`` of the scenario (PyPSA's ``primary_energy`` basis): PyPSA has no emissions statistic.

    Algorithm (per scenario s, generator g):
        $$C_s = \\sum_{c} \\mathrm{opex}_{s,c} + \\sum_{g,t} w_t \\pi_t e_g p^s_{g,t} / \\eta_g$$
        ASCII: cost_s = statistics.opex[s] + carbon_term[s].

        Symbols: opex = ``n.statistics.opex`` [currency], w = snapshot weight [h],
        pi = carbon price [currency/tCO2], e = carrier emission factor [tCO2/MWh_th],
        eta = efficiency [-], p = dispatch [MW].
    """
    if not config.enabled:
        return []
    asset_statistic = use("results_engine.asset_statistic")  # results imports this module

    opex = asset_statistic(network, "opex", ["Generator", "StorageUnit", "Store", "Link", "Line", "Transformer"])
    supply = asset_statistic(network, "supply", ["Generator"])
    carbon = emission_charges.carbon_cost_by_generator(network, per_scenario=True)

    def per_scenario(frame: pd.DataFrame) -> pd.Series:
        if frame.empty or "scenario" not in frame.index.names:
            return pd.Series(dtype=float)
        return frame.fillna(0.0).sum(axis=1).groupby(level="scenario").sum()

    cost_by_scenario = per_scenario(opex)
    if len(carbon) and isinstance(carbon.index, pd.MultiIndex):
        cost_by_scenario = cost_by_scenario.add(carbon.groupby(level="scenario").sum(), fill_value=0.0)
    charges = emission_charges.pollutant_cost_by_generator(network, per_scenario=True)
    if len(charges) and isinstance(charges.index, pd.MultiIndex):
        cost_by_scenario = cost_by_scenario.add(charges.groupby(level="scenario").sum(), fill_value=0.0)

    gens = network.generators
    static = gens.xs(config.scenarios[0].name, level="scenario") if isinstance(gens.index, pd.MultiIndex) else gens
    shed = {str(g) for g in static.index if is_shedding(g, static.at[g, "carrier"])}
    of_fuel = static["carrier"].map(lambda c: float(emissions_factors.get(str(c)) or 0.0)).astype(float)  # tCO2 per MWh of fuel, 0 in PyPSA when not stated

    rows: list[dict[str, Any]] = []
    for scenario in config.scenarios:
        energy = pd.Series(dtype=float)
        if not supply.empty and "scenario" in supply.index.names:
            sliced = supply.fillna(0.0).sum(axis=1).xs(scenario.name, level="scenario")
            energy = sliced.droplevel("component") if "component" in sliced.index.names else sliced
        is_shed = energy.index.isin(shed)
        own = gens.xs(scenario.name, level="scenario") if isinstance(gens.index, pd.MultiIndex) else gens
        factor = of_fuel / pd.to_numeric(own["efficiency"], errors="coerce").where(of_fuel != 0, 1.0)  # tCO2 per MWh of dispatch
        total_energy = float(energy[~is_shed].sum())
        total_emissions = float((energy[~is_shed] * factor.reindex(energy.index[~is_shed]).fillna(0.0)).sum())
        total_cost = float(cost_by_scenario.get(scenario.name, 0.0))
        rows.append({
            "name": scenario.name,
            "weight": scenario.weight,
            "overrideCount": len(scenario.overrides),
            "totalEnergyMwh": total_energy,
            "totalEmissionsTco2": total_emissions,
            "totalOperatingCost": total_cost,
            "totalOperatingCostFormatted": f"{round(total_cost):,} {currency_symbol}",
            "loadShedEnergyMwh": float(energy[is_shed].sum()),
        })
    return rows


def collapse_to_representative_scenario(
    network: pypsa.Network,
    config: StochasticConfig,
) -> str:
    """Reduce a solved stochastic network to its highest-weight scenario in
    place so the deterministic result-extraction pipeline can consume it.

    Returns the name of the chosen representative scenario for surfacing to
    the user.
    """
    if not config.enabled or not config.scenarios:
        return ""
    representative = max(config.scenarios, key=lambda s: s.weight)
    rep_name = representative.name

    # Static frames: (scenario, name) MultiIndex → slice to representative, drop level
    for list_name in network.components.keys():
        comp = network.components[list_name]
        static = comp.static
        if isinstance(static.index, pd.MultiIndex) and "scenario" in static.index.names:
            if len(static) == 0:
                # `xs` errors on empty MultiIndex frames in newer pandas; rebuild
                # a single-level empty frame with matching columns.
                comp.static = pd.DataFrame(columns=static.columns, index=pd.Index([], name="name"))
            else:
                comp.static = static.xs(rep_name, level="scenario")
        dynamic = comp.dynamic
        if dynamic is None:
            continue
        for attr in list(dynamic.keys()):
            df = dynamic[attr]
            if df is None or not isinstance(df, pd.DataFrame) or df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex) and "scenario" in df.columns.names:
                dynamic[attr] = df.xs(rep_name, level="scenario", axis=1)
                if _is_dual_attribute(attr):
                    dynamic[attr] = dynamic[attr] / representative.weight

    # Global-constraint duals live in the static frame (``mu``). PyPSA leaves
    # them at 0.0 on a scenario-indexed frame, so recover the representative
    # scenario's dual from the solved linopy model, then undo the weighting.
    gcs = network.global_constraints
    if "mu" in gcs.columns and len(gcs):
        model = getattr(network, "model", None)
        constraints = getattr(model, "constraints", None)
        for gc_name in gcs.index:
            mu = float(gcs.at[gc_name, "mu"]) if pd.notna(gcs.at[gc_name, "mu"]) else 0.0
            if mu == 0.0 and constraints is not None:
                try:
                    dual = constraints[f"GlobalConstraint-{gc_name}"].dual
                    if "scenario" in dual.dims:
                        dual = dual.sel(scenario=rep_name)
                    mu = float(dual.values.sum())
                    # linopy duals are the sensitivity of the (minimise)
                    # objective to the rhs; PyPSA stores them with the same sign.
                    gcs.at[gc_name, "mu"] = mu
                except Exception as exc:  # noqa: BLE001 — dual not available; keep PyPSA's value
                    _log.warning("stochastic: no price of the limit %s could be read (%s); it is reported as 0", gc_name, exc)
                    continue
            gcs.at[gc_name, "mu"] = float(gcs.at[gc_name, "mu"]) / representative.weight

    return rep_name


def _is_dual_attribute(attr: str) -> bool:
    """Whether a dynamic attribute is a shadow price (scaled by scenario weight).

    Algorithm:
        The stochastic objective is $$\\min \\sum_s w_s C_s$$, so a dual
        returned for scenario ``s`` is $\\lambda_s = w_s \\pi_s$ where
        $\\pi_s$ is the per-scenario price (currency per unit, w_s the
        normalised scenario probability). Reported price: $\\pi_s = \\lambda_s / w_s$.
        ASCII: price = dual / weight.
    """
    return attr == "marginal_price" or attr.startswith("mu_")
