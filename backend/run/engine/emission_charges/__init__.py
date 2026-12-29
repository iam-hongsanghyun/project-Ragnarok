"""Emissions of a run and what they cost: tonnes per generator, and the price on them as a term of the objective.

* :mod:`.accounting` - CO2 on PyPSA's own ``primary_energy`` basis: one factor definition (carrier ``co2_emissions`` / efficiency) and the
  totals that equal the left-hand side of the ``primary_energy`` GlobalConstraint;
* :mod:`.breakdown`  - the same by carrier and by generator (the ``emissionsBreakdown`` result block);
* :mod:`.pollutants` - SOx, NOx, dust ...: factors, prices, yearly limits and abatement equipment, read from the model sheets;
* :mod:`.price`      - the carbon price of a run: a scalar, or a year -> price schedule;
* :mod:`.term`       - price x emissions as one declared objective term, and the cost read back from it. PyPSA has no native carbon price.

The settings, limits, reports and routes stand in ``carbon_pricing`` and ``emissions`` of ``backend/market/policy/carbon``.
"""
from __future__ import annotations

from .accounting import (
    PrimaryEnergyEmissions,
    carrier_emission_factors,
    generator_efficiencies,
    per_generator_emission_factor,
    primary_energy_emissions,
    thermal_basis_factor,
)
from .breakdown import build_emissions_breakdown, emission_totals_by_carrier
from .price import (
    PLAN_KEY,
    CarbonPriceConfig,
    CarbonPriceScheduleEntry,
    config_from_run,
    early_snapshots,
    parse_carbon_price_config,
    price_series,
    schedule_problems,
    snapshot_years,
)
from .term import (
    ABATEMENT,
    add_adder,
    adder_frame,
    build_notes,
    carbon_adder_series,
    carbon_cost,
    carbon_cost_by_generator,
    charge_frame,
    effective_marginal_cost,
    emission_factors,
    equipment_cost,
    extra_functionality,
    is_charged,
    objective_weights,
    plan_of,
    pollutant_charge_frame,
    pollutant_cost_by_generator,
    pollutant_costs,
    pollutant_frames,
    set_plan,
    write_marginal_cost_adder,
)

__all__ = [
    "ABATEMENT",
    "PLAN_KEY",
    "CarbonPriceConfig",
    "CarbonPriceScheduleEntry",
    "PrimaryEnergyEmissions",
    "add_adder",
    "adder_frame",
    "build_emissions_breakdown",
    "build_notes",
    "carbon_adder_series",
    "carbon_cost",
    "carbon_cost_by_generator",
    "carrier_emission_factors",
    "charge_frame",
    "config_from_run",
    "early_snapshots",
    "effective_marginal_cost",
    "emission_factors",
    "emission_totals_by_carrier",
    "equipment_cost",
    "extra_functionality",
    "generator_efficiencies",
    "is_charged",
    "objective_weights",
    "parse_carbon_price_config",
    "per_generator_emission_factor",
    "plan_of",
    "pollutant_charge_frame",
    "pollutant_cost_by_generator",
    "pollutant_costs",
    "pollutant_frames",
    "price_series",
    "primary_energy_emissions",
    "schedule_problems",
    "set_plan",
    "snapshot_years",
    "thermal_basis_factor",
    "write_marginal_cost_adder",
]
