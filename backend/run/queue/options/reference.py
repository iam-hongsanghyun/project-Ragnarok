"""The run-options reference: every key a run submission carries, in one place.

``POST /api/queue`` / ``/api/validate`` take ``{sessionId, scenario,
options}``. The browser fills them from a scenario preset
(``frontend/.../run/scenarios/logic/buildRunPayload.ts``); this module documents each
key and nested field once - type, default, unit, allowed values, meaning, and the
backend reader that consumes it - and the MCP ``describe_run_options`` tool serves it.

One source of truth:

* defaults come from :mod:`backend.run.scenarios.presets` (the port of the preset defaults),
* the field tables below carry only what a default cannot say (type, unit, meaning),
* ``backend/tests/run/test_run_options_reference.py`` fails when the frontend sends a key
  (``buildRunPayload.ts``, ``App.tsx`` batch ``runLabel``, the ``app/types`` config
  interfaces) that this reference lacks, or a default drifts from ``scenarios.ts``.

Extension point: another module that adds a run option calls
:func:`register_options` with its entries (see :data:`EXTRA_OPTIONS`); no edit of the
tables below is needed. Entry shape: :class:`RunOption`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Any

from backend.app.hook_registry.table import use

sp = use("scenarios.presets")

_RESULTS = "backend/run/engine/results/__init__.py (run_pypsa)"
_NETWORK = "backend/run/engine/network/__init__.py (build_network)"


@dataclass
class RunOption:
    """One documented key. ``path`` is dotted from ``scenario.`` / ``options.``; ``[]`` marks a list item."""

    path: str
    type: str
    meaning: str
    default: Any = None
    unit: str | None = None
    allowed: list[Any] | None = None
    reader: str | None = None
    #: ``ui`` = the browser sends it; ``api`` = accepted but never sent by the UI;
    #: ``alias`` = legacy spelling still read; ``unread`` = sent but no backend code reads it.
    source: str = "ui"
    group: str = ""
    required: bool = False
    #: The range outside which the reader could not use the number as stated; a run refuses it (``required_inputs/choices.py``).
    least: float | None = None
    above: float | None = None
    most: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", False) or k == "default" or (k in ("least", "above", "most") and v is not None)}


#: path below ``options.`` -> the range of the number, where the reader has one.
_RANGES: dict[str, dict[str, float]] = {
    "snapshotStart": {"least": 0}, "snapshotEnd": {"least": 0}, "snapshotWeight": {"least": 1}, "solverThreads": {"least": 0},
    "rollingConfig.horizonSnapshots": {"least": 1}, "rollingConfig.overlapSnapshots": {"least": 0}, "rollingConfig.terminalSocPenalty": {"least": 0},
    "samplingConfig.blockSize": {"least": 1}, "samplingConfig.blockCount": {"least": 1}, "samplingConfig.gapSnapshots": {"least": 0},
    "mgaConfig.maxParallel": {"least": 1}, "powerFlowConfig.xTol": {"above": 0},
    "iterativeExpansion.msqThreshold": {"least": 0}, "iterativeExpansion.minIterations": {"least": 0}, "iterativeExpansion.maxIterations": {"least": 1},
    "iterativeExpansion.lineUnitSize": {"above": 0}, "iterativeExpansion.lineThreshold": {"least": 0, "most": 1},
}

#: Entries added by other modules (PyPSA-1.4 options, plugins). See :func:`register_options`.
EXTRA_OPTIONS: list[RunOption] = []


def register_options(entries: list[RunOption]) -> None:
    """Add options to the reference (idempotent by ``path``). The extension point."""
    known = {e.path for e in EXTRA_OPTIONS}
    for entry in entries:
        if entry.path not in known:
            EXTRA_OPTIONS.append(entry)
            known.add(entry.path)


# ── scenario.* ───────────────────────────────────────────────────────────────

#: A term of a structured constraint (``constraint_dsl._spec_to_parsed``).
_TERM = (
    ("coef", "number", "Factor of the term (default 1)."),
    ("kind", "string", "What is counted: gen (MWh), cap (MW), cf, emissions, load_shed, of (component and attribute) or const."),
    ("carrier", "string", "One carrier, the older form of values."),
    ("column", "string", "Column whose values choose the units; absent with values = carrier."),
    ("values[]", "string[]", "Values of the column, one or more."),
    ("where[]", "object[]", "Further conditions, all of which hold."),
    ("where[].column", "string", "Column of the condition."),
    ("where[].values[]", "string[]", "Its values, one or more."),
    ("component", "string", "With kind of: the component."),
    ("attribute", "string", "With kind of: its attribute."),
)

_SCENARIO: list[RunOption] = [
    RunOption("scenario.carbonPrice", "number", "Flat carbon price, handled by the carbon-pricing module: PyPSA gets price x carriers.co2_emissions / efficiency x output as an extra term of the OBJECTIVE (marginal_cost is left as the workbook states it, so n.statistics.opex is the fuel cost and the carbon cost is that term). Ignored per snapshot when options.carbonPriceSchedule has a row for that snapshot's year.", 0, "currency/tCO2", reader="backend/market/policy/carbon/carbon_pricing (config_from_run, extra_functionality)", required=True),
    RunOption("scenario.discountRate", "number", "The project discount rate: used by the finance outputs (NPV/IRR) and written into the workbook by Forge -> Fill discount rate. It no longer converts any cost at run time: PyPSA annuitises each overnight_cost row with the row's own discount_rate.", 0.05, "fraction/year (0.05 = 5%)", reader="backend/results/analysis/company/finance.py; Forge fill_discount_rate"),
    RunOption("scenario.constraints[]", "object[]", "Standard constraint table rows; only rows with enabled=true are applied (a missing 'enabled' means off). Fields below.", [], reader="backend/market/policy/constraints/custom_constraints.py (apply_custom_constraints)"),
    RunOption("scenario.constraints[].enabled", "boolean", "Apply this row.", False, reader="custom_constraints.py"),
    RunOption("scenario.constraints[].metric", "string", "Which constraint (see 'metrics' in the reference for units and whether a carrier is needed).", None, allowed=sorted(["co2_cap", "max_load_shed", "carrier_max_gen", "carrier_min_gen", "carrier_max_share", "carrier_min_share", "carrier_max_cf", "carrier_min_cf", "carrier_max_cap", "carrier_min_cap", "carrier_max_cap_share", "carrier_min_cap_share"]), reader="custom_constraints.py"),
    RunOption("scenario.constraints[].carrier", "string", "Generator carrier the constraint binds to; EXACT, case-sensitive match against generators.carrier (not the carriers sheet). Required for carrier_* metrics. An enabled row whose carrier no generator uses REFUSES the run.", "", reader="custom_constraints.py; pre-run guard backend/run/queue/options/guards.py"),
    RunOption("scenario.constraints[].value", "number", "Limit, in the metric's unit (MWh, MW, %, tCO2/MWh). 0 is a limit; an enabled constraint without a value is refused.", None, reader="custom_constraints.py"),
    RunOption("scenario.constraints[].label", "string", "Display label used in solver notes.", None, reader="custom_constraints.py"),
    RunOption("scenario.constraints[].id", "string", "Row id (UI only).", None, source="ui", reader="not read by the solver"),
    RunOption("scenario.constraints[].unit", "string", "Display unit (UI only).", None, source="ui", reader="not read by the solver"),
    RunOption("scenario.constraintSpecs[]", "object[]", "Structured custom constraints (the compiled form of the text DSL). When this key is PRESENT (even []) it is used and the text DSL / DSL sheet is not. One spec = lhs terms, sense, rhs terms.", None, reader="backend/market/policy/constraints/constraint_dsl.py (apply_constraint_specs)"),
    RunOption("scenario.constraintSpecs[].id", "string", "Spec text/label (shown in solver notes).", None, reader="constraint_dsl.py"),
    RunOption("scenario.constraintSpecs[].sense", "string", "Comparator.", None, allowed=["<=", ">=", "=="], reader="constraint_dsl.py"),
    RunOption("scenario.constraintSpecs[].lhs[]", "object[]", "Left-hand terms. Fields: coef (number), kind (gen|cap|cf|emissions|load_shed|const), carrier (legacy single selector), column + values[] (generator column in the set; column omitted with values = the carrier column).", None, reader="constraint_dsl.py"),
    RunOption("scenario.constraintSpecs[].rhs[]", "object[]", "Right-hand terms, same shape as lhs[].", None, reader="constraint_dsl.py"),
    *(RunOption(f"scenario.constraintSpecs[].{side}[].{name}", typ, meaning, None, reader="constraint_dsl.py") for side in ("lhs", "rhs") for name, typ, meaning in _TERM),
    RunOption("scenario.customDsl", "string", "Constraint DSL as text, one line per constraint, '#' comments (e.g. 'gen(coal) <= 1000', 'cap(solar & wind) >= 500'). Used when constraintSpecs is absent. If BOTH are absent the model's RAGNAROK_CustomDSL sheet text is used (precedence: constraintSpecs > customDsl > sheet). Lines that do not parse REFUSE the run.", None, reader="backend/market/policy/constraints/constraint_dsl.py (apply_dsl_constraints); precedence in backend/run/queue/options/guards.py", source="api"),
    RunOption("scenario.label", "string", "Fallback run label for the queue card when options.runLabel/scenarioLabel are absent.", None, source="api", reader="backend/run/queue/queue.py (_queue_label)"),
]

# ── options.* scalars ────────────────────────────────────────────────────────

_SCALARS: list[RunOption] = [
    RunOption("options.backend", "string", "Engine that runs the model. Only pypsa; any other name refuses the run, also one an old project was saved with.", "pypsa", allowed=["pypsa"], reader="backend/run/engine/engines (get_backend)"),
    RunOption("options.snapshotStart", "integer", "First snapshot row (0-based index into the snapshots sheet) of the modelled window.", 0, "snapshot rows", reader=_NETWORK + " (windowing)"),
    RunOption("options.snapshotEnd", "integer", "End of the window, exclusive. Used as end - start when snapshotCount is absent. end <= start refuses the run.", None, "snapshot rows", reader=_NETWORK),
    RunOption("options.snapshotCount", "integer", "Number of snapshots modelled from snapshotStart. Wins over snapshotEnd. <= 0 refuses the run. Absent (with snapshotEnd) = every snapshot.", None, "snapshot rows", reader=_NETWORK),
    RunOption("options.snapshotWeight", "integer", "REMOVED as a run option (core cleanup step 4): a value above 1 refuses the run (it used to point-sample every Nth row). Resolution is a visible transform: Model -> Time -> Temporal clustering, POST /api/transform/temporal (resample 'Nh' takes block means and writes the snapshots, weightings and series into the workbook). Only 1 is accepted; it is read for stored runs from before build version 4.", 1, "rows per modelled step", reader=_NETWORK),
    RunOption("options.dryRun", "boolean", "Build and check the run without solving it or putting it in the queue. The answer has status 'checked' and what was built, or the reason the run would fail.", False, reader="backend/run/queue/dry_run.py"),
    RunOption("options.forceLp", "boolean", "PyPSA's linearized unit commitment: the committable binaries become continuous, every UC constraint stays (nothing is cleared). Refused for maintainable units: run the visible step 'Relax maintenance' (POST /api/model/relax-maintenance) first.", False, reader="backend/run/engine/optimise_options.py (linearized_unit_commitment); " + _NETWORK),
    RunOption("options.enableLoadShedding", "boolean", "Call PyPSA's n.optimize.add_load_shedding: one generator per bus (\"<bus> load shedding\", carrier LoadShedding) at loadSheddingCost, sized by the system peak of static and time-series loads, so an infeasible-by-capacity model solves instead of failing.", False, reader="backend/run/engine/network/load_shedding.py"),
    RunOption("options.adequacyReadout", "boolean", "The default resource-adequacy readout every run carries (renewable ensemble vs load: LOLE / EENS, payload key `adequacy`). false skips it - a study whose scope excludes formal adequacy indices, or one that only needs the dispatch, then neither computes nor stores them. The opt-in Monte Carlo studies (outageMcConfig, elccConfig, ...) are separate and stay off unless enabled.", True, reader="backend/results/analysis/reliability/hooks.py"),
    RunOption("options.flexDemandFixed", "boolean", "Flexible demand stands still: the resources of RAGNAROK_FlexDemand and the demand response settings use no flexibility. Loads are served as they come, work of serve is done as soon as its limits allow, and each demand draws at its own bus or its first site. The difference of total cost to the same run without it is the value of the flexibility to the system (POST /api/procurement/flexibility, compareRun).", False, reader="backend/component/demand/flexible/hooks.py"),
    RunOption("options.loadSheddingCost", "number", "Value of lost load for the shedding generators.", 2000, "currency/MWh", reader="backend/run/engine/network/load_shedding.py"),
    RunOption("options.ownerColumn", "string", "Name of the generators/storage column holding the owner/company tag, used by company, merchant, bid-strategy, PPA and asset-swap analyses.", "owner", reader=_RESULTS + ", backend/results/analysis/company/company.py"),
    RunOption("options.carbonPriceSchedule[]", "object[]", "Year -> carbon price curve; overrides scenario.carbonPrice per snapshot (each snapshot takes its year's row; see backend/run/engine/emission_charges/price.py for the year-resolution rule). Fields: year, price, month (optional). A row that cannot be read refuses the run.", [], reader="backend/run/engine/emission_charges/price.py"),
    RunOption("options.carbonPriceSchedule[].year", "integer", "Calendar year the price starts to apply.", None, "year", reader="run/engine/emission_charges/price.py"),
    RunOption("options.carbonPriceSchedule[].month", "integer", "Month of that year the price starts in (1 to 12): a fiscal year, a price by quarter or by month. Optional; absent = 1.", None, "month", reader="run/engine/emission_charges/price.py"),
    RunOption("options.carbonPriceSchedule[].price", "number", "Carbon price in that year.", None, "currency/tCO2", reader="run/engine/emission_charges/price.py"),
    RunOption("options.modelOverrides[]", "object[]", "Per-run model cell patches applied to the run's model snapshot at submit time (never to the session). Each sets sheet[name].column = value on an EXISTING row; a sheet, name or column the model does not have refuses the run.", None, reader="backend/run/scenarios/overrides.py"),
    RunOption("options.modelOverrides[].sheet", "string", "Sheet name, e.g. generators.", None, reader="backend/run/scenarios/overrides.py"),
    RunOption("options.modelOverrides[].name", "string", "Row 'name' to patch; in a table whose rows have no name, column=value, e.g. offer=PPA with sheet RAGNAROK_BuyOffers, column active, value no.", None, reader="backend/run/scenarios/overrides.py"),
    RunOption("options.modelOverrides[].column", "string", "Column (PyPSA attribute) to set, e.g. p_nom.", None, reader="backend/run/scenarios/overrides.py"),
    RunOption("options.modelOverrides[].value", "number|string|boolean", "New cell value.", None, reader="backend/run/scenarios/overrides.py"),
    RunOption("options.runChoice", "object", "What this run solves, and the conditions of that solve, by name, in place of the switches of each block (GET /api/session/run-choices, MCP list_run_choices, has the names). Resolved at the submission into those switches. A switch stated against it refuses the run. Absent = the switches of the project.", None, source="api", reader="backend/run/scenarios/run_choices.py"),
    RunOption("options.runChoice.solve", "string", "What to solve: exactly one, e.g. grid, stages, clearing, procurement, power-flow, contingency. More than one is refused: several in order are a Flow. Absent = what the project has on.", None, source="api", reader="backend/run/scenarios/run_choices.py"),
    RunOption("options.runChoice.with", "string[]", "The conditions of this solve, e.g. rolling, reserve; every other one is off. Absent = those the project has on.", None, source="api", reader="backend/run/scenarios/run_choices.py"),
    RunOption("options.scenarioLabel", "string", "Label the stored run is tagged with (drives the Comparison pivot).", None, reader="backend/results/results/history/run_store.py, backend/run/queue/queue.py (_queue_label)"),
    RunOption("options.runLabel", "string", "Leads the History run-name derivation; give each run of a batch a distinct one.", None, source="ui", reader="backend/results/results/history/run_store.py"),
    RunOption("options.filename", "string", "Source file name; part of the run-name derivation and the export header.", None, reader="backend/results/results/history/run_store.py, backend/file/files/project_file/workbook.py"),
    RunOption("options.dateFormat", "string", "Date format hint stored with the run for re-export.", "auto", allowed=["auto", "dmy", "mdy", "ymd"], reader="backend/file/files/project_file/workbook.py"),
    RunOption("options.currencySymbol", "string", "Symbol shown next to money in results and notes. Written by the server from the currency of the project (Settings); a run that states another one is refused.", None, source="api", reader="backend/app/project_settings/currency.py (into_options), backend/app/utils/currency.py (of_run)"),
    RunOption("options.limits", "object", "The user's limits on study size (Settings > Limits): limitEssSteps, limitBidSteps, limitFinanceYears, limitMgaCarriers, limitResultRows. An absent key = no limit; a limit that cuts a study is named in its notes.", None, reader="backend/app/project_settings/limits.py"),
    *(RunOption(f"options.limits.{key}", "number | null", f"{label}. {meaning}", None, unit, reader="backend/app/project_settings/limits.py")
      for key, (label, unit, meaning) in use("project_settings.LIMITS").items()),
    RunOption("options.thresholds", "object", "The thresholds of Settings > Thresholds: thresholdSupplyGapShare, thresholdSupplyGapMw, thresholdSocPenaltyFactor, thresholdSocPenaltyShedShare, thresholdSocPenaltyNoCost, thresholdCongestedPct, thresholdValueMax, thresholdValueMin. An absent key = the default of the setting.", None, reader="backend/app/setting_defaults/thresholds.py"),
    *(RunOption(f"options.thresholds.{key}", "number | null", f"{label}. {meaning}", value, unit, reader="backend/app/setting_defaults/thresholds.py")
      for key, (label, unit, value, meaning) in use("project_settings.THRESHOLDS").items()),
    RunOption("options.solverType", "string", "HiGHS LP method: auto lets HiGHS pick; hipo uses HiPO where the build has it, else ipm. Applies to solverName highs and tz-highs.", "auto", allowed=["auto", "simplex", "ipm", "pdlp", "hipo"], reader=_RESULTS + " (_build_solver_options)"),
    RunOption("options.solverThreads", "integer", "HiGHS threads. 0 = automatic: the queue splits the machine's cores between concurrent solves.", 0, "threads", reader=_RESULTS + " (_build_solver_options), run/queue/queue.py (_resolve_cores)"),
    RunOption("options.solveAcceptance", "string", "lenient also accepts a validated solve whose HiGHS condition is 'unknown' (interior point without crossover); strict needs condition 'optimal'.", "lenient", allowed=["lenient", "strict"], reader=_RESULTS),
    RunOption("options.objectiveAutoScale", "boolean", "Pass HiGHS user_objective_scale=-1 (results-neutral; faster on wide cost ranges). The UI sends true; absent means off.", False, reader=_RESULTS + " (_build_solver_options)"),
    RunOption("options.buildVersion", "integer", "Build schema the run was built under (2 = PyPSA cost semantics; 3 = carbon price as an objective term and e_sum / GlobalConstraint constants as PyPSA horizon totals). 4 = no run-time stride, test-run sampling and rolling in hours as modules, ramps and UC times in RAGNAROK_TimeUnits, PyPSA's own ramp constraint and load shedding. 5 = fom_cost is money per year. Stamped by the server on every stored run; a run without it is re-derived through the legacy-run migration (including the old stride). Not sent by the UI.", None, source="api", reader=_NETWORK),
]

# ── nested config blocks: field -> (type, unit, meaning[, allowed]) ──────────

_BLOCK_INFO: dict[str, tuple[str, str]] = {
    "pathwayConfig": ("Multi-year investment pathway (PyPSA investment periods): capacity is optimised across periods, each weighted. Needs a 'period' column on every snapshots row (snapshotMappingMode explicit_period_column) and enabled=true.", "backend/run/engine/pathway.py (parse_pathway_config), run/engine/network/validators.py"),
    "rollingConfig": ("Rolling-horizon dispatch: PyPSA solves overlapping windows in sequence, carrying storage state, dispatch and commitment across them. Window and overlap are given in HOURS and converted with the weights the run uses. Cyclic storage is refused (visible step: POST /api/model/make-noncyclic).", "backend/run/engine/rolling.py"),
    "samplingConfig": ("Sampled snapshot blocks ('test run'): solve a reduced, re-weighted snapshot set that represents the full window.", "backend/run/engine/sampling.py"),
    "stochasticConfig": ("Two-stage stochastic planning: shared investment, per-scenario dispatch under weighted uncertainty overrides. Cannot be combined with custom constraints or reserve.", "backend/structure/horizon/stochastic/scenarios.py"),
    "securityConstrainedConfig": ("SCLOPF - security-constrained optimal power flow (N-1 line outages inside the solve).", _RESULTS),
    "reserveConfig": ("Operating-reserve co-optimisation: units keep headroom; a reserve price is reported next to the energy price. Not with stochastic.", "backend/market/market/reserves/reserves.py"),
    "dayAheadConfig": ("Day-ahead and real time: every rolling window is solved with the forecast of load, wind and solar, which fixes the on/off state of the slow units; the same rows are then solved in short intervals with the actual values. The results are those of real time; result block dayAhead compares both. Limits, fuel contracts and flexible demand count what real time did. Needs rollingConfig; cannot be combined with marketSimConfig.", "backend/run/engine/day_ahead.py"),
    "retirementConfig": ("Economic retirement: today's units become sizes between 0 and p_nom (p_nom_min is kept), charged only their fixed cost, the column "
                         "fom_cost (currency per MW and year; the older retirement_fixed_cost is read where it is blank or 0). closings lists each closing with its rule."
                         "  Investment is sunk: neither charged nor saved. Needs a run that chooses capacity: a single "
                         "run, or a chain with LT, whose MT and ST take the sizes over. The size is the choice for the modelled period, not a year of closure. Not with investment "
                         "periods, rolling without LT, stochastic, N-1, or studies that solve again.", "backend/app/retirement/units.py"),
    "capacityMarketConfig": ("Capacity market in the solve that chooses capacity. clearing: the credited capacity of all units, existing and new, meets a requirement; its dual is the "
                             "price (currency per MW and year). fixed: a stated payment instead of a requirement, a transfer that is in no line of the cost breakdown. Result block "
                             "capacityMarket: price, requirement, credited MW and income per unit, what consumers pay.", "backend/market/market/capacity/market.py"),
    "outageMcConfig": ("Thermal forced-outage Monte Carlo: distribution of LOLE / EUE over synthetic years.", "backend/results/analysis/reliability/outage_mc.py"),
    "correlatedSamplingConfig": ("Correlated multi-driver Monte Carlo: one weather stress factor moves demand up and renewables/inflow down together.", "backend/results/analysis/reliability/correlated_sampling.py"),
    "rampConfig": ("Ramp rate (fraction of p_nom per hour) for generators without their own. A generator that states no ramp and gets none here stops the run by name; one without a limit states unlimited in RAGNAROK_TimeUnits. Written into RAGNAROK_TimeUnits terms and converted for the run's weights; PyPSA's native ramp constraint enforces it (also under rolling horizon and stochastic).", "backend/run/engine/network/time_units.py (ramp_config_rows)"),
    "elccConfig": ("Effective load-carrying capability (capacity credit) of wind/solar/storage via outage-inclusive LOLE.", "backend/results/analysis/reliability/elcc.py"),
    "convergenceConfig": ("Convergence-controlled outage sampling: draw batches until the target metric's standard error is below tolerance; optional maintenance placement.", "backend/results/analysis/reliability/convergence.py"),
    "lmpDecompositionConfig": ("Split each bus's LMP into energy + congestion and report congestion rent. Post-process, does not change the solve.", "backend/results/analysis/prices/lmp_decomposition.py"),
    "powerFlowConfig": ("Power-flow study mode: solve network physics (lpf / pf) instead of an LP.", "backend/component/network/security/power_flow.py"),
    "marketSimConfig": ("Market clearing instead of a cost optimisation: a merit-order stack on one zone, or an auction with blocks, zones, reserve and settlement. It takes the place of the solve, so it cannot be combined with dayAheadConfig.", "backend/run/engine/results/market.py, strategic.py"),
    "contingencyConfig": ("N-1 contingency study: branch loading under each single outage.", "backend/component/network/security/contingency.py"),
    "mgaConfig": ("Modelling-to-generate-alternatives: map the near-optimal capacity space around the cost optimum.", "backend/run/engine/results/mga.py"),
    "merchantConfig": ("Merchant / price-taker analysis: one owner's profit against a price signal.", "backend/results/analysis/bidding/merchant.py"),
    "bidStrategyConfig": ("Bid-strategy simulator (fixed markup) and optimal-bid sweep for one owner.", "backend/results/analysis/bidding/bid_strategy.py, optimal_bid.py"),
    "assetSwapConfig": ("Asset-swap / repowering what-if: retire matched generators, add a replacement, compare before/after.", "backend/results/analysis/company/asset_swap.py"),
    "essConfig": ("ESS business case: sweep battery sizes against arbitrage on the run's prices; NPV / IRR / payback per size.", "backend/results/analysis/company/ess.py"),
    "ppaConfig": ("PPA contract valuation: fixed-price CfD vs the run's LMP, both sides.", "backend/results/analysis/contracts/ppa.py"),
    "procurementConfig": ("Procurement: solve the site of a buyer, from the tables of Market > Procurement, instead of the whole model. Result key procurement.", "backend/market/procurement/hooks.py"),
    "demandResponseConfig": ("Demand response: shiftable load (energy conserved) and optional price-elastic demand. The visible step POST /api/demand-response/apply writes the dr_* rows into the workbook and the run builds them; a workbook without those rows is rewired at build time (legacy, said in the notes).", "backend/component/demand/flexible"),
    "financeConfig": ("Optional debt assumptions for the company-finance DSCR. gearing 0 = all equity.", "backend/results/analysis/company/finance.py"),
}

_N = "number"
_I = "integer"
_B = "boolean"
_S = "string"

#: The parts that register with the retirement calculation (backend/app/retirement/parts.py), with their sheets.
_RETIREMENT_PARTS = {
    "generation": ("Every generator but wind and solar, links and processes", ["generators", "links", "processes"]),
    "renewables": ("Wind and solar generators", ["generators"]), "storage": ("Storage units", ["storage_units"]),
}
_FIELDS: dict[str, dict[str, tuple]] = {
    "pathwayConfig": {
        "planningMode": (_S, None, "Mirrors enabled; the backend reads enabled.", ["single_period", "pathway"]),
        "enabled": (_B, None, "Run as a multi-period pathway."),
        "snapshotMappingMode": (_S, None, "explicit_period_column: every snapshots row has a 'period' value matching periods[]; repeat_all_snapshots: every period reuses all snapshots.", ["explicit_period_column", "repeat_all_snapshots"]),
        "periods[]": ("object[]", None, "Investment periods, increasing and unique."),
        "periods[].period": (_I, "year", "Period label (e.g. 2030); must equal the snapshots 'period' values."),
        "periods[].objectiveWeight": (_N, "-", "Weight of this period's cost in the objective."),
        "periods[].yearsWeight": (_N, "years", "Number of years the period represents (annuity/OPEX weighting)."),
        "socialDiscountRate": (_N, "fraction per year", "Sets the objective weight of every period: the value at the first period of one unit of money in each year the period stands for, "
                               "sum over k of (1+r)^-(period - first + k), k = 0 .. yearsWeight - 1 (0.03 = 3 %; 0 = the years themselves; above -1). The typed objectiveWeight is then not used, and the run notes show the weights. "
                               "Optional; absent or null = the typed weights."),
        "selectedPeriod": (_I, "year", "UI cursor (which period is shown); the builder fills it with the first period when unset."),
    },
    "rollingConfig": {
        "enabled": (_B, None, "Solve in rolling windows."),
        "horizonHours": (_N, "hours", "Window length in hours; converted to snapshots as ceil(hours / step) with the run's weights. Wins over horizonSnapshots. One of the two is needed while rolling is on (not for calendar-month windows); no default."),
        "overlapHours": (_N, "hours", "Overlap between consecutive windows in hours (0 <= overlap < horizon). This or overlapSnapshots is needed while rolling is on (not for calendar-month windows); no default, 0 = none."),
        "terminalSoc": (_B, None, "Soft terminal state of charge on the LAST window (RE7): storage units and stores must end the horizon with at least their horizon-start energy, "
                        "enforced as soc_end + shortfall >= initial with a penalised shortfall (options.rollingConfig.terminalSocPenalty), so it can never make a window infeasible. "
                        "An explicit option of the rolling module, default OFF; declared in the run notes when on. Ignored in pathway runs."),
        "horizonSnapshots": (_I, "snapshots", "Window length in snapshots (old presets; ignored when horizonHours is set)."),
        "overlapSnapshots": (_I, "snapshots", "Overlap in snapshots (old presets; ignored when overlapHours is set)."),
        "stepSnapshots": (_I, "snapshots", "horizon - overlap; derived and echoed by the UI, the backend recomputes it."),
    },
    "samplingConfig": {
        "enabled": (_B, None, "Solve sampled blocks instead of the whole window."),
        "mode": (_S, None, "count = N equally spaced blocks; gap = block + gap repeating; average = ONE synthetic block of the positional mean of all periods ('average week'). Needed while sampling is on; no default.", ["count", "gap", "average"]),
        "blockSize": (_I, "snapshots", "Snapshots per block (>= 1). Needed while sampling is on; no default."),
        "blockCount": (_I, "blocks", "Blocks (>= 1). Needed for mode count; no default."),
        "gapSnapshots": (_I, "snapshots", "Skipped snapshots between blocks (>= 0). Needed for mode gap; no default."),
        "scaleStartUpCosts": (_B, None, "Multiply start_up_cost / shut_down_cost of committable units by the representation factor (PyPSA charges them per event, unweighted). Default true; declared in the run notes."),
    },
    "stochasticConfig": {
        "enabled": (_B, None, "Run stochastic."),
        "scenarios[]": ("object[]", None, "Uncertainty scenarios; weights are PyPSA scenario probabilities and must sum to 1 (a run with another sum is refused)."),
        "scenarios[].id": (_S, None, "Scenario id (UI)."),
        "scenarios[].name": (_S, None, "Scenario name."),
        "scenarios[].weight": (_N, "-", "Probability weight."),
        "scenarios[].overrides[]": ("object[]", None, "Attribute overrides applied in this scenario."),
        "scenarios[].overrides[].id": (_S, None, "Override id (UI)."),
        "scenarios[].overrides[].sheet": (_S, None, "Component sheet, e.g. generators or loads."),
        "scenarios[].overrides[].attribute": (_S, None, "PyPSA attribute, e.g. p_max_pu, marginal_cost, p_set."),
        "scenarios[].overrides[].scopeType": (_S, None, "Which rows: all, one name, or a carrier.", ["all", "name", "carrier"]),
        "scenarios[].overrides[].scopeValue": (_S, None, "The name or carrier when scopeType is not all."),
        "scenarios[].overrides[].operation": (_S, None, "multiply the attribute by value, or set it to value.", ["multiply", "set"]),
        "scenarios[].overrides[].value": (_N, "-", "Multiplier or new value."),
    },
    "securityConstrainedConfig": {"enabled": (_B, None, "Run SCLOPF.")},
    "dayAheadConfig": {
        "enabled": (_B, None, "Solve each rolling window day-ahead and in real time. The column day_ahead_slow (true or false) on the generators or links sheet says for one unit whether its day-ahead state binds."),
        "intervalHours": (_N, "hours", "Length of one real-time interval; null = one snapshot."),
        "lookaheadHours": (_N, "hours", "How far a real-time solve looks past its interval; null = to the end of the day-ahead window. With a number, storage follows its day-ahead level."),
        "loadErrorPct": (_N, "% of the actual load", "Standard deviation of the load forecast error. A load with a column in the sheet RAGNAROK_ForecastLoad (MW per snapshot) uses that forecast instead."),
        "windErrorPct": (_N, "% of the actual output", "The same for generators whose carrier name contains wind; the sheet RAGNAROK_ForecastAvailability (share of capacity per snapshot, one column per generator) replaces it."),
        "solarErrorPct": (_N, "% of the actual output", "The same for generators whose carrier name contains solar or pv."),
        "carrierErrorPct": ("object", "% of the actual output", "Error of the generators of a carrier, as {carrier: %}: any carrier, whatever its name. It takes the place of windErrorPct or solarErrorPct for that carrier. Optional; absent = none."),
        "errorPersistence": (_N, "0-1", "Correlation of an error with that of the hour before; required when an error is stated."),
        "errorCorrelation": (_N, "0-1", "Correlation between the errors of assets of one kind (loads, wind, solar); required when an error is stated."),
        "seed": (_I, None, "Seed of the random errors."),
        "knownHours": (_N, "hours", "Hours after the interval whose actual values real time knows; later hours keep the day-ahead forecast."),
        "slowMinUpHours": (_N, "hours", "A committable unit with at least this minimum up time is slow: it keeps its day-ahead on/off state."),
        "reserveHeldPct": (_N, "%", "Share of the reserve requirement that stays unused in the interval being settled; 0 = all of it may serve the error."),
        "storageBandPct": (_N, "%", "With lookaheadHours: storage leaves its day-ahead level when prices differ from the day-ahead value of stored energy by more than this."),
        "outages": (_S, None, "Outages of a sample (chain setting outages = samples): known day-ahead, or a surprise until they begin.", ["known", "surprise"]),
        "pricing": (_B, None, "Solve each on/off problem once more with the units fixed, for prices and the settlement."),
    },
    "retirementConfig": {
        "enabled": (_B, None, "Let units retire. A unit without an avoidable fixed cost stays, and the results say so."),
        "units": (_S, None, "Which units may retire: selected = those with can_retire = true or named by a rule; all = every unit that gives power to the electric system, except can_retire = false.", ["selected", "all"]),
        "rules[]": ("object[]", None, "Rows of a sheet that may retire, by a column. A rule that finds no row refuses the run."),
        "rules[].component": (_S, None, "Sheet.", ["generators", "storage_units", "links", "processes"]),
        "rules[].column": (_S, None, "Column of that sheet, e.g. carrier, name or bus."),
        "rules[].values": ("string[]", None, "Values of the column, one or more."),
        "wholeUnits": (_B, None, "Retire only whole units, a whole-number problem: the size of one is p_nom_mod, else outage_unit_mw, else the row. false = any part of a unit."),
        "parts": ("object", None, "What one part of the system has of its own; a field that is not stated is read from the common values above. Its rules are added to the common ones."),
        **{f"parts.{part}{field}": info for part, (what, sheets) in _RETIREMENT_PARTS.items() for field, info in {
            "": ("object", None, f"{what}."),
            ".enabled": (_B, None, "Let them retire; null = the common value."),
            ".units": (_S, None, "Which of them may retire; null = the common value.", ["selected", "all"]),
            ".rules[]": ("object[]", None, "More rows of this part that may retire. A rule that finds no row of the part refuses the run."),
            ".rules[].component": (_S, None, "Sheet of this part.", sheets),
            ".rules[].column": (_S, None, "Column of that sheet."),
            ".rules[].values": ("string[]", None, "Values of the column, one or more."),
            ".wholeUnits": (_B, None, "Retire only whole units of this part; null = the common value."),
        }.items()},
    },
    "capacityMarketConfig": {
        "enabled": (_B, None, "Capacity market on. The column capacity_credit (0 to 1) of generators, storage_units, links and processes goes before the credit of the carrier."),
        "mode": (_S, None, "clearing = a requirement, whose dual is the price; fixed = a stated payment per credited MW and year.", ["clearing", "fixed"]),
        "requirement": (_S, None, "Mode clearing: peak = highest load of the electric buses x (1 + marginPct/100); mw = requirementMw; target = what the reliability target of the chain (adequacyLoop) asks for, with PASA's credits.", ["peak", "mw", "target"]),
        "marginPct": (_N, "% of the highest load", "Margin of requirement = peak. No starting value: a run asks for it."),
        "requirementMw": (_N, "MW of credited capacity", "Requirement of requirement = mw."),
        "shortfallPrice": (_N, "currency per MW and year", "Cost of missing credited capacity, above 0; the price never goes above it. null = none may be missing. Not with requirement = target."),
        "payment": (_N, "currency per credited MW and year", "Mode fixed: the payment."),
        "credits[]": ("object[]", None, "Capacity credit by carrier. A carrier without one has none, and the results list its units."),
        "credits[].carrier": (_S, None, "Carrier of the units; exact match."),
        "credits[].credit": (_N, "0-1", "Credited MW per MW of electric output at full load."),
    },
    "reserveConfig": {
        "enabled": (_B, None, "Co-optimise reserve. The generators sheet column reserve_max_pu (share of p_nom, 0-1) caps what one unit holds."),
        "name": (_S, None, "Name of this product, upward, in the results (default Reserve)."),
        "requirementType": (_S, None, "fraction of demand, the largest unit (with the capacity this run chooses for an extendable generator; a row counts as one unit), both (their sum), or fixed (requirementMw alone).", ["fraction", "largestUnit", "both", "fixed"]),
        "fraction": (_N, "fraction of demand", "Reserve held, 0.1 = 10%."),
        "requirementMw": (_N, "MW", "A fixed reserve added to the requirement at every snapshot (a grid code's MW); the whole requirement when requirementType is fixed."),
        "providers": (_S, None, "thermal excludes variable renewables.", ["all", "thermal"]),
        "providerSelector": (_S, None, "Only generators this selector names hold reserve: column=value|value&column2=value on the generators sheet (else the generator's bus), e.g. fuel=coal|lng."),
        "spinning": (_B, None, "Only a generating unit holds reserve: r <= (1 - m) / m x p for a plain generator, p + r <= available x status for a committable one. Needs minStableLoad."),
        "minStableLoad": (_N, "fraction of available output", "Minimum stable load m in (0, 1) for the spinning rule; the generators sheet column reserve_min_load_pu overrides it per generator."),
        "includeStorageUnits": (_B, None, "Storage units hold reserve from standstill, within their discharge headroom and stored energy, also those whose size the run chooses."),
        "includeFlexDemand": (_B, None, "Flexible demand (RAGNAROK_FlexDemand: shift, reduce, serve, at its sites) holds reserve too: what it can draw less now and still make up by its deadline or closing, a reduction within its energy and its limits on calls."),
        "flexDemandNames": (_S, None, "Only these flexible demand resources, separated by commas. Blank = all. A site holds for the resource it serves."),
        "reserveDurationHours": (_N, "hours", "How long a storage unit or flexible demand must be able to sustain its reserve (default 1)."),
        "reserveCost": (_N, "currency per MW and hour", "Cost of holding reserve added to the objective (usually 0)."),
        "shortfallPrice": (_N, "currency per MW and hour", "Penalty for reserve that is missing, above 0. The reserve price then never goes above it, and the result states the shortfall. null = the requirement must hold, and a run that cannot hold it has no solution, also with load shedding. Below the cost of load shedding, reserve is given up before load is shed."),
        "windError": (_N, "share of available wind output", "Added to the requirement for the forecast error of wind, 0.1 = 10%. null or 0 = none."),
        "solarError": (_N, "share of available solar output", "Added to the requirement for the forecast error of solar. null or 0 = none."),
        "carrierErrors": ("object", "share of available output", "Forecast error by carrier, as {carrier: share}: any carrier, whatever its name. It takes the place of windError or solarError for that carrier."),
        "largestUnitCount": (_N, "times", "How often the largest unit counts: 2 = two units of that size lost at once. null = 1."),
        "responseMinutes": (_N, "minutes", "Response time, above 0: a generator holds at most what it can ramp in this time. The rate comes from RAGNAROK_TimeUnits, else from ramp_limit_up / ramp_limit_down. null = no ramp limit on the reserve."),
        "regionColumn": (_S, None, "Requirement by region: a column of the buses sheet whose values are the regions, e.g. region. Every region then has a requirement and a price of its own, from the load, the units and the wind and solar at its buses, held by the units, storage and flexible demand there. Blank = one requirement for the whole system. A MW held for this product counts for no other one, also not for one of the whole system. Not with the auction."),
        "regions[]": ("object[]", None, "With regionColumn: what differs by region, one row each. A null field has the value of this product; a region without a row has all of them."),
        "regions[].region": (_S, None, "Value of the column."),
        "regions[].requirementType": (_S, None, "As above; none = this region has no requirement (it may still hold reserve for others).", ["fraction", "largestUnit", "both", "fixed", "none"]),
        "regions[].fraction": (_N, "fraction of demand in the region", "As above."),
        "regions[].requirementMw": (_N, "MW", "As above. fixed with 0 = no requirement."),
        "regions[].windError": (_N, "share of available wind output in the region", "As above."),
        "regions[].solarError": (_N, "share of available solar output in the region", "As above."),
        "regions[].shortfallPrice": (_N, "currency per MW and hour", "Penalty for what is missing in this region."),
        "regionSharing[]": ("object[]", None, "With regionColumn: how much reserve may be held in other regions. Without a row a region holds all of its own. Line capacity between the regions is not checked: state what the lines allow."),
        "regionSharing[].to": (_S, None, "The region the reserve is for."),
        "regionSharing[].from": (_S, None, "The region that holds it; null = all other regions together. With both kinds of rows, both limits hold."),
        "regionSharing[].mostMw": (_N, "MW", "Most MW at any time; null or 0 = none."),
        "products[]": ("object[]", None, "Further reserve products, up or down, held at the same time. A unit cannot use the same headroom, ramp or stored energy for two of them. A null field is not set. minStableLoad of this block serves all."),
        "products[].name": (_S, None, "Name of the product; each one its own."),
        "products[].direction": (_S, None, "up: more output on call. down: less output on call, held in the room above the minimum output (storage: less discharge or more charging).", ["up", "down"]),
        "products[].requirementType": (_S, None, "As above, fixed when not stated. A downward product takes fraction or fixed.", ["fraction", "largestUnit", "both", "fixed"]),
        "products[].fraction": (_N, "fraction of demand", "Needed for fraction and both."),
        "products[].requirementMw": (_N, "MW", "As above."),
        "products[].windError": (_N, "share of available wind output", "As above."),
        "products[].solarError": (_N, "share of available solar output", "As above."),
        "products[].carrierErrors": ("object", "share of available output", "As above."),
        "products[].largestUnitCount": (_N, "times", "As above. Only for an upward product."),
        "products[].responseMinutes": (_N, "minutes", "As above. All products with this response time or a shorter one come out of one ramp."),
        "products[].includeFlexDemand": (_B, None, "Flexible demand holds it too. Down: it draws more now and less later. The same MW never serves two products."),
        "products[].flexDemandNames": (_S, None, "As above."),
        "products[].reserveDurationHours": (_N, "hours", "How long a storage unit or flexible demand must be able to give it (default 1)."),
        "products[].providers": (_S, None, "As above (default all).", ["all", "thermal"]),
        "products[].providerSelector": (_S, None, "As above."),
        "products[].spinning": (_B, None, "Only a generating unit holds it. Not set: a unit that is off may hold an upward product."),
        "products[].includeStorageUnits": (_B, None, "Storage units hold it too."),
        "products[].reserveCost": (_N, "currency per MW and hour", "Cost of holding it (usually 0)."),
        "products[].shortfallPrice": (_N, "currency per MW and hour", "Penalty for what is missing of this product. null = it must be held."),
        "products[].regionColumn": (_S, None, "This product by region, as above. Blank = for the whole system."),
        "products[].regions[]": ("object[]", None, "As regions[] above, with the same fields. A downward product takes no largest unit."),
        "products[].regions[].region": (_S, None, "Value of the column."),
        "products[].regions[].requirementType": (_S, None, "As regions[].requirementType above.", ["fraction", "largestUnit", "both", "fixed", "none"]),
        "products[].regions[].fraction": (_N, "fraction of demand in the region", "As above."),
        "products[].regions[].requirementMw": (_N, "MW", "As above. fixed with 0 = no requirement."),
        "products[].regions[].windError": (_N, "share of available wind output in the region", "As above."),
        "products[].regions[].solarError": (_N, "share of available solar output in the region", "As above."),
        "products[].regions[].shortfallPrice": (_N, "currency per MW and hour", "Penalty for what is missing in this region."),
        "products[].regionSharing[]": ("object[]", None, "As regionSharing[] above, with the same fields."),
        "products[].regionSharing[].to": (_S, None, "The region the reserve is for."),
        "products[].regionSharing[].from": (_S, None, "The region that holds it; null = all other regions together. With both kinds of rows, both limits hold."),
        "products[].regionSharing[].mostMw": (_N, "MW", "Most MW at any time; null or 0 = none."),
    },
    "outageMcConfig": {
        "enabled": (_B, None, "Run the outage Monte Carlo."),
        "nMembers": (_I, "samples", "Synthetic years drawn."),
        "seed": (_I, None, "RNG seed (reproducible). Sample k of a seed has the same outages as in the chain (outageSeed, loleSeed) and in the other outage studies."),
        "forcedOutageRate": (_N, "fraction", "Outage rate of generators with a blank forced_outage_rate cell (generators sheet column, share of time, 0 <= rate < 1; 0 = never fails). Required when a cell is blank."),
        "mttrHours": (_N, "hours", "Mean time to repair of generators with a blank mean_time_to_repair cell (generators sheet column, hours). Required when a generator that can fail has a blank cell."),
        "includeRenewableEnsemble": (_B, None, "Also sample renewable profiles."),
        "physicalRiskUplift": (_B, None, "Raise each generator's outage rate by its Physical Risk damage ratio (needs physicalRiskSessionId with a completed run)."),
        "physicalRiskSessionId": (_S, None, "Physical-risk session id to take the damage ratios from."),
    },
    "correlatedSamplingConfig": {
        "enabled": (_B, None, "Run correlated sampling."),
        "nMembers": (_I, "samples", "Synthetic years."),
        "seed": (_I, None, "RNG seed."),
        "loadSensitivity": (_N, "-", "Demand response to the common stress factor."),
        "renewableSensitivity": (_N, "-", "Renewable output response to the factor."),
        "inflowSensitivity": (_N, "-", "Hydro inflow response to the factor."),
        "loadStd": (_N, "-", "Independent demand noise, std dev."),
        "renewableStd": (_N, "-", "Independent renewable noise, std dev."),
        "inflowStd": (_N, "-", "Independent inflow noise, std dev."),
    },
    "rampConfig": {
        "enabled": (_B, None, "Hold every generator of the block to a ramp limit: its own, else the rates here; the time-units module converts it for the run's weights and PyPSA's native ramp constraint enforces it."),
        "rampLimitUp": (_N, "fraction of p_nom per hour", "Max upward ramp, 0.5 = 50%/h; 0 = the output cannot rise, null = not stated: every generator then needs its own."),
        "rampLimitDown": (_N, "fraction of p_nom per hour", "Max downward ramp; 0 = the output cannot fall, null = not stated: every generator then needs its own."),
        "appliesTo": (_S, None, "thermal excludes variable renewables.", ["all", "thermal"]),
        "carriers": ("string[]", None, "Generator carriers the rate applies to, in the place of appliesTo. Optional; absent or empty = appliesTo decides."),
    },
    "elccConfig": {
        "enabled": (_B, None, "Compute ELCC."),
        "nMembers": (_I, "samples", "Synthetic years for the LOLE."),
        "seed": (_I, None, "RNG seed."),
        "forcedOutageRate": (_N, "fraction", "Outage rate of generators with a blank forced_outage_rate cell (generators sheet column). Required when a cell is blank."),
        "mttrHours": (_N, "hours", "Mean time to repair of generators with a blank mean_time_to_repair cell (generators sheet column, hours). Required when a generator that can fail has a blank cell."),
        "carriers": ("string[]", None, "Carriers to evaluate; empty = variable renewables + storage."),
    },
    "convergenceConfig": {
        "enabled": (_B, None, "Run convergence-controlled sampling."),
        "targetMetric": (_S, None, "Metric whose standard error is controlled.", ["eue", "lole"]),
        "tolerance": (_N, "relative std error", "Stop when the standard error falls below this."),
        "batchSize": (_I, "samples", "Samples per batch."),
        "maxMembers": (_I, "samples", "Hard cap on total samples."),
        "seed": (_I, None, "RNG seed."),
        "forcedOutageRate": (_N, "fraction", "Outage rate of generators with a blank forced_outage_rate cell (generators sheet column). Required when a cell is blank."),
        "mttrHours": (_N, "hours", "Mean time to repair of generators with a blank mean_time_to_repair cell (generators sheet column, hours). Required when a generator that can fail has a blank cell."),
        "maintenanceEnabled": (_B, None, "Schedule planned maintenance into low-load windows. A unit that already has maintenance dates, or that the run placed, gets no second outage."),
        "maintenanceWeeks": (_N, "weeks", "Length of each maintenance outage."),
        "maintenanceCarriers": ("string[]", None, "Carriers to schedule maintenance for; empty = auto."),
    },
    "lmpDecompositionConfig": {
        "enabled": (_B, None, "Decompose LMPs."),
        "referenceMode": (_S, None, "How the energy-price reference is chosen.", ["load-weighted", "min", "bus"]),
        "referenceBus": (_S, None, "Bus used as reference when referenceMode is bus."),
    },
    "powerFlowConfig": {
        "enabled": (_B, None, "Run a power-flow study instead of an LP."),
        "linear": (_B, None, "true = linear DC lpf(); false = AC Newton-Raphson pf()."),
    },
    "marketSimConfig": {
        "busCarriers": ("string[]", None, "Only the buses of these carriers are in the market, e.g. AC; empty = all."),
        "enabled": (_B, None, "Run the market simulation."),
        "pricing": (_S, None, "Settlement: all dispatched units paid the clearing price, or their own bid.", ["uniform", "payAsBid"]),
        "voll": (_N, "currency/MWh", "Price applied to unserved energy."),
        "chargeQuantile": (_N, "quantile 0-1", "Storage charges at or below this price quantile."),
        "dischargeQuantile": (_N, "quantile 0-1", "Storage discharges at or above this price quantile."),
        "clearingModel": (_S, None, "singleSided = fixed demand merit order; twoSided = part of demand bids a willingness to pay.", ["singleSided", "twoSided"]),
        "demandElasticFraction": (_N, "fraction 0-1", "Share of demand that is price-elastic (twoSided)."),
        "demandWtp": (_N, "currency/MWh", "Elastic demand's willingness to pay (twoSided)."),
        "demandBids[]": ("object[]", None, "Extra stepped demand curve (twoSided): {fraction, wtp} steps."),
        "demandBids[].fraction": (_N, "fraction 0-1", "Share of load in this step."),
        "demandBids[].wtp": (_N, "currency/MWh", "Willingness to pay of this step."),
        "bids": ("object", "currency/MWh", "Fixed offers: {generator: bid}, the same in every snapshot. A generator not named offers its cost of each snapshot."),
        "markups": ("object", "currency/MWh", "{generator: adder}: it offers its cost of each snapshot plus the adder. Wins over a fixed bid of the same generator."),
        "withheldMw": ("object", "MW", "{generator: MW} kept out of the market in every snapshot."),
        "engine": (_S, None, "stack = each hour from the cheapest offer up, one zone; auction = offers accepted for the largest welfare, with blocks, zones, unit limits and the reserve products of reserveConfig (fields below; rows: set_auction_inputs).", ["stack", "auction"]),
        "auction": ("object", None, "Settings of the auction engine (fields below)."),
        "auction.network": (_S, None, "single = no network limits; zones = one price per zone, a transport limit between zones; nodes = one price per bus, linear power flow.", ["single", "zones", "nodes"]),
        "auction.zoneColumn": (_S, None, "Column of the buses sheet with the zone (zones)."),
        "auction.zoneLimits": (_S, None, "Capacity between zones: lines = sum of the lines, transformers and links; sheet = RAGNAROK_AuctionLimits.", ["lines", "sheet"]),
        "auction.hours": (_N, "hours", "Hours cleared together, from the first snapshot on; 0 = the whole run. A block must fit in one auction."),
        "auction.unitCommitment": (_B, None, "Start-up, shut-down and stand-by cost, minimum output and minimum times inside the clearing."),
        "auction.ramps": (_B, None, "Ramp limits inside the clearing."),
        "auction.storage": (_S, None, "rule = the price quantiles above; cleared = the auction decides charge and discharge (needed for storage that holds reserve and for electric vehicles).", ["rule", "cleared"]),
        "auction.blockLoss": (_S, None, "Accepted block that loses at the price: mark = keep and show it; drop = reject the largest loser and clear again; exact = the best result in which no block loses (not with unitCommitment).", ["mark", "drop", "exact"]),
        "auction.makeWhole": (_B, None, "Pay units what their energy and reserve revenue misses of their offers and start-up costs, per auction."),
        "auction.mipGap": (_N, "fraction", "Relative gap at which the block and commitment decisions may stop; 0 = proven best."),
        "strategic": ("object", None, "Optional price-maker analysis riding the simulation (fields below); omit to skip."),
        "strategic.enabled": (_B, None, "Run the strategic sweep."),
        "strategic.owner": (_S, None, "Owner (value in the owner column) acting strategically."),
        "strategic.strategy": (_S, None, "Bid adder or capacity withholding.", ["markup", "withhold"]),
        "strategic.maxAdder": (_N, "currency/MWh", "Grid top for the bid adder (markup)."),
        "strategic.maxWithholdPct": (_N, "fraction 0-1", "Grid top for the withheld capacity share (withhold)."),
        "strategic.steps": (_I, "grid points", "Points on the sweep."),
        "strategic.rivalOwner": (_S, None, "Optional second strategic owner (alternating best responses ~ Nash); '' = none."),
        "strategic.rounds": (_I, "rounds", "Best-response rounds with a rival."),
    },
    "contingencyConfig": {
        "enabled": (_B, None, "Run the N-1 study."),
        "ratingFactor": (_N, "share of s_nom", "Rating after an outage: a branch is overloaded above ratingFactor x s_nom (1.2 = an emergency rating of 120 %). Optional; absent = 1."),
    },
    "mgaConfig": {
        "enabled": (_B, None, "Run MGA after the optimum."),
        "slack": (_N, "fraction of optimal cost", "Alternatives stay within 1 + slack of the optimal cost. 0 is 0; a run without a slack is refused."),
        "carriers": ("string[]", None, "Extendable-generator carriers to explore; empty = all. One that cannot expand is named in the notes; none that can: refused. options.limits.limitMgaCarriers limits how many are explored."),
    },
    "merchantConfig": {
        "enabled": (_B, None, "Run the merchant analysis."),
        "owner": (_S, None, "Owner value whose assets are analysed."),
        "priceSource": (_S, None, "Where the price comes from; required. lmp = the run's system marginal price; series = an exogenous price.", ["lmp", "series"]),
        "flatPrice": (_N, "currency/MWh", "Flat price when priceSource is series."),
        "priceSeries": ("number[]", "currency/MWh", "Optional hourly price overriding flatPrice (series mode)."),
    },
    "bidStrategyConfig": {
        "enabled": (_B, None, "Run the bid-strategy analysis."),
        "mode": (_S, None, "fixed simulates the given markup; optimal sweeps for the profit-maximising one.", ["fixed", "optimal"]),
        "owner": (_S, None, "Owner whose offers are marked up."),
        "markupType": (_S, None, "percent: offer = cost x (1 + markup); absolute: offer = cost + markup.", ["percent", "absolute"]),
        "markup": (_N, "fraction (percent) or currency/MWh (absolute)", "Fixed-mode markup."),
        "maxMarkup": (_N, "same unit as markup", "Upper bound of the optimal-mode sweep."),
        "steps": (_I, "grid points", "Sweep steps (optimal mode)."),
    },
    "assetSwapConfig": {
        "enabled": (_B, None, "Run the asset-swap what-if."),
        "removeFilters[]": ("object[]", None, "Which generators to retire: matched on ALL filters; values within one filter are OR."),
        "removeFilters[].field": (_S, None, "Generator column to match (carrier, owner, ...)."),
        "removeFilters[].values": ("string[]", None, "Accepted values of that column."),
        "addCarrier": (_S, None, "Carrier of the replacement."),
        "addCapitalCost": (_N, "currency per MW per year", "Replacement cost, yearly, when the carrier is not already in the model."),
        "addMarginalCost": (_N, "currency/MWh", "Replacement marginal cost."),
        "replaceRatio": (_N, "-", "Replacement MW = retired MW x ratio (a ceiling when sizeReplacement)."),
        "sizeReplacement": (_B, None, "Let the optimiser size the replacement instead of fixing it at retired MW x ratio."),
        "addStorageMW": (_N, "MW", "Paired battery power (0 = none)."),
        "addStorageHours": (_N, "hours", "Paired battery duration."),
        "addStorageCapexPerMW": (_N, "currency per MW per year", "Paired battery capital cost, yearly."),
    },
    "essConfig": {
        "enabled": (_B, None, "Run the ESS business case."),
        "bus": (_S, None, "Bus to site the battery; '' = automatic (most price-volatile bus)."),
        "maxHours": (_N, "hours", "Storage duration at rated power. Needed."),
        "capitalCostPerMW": (_N, "currency per MW per year", "Annualised capital cost of power capacity. This or capitalCostPerMWh is needed."),
        "minSizeMW": (_N, "MW", "Smallest size in the sweep. Needed."),
        "maxSizeMW": (_N, "MW", "Largest size in the sweep. Needed."),
        "steps": (_I, "sizes", "Sizes in the sweep."),
        "roundTripEfficiency": (_N, "fraction 0-1", "Round-trip efficiency. Blank = 1, no loss."),
        "capitalCostPerMWh": (_N, "currency per MWh per year", "Annualised capital cost of energy capacity. This or capitalCostPerMW is needed."),
        "fixedOmPerMWYear": (_N, "currency per MW per year", "Fixed O&M. Optional; blank = none."),
        "variableCostPerMWh": (_N, "currency/MWh discharged", "Variable cost. Optional; blank = none."),
        "lifetimeYears": (_N, "years", "Project life. Optional; blank = no end of life."),
        "standingLoss": (_N, "fraction/hour 0-1", "Stored energy lost per hour. Optional; blank = no loss."),
    },
    "ppaConfig": {
        "enabled": (_B, None, "Value the PPA."),
        "owner": (_S, None, "Owner whose generation backs the PPA (volumeType generation)."),
        "volumeType": (_S, None, "generation = the owner's hourly output; flat = a constant block.", ["generation", "flat"]),
        "flatMW": (_N, "MW", "Block size when volumeType is flat."),
        "strikePrice": (_N, "currency/MWh", "Contract strike price."),
    },
    "procurementConfig": {
        "enabled": (_B, None, "Solve the sites of RAGNAROK_BuySites instead of the whole model: offers, tariff, market price and own equipment of a buyer (Market > Procurement)."),
        "gridRun": ("string", None, "A stored run with procurementGridConfig.enabled: its price at the bus of each site is the market price, in the place of that of the table. Blank = the table."),
    },
    "demandResponseConfig": {
        "enabled": (_B, None, "Make loads shiftable."),
        "loads": ("string[]", None, "Load names to make shiftable; empty = all loads."),
        "shiftFraction": (_N, "fraction of peak 0-1", "Buffer power as a share of each load's peak."),
        "maxShiftHours": (_N, "hours", "Buffer duration (shiftable energy = power x hours)."),
        "elasticEnabled": (_B, None, "Also model price-elastic demand."),
        "elasticFraction": (_N, "fraction 0-1", "Share of each load that is price-responsive."),
        "wtpMax": (_N, "currency/MWh", "Highest willingness-to-pay tier; the curve ramps down to ~0."),
        "elasticTiers": ("integer", None, "Number of equal steps the demand curve is cut into."),
    },
    "financeConfig": {
        "gearing": (_N, "fraction 0-1", "Debt share of overnight capex; 0 = all equity (then DSCR is null)."),
        "interestRate": (_N, "fraction/year", "Debt interest rate."),
        "tenorYears": (_N, "years", "Debt tenor."),
    },
}

#: Fields the backend accepts that the browser never sends (aliases, API-only extras).
_API_ONLY: list[RunOption] = [
    RunOption("options.capacityMarketPeakMw", "number", "Filled in by the backend at submit time (highest load of the electric buses in the run window); do not send.", None, "MW", source="api", reader="backend/market/market/capacity/hooks.py"),
    RunOption("options.assetSwapConfig.removeCarrier", "string", "Legacy single-carrier spelling of removeFilters (kept as an alias).", None, source="alias", reader="backend/results/analysis/company/asset_swap.py"),
    RunOption("options.merchantConfig.ownerColumn", "string", "Legacy home of ownerColumn for scenarios saved before options.ownerColumn existed.", None, source="alias", reader=_RESULTS),
    RunOption("options.financeConfig.enabled", "boolean", "Not needed: company finance is in the results of every run. false leaves this block out of the checks before a run.", None, source="api", reader="backend/app/required_inputs"),
    RunOption("options.procurementConfig.applied", "object", "Filled in by the backend at submit time (how the site was taken out of the model); do not send.", None, source="api", reader="backend/market/procurement/hooks.py"),
    RunOption("options.outageMcConfig.forRateUpliftNote", "string", "Filled in by the backend beside forRateUplift; do not send.", None, source="api", reader="backend/results/analysis/climate_risk/uplift.py"),
    RunOption("options.outageMcConfig.forRateUplift", "object", "Filled in by the backend from physicalRiskUplift at submit time; do not send.", None, source="api", reader="backend/results/analysis/climate_risk/uplift.py"),
]

_API_ONLY_PATH = {e.path for e in _API_ONLY}

# What a missing nested default means; keys with no default in scenarios.ts (optional extras).
_OPTIONAL_NO_DEFAULT = {
    "options.pathwayConfig.socialDiscountRate", "options.rampConfig.carriers", "options.dayAheadConfig.carrierErrorPct",
    "options.contingencyConfig.ratingFactor",
    "options.essConfig.capitalCostPerMWh", "options.essConfig.fixedOmPerMWYear", "options.essConfig.variableCostPerMWh",
    "options.essConfig.lifetimeYears", "options.essConfig.standingLoss",
    "options.marketSimConfig.strategic", "options.marketSimConfig.bids", "options.marketSimConfig.markups",
    "options.marketSimConfig.withheldMw", "options.merchantConfig.priceSeries",
}

_UNREAD_NESTED = {"options.pathwayConfig.planningMode"}

_METRIC_UNITS = {
    "co2_cap": ("tCO2/MWh", False, "Average emission intensity <= value."),
    "max_load_shed": ("MWh", False, "Total unserved energy <= value."),
    "carrier_max_gen": ("MWh", True, "Total output of carrier <= value."),
    "carrier_min_gen": ("MWh", True, "Total output of carrier >= value."),
    "carrier_max_share": ("%", True, "Carrier dispatch / total dispatch <= value."),
    "carrier_min_share": ("%", True, "Carrier dispatch / total dispatch >= value."),
    "carrier_max_cf": ("%", True, "Carrier capacity factor <= value."),
    "carrier_min_cf": ("%", True, "Carrier capacity factor >= value."),
    "carrier_max_cap": ("MW", True, "Installed/optimised carrier capacity <= value (needs extendable capacity to bind)."),
    "carrier_min_cap": ("MW", True, "Installed/optimised carrier capacity >= value (needs extendable capacity to bind)."),
    "carrier_max_cap_share": ("%", True, "Carrier capacity / total capacity <= value."),
    "carrier_min_cap_share": ("%", True, "Carrier capacity / total capacity >= value."),
}

NOTES: list[str] = [
    "A run body is {sessionId, scenario, options}; submit_solve forwards scenario/options verbatim. To run a SAVED scenario use list_scenarios, then submit_scenario / submit_scenarios (they build the body exactly like the browser).",
    "DSL precedence: scenario.constraintSpecs (when the key is present, even []) > scenario.customDsl > the model's RAGNAROK_CustomDSL sheet (first row, column 'text'), which is applied when neither scenario field is present.",
    "Pre-run guards (the run is refused with a sentence saying what to fix): empty/inverted snapshot window; DSL text that does not parse; an enabled carrier constraint whose carrier no generator uses; plus the model validator's errors. Use validate_model first.",
    "Every config block is a no-op unless its enabled flag is true; omit a block to leave the feature off. A partially specified block takes the default of a missing field where it has one (see 'default' per field); a field without one that the feature needs stops the run by name.",
    "Study modes that replace the LP (powerFlowConfig, marketSimConfig, contingencyConfig) and the add-on analyses (mga, merchant, bidStrategy, assetSwap, ess, ppa) layer on a normal solve or on stored results; see each block's meaning.",
    "Scenario presets live in the model sheet RAGNAROK_Scenarios (row: id, label, active, notes, json = the preset fields without id/label/notes); carbon schedules in RAGNAROK_CarbonSchedules (id, name, json = [{year, price}]); DSL in RAGNAROK_CustomDSL.",
]


def _default_for(block: str, field_path: str) -> Any:
    """Default of a block's direct field, from the preset defaults (one source of truth)."""
    if "." in field_path:
        return None
    return sp.CONFIG_BLOCKS[block][0]().get(field_path.replace("[]", ""))


def _build_block_entries() -> list[RunOption]:
    out: list[RunOption] = []
    for block, fields in _FIELDS.items():
        meaning, reader = _BLOCK_INFO[block]
        out.append(RunOption(f"options.{block}", "object", meaning, sp.CONFIG_BLOCKS[block][0](), reader=reader, group=block))
        for fpath, info in fields.items():
            typ, unit, desc = info[0], info[1], info[2]
            allowed = info[3] if len(info) > 3 else None
            path = f"options.{block}.{fpath}"
            source = "ui"
            r = reader
            if path in _UNREAD_NESTED:
                source = "unread"
                r = "none (sent by the UI, not read by the backend)"
            out.append(
                RunOption(path, typ, desc, _default_for(block, fpath), unit, allowed, r, source, group=block)
            )
    return out


def _all_entries() -> list[RunOption]:
    """Every entry; collected again only after a module added one (:func:`register_options`)."""
    return list(_collected(tuple(e.path for e in EXTRA_OPTIONS)))


@lru_cache(maxsize=1)
def _collected(_extra: tuple[str, ...]) -> tuple[RunOption, ...]:
    entries: list[RunOption] = []
    for e in _SCENARIO:
        e.group = e.group or "scenario"
        entries.append(e)
    for e in _SCALARS:
        e.group = e.group or e.path.split(".")[1].split("[")[0]
        entries.append(e)
    entries.extend(_build_block_entries())
    for e in _API_ONLY:
        e.group = e.path.split(".")[1]
        entries.append(e)
    entries.extend(EXTRA_OPTIONS)
    for e in entries:
        for bound, value in _RANGES.get(e.path.removeprefix("options."), {}).items():
            setattr(e, bound, value)
    return tuple(entries)


def all_entries() -> list[RunOption]:
    """Every documented key (built-in plus :func:`register_options` extras)."""
    return _all_entries()


def documented_paths() -> set[str]:
    return {e.path for e in _all_entries()}


def top_level_keys() -> dict[str, list[str]]:
    """``{"scenario": [...], "options": [...]}`` - the names directly under each section."""
    keys: dict[str, set[str]] = {"scenario": set(), "options": set()}
    for e in _all_entries():
        section, _, rest = e.path.partition(".")
        head = rest.split(".")[0].replace("[]", "")
        if section in keys:
            keys[section].add(head)
    return {k: sorted(v) for k, v in keys.items()}


def validate_options_patch(patch: dict[str, Any]) -> list[str]:
    """Sentences for any top-level key of ``patch`` that is not a documented ``options`` key."""
    if not patch:
        return []
    valid = set(top_level_keys()["options"])
    unknown = sorted(k for k in patch if k not in valid)
    if not unknown:
        return []
    return [f'unknown option(s) {", ".join(unknown)}; valid options keys: {", ".join(sorted(valid))}.']


def _index_row(group: str, entries: list[RunOption]) -> dict[str, Any]:
    head = next((e for e in entries if e.path.count(".") == 1 and not e.path.endswith("[]")), entries[0])
    return {
        "key": group,
        "type": head.type,
        "default": head.default,
        "meaning": head.meaning,
        "fields": len([e for e in entries if e.path != head.path]),
    }


def build_reference(key: str | None = None) -> dict[str, Any]:
    """The reference document.

    ``key=None`` returns the compact index (one row per top-level key: type, default,
    meaning, number of nested fields) plus ``notes``; ``key="essConfig"`` (also
    ``"scenario.constraints"`` / ``"options.solverType"``) returns every field of that key.
    """
    entries = _all_entries()
    if key:
        section, wanted = None, key
        for prefix in ("scenario", "options"):
            if key.startswith(prefix + "."):
                section, wanted = prefix, key[len(prefix) + 1:]
        wanted = wanted.replace("[]", "")
        matches = []
        for e in entries:
            e_section, rest = e.path.split(".", 1)
            rest = rest.replace("[]", "")
            if (section is None or e_section == section) and (rest == wanted or rest.startswith(wanted + ".")):
                matches.append(e)
        if not matches:
            valid = top_level_keys()
            raise KeyError(
                f'unknown run-option key "{key}"; valid: scenario: {", ".join(valid["scenario"])}; '
                f'options: {", ".join(valid["options"])}'
            )
        return {"key": key, "fields": [e.to_dict() for e in matches], "notes": NOTES}
    groups: dict[str, list[RunOption]] = {}
    for e in entries:
        section, rest = e.path.split(".", 1)
        head = rest.split(".")[0].replace("[]", "")
        groups.setdefault(f"{section}.{head}", []).append(e)
    index = []
    for gkey, es in groups.items():
        es_sorted = sorted(es, key=lambda e: e.path.count(".") + e.path.count("[]"))
        index.append(_index_row(gkey, es_sorted))
    return {
        "index": index,
        "metrics": {m: {"unit": u, "needsCarrier": nc, "meaning": d} for m, (u, nc, d) in _METRIC_UNITS.items()},
        "notes": NOTES,
        "howToRead": "Call describe_run_options(key=<key>) for every nested field of one key, e.g. 'options.essConfig' or 'scenario.constraints'. A number given as null is not set, never 0: the run uses its default.",
    }
