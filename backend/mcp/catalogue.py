"""Area registry for the MCP tool surface: the single source of truth for "which tool is for what".

Every tool module declares, next to its tools, ``declare_areas({"tool_name": "area_id", ...})``. A test
(``backend/tests/mcp/test_mcp_catalogue.py``) fails when a registered tool has no area, when an area names a tool that
does not exist, and when the generated documentation block in ``docs/bifrost-agent.md`` is out of date.

This module imports nothing from :mod:`backend.mcp.server` (the server imports it), so it is safe to import first.
It holds three things:

* ``AREAS``      - the areas, in display order: purpose, entry-point tools, search keywords, recipes.
* ``TOOL_AREA``  - tool name -> area id, filled by ``declare_areas`` as the tool modules are imported.
* renderers      - the ``tool_catalogue`` tool output, the routing text in the server instructions, and the
  documentation block, all derived from the two above plus the live tool list (so descriptions never drift).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from backend import module_register

from .experimental import experimental_tool_names

# A recipe is (request in words, ordered steps). A step is a tool name, optionally followed by "(args)"
# such as "add_plant(confirm=true)". The first word of every step must be a registered tool (tested).
Recipe = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class Area:
    """One area of the tool surface."""

    id: str
    title: str
    purpose: str  # one line
    entry_points: tuple[str, ...]  # where to start
    keywords: str  # extra search words; shown by tool_catalogue and used by the routing eval
    recipes: tuple[Recipe, ...] = field(default_factory=tuple)


AREAS: dict[str, Area] = {
    a.id: a
    for a in (
        Area(
            "inspect",
            "Inspect the model",
            "Read what is loaded: sheets, component schema, series windows, validity and grid-topology checks. Never changes anything.",
            ("get_world_state", "check_model", "get_sheet_page"),
            "loaded model buses carriers snapshots sheet rows statistics validate check schema attribute topology "
            "consistency ptdf subnetwork model bus verify inspect property",
            (
                (
                    "what is loaded and is it right",
                    ("get_world_state", "check_model", "validate_model"),
                ),
                (
                    "look inside a sheet",
                    ("get_sheet_stats", "get_sheet_page", "derive_series"),
                ),
                (
                    "check the grid structure before a solve",
                    ("consistency_check", "network_analysis", "validate_model"),
                ),
            ),
        ),
        Area(
            "data",
            "Data import",
            "Bring data in: country models and starter packs, importer datasets, the demand database, weather-derived "
            "profiles, PyPSA-Earth builds, importer API keys.",
            (
                "list_starter_packs",
                "build_starter_pack",
                "import_dataset",
                "one_click_model",
            ),
            "import download dataset country starter pack osm power plants demand database weather renewable profile "
            "hydro inflow pypsa-earth api key source health fetch",
            (
                (
                    "a model for a country from the datasets of a pack",
                    (
                        "list_starter_packs",
                        "build_starter_pack",
                        "build_starter_pack(confirm=true)",
                        "check_model",
                    ),
                ),
                (
                    "build a model from data, check it and solve",
                    (
                        "list_starter_packs",
                        "build_starter_pack(confirm=true)",
                        "check_model",
                        "validate_model",
                        "submit_solve(confirm=true)",
                        "get_kpis",
                    ),
                ),
                (
                    "pick datasets for a country yourself",
                    (
                        "list_importers",
                        "list_import_databases",
                        "import_dataset",
                        "import_dataset(confirm=true)",
                    ),
                ),
                (
                    "add weather-based solar and wind profiles to the fleet",
                    (
                        "attach_renewable_profiles",
                        "attach_renewable_profiles(confirm=true)",
                        "check_model",
                    ),
                ),
                (
                    "take demand from the demand database",
                    (
                        "list_demand_db",
                        "get_demand_db_slice",
                        "import_demand_db(confirm=true)",
                    ),
                ),
                (
                    "build a country grid with PyPSA-Earth",
                    (
                        "pypsa_earth_status",
                        "pypsa_earth_build(confirm=true)",
                        "pypsa_earth_build_status",
                        "pypsa_earth_apply(confirm=true)",
                    ),
                ),
            ),
        ),
        Area(
            "files",
            "Files, projects and examples",
            "Save and load the model as a project file (.db, model + every setting), workbook, project zip, PyPSA netCDF / HDF5 / "
            "Excel / CSV or a MATPOWER / pandapower case; author a project file from another tool; export a stored run; the "
            "multi-year master model; bundled examples.",
            ("export_workbook", "import_project", "export_model", "load_example"),
            "export save file workbook xlsx netcdf hdf5 csv zip project matpower pandapower import example sample network "
            "master multi-year result download project.db sqlite db project-file author build void pipeline format guide "
            "open create",
            (
                ("save the model to a file", ("export_workbook", "export_model")),
                (
                    "open a PyPSA or grid-model file",
                    (
                        "pypsa_io_capabilities",
                        "import_pypsa_native",
                        "import_pypsa_native(confirm=true)",
                        "check_model",
                    ),
                ),
                (
                    "export a stored run for someone else",
                    ("list_runs", "export_run"),
                ),
                (
                    "start from a bundled example",
                    ("list_examples", "load_example", "load_example(confirm=true)", "check_model"),
                ),
                (
                    "make a Ragnarok project file from another tool (VOID, a script)",
                    ("describe_project_file", "get_project_template", "build_project_file", "import_project(confirm=true)", "check_model"),
                ),
                (
                    "save the whole project, settings included",
                    ("export_project_file",),
                ),
                (
                    "keep a multi-year master and work on one year",
                    ("import_master(confirm=true)", "get_master_meta", "derive_from_master", "derive_from_master(confirm=true)"),
                ),
            ),
        ),
        Area(
            "build",
            "Build and edit components",
            "Add or change buses, generators, loads, lines, storage and any PyPSA component; bulk edits; piecewise cost curves; "
            "Forge fixes (discount rate, placeholder bounds).",
            ("add_generator", "edit_sheet", "forge_query", "add_component"),
            "add generator load line bus battery storage edit sheet cell bulk adjust capacity capital cost discount rate "
            "overnight cost placeholder bound piecewise curve modify",
            (
                (
                    "build a small network from scratch",
                    (
                        "add_bus",
                        "add_generator",
                        "add_load",
                        "add_line",
                        "set_snapshots",
                        "validate_model",
                    ),
                ),
                (
                    "bulk-change a column with a preview",
                    (
                        "adjust_values",
                        "adjust_values(confirm=true)",
                        "get_journal_diff",
                    ),
                ),
                (
                    "see what is applied to the model and go back to the original values",
                    ("get_function_log", "remove_log_entry", "go_back_in_log", "go_back_in_log(confirm=true)"),
                ),
                (
                    "take up an earlier state of one part of the model, and come back to the present one",
                    ("get_log_tree", "get_log_point", "go_to_log_point", "go_to_log_point(confirm=true)"),
                ),
                (
                    "clean an imported model: annuity rate and placeholder bounds",
                    (
                        "check_model",
                        "fill_discount_rate",
                        "fill_discount_rate(confirm=true)",
                        "clean_placeholder_bounds",
                        "clean_placeholder_bounds(confirm=true)",
                    ),
                ),
            ),
        ),
        Area(
            "composites",
            "Plants and composite builders (CCGT, OCGT, BESS, co-firing, conversions)",
            "Add one plant as a unit (CCGT / OCGT with part-load and start costs, gas + H2 co-firing, BESS battery, hydro cascade) or a "
            "sector-coupling conversion, list and edit the plants in the model, place a composite on several buses, "
            "read plant-level results.",
            ("list_plants", "list_plant_types", "add_plant", "place_composite", "get_plant_results"),
            "plant ccgt ocgt gas turbine combined cycle bess battery hydro cascade dam river reservoir cofiring co-firing conversion heat pump boiler chp "
            "composite template place copy paste detach sync power station",
            (
                (
                    "add a CCGT on bus X and solve",
                    (
                        "list_plant_types",
                        "add_plant",
                        "add_plant(confirm=true)",
                        "submit_solve",
                        "get_plant_results",
                    ),
                ),
                (
                    "see which plants exist and change one",
                    (
                        "list_plants",
                        "edit_plant",
                        "edit_plant(confirm=true)",
                        "get_plant_results",
                    ),
                ),
                (
                    "add a simple conversion link (heat pump, boiler, CHP)",
                    (
                        "list_conversions",
                        "add_conversion",
                        "add_conversion(confirm=true)",
                    ),
                ),
                (
                    "put a composite on several buses, or keep it as a template",
                    (
                        "list_composite_templates",
                        "save_composite_template",
                        "save_composite_template(confirm=true)",
                        "place_composite",
                        "place_composite(confirm=true)",
                    ),
                ),
                (
                    "detach a composite into plain rows, or re-sync edited sheet rows",
                    (
                        "detach_composite",
                        "detach_composite(confirm=true)",
                        "sync_composites",
                        "sync_composites(confirm=true)",
                    ),
                ),
            ),
        ),
        Area(
            "p2x",
            "Power-to-X (hydrogen, ammonia, methanol, e-fuel)",
            "Preview and build of an electrolyser / storage / synthesis chain, RFNBO settings and pre-solve checks, "
            "LCOH / LCOA / LCOM results of a stored run.",
            ("get_p2x_chain_defaults", "preview_p2x_chain", "build_p2x_chain", "get_p2x_results"),
            "p2x power-to-x hydrogen h2 electrolyser electrolysis ammonia methanol e-fuel lcoh lcoa lcom rfnbo additionality "
            "temporal matching hourly monthly production cost renewable fuel",
            (
                (
                    "hydrogen production cost (LCOH)",
                    (
                        "get_p2x_chain_defaults",
                        "preview_p2x_chain",
                        "build_p2x_chain(confirm=true)",
                        "submit_solve",
                        "get_p2x_results",
                    ),
                ),
                (
                    "RFNBO-compliant hydrogen",
                    (
                        "get_rfnbo_config",
                        "set_rfnbo_config",
                        "check_rfnbo",
                        "build_p2x_chain(confirm=true)",
                        "submit_solve(confirm=true)",
                        "get_p2x_results",
                    ),
                ),
            ),
        ),
        Area(
            "time_ops",
            "Time units and operations",
            "Ramp rates, minimum up/down time and start-up times stated in hours or minutes; snapshot step and "
            "weightings; maintenance; the plans (chain paths) a rolling run follows for yearly limits and storage.",
            ("get_time_units", "set_time_units", "retarget_snapshots"),
            "ramp ramping unit commitment min up down time hours minutes snapshot step resolution weightings "
            "maintenance outage rolling horizon chain path plan follow target hard price band yearly limit storage level "
            "annual reservoir control panel switch toggle on off disable constraint filter carrier "
            "start-up shutdown",
            (
                (
                    "state a ramp limit in per-minute or hours",
                    ("get_time_units", "set_time_units", "preview_time_units"),
                ),
                (
                    "switch ramp limits off for coal and gas without deleting the values",
                    ("get_control_switches", "get_column_values", "set_control_switches", "submit_solve(confirm=true)"),
                ),
                (
                    "change the time step to 3 hours",
                    (
                        "retarget_snapshots",
                        "set_weightings_from_spacing",
                        "validate_model",
                    ),
                ),
                (
                    "choose capacities on coarse steps, check them in rolling windows, then keep them",
                    ("set_chain_settings", "preview_chain", "submit_chain(confirm=true)", "get_chain_run", "apply_chain_capacities(confirm=true)"),
                ),
                (
                    "give planned maintenance fixed dates within crew limits",
                    ("set_maintenance", "set_maintenance_schedule(confirm=true)", "get_maintenance_plan", "place_maintenance(confirm=true)"),
                ),
                (
                    "plan the year coarsely and run it in rolling windows in one go (MT to ST)",
                    ("get_chain_definition", "set_chain_definition(template)", "preview_chain", "submit_chain(confirm=true)", "get_chain_run", "rerun_chain_st(confirm=true)"),
                ),
                (
                    "make the plans with MT, look at them, then run the windows",
                    ("set_chain_settings", "build_chain_paths(confirm=true)", "apply_chain_paths(confirm=true)", "set_run_settings", "submit_solve(confirm=true)"),
                ),
                (
                    "make a rolling run follow a yearly plan (method, band, prices)",
                    ("get_chain_paths", "set_chain_path", "set_chain_settings", "submit_solve(confirm=true)", "get_analytics"),
                ),
                (
                    "schedule maintenance",
                    ("set_maintenance", "set_maintenance(confirm=true)", "get_study_result"),
                ),
            ),
        ),
        Area(
            "transforms",
            "Transforms (cluster, slice, merge, sample, reshape)",
            "Reduce or reshape the working model: spatial clustering, temporal clustering, window/bus slice, merge another "
            "model, test-run sampling, demand forecast, series scaling, derive a year from the master.",
            ("cluster_network", "temporal_cluster", "slice_model", "sample_workbook"),
            "cluster reduce aggregate slice window merge sample representative days forecast demand growth ev "
            "scale series master derive shrink",
            (
                (
                    "make the model small for a quick test",
                    (
                        "cluster_network",
                        "cluster_network(confirm=true)",
                        "slice_model",
                        "validate_model",
                    ),
                ),
                (
                    "project demand to 2040",
                    ("forecast_demand", "forecast_demand(confirm=true)", "check_model"),
                ),
            ),
        ),
        Area(
            "fuel_costs",
            "Fuel prices, fuel contracts and variable O&M",
            "Fuel prices per carrier (a constant or a series, in MWh_thermal or the fuel's native unit), variable O&M, per-scenario fuel "
            "prices for stochastic runs: marginal cost = fuel / efficiency + VOM. Fuel contracts with a yearly quantity and take-or-pay. "
            "Read the inputs, preview the resulting costs.",
            ("get_fuel_inputs", "set_fuel_price", "set_fuel_contracts", "set_vom", "get_fuel_costs"),
            "fuel price gas coal oil biomass uranium mmbtu tonne thermal vom variable o&m marginal cost heat rate efficiency "
            "scenario high low smp contract take-or-pay lng supply obligation contract quantity operating cost time series",
            (
                (
                    "gas price series and VOM",
                    (
                        "get_fuel_inputs",
                        "set_fuel_price",
                        "set_vom",
                        "get_fuel_costs",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
                (
                    "a gas contract with take-or-pay",
                    (
                        "set_fuel_price",
                        "get_fuel_contracts",
                        "set_fuel_contracts(confirm=true)",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
                (
                    "high and low gas price scenarios",
                    (
                        "set_fuel_price_scenario",
                        "get_fuel_costs",
                        "describe_run_options",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
                (
                    "gas price and carbon price together",
                    (
                        "set_fuel_price",
                        "set_carbon_price",
                        "get_fuel_costs",
                        "submit_scenario(confirm=true)",
                        "compare_runs",
                    ),
                ),
            ),
        ),
        Area(
            "procurement",
            "Procurement (site of a buyer: offers, tariff, own equipment)",
            "What a buyer of electricity should sign: a site with its load, offers made to it, its retail tariff, own solar or battery on the site bus, its heat and gas, renewable targets with certificates, and programs that pay its equipment. "
            "A run of the site gives the cheapest purchase plan and the bill by line, the cost of the contracts in many scenarios (risk, CVaR, hedging mix), and a table of stored cases side by side. A buyer large enough to change the price is solved in turns with the grid model. Each part is there when it has rows.",
            ("get_procurement", "make_procurement_site", "add_procurement_heat", "set_procurement_rows", "compare_procurement_cases", "set_procurement_loop"),
            "buyer factory data centre site supply contract offer ppa index floor cap collar cfd retail tariff time of use bill purchase plan behind the meter "
            "self consumption export price take-or-pay procurement renewable target 24/7 certificate heat pump boiler gas demand response program virtual power plant hedge hedging portfolio cvar risk scenario swap forward compare cases large buyer price loop market power grid",
            (
                (
                    "hedge power procurement: how far the cost can move and which mix lowers that",
                    (
                        "set_procurement_rows(sheet=RAGNAROK_BuyRisk, confirm=true)",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                        "compare_procurement_cases",
                        "get_report(perspective=procurement)",
                    ),
                ),
                (
                    "a buyer so large that its draw changes the market price",
                    (
                        "set_procurement_rows(confirm=true)",
                        "set_procurement_loop(confirm=true)",
                        "run_flow(confirm=true)",
                        "get_procurement_loop",
                    ),
                ),
                (
                    "which offers should a factory sign",
                    (
                        "make_procurement_site(confirm=true)",
                        "set_procurement_rows(confirm=true)",
                        "get_procurement(check=true)",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
                (
                    "solar and a battery behind the meter against a tariff",
                    (
                        "make_procurement_site(confirm=true)",
                        "add_generator",
                        "add_plant(confirm=true)",
                        "set_procurement_rows(confirm=true)",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
            ),
        ),
        Area(
            "policy",
            "Policy (carbon, pollutants, budgets, constraints, demand response, EV fleets)",
            "Carbon price (flat or schedule), SOx / NOx / dust factors, prices, limits and abatement, annual energy/emission budgets, custom constraint DSL, carrier growth limits, "
            "demand response, EV fleets with smart charging and V2G; RFNBO is under p2x, fuel prices under fuel_costs.",
            (
                "set_carbon_price",
                "set_pollutants",
                "set_annual_budget",
                "set_custom_dsl",
                "apply_demand_response",
            ),
            "carbon price co2 sox nox dust pollutant emission factor abatement scrubber emission cap budget constraint dsl demand response shiftable load growth limit electric vehicle ev v2g smart charging flexible demand data centre deadline curtail "
            "air pollution sulphur nitrogen oxide limit",
            (
                (
                    "price carbon and compare",
                    (
                        "set_carbon_price",
                        "set_carbon_price(confirm=true)",
                        "submit_scenario",
                        "compare_runs",
                    ),
                ),
                (
                    "price or cap SOx, NOx or dust and read the shadow price",
                    ("get_pollutants", "set_pollutants(confirm=true)", "submit_solve(confirm=true)", "get_study_result"),
                ),
                (
                    "cap a carrier's annual energy and see whether it bound",
                    (
                        "get_annual_budgets",
                        "set_annual_budget",
                        "apply_annual_budgets",
                        "submit_solve(confirm=true)",
                        "get_annual_budgets",
                    ),
                ),
                (
                    "add a CO2 cap or a generation limit as a constraint",
                    ("set_custom_dsl", "set_custom_dsl(confirm=true)", "submit_solve"),
                ),
                (
                    "let demand shift in time",
                    ("get_demand_response", "apply_demand_response", "apply_demand_response(confirm=true)", "get_study_result"),
                ),
                (
                    "let part of a load be reduced at a cost, or run work by a deadline",
                    ("list_flex_demand", "set_flex_demand", "preview_flex_demand", "submit_solve(confirm=true)", "get_study_result"),
                ),
                (
                    "add an EV fleet with smart charging and V2G",
                    ("get_ev_fleets", "apply_ev_fleets", "apply_ev_fleets(confirm=true)", "submit_solve(confirm=true)", "get_study_result"),
                ),
            ),
        ),
        Area(
            "run",
            "Run and solve",
            "Queue solves (deterministic, stochastic, pathway, rolling and the other modes), watch and cancel them, saved scenarios, "
            "run options and solver reference, stored-run housekeeping.",
            ("submit_solve", "get_queue", "describe_run_options", "submit_scenario"),
            "solve run optimise queue scenario solver options linear programming mip dispatch capacity expansion "
            "pathway multi-period stochastic rolling horizon sclopf mga lp run settings window carbon price discount load shedding "
            "period budget monthly limit execute optimisation constraint",
            (
                (
                    "set how the project runs (window, rolling, carbon price, solver)",
                    ("get_run_settings", "set_run_settings", "set_run_settings(confirm=true)", "submit_solve"),
                ),
                (
                    "choose what a run solves and see why something cannot run",
                    ("list_run_choices", "submit_solve", "submit_solve(confirm=true)", "get_queue"),
                ),
                (
                    "solve the working model and read the cost",
                    (
                        "validate_model",
                        "submit_solve",
                        "submit_solve(confirm=true)",
                        "get_queue",
                        "get_kpis",
                    ),
                ),
                (
                    "run saved scenarios as a batch",
                    (
                        "list_scenarios",
                        "submit_scenarios",
                        "submit_scenarios(confirm=true)",
                        "compare_runs",
                    ),
                ),
                (
                    "stochastic scenarios with an expected cost",
                    (
                        "describe_run_options(key=options.stochasticConfig)",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
                (
                    "multi-period capacity expansion (pathway)",
                    (
                        "describe_run_options(key=options.pathwayConfig)",
                        "submit_solve(confirm=true)",
                        "get_period_results",
                    ),
                ),
                (
                    "rolling-horizon dispatch",
                    (
                        "make_noncyclic_for_rolling",
                        "describe_run_options(key=options.rollingConfig)",
                        "submit_solve(confirm=true)",
                        "get_kpis",
                    ),
                ),
                (
                    "compare several variants of one module, such as PPA prices in procurement, without a change of the project (cases in Flow, experimental)",
                    (
                        "list_flow_modules",
                        "add_flow_module(module=market/procurement)",
                        "add_flow_case",
                        "change_flow_case",
                        "compare_flow_cases",
                        "run_flow(confirm=true)",
                        "compare_procurement_cases",
                    ),
                ),
                (
                    "build, branch, run and export a multi-stage project Flow (experimental)",
                    (
                        "get_flow",
                        "save_flow",
                        "plan_flow",
                        "run_flow(confirm=true)",
                        "export_flow",
                    ),
                ),
            ),
        ),
        Area(
            "results",
            "Results and analytics",
            "Read stored runs: KPIs, carrier mix, prices, cost, emissions, dispatch series, weighted per-asset totals, PyPSA statistics, "
            "comparison, reports.",
            ("list_runs", "get_kpis", "get_analytics", "get_report"),
            "results kpi cost emissions price dispatch generation capacity factor mix compare runs report statistics "
            "totals asset company pathway period",
            (
                (
                    "explain a run",
                    ("list_runs", "get_kpis", "get_analytics", "get_report"),
                ),
                (
                    "compare two runs",
                    ("list_runs", "compare_runs", "compare_run_statistics"),
                ),
                (
                    "who produced what, and at what cost",
                    ("get_run_totals", "get_asset_details", "compare_companies"),
                ),
            ),
        ),
        Area(
            "studies",
            "Reliability, market and company studies",
            "Studies that ride a normal solve as options: adequacy (LOLE / EENS), reserves, outage Monte Carlo, ELCC, LMP decomposition, "
            "price formation, merchant revenue, bid strategy, PPA, ESS, company finance, stochastic, near-optimal; value of flexible demand; finance of candidate projects and policies; one day of the market simulation. "
            "Auction clearing with block offers, zones, reserve and settlement.",
            ("describe_studies", "get_study_result", "describe_analytics", "value_flexible_demand", "set_auction_inputs"),
            "study adequacy reliability lole eens reserve outage monte carlo elcc lmp congestion price formation merchant bid ppa "
            "ess asset swap company finance npv irr stochastic mga near-optimal auction clearing block bid zone settlement make-whole reserve offer "
            "project finance wacc needed price subsidy guarantee interest support policy comparison "
            "supply market research analysis",
            (
                (
                    "run an adequacy and reserve study",
                    (
                        "describe_studies",
                        "describe_run_options",
                        "submit_solve",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                    ),
                ),
                (
                    "merchant revenue or PPA value of one owner",
                    (
                        "describe_studies(study=merchant)",
                        "submit_solve(confirm=true)",
                        "get_study_result",
                        "compare_companies",
                    ),
                ),
                (
                    "what sets the price (price formation, LMP components)",
                    (
                        "submit_solve(confirm=true)",
                        "get_study_result(study=price-formation)",
                        "get_study_result(study=lmp-decomposition)",
                    ),
                ),
                (
                    "storage business case",
                    ("describe_studies(study=ess)", "submit_solve(confirm=true)", "get_study_result(study=ess)"),
                ),
                (
                    "how a policy changes WACC and needed price of a project",
                    ("list_policy_sets", "get_project_finance", "compare_project_policies", "get_finance_formulas"),
                ),
                (
                    "one day of the market: price, dispatch with and without the grid, cost of must-run rules",
                    ("list_market_rules", "set_market_rule", "try_market_day", "try_market_day(compare_rules=true)"),
                ),
                (
                    "the price that investments can expect from costs and market rules, without a daily market",
                    ("get_sheet_page(sheet=RAGNAROK_SimOutlookDays)", "edit_sheet(sheet=RAGNAROK_SimOutlookDays)", "get_price_outlook", "get_project_finance"),
                ),
                (
                    "what a policy set changes in a whole market run",
                    ("list_policy_sets", "start_market_run(settings={policies: [..]})", "start_market_run(confirm=true)", "list_market_runs", "compare_market_runs"),
                ),
                (
                    "what an optimiser would build in the place of the actors, and what foresight and the actors cost",
                    ("get_sheet_page(sheet=RAGNAROK_SimBaseline)", "decide_market_baseline(way=yearly)", "decide_market_baseline(way=whole)", "compare_market_ways"),
                ),
                (
                    "value of flexible demand",
                    ("set_run_settings(flexDemandFixed=true)", "submit_solve(confirm=true)", "set_run_settings(flexDemandFixed=false)", "submit_solve(confirm=true)", "value_flexible_demand"),
                ),
                (
                    "clear a day-ahead auction with block offers, zones and reserve",
                    (
                        "get_auction_inputs",
                        "set_auction_inputs(confirm=true)",
                        "set_run_settings(confirm=true)",
                        "submit_solve(confirm=true)",
                        "get_study_result(study=market-simulation)",
                    ),
                ),
            ),
        ),
        Area(
            "market",
            "Market simulation (companies decide by year, month and day)",
            "Each company decides on its own plants and demand, dispatch and prices follow, and every payment is booked: choose the rules, check the inputs, "
            "run, stop and continue, read decisions with reasons, prices, payments and statements; the offers of a day as a game between companies.",
            (
                "list_market_rules",
                "list_company_rules",
                "list_policy_sets",
                "list_market_contracts",
                "check_market_inputs",
                "start_market_run",
                "get_market_run",
                "get_market_statement",
            ),
            "market simulation actor agent company decision reason clock year month day settlement ledger statement cash debt cfd ppa "
            "tariff data centre move demand stop continue stage stages lt pasa mt st only investments off optimise optimize least cost mix simulate order loop once interval quarter look ahead resolution hours representative year sequence game nash equilibrium markup offer strategic market power strategy rule choose earnings contract "
            "policy set instrument subsidy guarantee interest support carbon price switch on off copy scenario loan capacity limit total bus region grid connection room left "
            "contract ppa partner price range take-or-pay minimum supply grid charge on-site rps obligation certificate rec penalty direct purchase match find "
            "grid finance line loan grant debt limit transmission cost-reflective tariff deficit refund rebate lump sum investment funding dividend",
            (
                (
                    "choose the rules of the market and what each company decides by",
                    ("list_market_rules", "set_market_rule", "list_company_rules", "set_company_rule", "set_company_rule_values", "check_market_inputs"),
                ),
                (
                    "let companies choose among policies with yearly limits, and see who got what",
                    ("list_policy_sets", "set_policy_rules", "set_policy_pair", "set_policy_limit", "list_policy_options", "check_market_inputs", "start_market_run", "get_policy_results"),
                ),
                (
                    "make a policy set, copy it with more in it, and compare the two",
                    ("list_policy_sets", "set_policy_values", "change_policy_set(action=copy)", "set_policy_values", "switch_policy_instrument", "list_policy_sets", "compare_project_policies",
                     "set_market_settings"),
                ),
                (
                    "limit how much capacity may stand at a bus, in a region or of a technology, and see the room left",
                    ("get_capacity_limits", "set_capacity_limit", "get_capacity_limits", "check_market_inputs"),
                ),
                (
                    "find who would sign a PPA with whom, at which price, and add the contracts",
                    ("list_market_contracts", "set_market_contract(sheet=offers)", "set_market_rule(name=ppa_price_rule)", "find_ppa_partners", "add_ppa_contracts"),
                ),
                (
                    "state a renewable obligation (RPS) with its certificates",
                    ("list_market_contracts", "set_market_contract(sheet=obligations)", "set_market_contract(sheet=certificates)", "set_market_rule(name=certificate_price_rule)", "check_market_inputs"),
                ),
                (
                    "finance the grid, let the tariff follow cost and hand incomes back",
                    ("list_market_tariffs", "set_market_tariff(sheet=lines)", "set_market_rule(name=line_rule)", "set_market_tariff(sheet=grid_finance)", "set_policy_values(instrument=grid_grant_share)", "set_market_tariff(sheet=tariff_rules)", "set_market_tariff(sheet=refunds)",
                     "check_market_inputs"),
                ),
                (
                    "simulate how companies decide",
                    ("get_market_settings", "set_market_settings", "check_market_inputs", "start_market_run", "start_market_run(confirm=true)", "get_market_run"),
                ),
                (
                    "run only some stages of the simulation, such as the investments alone",
                    ("set_market_settings(settings={stages:{PASA:off,MT:off,ST:off}})", "check_market_inputs", "start_market_run(confirm=true)", "get_market_run",
                     "get_market_table(table=project_finance)", "get_market_table(table=fleet)", "get_market_table(table=loans)"),
                ),
                (
                    "decide investments every five years and run one year for them, months by quarter, days in steps of 4 hours",
                    ("set_market_settings(settings={timing:{LT:{every:5},MT:{every:3},ST:{hours:4}},years:[{year:1,standsFor:5}]})", "check_market_inputs",
                     "start_market_run(confirm=true)", "get_market_run"),
                ),
                (
                    "decide all investments first and then run the days with them",
                    ("set_market_settings(settings={order:once})", "check_market_inputs", "start_market_run(confirm=true)", "get_market_run"),
                ),
                (
                    "why did a company do that and what did it earn",
                    ("list_market_runs", "get_market_table(table=decisions)", "get_market_statement", "get_market_ledger"),
                ),
                (
                    "stop a long run and go on later",
                    ("stop_market_run", "continue_market_run", "get_market_run"),
                ),
                (
                    "which offers of the companies are an equilibrium on a day",
                    ("list_company_rules(decision=offer)", "set_company_rule_values", "set_market_game_settings", "check_market_game", "start_market_game", "start_market_game(confirm=true)", "get_market_game"),
                ),
            ),
        ),
        Area(
            "physical_risk",
            "Physical climate risk",
            "A separate subsystem (own session id): seed a portfolio from the model, set perils/climate/horizon, run, "
            "read damage, transition and finance results.",
            ("physical_risk_seed", "physical_risk_run", "physical_risk_report"),
            "physical risk climate flood heat wave wildfire peril ngfs rcp ssp damage transition premium heatwave",
            (
                (
                    "climate damage for the current model",
                    (
                        "physical_risk_seed",
                        "physical_risk_set_scenario",
                        "physical_risk_run",
                        "physical_risk_report",
                    ),
                ),
            ),
        ),
        Area(
            "siting",
            "Siting and screening",
            "Add a renewable potential from a file (points or areas with MW, or a raster) as plants: share it among the buses, cut it into plants, for expansion, as existing plants or for the market simulation. "
            "Screen sites on their history: correlation, portfolio diversification.",
            ("upload_siting_potential", "set_siting_plan", "apply_siting_potential", "upload_siting_dataset", "siting_portfolio_metrics"),
            "siting site screening solar wind capacity factor correlation complementarity portfolio diversification "
            "location renewable potential shapefile geojson geopackage kml raster geotiff netcdf area nearest bus region attach plants",
            (
                (
                    "add a renewable potential from a file as plants",
                    (
                        "upload_siting_potential(confirm=true)",
                        "get_siting_potential",
                        "set_siting_plan",
                        "preview_siting_potential",
                        "apply_siting_potential(confirm=true)",
                    ),
                ),
                (
                    "add a renewable potential from a raster, best cells first",
                    (
                        "upload_siting_potential(confirm=true)",
                        "add_siting_files(confirm=true)",
                        "set_siting_plan",
                        "apply_siting_potential(confirm=true)",
                    ),
                ),
                (
                    "pick complementary wind and solar sites",
                    (
                        "validate_siting_dataset",
                        "upload_siting_dataset",
                        "siting_correlation",
                        "siting_optimise_portfolio",
                        "promote_siting_sites",
                        "set_siting_plan",
                        "apply_siting_potential(confirm=true)",
                    ),
                ),
            ),
        ),
        Area(
            "plugins",
            "Plugins and tab modules",
            "Backend plugins (analysis, contribute, transform, action hooks, uploaded data files) and third-party tab modules: "
            "list, install, run, remove.",
            ("list_plugins", "get_plugin", "run_plugin_analysis", "list_tab_modules"),
            "plugin tab module install uninstall upload analysis contribute transform action hook extension add-on",
            (
                (
                    "run a plugin analysis on a run",
                    ("list_plugins", "get_plugin", "run_plugin_analysis"),
                ),
                (
                    "install a plugin and use it",
                    (
                        "install_plugin",
                        "install_plugin(confirm=true)",
                        "get_plugin",
                        "run_plugin_action(confirm=true)",
                    ),
                ),
                (
                    "install a third-party tab module",
                    (
                        "install_tab_module",
                        "install_tab_module(confirm=true)",
                        "set_tab_module_enabled",
                        "list_tab_modules",
                    ),
                ),
            ),
        ),
        Area(
            "session",
            "Session, journal, server",
            "Undo and journal of edits, revert, clear the session, the project's app settings (run controls, "
            "plugin settings), server health and log, reload the schema, and tool_catalogue (this routing).",
            ("tool_catalogue", "get_journal", "undo_journal_entry", "get_server_info"),
            "undo journal revert history session clear server log health version catalogue routing settings app state "
            "preferences currency solver threads status enable",
            (
                (
                    "undo a bad edit",
                    (
                        "get_journal",
                        "get_journal_diff",
                        "undo_journal_entry",
                        "undo_journal_entry(confirm=true)",
                    ),
                ),
                (
                    "read or change the app settings the project carries",
                    ("get_app_state", "set_app_state", "set_app_state(confirm=true)"),
                ),
                (
                    "is the server healthy and which build is it",
                    ("get_server_info", "get_server_log"),
                ),
            ),
        ),
    )
}

# Recipes quoted in the server instructions (area id, index into that area's recipes). Order = display order.
_INSTRUCTION_RECIPES: tuple[tuple[str, int], ...] = (
    ("data", 1),
    ("composites", 0),
    ("p2x", 0),
    ("fuel_costs", 0),
    ("build", 0),
    ("time_ops", 0),
    ("transforms", 0),
    ("run", 0),
    ("run", 2),
    ("results", 0),
    ("studies", 0),
    ("policy", 0),
    ("physical_risk", 0),
)

TOOL_AREA: dict[str, str] = {}


#: Every sheet of the project workbook that is Ragnarok's own: what it holds, and the tools that read or write it. A sheet with
#: ``edit_sheet`` alone has no tool of its own; its columns are in docs/project-file.md. A test keeps the list complete.
SHEETS: dict[str, tuple[str, tuple[str, ...]]] = {
    "RAGNAROK_RunSettings": ("how the project runs, a row per setting", ("get_run_settings", "set_run_settings")),
    "RAGNAROK_Assumptions": ("universal project assumptions (key, value, unit, category, status, source, notes) bound by Flow", ("get_assumptions", "set_assumptions", "get_sheet_page", "edit_sheet", "get_flow")),
    "RAGNAROK_Scenarios": ("saved scenarios", ("list_scenarios", "save_scenario", "delete_scenario")),
    "RAGNAROK_CustomDSL": ("custom constraints as text", ("list_scenarios", "set_custom_dsl")),
    "RAGNAROK_CarbonSchedules": ("carbon price schedules by year", ("list_scenarios", "set_carbon_schedule", "delete_carbon_schedule")),
    "RAGNAROK_PeriodBudgets": ("energy, CO2 or discharge limits over a month, a year or a range", ("get_sheet_page", "edit_sheet")),
    "RAGNAROK_AnnualBudgets": ("yearly budgets of generators and global constraints", ("get_annual_budgets", "set_annual_budget")),
    "RAGNAROK_CarrierOutputCap": ("highest hourly output of a group of generators (MW)", ("get_sheet_page", "edit_sheet")),
    "RAGNAROK_CarrierOutputFloor": ("lowest hourly output of a group of generators (MW)", ("get_sheet_page", "edit_sheet")),
    "RAGNAROK_Pollutants": ("air pollutants: price and yearly limit", ("get_pollutants", "set_pollutants")),
    "RAGNAROK_EmissionFactors": ("emission of each pollutant per MWh of fuel or electricity", ("get_pollutants", "set_pollutants")),
    "RAGNAROK_Abatement": ("cleaning equipment: removal, cost, loss", ("get_pollutants", "set_pollutants")),
    "RAGNAROK_FuelPrices": ("fuel price series", ("get_fuel_inputs", "set_fuel_price")),
    "RAGNAROK_FuelPriceScenarios": ("fuel price scenarios", ("get_fuel_inputs", "set_fuel_price_scenario")),
    "RAGNAROK_VariableOM": ("variable O&M per generator or carrier", ("get_fuel_inputs", "set_vom")),
    "RAGNAROK_FuelContracts": ("fuel contracts: price, quantity, take-or-pay", ("get_fuel_contracts", "set_fuel_contracts")),
    "RAGNAROK_BuySites": ("procurement: the sites of a buyer, their buses and market price", ("get_procurement", "make_procurement_site", "set_procurement_rows")),
    "RAGNAROK_BuyOffers": ("procurement: offers made to the buyer", ("get_procurement", "set_procurement_rows")),
    "RAGNAROK_BuyTariffs": ("procurement: lines of the retail tariff", ("get_procurement", "set_procurement_rows")),
    "RAGNAROK_BuyTargets": ("procurement: renewable targets of a site", ("get_procurement", "set_procurement_rows")),
    "RAGNAROK_BuyPrograms": ("procurement: programs that pay own equipment", ("get_procurement", "set_procurement_rows")),
    "RAGNAROK_BuyRisk": ("procurement: risk: scenarios to draw, CVaR level, weight of risk", ("get_procurement", "set_procurement_rows")),
    "RAGNAROK_BuyScenarios": ("procurement: scenarios the user states", ("get_procurement", "set_procurement_rows")),
    "RAGNAROK_BuySeries": ("procurement: hourly prices and profiles", ("get_procurement", "set_procurement_series")),
    "RAGNAROK_FlexDemand": ("flexible demand: reduce, shift, move between sites", ("list_flex_demand", "set_flex_demand", "remove_flex_demand")),
    "RAGNAROK_FlexDemandMin": ("lowest power of a flexible demand by hour (MW)", ("get_sheet_page", "edit_sheet", "list_flex_demand")),
    "RAGNAROK_FlexDemandMax": ("highest power of a flexible demand by hour (MW)", ("get_sheet_page", "edit_sheet", "list_flex_demand")),
    "RAGNAROK_ForecastLoad": ("day-ahead forecast of load (MW)", ("get_sheet_page", "edit_sheet", "set_run_settings")),
    "RAGNAROK_ForecastAvailability": ("day-ahead forecast of wind and solar (share of capacity)", ("get_sheet_page", "edit_sheet", "set_run_settings")),
    "RAGNAROK_AuctionOffers": ("auction: hourly offers", ("get_auction_inputs", "set_auction_inputs")),
    "RAGNAROK_AuctionBlocks": ("auction: block offers", ("get_auction_inputs", "set_auction_inputs")),
    "RAGNAROK_AuctionLimits": ("auction: limits between zones", ("get_auction_inputs", "set_auction_inputs")),
    "RAGNAROK_AuctionReserves": ("auction: reserve offers", ("get_auction_inputs", "set_auction_inputs")),
    "RAGNAROK_InflowScenarios": ("inflows the medium-term stage is solved for", ("get_inflow_scenarios", "set_inflow_scenarios")),
    "RAGNAROK_InflowSeries": ("inflow series of those scenarios", ("get_sheet_page", "edit_sheet", "get_inflow_scenarios")),
    "RAGNAROK_WaterCuts": ("future cost of stored water found by SDDP", ("get_water_values", "apply_chain_paths", "get_sheet_page")),
    "RAGNAROK_ChainPaths": ("plans a rolling run follows", ("get_chain_paths", "set_chain_path", "apply_chain_paths", "delete_chain_path")),
    "RAGNAROK_MaintenanceSchedule": ("planned outages on fixed dates", ("get_maintenance_plan", "set_maintenance_schedule", "place_maintenance")),
    "RAGNAROK_MaintenanceRules": ("limits for placing maintenance", ("get_maintenance_plan", "set_maintenance_schedule")),
    "RAGNAROK_OutageSamples": ("forced outages a chain draws; written into the run, not the project", ("get_run_model_sheet", "get_chain_run")),
    "RAGNAROK_Log": ("the log: bulk operations that act on the model, one row each", ("get_function_log", "remove_log_entry", "go_back_in_log", "take_back_typed_value")),
    "RAGNAROK_LogCells": ("the cells of each entry of the log, with its amount", ("get_function_log",)),
    "RAGNAROK_LogOriginals": ("the first original values, and what was typed over them", ("get_function_log", "go_back_in_log", "take_back_typed_value")),
    "RAGNAROK_LogSeries": ("the first original time series, one column <sheet>:<asset>", ("get_function_log", "go_back_in_log", "take_back_typed_value")),
    "RAGNAROK_LogRows": ("the snapshots an entry took away, which come back with it", ("get_function_log", "remove_log_entry", "go_back_in_log")),
    "RAGNAROK_LogTree": ("the points of the log, one row per state of a part", ("get_log_tree", "get_log_point", "go_to_log_point")),
    "RAGNAROK_LogBranches": ("the branches of the log and the present point of each part", ("get_log_tree", "go_to_log_point", "name_log_branch")),
    "RAGNAROK_LogChanges": ("what each point of the log did, compressed", ("get_log_point",)),
    "RAGNAROK_TimeUnits": ("time units of ramp limits and up / down times", ("get_time_units", "set_time_units")),
    "RAGNAROK_Composites": ("plants placed as one unit", ("list_plants", "place_composite", "edit_plant", "remove_plant")),
    "RAGNAROK_CompositeTemplates": ("saved plant templates", ("list_composite_templates", "save_composite_template", "delete_composite_template")),
    "RAGNAROK_PLANTS": ("plants of older projects, read as composites", ("list_plants", "edit_plant")),
    "RAGNAROK_StartCosts": ("warm and cold start costs of a plant", ("add_plant", "edit_plant")),
    "RAGNAROK_P2X": ("power-to-X chains and the RFNBO rule", ("build_p2x_chain", "get_p2x_results", "set_rfnbo_config")),
    "RAGNAROK_Pathway": ("pathway set-up of a stored run", ("get_run_settings", "set_run_settings")),
    "RAGNAROK_PathwayPeriods": ("its investment periods", ("get_run_settings", "set_run_settings")),
    "RAGNAROK_Rolling": ("rolling set-up of a stored run", ("get_run_settings", "set_run_settings")),
    "RAGNAROK_SitingPotential": ("what Siting added from a potential: one row for each plant, project and limit", ("list_siting_potentials", "remove_siting_plants")),
    "RAGNAROK_SimActors": ("market simulation: who decides, and its type", ("get_sheet_page", "edit_sheet", "get_project_finance", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimProjects": ("market simulation: candidate projects with their own costs", ("get_sheet_page", "edit_sheet", "get_project_finance", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimRules": ("market simulation: which rule decides what", ("list_company_rules", "set_company_rule", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimRuleValues": ("market simulation: values of those rules", ("list_company_rules", "set_company_rule_values", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimSites": ("market simulation: sites of a company, with bus and limits", ("get_sheet_page", "edit_sheet", "decide_market_baseline", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimDemands": ("market simulation: demands of a site, by use", ("get_sheet_page", "edit_sheet", "decide_market_baseline", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimShapes": ("market simulation: their shapes over time", ("get_sheet_page", "edit_sheet", "decide_market_baseline", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimFinance": ("market simulation: loan, tax and return of equity", ("get_sheet_page", "edit_sheet", "get_project_finance", "get_finance_formulas", "check_market_inputs")),
    "RAGNAROK_SimContracts": ("market simulation: tariffs, PPAs, CfDs, capacity contracts", ("list_market_contracts", "set_market_contract", "remove_market_contract", "add_ppa_contracts", "get_sheet_page", "edit_sheet", "get_project_finance", "check_market_inputs")),
    "RAGNAROK_SimTariffs": ("market simulation: prices of a supply tariff by month, weekday and hour", ("list_market_contracts", "set_market_contract", "remove_market_contract", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimPpaOffers": ("market simulation: who may sign a PPA with whom, and on which terms", ("list_market_contracts", "set_market_contract", "remove_market_contract", "find_ppa_partners", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimObligations": ("market simulation: renewable obligations (RPS) with their penalty", ("list_market_contracts", "set_market_contract", "remove_market_contract", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimCertificates": ("market simulation: which plants get certificates, by weight", ("list_market_contracts", "set_market_contract", "remove_market_contract", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimPolicies": ("market simulation: policies, a row per instrument", ("list_policy_sets", "set_policy_values", "switch_policy_instrument", "change_policy_set", "get_sheet_page", "edit_sheet", "compare_project_policies", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimPolicyRules": ("market simulation: how each policy applies, its order and how its limit is shared out", ("list_policy_sets", "set_policy_rules", "order_policies", "list_policy_options", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimPolicyPairs": ("market simulation: pairs of policies that do not go together", ("list_policy_sets", "set_policy_pair", "list_policy_options", "get_sheet_page", "edit_sheet")),
    "RAGNAROK_SimPolicyLimits": ("market simulation: yearly limits of a policy by cost, MW and MWh", ("list_policy_sets", "set_policy_limit", "get_policy_results", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimMarket": ("market simulation: rules of the market", ("list_market_rules", "set_market_rule", "get_sheet_page", "edit_sheet", "get_project_finance", "try_market_day", "check_market_inputs")),
    "RAGNAROK_SimOutlooks": ("market simulation: how a project looks at the price of its first year", ("get_sheet_page", "edit_sheet", "get_project_finance", "get_price_outlook", "check_market_inputs")),
    "RAGNAROK_SimOutlookValues": ("market simulation: stated prices and sales by year", ("get_sheet_page", "edit_sheet", "get_project_finance")),
    "RAGNAROK_SimOutlookDays": ("market simulation: days whose dispatch at cost gives LT the expected price where no simulated or stated one is there", ("get_sheet_page", "edit_sheet", "get_price_outlook", "check_market_inputs")),
    "RAGNAROK_SimBuildLimits": ("market simulation: greatest total MW by bus, region and carrier, and MW that may begin per year", ("get_capacity_limits", "set_capacity_limit", "get_sheet_page", "edit_sheet", "decide_market_baseline")),
    "RAGNAROK_SimMustRun": ("market simulation: units that must run, or may not, for reasons outside the market", ("get_sheet_page", "edit_sheet", "try_market_day")),
    "RAGNAROK_SimLines": ("market simulation: lines that may be widened, with their cost", ("list_market_tariffs", "set_market_tariff", "get_sheet_page", "edit_sheet", "decide_market_baseline")),
    "RAGNAROK_SimLinePlan": ("market simulation: stated line plan: begun in time, and the least that an optimisation widens (line_rule)", ("list_market_tariffs", "set_market_tariff", "get_sheet_page", "edit_sheet", "decide_market_baseline")),
    "RAGNAROK_SimGridFinance": ("market simulation: who finances the grid: loans and own money of the line owners", ("list_market_tariffs", "set_market_tariff", "remove_market_tariff", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimGridAssets": ("market simulation: the grid that stands: value left, years left, operation", ("list_market_tariffs", "set_market_tariff", "remove_market_tariff", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimDebtLimits": ("market simulation: the most an actor may owe", ("list_market_tariffs", "set_market_tariff", "remove_market_tariff", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimTariffRules": ("market simulation: supply tariffs that follow cost", ("list_market_tariffs", "set_market_tariff", "remove_market_tariff", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimTariffGroups": ("market simulation: groups of users that share the cost of a tariff", ("list_market_tariffs", "set_market_tariff", "remove_market_tariff", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimRefunds": ("market simulation: refunds of incomes to consumers", ("list_market_tariffs", "set_market_tariff", "remove_market_tariff", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimDemandPath": ("market simulation: use of later years and when it is known", ("get_sheet_page", "edit_sheet", "decide_market_baseline")),
    "RAGNAROK_SimBaseline": ("market simulation: settings of the two optimisations", ("get_sheet_page", "edit_sheet", "decide_market_baseline")),
    "RAGNAROK_SimBaselinePeriods": ("market simulation: representative periods of the optimisations", ("get_sheet_page", "edit_sheet", "decide_market_baseline")),
    "RAGNAROK_SimRuleDocuments": ("market simulation: the user's own decision rules, as JSON documents", ("list_company_rules", "get_sheet_page", "edit_sheet", "check_market_inputs")),
    "RAGNAROK_SimMoves": ("market simulation: where a demand may move", ("get_sheet_page", "edit_sheet", "check_market_inputs")),
}


def render_sheets() -> str:
    """Ragnarok's own workbook sheets, one line each with their tools (``tool_catalogue(area='sheets')``)."""
    gone = module_register.gone()
    lines = ["Sheets of the project workbook that are Ragnarok's own (columns: describe_project_file). A PyPSA component has its sheet by name (list_components)."]
    lines += [f"- {name}: {what} -> {', '.join(tools)}" for name, (what, tools) in SHEETS.items() if name not in gone]
    return "\n".join(lines)


def declare_areas(mapping: dict[str, str]) -> None:
    """Register ``{tool_name: area_id}``; called by each tool module next to its tools."""
    for tool, area in mapping.items():
        if area not in AREAS:
            raise ValueError(
                f"tool {tool!r}: unknown area {area!r}; valid: {', '.join(AREAS)}"
            )
        if tool in TOOL_AREA and TOOL_AREA[tool] != area:
            raise ValueError(
                f"tool {tool!r} declared in two areas: {TOOL_AREA[tool]!r} and {area!r}"
            )
        TOOL_AREA[tool] = area


# ── helpers over the live tool list (objects from FastMCP's tool manager) ───────────────────────────
def _first_sentence(text: str, limit: int = 110) -> str:
    text = " ".join((text or "").split())
    # sentence end: ". " (not after e.g / i.e / vs), " — ", or "; "
    protected = re.sub(r"\b(e\.g|i\.e|vs|etc)\.", lambda m: m.group(0).replace(".", "\x00"), text)
    m = re.search(r"(?<=[a-z0-9)\]'])\. |\s[—–]\s|; ", protected)
    s = text[: m.start() + 1] if m and m.start() > 25 else text
    s = s.rstrip(".;")
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _mode(tool: Any) -> str:
    """``R`` read-only, ``W+confirm`` writes behind confirm=true, ``W`` writes without a confirm argument."""
    ann = getattr(tool, "annotations", None)
    if ann is not None and ann.readOnlyHint:
        return "R"
    props = (getattr(tool, "parameters", None) or {}).get("properties", {})
    return "W+confirm" if "confirm" in props else "W"


def tools_by_area(tools: Iterable[Any]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {a: [] for a in AREAS}
    for t in tools:
        out.setdefault(TOOL_AREA.get(t.name, "?"), []).append(t)
    return out


def _recipe_text(recipe: Recipe) -> str:
    return f"{recipe[0]}: " + " -> ".join(recipe[1])


def render_catalogue(tools: Iterable[Any], area: str | None = None, experimental_on: bool | None = None) -> str:
    """Text of the ``tool_catalogue`` tool: the area overview, or one area's tools and recipes.

    ``experimental_on`` is the switch of the open project. While it is off the experimental tools stay listed, each marked
    ``OFF``; ``None`` (no project asked) leaves that out.
    """
    off = experimental_on is False
    groups = tools_by_area(tools)
    exp_tools = experimental_tool_names()
    if area is None:
        lines = [
            ("Ragnarok tool areas (call tool_catalogue(area=<id>) for one area's tools and recipes). "
            "R = read-only, W+confirm = writes, preview first then confirm=true, W = writes without a confirm argument, "
            "experimental = disabled until Experimental functions are enabled in Settings."
            + (" They are OFF in this project now." if off else "")),
        ]
        for a in AREAS.values():
            exp_count = sum(1 for t in groups[a.id] if t.name in exp_tools)
            exp_note = f", {exp_count} experimental{' and OFF' if off else ''}" if exp_count else ""
            lines.append(
                f"- {a.id} ({len(groups[a.id])} tools{exp_note}): {a.purpose} Start with: {', '.join(a.entry_points)}."
            )
        return "\n".join(lines)
    key = area.strip().lower().replace("-", "_").replace(" ", "_")
    if key not in AREAS:
        close = [k for k in AREAS if key and (key in k or k in key)]
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise ValueError(f'unknown area "{area}"; valid: {", ".join(AREAS)}.{hint}')
    a = AREAS[key]
    lines = [
        f"{a.id}: {a.title}. {a.purpose}",
        f"Search words: {a.keywords}",
        "Tools (mode, name: what it does):",
    ]
    for t in sorted(groups[key], key=lambda t: (t.name not in a.entry_points, t.name)):
        star = "*" if t.name in a.entry_points else " "
        mode = f"{_mode(t)}, experimental" if t.name in exp_tools else _mode(t)
        lines.append(
            f"{star} [{mode}] {t.name}: {'OFF. ' if off and t.name in exp_tools else ''}{_first_sentence(t.description or '')}"
        )
    lines.append("(* = entry point; experimental tools require Experimental functions to be on in Settings"
                 + ("; OFF = refused now, because they are off in this project)" if off else ")"))
    lines.append("Recipes:")
    lines.extend(f"- {_recipe_text(r)}" for r in a.recipes)
    return "\n".join(lines)


# ── server instructions ────────────────────────────────────────────────────────────────────────────
_INSTRUCTIONS_HEAD = (
    "Drive a PyPSA power-system model in Ragnarok: introspect the loaded model, import/build data, edit and "
    "transform sheets, solve, and read results. All tools act on one working session (RAGNAROK_SESSION_ID, default 'bifrost'). "
    "The web UI shows one session at a time, by default another one ('default'): the work here is visible live there "
    "when the UI is on the same session (Settings -> Sessions, or ?session=<id>). Read-only tools are safe to call freely. Mutating tools (imports, edits, transforms, "
    "solves) may return a PREVIEW first: re-call the same tool with confirm=true to apply. That is the "
    "human-in-the-loop guard, not an error.\n\n"
    "Finding the right tool: call tool_catalogue() for the areas, tool_catalogue(area) for that area's tools "
    "(one line each, read vs write) and ready-made recipes. Do this whenever unsure instead of guessing a name. "
    "Area entry points:\n"
)

_INSTRUCTIONS_TAIL = (
    "\n\nStudies (adequacy, reserves, outage Monte Carlo, ELCC, LMP, merchant, PPA, ESS, company finance, stochastic ...) "
    "ride the same solve as options: describe_studies lists each option key and result key, get_study_result reads one "
    "study of a stored run. RFNBO and co-firing limits are run options too (describe_run_options).\n\n"
    "Physical risk has its OWN server-minted session id; every physical_risk_* tool defaults to the seeded "
    "session. Follow the climate-damage recipe above."
)


def build_instructions() -> str:
    """The server instructions: routing map per area, the confirm convention, recipes."""
    lines = [f"- {a.title}: {', '.join(a.entry_points)}" for a in AREAS.values()]
    recipes = []
    for area_id, idx in _INSTRUCTION_RECIPES:
        recipes.append(f"- {_recipe_text(AREAS[area_id].recipes[idx])}")
    return (
        _INSTRUCTIONS_HEAD
        + "\n".join(lines)
        + "\n\nRecipes (steps marked (confirm=true) are the second call "
        "of a preview/confirm pair):\n" + "\n".join(recipes) + _INSTRUCTIONS_TAIL
    )


# ── generated documentation block ──────────────────────────────────────────────────────────────────
DOC_START = "<!-- tool-catalogue:start (generated by scripts/gen_mcp_catalogue_doc.py; do not edit by hand) -->"
DOC_END = "<!-- tool-catalogue:end -->"


def render_doc_block(tools: Iterable[Any]) -> str:
    """Markdown tables of every tool by area, derived from the registry and the live descriptions."""
    tools = list(tools)
    groups = tools_by_area(tools)
    out = [
        DOC_START,
        "",
        (f"The server has {len(tools)} tools in {len(AREAS)} areas "
        "(mode: R read-only, W+confirm preview then confirm=true, W writes without confirm)."),
        "",
        "| Area | Tools | Start with |",
        "|---|---|---|",
    ]
    for a in AREAS.values():
        out.append(
            f"| `{a.id}` | {len(groups[a.id])} | {', '.join(f'`{e}`' for e in a.entry_points)} |"
        )
    for a in AREAS.values():
        out += [
            "",
            f"**`{a.id}`** - {a.title}. {a.purpose}",
            "",
            "| Tool | Mode | What it does |",
            "|---|---|---|",
        ]
        for t in sorted(groups[a.id], key=lambda t: t.name):
            out.append(
                f"| `{t.name}` | {_mode(t)} | {_first_sentence(t.description or '', 140).replace('|', chr(92) + '|')} |"
            )
        out += ["", "Recipes:", ""] + [f"- {_recipe_text(r)}" for r in a.recipes]
    out += ["", DOC_END]
    return "\n".join(out)
