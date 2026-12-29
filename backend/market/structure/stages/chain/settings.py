"""The chain module's settings: every tuning number of the path rule, set by the user.

They live in the project's app state under :data:`STATE_KEY` (``{"band": 0.25, ...}``), are edited on the Chain tab or with
the MCP tool ``set_chain_settings``, and are copied into ``options.chainSettings`` when a run is submitted.
A key that is not stored shows its starting value from :class:`.paths.Settings`.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from .paths import METHODS, SHEET, Settings

app_state = use("project_settings.app_state")

STATE_KEY = "ragnarok:chain:settings"
OPTION_KEY = "chainSettings"


@dataclass(frozen=True)
class Spec:
    key: str
    field: str  # of paths.Settings
    unit: str
    label: str
    meaning: str
    effect: str = ""
    choices: tuple[str, ...] = ()
    low: float = 0.0
    high: float = math.inf  # exclusive
    group: str = "follow"  # "follow": how a rolling run follows a plan; "mt": how an MT run makes one; "report": when to warn; "pasa": placing maintenance; "lt": choosing capacities; "outages": units that fail; "network": regions of PASA; "loop": LT builds until PASA measures the target; "periods": what an investment period hands to the next; "water": the value of water MT gives to ST; "sddp": how SDDP finds it
    whole: bool = False  # only whole numbers
    text: bool = False  # any text


SPECS: tuple[Spec, ...] = (
    Spec("method", "method", "", "How a run follows a plan",
         "target: leave the plan when that is worth more than its price, within the band. hard: never past the plan. price: only "
         "the plan's price guides the run. A plan may state its own.",
         "Measured on a 60-day test system, six cases: hard stayed within 0.1 % of the full solve; price drifted far from the plan "
         "when a CO2 limit was tight.",
         choices=METHODS),
    Spec("band", "band", "share of the price", "Price band of target",
         "Going past the plan costs price x (1 + band); staying short of it earns price x (1 - band). Wider = closer to the plan. "
         "From 1 on, staying short of it costs too, so the run keeps near the plan on both sides. A plan may state its own.",
         "Measured on a 60-day test system, six cases. 0.25: within 0.01 % of the full solve in five cases, but 5 to 9 % dearer, "
         "with load shed, at the tightest CO2 limit. 0.5: within 0.02 % in all six."),
    Spec("priceFloor", "price_floor", "currency per MWh or tCO2", "Price when the plan's price is 0",
         "With target, going past a plan that has no price costs at least this much, so that equal choices follow the plan."),
    Spec("priceCapShare", "price_cap_share", "share", "Highest price, as a share of load shedding",
         "Prices are capped at this share of what avoided load shedding is worth. Below 1, following a plan is never worth "
         "shedding load; from 1 on it can be. Not used when priceCap is stated."),
    Spec("priceCap", "price_cap", "currency per MWh of power", "Highest price, stated",
         "The most that keeping to a plan may be worth, per MWh of power. For a CO2 limit it is divided by the highest emission factor of the limit (tCO2 per MWh), for a "
         "storage multiplied by its discharge efficiency. Replaces priceCapShare, and also holds in a run without load shedding. Blank: priceCapShare."),
    Spec("mtUpdate", "mt_update", "", "Make the plan again during ST",
         "off: ST follows the plan MT made before it. every: MT is solved again for the rest of the run after every few windows, from what is left of the limits, "
         "the storage levels and the units that are out then. deviation: only when ST has left a plan, or when other units are out than the plan assumed. both: "
         "either. Each time is one more MT solve. Outages after the coming window are not known; the new plan has their mean.",
         "Measured on a 60-day test system with ten outage samples and a tight CO2 limit, cost above a solve that knows the outages: hard 6.8 %, made again before "
         "every window 5.9 % (dearer in two samples, with more load shed); target with band 0.25 29.4 % and 8.0 %. With deviation at 5 % and 5 % little changed.",
         choices=("off", "every", "deviation", "both")),
    Spec("mtUpdateWindows", "mt_update_windows", "windows", "Make it again after",
         "Used by every and both. 1: before every window.", low=1.0, whole=True),
    Spec("mtUpdatePct", "mt_update_pct", "%", "Make it again when ST has left a plan by more than",
         "Used by deviation and both. Distance at the start of a window, as a share of the plan's largest value."),
    Spec("mtUpdateOutPct", "mt_update_out_pct", "% of peak load", "Make it again when capacity out differs from the plan by more than",
         "Used by deviation and both. Mean over the coming window of the capacity that is out, against what the plan assumed for it. With hard, ST stays "
         "on its plan and sheds load, so the setting before does not notice an outage."),
    Spec("stepHours", "step_hours", "h", "Time step of the MT run",
         "The year is solved once on blocks of this length, each with the mean of its hours. Longer = faster and coarser. A step "
         "not longer than the model's own leaves the snapshots as they are.",
         low=0.25, group="mt"),
    Spec("commitment", "commitment", "", "Unit commitment in the MT run",
         "off: units run anywhere between 0 and full load, without start-up costs. relaxed: the on/off decisions of the model as "
         "shares between 0 and 1. Both stay linear, so every limit has a price.",
         choices=("off", "relaxed"), group="mt"),
    Spec("minStorageHours", "min_storage_hours", "h at full power", "Smallest storage that gets a level plan",
         "Storage that empties faster is left to the look-ahead of the rolling run. Storage units with natural inflow always get a "
         "plan.", group="mt"),
    Spec("unusedLimit", "unused_limit", "", "What an MT plan does with an unused part of a limit",
         "hours: what MT leaves unused of a <= limit is spread evenly over the hours, so ST may use it at any time. use: it is spread in proportion to what MT uses, so most of it "
         "is there when most is needed. Period budgets, global constraints and e_sum_max of generators.", choices=("hours", "use"), group="mt"),
    Spec("negativeWaterValues", "negative_water_values", "", "Water that is worth less than nothing",
         "zero: a value of stored energy below 0 is planned as 0. keep: the plan has the value below 0, so ST is paid for a lower level where water must be spilled at a cost. "
         "The notes of the MT run say where values below 0 were found.", choices=("zero", "keep"), group="water"),
    Spec("inflowScenarios", "inflow_scenarios", "", "Water values from several inflow scenarios",
         "off: MT is solved once, with the inflow of the model. on: MT is solved for each inflow scenario of the project (sheet RAGNAROK_InflowScenarios), and ST "
         "gets the mean of their plans by probability: the value of stored water, the levels, and the use and price of limits. To let the mean value of water alone "
         "guide storage, set the method of storage plans to price; target and hard also hold ST near the mean level. Each scenario knows its own future, "
         "so the value of keeping water back is usually too low. sddp: the scenarios are what can happen in each stage of the run, and nobody knows the next "
         "stage. MT finds the future cost of water as a function of all levels, and ST adds that function at the end of each window. Reservoirs of a cascade are "
         "then always counted. A plan or a link that states a method of its own follows the mean level and value instead.",
         "One more MT solve for each scenario that differs from the inflow of the model, and again at each update with mtUpdate. sddp solves the stages many "
         "times after that; the run says how long it took.",
         choices=("off", "on", "sddp"), group="water"),
    Spec("cascadePlans", "cascade_plans", "", "Plans for the reservoirs of a hydro cascade",
         "off: MT makes no plan for a reservoir that counts water; its end volume on the hydro cascade is what holds it. on: it gets a level in 1000 m3 and a value "
         "per 1000 m3, which holds what the water earns at every dam below.",
         choices=("off", "on"), group="water"),
    Spec("sddpStageHours", "sddp_stage_hours", "h", "Length of a stage",
         "The inflow of a stage is known when the stage begins, that of later stages is not. Shorter = less is known ahead and more stages to solve. 168: a week.",
         low=1.0, group="sddp"),
    Spec("sddpWindowEnds", "sddp_window_ends", "", "Also cut where an ST window ends",
         "on: the future cost is also worked out at the end of each ST window, look-ahead included. The inflow stays the same on both sides of such a point. off: ST takes the "
         "stages before and after the end of its window, weighted by distance.",
         "On is exact where the window ends, and has more points to solve.", choices=("on", "off"), group="sddp"),
    Spec("sddpPersistence", "sddp_persistence", "chance", "Chance that a dry or wet stage goes on",
         "0: each stage draws its inflow anew by the probabilities of the scenarios. Above 0: with this chance the next stage has the same scenario, otherwise it is drawn anew. "
         "Closer to 1 = a dry year stays dry.", high=1.0, group="sddp"),
    Spec("sddpSamples", "sddp_samples", "paths", "Sampled paths per iteration",
         "Each path is one series of inflows. More paths add more cuts per iteration, and each iteration takes longer.", low=1.0, group="sddp", whole=True),
    Spec("sddpIterations", "sddp_iterations", "iterations", "Most iterations",
         "SDDP stops here even when it has not converged; the result then says so.", low=1.0, group="sddp", whole=True),
    Spec("sddpTolerancePct", "sddp_tolerance_pct", "%", "Tolerance",
         "SDDP ends when the lower bound has risen by less than this and the simulated cost agrees with it within this and its confidence interval.",
         group="sddp"),
    Spec("sddpStableIterations", "sddp_stable", "iterations", "Iterations without progress before it checks",
         "The lower bound has to stay within the tolerance for this many iterations before the cost is simulated.", low=1.0, group="sddp", whole=True),
    Spec("sddpSimulations", "sddp_simulations", "paths", "Simulated paths",
         "Paths for the simulated cost, the mean levels and values, and the range of levels. When there are not more possible paths than this, all are "
         "solved and nothing is drawn.", low=2.0, group="sddp", whole=True),
    Spec("sddpConfidencePct", "sddp_confidence_pct", "%", "Confidence of the interval",
         "Of the interval of the simulated cost.", low=1.0, high=100.0, group="sddp"),
    Spec("sddpSeed", "sddp_seed", "", "Random seed of SDDP", "The same seed gives the same paths and the same result.", group="sddp", whole=True),
    Spec("sddpPenalty", "sddp_penalty", "x the highest cost", "Price of a level that cannot be kept",
         "A stage that has no solution from the level it gets may leave that level at this price, and the stages before learn to avoid it. Too low: levels are left "
         "in earnest, and the result says so.", low=1.0, group="sddp"),
    Spec("ltStepHours", "lt_step_hours", "h", "Time step of the LT run",
         "Capacities are chosen on blocks of this length, each with the mean of its hours. Peaks shorter than a block are not seen, so a "
         "longer step builds less.", low=0.25, group="lt"),
    Spec("ltCommitment", "lt_commitment", "", "Unit commitment in the LT run",
         "off: units run anywhere between 0 and full load, without start-up costs. relaxed: the on/off decisions as shares between 0 and 1.",
         choices=("off", "relaxed"), group="lt"),
    Spec("gapWarnPct", "gap_warn_pct", "%", "Warn when ST and MT differ in cost by more than",
         "Cost of the ST run against the MT run it followed. MT is coarser and usually cheaper, so some difference is normal.", group="report"),
    Spec("planWarnPct", "plan_warn_pct", "%", "Warn when ST leaves a plan by more than",
         "Largest distance to the plan at any time, as a share of the plan's largest value.", group="report"),
    Spec("placeMethod", "place_method", "", "How maintenance is placed",
         "rule: the hardest and largest units first, each on the days with the lowest net load. exact: the lowest possible peak, solved "
         "as a MILP. The rule also turns to exact when it leaves an outage without a place.",
         choices=("rule", "exact"), group="pasa"),
    Spec("placeSeconds", "place_seconds", "s", "Longest time for one exact solve",
         "When the time is up, the best placement found so far is used.", low=1.0, group="pasa"),
    Spec("zeroRunHours", "zero_run_hours", "h", "Zeros in p_max_pu that count as an outage",
         "A unit whose p_max_pu is 0 for at least this long without a break already has its outage, and gets no other. Never read from "
         "wind and solar. The column maintenance_source (series, place, none) overrules it for one unit.", low=1.0, group="pasa"),
    Spec("pasaReserve", "pasa_reserve", "", "Operating reserve in PASA",
         "off: all available power can serve load. on: the operating reserve of the run settings is kept free: LOLE, unserved energy and the ranking of "
         "outage samples count only the power that is left, and maintenance goes where room is left after it. The requirement is the one LT, MT and ST "
         "hold; its largest unit counts with its rating also while it is out. Does nothing when the run holds no reserve.",
         "On is stricter: LOLE rises, and LT builds more to reach the same target.",
         choices=("off", "on"), group="pasa"),
    Spec("pasaNetwork", "pasa_network", "", "Transmission limits in PASA",
         "off: power can go anywhere, as on one bus. column: the buses form regions by a column of the sheet buses. auto: PASA makes the regions, so that the weakest ties "
         "lie between them. With regions, LOLE, unserved energy and the ranking of outage samples count what the lines, transformers and links between them can carry; power inside "
         "a region is not limited. Voltage angles and losses of the sender are left out, so the shortfall is a lower estimate. The placement of maintenance does not use it.",
         "On is stricter: LOLE stays the same or rises.",
         choices=("off", "column", "auto"), group="network"),
    Spec("pasaRegionColumn", "pasa_region_column", "column of buses", "Column that names the region",
         "Used with column: one region for each value, such as a province or a price zone.", group="network", text=True),
    Spec("pasaPowerFactor", "pasa_power_factor", "MW per MVA", "Power factor of lines and transformers",
         "What a line or transformer between regions carries is its rating times this. 1: 1 MVA carries 1 MW.", group="network"),
    Spec("pasaRegions", "pasa_regions", "regions", "Number of regions",
         "Used with auto. Buses are joined, the strongest tie first, until this many regions are left. n regions have 2^n - 1 cuts, and each is worked out for every sample and "
         "snapshot: one more region doubles the time.", low=1.0, group="network", whole=True),
    Spec("outages", "outages", "", "Forced outages in Run chain",
         "off: no unit ever fails. average: every unit is smaller by its outage rate, all the time. samples: units fail at drawn times, and ST is "
         "solved once for each sample; LT and MT use the average, since they must not know when a unit fails. Dispatchable generators fail, and "
         "links that state a forced_outage_rate.",
         choices=("off", "average", "samples"), group="outages"),
    Spec("outageSamples", "outage_samples", "ST runs", "Number of outage samples",
         "Each sample is one more ST run, one after the other. More samples narrow the standard error, which falls with the square root of their number. "
         "One sample is an example, not an average.", low=1.0, group="outages", whole=True),
    Spec("outagePick", "outage_pick", "", "Which outage samples ST solves",
         "first: the first ones drawn. middle, groups: PASA draws more of them (loleSamples), ranks them by unserved energy and then by the smallest "
         "reserve margin, with the system as one bus or as regions (pasaNetwork), and cuts the ranking into as many equal groups as ST has runs. middle: the sample in the middle "
         "of each group; with one run, the middle of the ranking. groups: one at random from each group, which keeps the mean fair.",
         choices=("first", "middle", "groups"), group="outages"),
    Spec("outageRankBy", "outage_rank_by", "", "What the ranking of outage samples goes by",
         "Used by middle and groups. unserved: unserved energy, then the smallest reserve margin. hours: hours with a shortfall, then unserved energy. margin: the smallest reserve "
         "margin, then unserved energy.", choices=("unserved", "hours", "margin"), group="outages"),
    Spec("outageShown", "outage_shown", "", "Which outage sample is shown in full",
         "mean: the sample with cost nearest the mean. median: the one in the middle of the costs. highest, lowest: the dearest or the cheapest one. Mean and range over all "
         "samples do not depend on it.", choices=("mean", "median", "highest", "lowest"), group="outages"),
    Spec("outageSeed", "outage_seed", "", "Random seed of the outages",
         "The same seed gives the same outages, sample by sample. Another seed gives other samples.", group="outages", whole=True),
    Spec("defaultOutageRate", "default_outage_rate", "share of time", "Outage rate of a generator that states none",
         "Used where the column forced_outage_rate is blank. 0: such a unit is never out in full.", high=1.0, group="outages"),
    Spec("defaultRepairHours", "default_repair_hours", "h", "Mean length of an outage of a unit that states none",
         "Used where the column mean_time_to_repair is blank, also for a partial outage without a length of its own.", low=0.25, group="outages"),
    Spec("largeUnitWarnPct", "large_unit_warn_pct", "% of peak load", "Warn when one unit is larger than",
         "A row that stands for several units must not fail as one. The column outage_unit_mw gives the size of one unit (MW).", group="outages"),
    Spec("adequacyLoop", "adequacy_loop", "", "Build to a reliability target",
         "off: LT builds the cheapest mix, and nothing checks whether it is enough when units fail. on: PASA draws outages on the capacities LT chose and "
         "measures the hours per year without enough power (LOLE). Above the target, LT is solved again and must build more firm capacity.",
         choices=("off", "on"), group="loop"),
    Spec("reliabilityMeasure", "reliability_measure", "", "What the reliability target measures",
         "lole: hours per year with too little power (loleTarget). eue: energy per year that is not served (eueTarget). Capacity credits are searched by the same measure.",
         choices=("lole", "eue"), group="loop"),
    Spec("eueTarget", "eue_target", "MWh per year", "Reliability target (EUE)",
         "Used by eue: energy per year that is not served, on average over the outage samples. There is no starting value; state it.", group="loop"),
    Spec("loleTarget", "lole_target", "h per year", "Reliability target (LOLE)",
         "Used by lole. Hours per year in which load may exceed the available power, on average over the outage samples. Lower = more capacity. In a pathway it holds in every investment period.", high=8760.0, group="loop"),
    Spec("loleSamples", "lole_samples", "samples", "Outage samples of PASA",
         "Samples on which LOLE is measured, and how many PASA ranks for ST (outagePick). No dispatch is solved for them. More samples narrow the standard error.", low=1.0, group="loop", whole=True),
    Spec("loleSeed", "lole_seed", "", "Random seed of these samples",
         "The same seed gives the same outages in every pass. Another seed shows how far the result depends on the draw. Equal to outageSeed, these are the samples that ST draws from too.", group="loop", whole=True),
    Spec("maxRounds", "max_rounds", "LT runs", "Most times LT is solved again",
         "After that the chain goes on with the pass that has the lowest LOLE (in a pathway: in its worst period), and the results say that the target is not met. 0: only measure.",
         group="loop", whole=True),
    Spec("toleranceMw", "tolerance_mw", "MW", "Missing firm capacity that is close enough",
         "The loop also ends when less than this is missing. The larger of this and the next setting counts.", group="loop"),
    Spec("tolerancePct", "tolerance_pct", "% of peak load", "The same, as a share of peak load",
         "The loop also ends when less than this share of the peak load is missing.", high=100.0, group="loop"),
    Spec("creditSteps", "credit_steps", "halvings", "Search steps for one capacity credit",
         "The credit of wind, solar and storage units is searched by halving a range. Each step halves the error and measures LOLE once more: 10 steps "
         "find the credit to a thousandth. An asset with a number in the column capacity_credit has that credit and is not searched.", low=1.0, group="loop", whole=True),
    Spec("splitLimits", "split_limits", "", "How a limit over all periods is divided",
         "use: each period gets what LT used in it, and what is left is divided by years. years: each period gets a part by its years, whatever LT used. Holds for "
         "global_constraints, e_sum_max and e_sum_min; period budgets and custom constraints are divided by use. Without an LT stage always by years.",
         choices=("use", "years"), group="periods"),
    Spec("carryLimits", "carry_limits", "", "Pass unused limits to later periods",
         "off: what a period leaves unused of its part of a <= limit over all periods is lost. on: it is added to the parts of the later periods, "
         "divided by their years; a period that used more than its part leaves them less. A limit stated for one period is never passed on, "
         "nor is a part of a period budget or of a custom constraint. The "
         "periods then run one after the other, and one that fails ends the chain.",
         choices=("off", "on"), group="periods"),
    Spec("carryStorage", "carry_storage", "", "Pass storage levels to the next period",
         "off: every storage starts each period at the level the model states. on: it starts at the level it had at the end of the period before, in LT "
         "too, if it exists in both. This only makes sense when the periods are consecutive years. MT and ST of a year do not know the next one, so a "
         "storage may end its year empty. The periods then run one after the other, and one that fails ends the chain.",
         choices=("off", "on"), group="periods"),
)
BY_KEY = {s.key: s for s in SPECS}


def clean(values: Any) -> dict[str, Any]:
    """``values`` checked; ``None`` and blank keys are dropped (starting value). A bad key or value is a 400."""
    if not isinstance(values, dict):
        raise HTTPException(status_code=400, detail="Chain settings must be an object {setting: value}.")
    out: dict[str, Any] = {}
    for key, raw in values.items():
        spec = BY_KEY.get(key)
        if spec is None:
            raise HTTPException(status_code=400, detail=f"Unknown chain setting {key!r}. Known: {', '.join(BY_KEY)}.")
        if raw is None or raw == "":
            continue
        if spec.choices:
            text = str(raw).strip().lower()
            if text not in spec.choices:
                raise HTTPException(status_code=400, detail=f"Chain setting {key}: {raw!r} is not one of {', '.join(spec.choices)}.")
            out[key] = text
            continue
        if spec.text:
            if str(raw).strip():
                out[key] = str(raw).strip()
            continue
        try:
            value = math.nan if isinstance(raw, bool) else float(raw)
        except (TypeError, ValueError):
            value = math.nan
        if not math.isfinite(value) or not spec.low <= value < spec.high:
            top = "" if math.isinf(spec.high) else f" and < {spec.high:g}"
            raise HTTPException(status_code=400, detail=f"Chain setting {key}: {raw!r} must be a number >= {spec.low:g}{top}.")
        if spec.whole and value != int(value):
            raise HTTPException(status_code=400, detail=f"Chain setting {key}: {raw!r} must be a whole number.")
        out[key] = value
    return out


def stored(state: dict[str, str] | None) -> dict[str, Any]:
    """What the project states (checked); a value that cannot be read is a 400, not a silent starting value."""
    raw = (state or {}).get(STATE_KEY)
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Project setting {STATE_KEY} is not valid JSON.") from None
    return clean(values)


def with_starting_values(values: dict[str, Any]) -> dict[str, Any]:
    start = Settings()
    return {s.key: values.get(s.key, getattr(start, s.field)) for s in SPECS}


def to_settings(values: dict[str, Any]) -> Settings:
    return Settings(**{BY_KEY[k].field: v for k, v in values.items()})


def of_run(options: dict[str, Any] | None) -> Settings:
    """The settings a run was submitted with (``options.chainSettings``), else the starting values."""
    return to_settings(clean((options or {}).get(OPTION_KEY) or {}))


def for_run(model: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """Every setting of a run: the stated option over the project's (from the run's own workbook) over the starting values."""
    rows = model.get(app_state.SHEET)
    project = stored(app_state.from_rows(rows)) if isinstance(rows, list) else {}
    return with_starting_values(project | clean(options.get(OPTION_KEY) or {}))


def freeze(data: dict[str, Any]) -> dict[str, Any]:
    """Submit hook: the run's settings = the stated option over the project's, checked and kept with the run."""
    model, options = data.get("model") or {}, data.get("options") or {}
    clean(options.get(OPTION_KEY) or {})
    if not model.get(SHEET):
        return data
    data["options"] = {**options, OPTION_KEY: for_run(model, options)}
    return data


def row(s: Spec, values: dict[str, Any]) -> dict[str, Any]:
    """One setting as the screen and MCP show it. ``startingValue`` is null for a setting that is not a chain setting (the windows of ST)."""
    start = getattr(Settings(), s.field, None) if s.key in BY_KEY else None
    return {
        "key": s.key, "label": s.label, "value": values.get(s.key, start), "startingValue": start, "isSet": s.key in values,
        "unit": s.unit, "meaning": s.meaning, "effect": s.effect, "choices": list(s.choices), "group": s.group, "whole": s.whole, "text": s.text,
        "min": None if s.choices or s.text else s.low, "below": None if s.choices or s.text or math.isinf(s.high) else s.high,
    }


def table(values: dict[str, Any]) -> list[dict[str, Any]]:
    """Every setting as the screen and MCP show it."""
    return [row(s, values) for s in SPECS]
