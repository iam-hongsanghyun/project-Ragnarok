"""The run-options reference: every key a run submission carries, in one place.

``POST /api/queue`` / ``/api/validate`` take ``{sessionId, scenario,
options}``. The browser fills them from a scenario preset
(``frontend/.../run/scenarios/logic/buildRunPayload.ts``); this module documents each
key and nested field once - type, default, unit, allowed values, meaning, and the
backend reader that consumes it - and the MCP ``describe_run_options`` tool serves it.

One source of truth:

* a block of options is stated by the module that owns it, with its default and its fields (:mod:`backend.app.hook_registry.statements`),
* the tables below hold what belongs to no module: the scenario, the window, the solver,
* ``backend/tests/run/test_run_options_reference.py`` fails when the frontend sends a key
  (``buildRunPayload.ts``, ``App.tsx`` batch ``runLabel``, the ``app/types`` config
  interfaces) that this reference lacks, or a default drifts from ``scenarios.ts``.

Extension point: another module that adds a run option calls
:func:`register_options` with its entries (see :data:`EXTRA_OPTIONS`); no edit of the
tables below is needed. Entry shape: :class:`RunOption`.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Any

from backend.app.hook_registry.table import use

module_hooks = use("hook_registry.module_hooks")
statements = use("hook_registry.statements")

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
    #: The reader takes the words of ``allowed`` in capitals too.
    any_case: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", False) or k == "default" or (k in ("least", "above", "most") and v is not None)}


#: path below ``options.`` -> the range of the number, where the reader has one.
_RANGES: dict[str, dict[str, float]] = {
    "snapshotStart": {"least": 0}, "snapshotEnd": {"least": 0}, "snapshotWeight": {"least": 1}, "solverThreads": {"least": 0},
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
    RunOption("options.limits", "object", "The user's limits on study size (Settings > Limits), each below. An absent key = no limit; a limit that cuts a study is named in its notes.", None, reader="backend/app/project_settings/limits.py"),
    RunOption("options.thresholds", "object", "The thresholds of Settings > Thresholds: thresholdSupplyGapShare, thresholdSupplyGapMw, thresholdSocPenaltyFactor, thresholdSocPenaltyShedShare, thresholdSocPenaltyNoCost, thresholdCongestedPct, thresholdValueMax, thresholdValueMin. An absent key = the default of the setting.", None, reader="backend/app/setting_defaults/thresholds.py"),
    *(RunOption(f"options.thresholds.{key}", "number | null", f"{label}. {meaning}", value, unit, reader="backend/app/setting_defaults/thresholds.py")
      for key, (label, unit, value, meaning) in use("project_settings.THRESHOLDS").items()),
    RunOption("options.solverType", "string", "HiGHS LP method: auto lets HiGHS pick; hipo uses HiPO where the build has it, else ipm. Applies to solverName highs and tz-highs.", "auto", allowed=["auto", "simplex", "ipm", "pdlp", "hipo"], any_case=True, reader=_RESULTS + " (_build_solver_options)"),
    RunOption("options.solverThreads", "integer", "HiGHS threads. 0 = automatic: the queue splits the machine's cores between concurrent solves.", 0, "threads", reader=_RESULTS + " (_build_solver_options), run/queue/queue.py (_resolve_cores)"),
    RunOption("options.solveAcceptance", "string", "lenient also accepts a validated solve whose HiGHS condition is 'unknown' (interior point without crossover); strict needs condition 'optimal'.", "lenient", allowed=["lenient", "strict"], any_case=True, reader=_RESULTS),
    RunOption("options.objectiveAutoScale", "boolean", "Pass HiGHS user_objective_scale=-1 (results-neutral; faster on wide cost ranges). The UI sends true; absent means off.", False, reader=_RESULTS + " (_build_solver_options)"),
    RunOption("options.buildVersion", "integer", "Build schema the run was built under (2 = PyPSA cost semantics; 3 = carbon price as an objective term and e_sum / GlobalConstraint constants as PyPSA horizon totals). 4 = no run-time stride, test-run sampling and rolling in hours as modules, ramps and UC times in RAGNAROK_TimeUnits, PyPSA's own ramp constraint and load shedding. 5 = fom_cost is money per year. Stamped by the server on every stored run; a run without it is re-derived through the legacy-run migration (including the old stride). Not sent by the UI.", None, source="api", reader=_NETWORK),
]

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


def _block_entries(key: str, stated: Any) -> list[RunOption]:
    """The entries of one setting that a module states (:class:`backend.app.hook_registry.statements.RunSetting`)."""
    block = stated.default()
    out = [RunOption(f"options.{key}", "object", stated.meaning, block, reader=stated.reader, group=key)]
    for at, (typ, unit, meaning, *allowed) in stated.fields.items():
        unread = at in stated.unread
        out.append(RunOption(
            f"options.{key}.{at}", typ, meaning, None if "." in at else block.get(at.replace("[]", "")), unit, allowed[0] if allowed else None,
            "none (sent by the UI, not read by the backend)" if unread else stated.reader, "unread" if unread else "ui", group=key, any_case=at in stated.any_case,
        ))
    return out


def _all_entries() -> list[RunOption]:
    """Every entry; collected again only after a module added one (:func:`register_options`)."""
    return list(_collected(tuple(e.path for e in EXTRA_OPTIONS), tuple(statements.run_settings().values()), tuple(h for h in module_hooks.hooks("option_choices") if h.hook_id != "reference"), statements.inputs()))


def _numbers_of_modules() -> Iterator[RunOption]:
    """The limits of Settings > Limits and the numbers of Settings > Calculation that a run reads."""
    for key, (label, unit, meaning) in use("project_settings.limits").every().items():
        yield RunOption(f"options.limits.{key}", "number | null", f"{label}. {meaning}", None, unit, reader="backend/app/project_settings/limits.py", group="limits")
    for key, numbers in use("project_settings.module_configs").every().items():
        if not numbers.in_a_run:
            continue
        where = "backend/app/project_settings/module_configs.py"
        yield RunOption(f"options.{key}", "object", f"{numbers.label}, numbers of the calculation (Settings > Calculation), where the run states none of its own.", None,
                        source="ui", reader=where, group=key)
        for name, field in numbers.fields.items():
            kind = "string" if field.choices else "integer" if field.whole else "number"
            yield RunOption(f"options.{key}.{name}", kind, f"{field.label}. {field.meaning}", field.default, field.unit or None, allowed=list(field.choices) or None,
                            source="ui", reader=where, group=key)


@lru_cache(maxsize=1)
def _collected(_extra: tuple[str, ...], settings: tuple[Any, ...], rows: tuple[Any, ...], _inputs: tuple[Any, ...]) -> tuple[RunOption, ...]:
    entries: list[RunOption] = []
    for e in _SCENARIO:
        e.group = e.group or "scenario"
        entries.append(e)
    for e in _SCALARS:
        e.group = e.group or e.path.split(".")[1].split("[")[0]
        entries.append(e)
    for setting in settings:
        if setting.fields:
            entries.extend(_block_entries(setting.key, setting))
        entries.extend(RunOption(**row, group=row["path"].split(".")[1]) for row in setting.beside)
    entries.extend(_numbers_of_modules())
    known = {e.path for e in EXTRA_OPTIONS}
    # Options that a module states as rows have no default: blank keeps what the study does without them.
    entries.extend(RunOption(**{"default": None, **row}) for hook in rows for row in hook.fn() if row["path"] not in known)
    entries.extend(EXTRA_OPTIONS)
    ranges = {**_RANGES, **{f"{setting.key}.{at}": bounds for setting in settings for at, bounds in setting.bounds.items()}}
    for e in entries:
        for bound, value in ranges.get(e.path.removeprefix("options."), {}).items():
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
