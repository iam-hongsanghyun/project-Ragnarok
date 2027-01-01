"""The required inputs of the run options, each stated once (see the package)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.hook_registry.table import use

from .choices import unknown_choices, unknown_in, unknown_names_in
from .message import is_given, missing, required
from .numbers import wrong_numbers

number = use("utils.number")
weather_driven = use("utils.weather_driven")

Block = dict[str, Any]
Need = Callable[[Block, dict[str, Any]], bool]


def _always(_cfg: Block, _model: dict[str, Any]) -> bool:
    return True


@dataclass(frozen=True)
class Input:
    """One required input.

    Attributes:
        block: options block it stands in; a dot leads into a block of that block (``marketSimConfig.strategic``).
        keys: its field. Several: one of them is enough.
        what: what it is, with its unit, as a sentence begins with it.
        place: where the screen has it.
        when: ``(block, model)``: whether a run with the block switched on needs it. ``None``: only the calculation can tell (which units lack a value
            of their own, whether demand is unserved), and it asks for it itself.
        per_unit: where each unit may state a value of its own instead.
        switch: the field that switches the block on; blank: the block counts as soon as it holds anything.
        verb: "are" for a name in the plural.
    """

    block: str
    keys: tuple[str, ...]
    what: str
    place: str
    when: Need | None = _always
    per_unit: str = ""
    switch: str = "enabled"
    verb: str = "is"

    @property
    def field(self) -> str:
        """The key an agent sets: ``essConfig.maxHours``."""
        return f"{self.block}.{' or '.join(self.keys)}"

    @property
    def where(self) -> str:
        place = f"{self.place} ({self.field})"
        return f"{self.per_unit}, or once for all in {place}" if self.per_unit else place

    def given(self, cfg: Block) -> bool:
        return any(is_given(cfg.get(key)) and cfg[key] != [] for key in self.keys)

    def error(self, of: str = "", why: str = "") -> ValueError:
        """The error for the missing input. ``of``: the units that lack it. ``why``: what makes the run need it, where that is not plain."""
        said = missing(f"{self.what} of {of}" if of else self.what, self.where, self.verb)
        return ValueError(f"{said} It is needed because {why}.") if why else said


# ── when ─────────────────────────────────────────────────────────────────────


def _above_zero(key: str) -> Need:
    return lambda cfg, _model: number(cfg.get(key)) > 0


def _is(key: str, *words: str, blank: str = "") -> Need:
    """Whether a choice is one of ``words``; an empty choice reads as ``blank``."""
    return lambda cfg, _model: str(cfg.get(key) or blank) in words


def _on(key: str) -> Need:
    return lambda cfg, _model: bool(cfg.get(key))


def _fixed_windows(cfg: Block, _model: dict[str, Any]) -> bool:
    """Windows of a fixed length need one; a window per calendar month has its own."""
    return str(cfg.get("window") or "hours").strip().lower() != "month"


def _reserve_share(cfg: Block, _model: dict[str, Any]) -> bool:
    # With regions, each states its own; they are checked together with the requirement they give.
    return cfg.get("requirementType") in ("fraction", "both") and not is_given(cfg.get("regionColumn"))


def _fixed_reserve(cfg: Block, _model: dict[str, Any]) -> bool:
    # A requirement for the forecast error of wind and solar is one too.
    errors = (cfg.get("windError"), cfg.get("solarError"), *(cfg.get("carrierErrors") or {}).values())
    return cfg.get("requirementType") == "fixed" and not is_given(cfg.get("regionColumn")) and not any(number(v) > 0 for v in errors)


def _one_elastic_step(cfg: Block, _model: dict[str, Any]) -> bool:
    return cfg.get("clearingModel") == "twoSided" and (not cfg.get("demandBids") or any(is_given(cfg.get(k)) for k in ("demandElasticFraction", "demandWtp")))


def _entered_costs(cfg: Block, model: dict[str, Any]) -> bool:
    """The replacement has no unit in the model to take its costs from, or the user wants the entered ones."""
    carrier = str(cfg.get("addCarrier") or "").strip()
    return bool(carrier) and (bool(cfg.get("useEnteredCosts")) or (bool(model) and carrier not in {str(g.get("carrier") or "") for g in model.get("generators") or []}))


def _nothing_to_credit(_cfg: Block, model: dict[str, Any]) -> bool:
    """Neither storage nor a weather-driven generator, the carriers that are credited unless others are named."""
    if not model or model.get("storage_units") or model.get("stores"):
        return False
    weather = weather_driven(model.get("carriers"))
    return not any(weather(str(g.get("carrier") or "")) for g in model.get("generators") or [])


def _always_out(cfg: Block, model: dict[str, Any]) -> bool:
    """Climate damage on top of the outage rate of a unit leaves it no hour in service."""
    uplift = cfg.get("forRateUplift")
    if not isinstance(uplift, dict):
        return False
    weather = weather_driven(model.get("carriers"))

    def total(unit: dict[str, Any]) -> float:
        own = unit.get("forced_outage_rate")
        if not is_given(own) and weather(str(unit.get("carrier") or "")):
            return 0.0  # it has a profile and no outages
        return number(own if is_given(own) else cfg.get("forcedOutageRate")) + number(unit.get("partial_outage_rate")) + number(uplift[str(unit["name"])])

    return any(total(g) >= 1 for g in model.get("generators") or [] if number(uplift.get(str(g.get("name")))) > 0)


def _forecast_error(cfg: Block, _model: dict[str, Any]) -> bool:
    return any(number(v) > 0 for v in (*(cfg.get(k) for k in ("loadErrorPct", "windErrorPct", "solarErrorPct")), *(cfg.get("carrierErrorPct") or {}).values()))


# ── the inputs ───────────────────────────────────────────────────────────────

_RESERVE = "Market > Reserves > Operating reserve"
_CAPACITY = "Market > Capacity > Capacity market"
_SIMULATION = "Market > Rules > Market simulation"
_ESS, _SWAP, _COMPANY = (f"Results > Company > {name}" for name in ("ESS business case", "Asset swap (repowering)", "Company / ownership"))
_PPA = "Results > Contracts > PPA contract"
_BID = "Results > Bidding > Bid strategy (market power)"
_RAMP = "Component > Generation > Plants > Ramp-rate limits"
_DAY_AHEAD = "Market > Day-ahead > Day-ahead and real time"
_RISK = "Market > Horizon > Risk (CVaR) and two-stage"
_FLEXIBLE = "Component > Demand > Flexible demand > Demand response"
_SAMPLING = "Market > Horizon > Simulation window, Sampled blocks (or Write sample, for a sample written into the workbook)"
_ROLLING = "Market > Horizon > Rolling horizon, or in the run setting"
#: Studies that draw outages: block -> its section.
OUTAGE_STUDIES = {"outageMcConfig": "Outage Monte Carlo", "elccConfig": "ELCC / capacity credit", "convergenceConfig": "Convergence sampling"}
_OWN_RAMP = "Time units (sheet RAGNAROK_TimeUnits) for each unit, where the unit 'unlimited' says that it has no limit"


def _requirement(*kinds: str) -> Need:
    return lambda cfg, _model: cfg.get("mode") not in (None, "", "fixed") and cfg.get("requirement") in kinds


INPUTS: tuple[Input, ...] = (
    Input("reserveConfig", ("requirementType",), "The kind of the reserve requirement (fraction, largestUnit, both, fixed)", _RESERVE),
    Input("reserveConfig", ("fraction",), "The reserve as a share of the load", _RESERVE, _reserve_share),
    Input("reserveConfig", ("requirementMw",), "The fixed reserve requirement (MW)", _RESERVE, _fixed_reserve),
    Input("reserveConfig", ("minStableLoad",), "The minimum stable load of a unit (share of its available output)", _RESERVE, _on("spinning")),
    Input("reserveConfig", ("reserveDurationHours",), "The time that storage or flexible demand must be able to hold the reserve (h)", _RESERVE,
          lambda c, _: bool(c.get("includeStorageUnits") or c.get("includeFlexDemand"))),
    Input("capacityMarketConfig", ("mode",), "The kind of the capacity market (clearing, fixed)", _CAPACITY),
    Input("capacityMarketConfig", ("requirement",), "What the requirement is stated as (peak, mw, target)", _CAPACITY, lambda c, _: c.get("mode") not in (None, "", "fixed")),
    Input("capacityMarketConfig", ("payment",), "The payment (currency per credited MW and year)", _CAPACITY, _is("mode", "fixed")),
    Input("capacityMarketConfig", ("marginPct",), "The margin over the highest load (%)", _CAPACITY, _requirement("peak")),
    Input("capacityMarketConfig", ("requirementMw",), "The requirement (MW of credited capacity)", _CAPACITY, _requirement("mw")),
    Input("marketSimConfig", ("voll",), "The value of lost load (currency/MWh)", _SIMULATION, None),
    Input("marketSimConfig", ("chargeQuantile",), "The charge quantile of the storage rule", _SIMULATION, None),
    Input("marketSimConfig", ("dischargeQuantile",), "The discharge quantile of the storage rule", _SIMULATION, None),
    Input("marketSimConfig", ("demandElasticFraction",), "The share of the demand that follows the price", _SIMULATION, _one_elastic_step),
    Input("marketSimConfig", ("demandWtp",), "The price that elastic demand is willing to pay (currency/MWh)", _SIMULATION, _one_elastic_step),
    Input("marketSimConfig.strategic", ("owner",), "The company whose bids are searched", _SIMULATION),
    Input("marketSimConfig.strategic", ("maxAdder",), "The highest adder on the bids (currency/MWh)", _SIMULATION, lambda c, _: c.get("strategy") != "withhold"),
    Input("marketSimConfig.strategic", ("maxWithholdPct",), "The largest share of the capacity to withhold", _SIMULATION, _is("strategy", "withhold")),
    Input("dayAheadConfig", ("errorPersistence",), "The persistence of the forecast error from hour to hour (0 to 1; 0 = every hour on its own)", _DAY_AHEAD, _forecast_error),
    Input("dayAheadConfig", ("errorCorrelation",), "The correlation of the forecast error between assets (0 to 1; 0 = every asset on its own)", _DAY_AHEAD, _forecast_error),
    Input("rollingConfig", ("horizonHours", "horizonSnapshots"), "The length of a rolling window (h)", f"{_ROLLING} rollingWindowHours", _fixed_windows),
    Input("rollingConfig", ("overlapHours", "overlapSnapshots"), "The overlap of the rolling windows (h; 0 = none)", f"{_ROLLING} rollingOverlapHours", _fixed_windows),
    Input("samplingConfig", ("mode",), "The kind of sampling (count, gap, average)", _SAMPLING),
    Input("samplingConfig", ("blockSize",), "The size of a sampled block (snapshots)", _SAMPLING),
    Input("samplingConfig", ("blockCount",), "The number of sampled blocks", _SAMPLING, _is("mode", "count")),
    Input("samplingConfig", ("gapSnapshots",), "The gap between sampled blocks (snapshots; 0 = none)", _SAMPLING, _is("mode", "gap")),
    Input("mgaConfig", ("slack",), "The cost slack (share of the least cost, 0 or more: 0.02 = up to 2 % dearer)", "Market > Horizon > Near-optimal (MGA)"),
    Input("riskPreference", ("alpha",), "The confidence level of the CVaR (0 to 1)", _RISK, switch=""),
    Input("riskPreference", ("omega",), "The weight of the CVaR (0 to 1)", _RISK, switch=""),
    Input("rampConfig", ("rampLimitUp",), "The upward ramp limit (ramp_limit_up, share of the capacity per hour)", _RAMP, None, _OWN_RAMP),
    Input("rampConfig", ("rampLimitDown",), "The downward ramp limit (ramp_limit_down, share of the capacity per hour)", _RAMP, None, _OWN_RAMP),
    Input("demandResponseConfig", ("shiftFraction",), "The share of the peak that can be shifted", _FLEXIBLE, None),
    Input("demandResponseConfig", ("maxShiftHours",), "The longest shift (h)", _FLEXIBLE, None),
    Input("demandResponseConfig", ("elasticFraction",), "The share of each load that follows the price", _FLEXIBLE, None),
    Input("demandResponseConfig", ("wtpMax",), "The highest price that elastic demand is willing to pay (currency/MWh)", _FLEXIBLE, None),
    Input("demandResponseConfig", ("elasticTiers",), "The number of steps of the demand curve", _FLEXIBLE, None),
    *(Input(block, (key,), what, f"Results > Reliability > {title}", None, f"the column {column} of the generators sheet for each unit")
      for block, title in OUTAGE_STUDIES.items() for key, column, what in (
          ("forcedOutageRate", "forced_outage_rate", "The forced outage rate (share of time, 0 = never out)"), ("mttrHours", "mean_time_to_repair", "The mean time to repair (h)"))),
    Input("elccConfig", ("carriers",), "The carriers to credit (needed in a model without storage and without a weather-driven carrier)",
          f"Results > Reliability > {OUTAGE_STUDIES['elccConfig']}", _nothing_to_credit, verb="are"),
    Input("outageMcConfig", ("readoutVariability",), "The relative spread of the renewable profiles", "Results > Reliability > Outage Monte Carlo", _on("includeRenewableEnsemble")),
    Input("outageMcConfig", ("maxTotalOutageRate",), "The highest total outage rate (the climate damage brings a unit to 1 or above: always out)",
          "Results > Reliability > Outage Monte Carlo", _always_out),
    Input("convergenceConfig", ("maintenanceWeeks",), "The weeks of planned maintenance of each unit per year", "Results > Reliability > Convergence sampling",
          _on("maintenanceEnabled"), verb="are"),
    Input("correlatedSamplingConfig", ("loadSensitivity", "renewableSensitivity", "inflowSensitivity", "loadStd", "renewableStd", "inflowStd"),
          "Any sensitivity or spread of demand, renewables or inflow (share)", "Results > Reliability > Correlated sampling"),
    Input("lmpDecompositionConfig", ("referenceBus",), "The reference bus", "Results > Prices > LMP decomposition", lambda c, _: str(c.get("referenceMode") or "").lower() == "bus"),
    Input("merchantConfig", ("owner",), "The owner whose assets are analysed", "Results > Bidding > Merchant (price-taker)"),
    Input("merchantConfig", ("priceSource",), "Where the price comes from (lmp = the prices of the run, series = a price of your own)",
          "Results > Bidding > Merchant (price-taker)"),
    Input("merchantConfig", ("flatPrice", "priceSeries"), "The price the assets sell at (currency/MWh)", "Results > Bidding > Merchant (price-taker)", _is("priceSource", "series")),
    Input("bidStrategyConfig", ("owner",), "The owner whose offers are marked up", _BID),
    Input("bidStrategyConfig", ("markup",), "The markup", _BID, lambda c, _: c.get("mode") != "optimal"),
    Input("bidStrategyConfig", ("maxMarkup",), "The highest markup to try", _BID, _is("mode", "optimal")),
    Input("assetSwapConfig", ("removeFilters", "removeCarrier"), "What is to be retired (a column of the generators sheet and its values)", _SWAP),
    Input("assetSwapConfig", ("addCarrier",), "The carrier of the replacement", _SWAP),
    Input("assetSwapConfig", ("addCapitalCost",), "The capital cost of the replacement (currency/MW per year)", _SWAP, _entered_costs),
    Input("assetSwapConfig", ("addMarginalCost",), "The marginal cost of the replacement (currency/MWh)", _SWAP, _entered_costs),
    Input("assetSwapConfig", ("addStorageHours",), "The duration of the paired storage (h)", _SWAP, _above_zero("addStorageMW")),
    Input("assetSwapConfig", ("addStorageCapexPerMW",), "The capital cost of the paired storage (currency/MW per year)", _SWAP, _above_zero("addStorageMW")),
    Input("essConfig", ("maxHours",), "The storage duration (h)", _ESS),
    Input("essConfig", ("capitalCostPerMW", "capitalCostPerMWh"), "The capital cost of the storage (currency per MW and year, or per MWh and year)", _ESS),
    Input("essConfig", ("minSizeMW",), "The smallest size to try (MW)", _ESS),
    Input("essConfig", ("maxSizeMW",), "The largest size to try (MW)", _ESS),
    # A cap pays above capPrice only: the strike is no part of it.
    Input("ppaConfig", ("strikePrice",), "The strike price (currency/MWh)", _PPA, lambda c, _: c.get("structure") != "cap"),
    Input("ppaConfig", ("capPrice",), "The cap price (currency/MWh)", _PPA, _is("structure", "cap", "collar")),
    Input("ppaConfig", ("owner",), "The owner whose generation backs the contract", _PPA, _is("volumeType", "generation", blank="generation")),
    Input("ppaConfig", ("settlementBus",), "The bus the contract is settled at", _PPA, _is("settlement", "bus")),
    Input("ppaConfig", ("flatMW",), "The block of the contract (MW)", _PPA, _is("volumeType", "flat")),
    Input("financeConfig", ("interestRate",), "The interest rate of the loan (share per year)", _COMPANY, _above_zero("gearing"), switch=""),
    Input("financeConfig", ("tenorYears",), "The tenor of the loan (years)", _COMPANY, _above_zero("gearing"), switch=""),
    Input("financeConfig", ("defaultLifetimeYears",), "The lifetime (years)", _COMPANY, None, "the column lifetime of its sheet", switch=""),
)
_BY_FIELD = {(i.block, key): i for i in INPUTS for key in i.keys}


# ── reading ──────────────────────────────────────────────────────────────────


def input_of(block: str, key: str) -> Input:
    """The statement of one input."""
    return _BY_FIELD[block, key]


def input_at(field: str) -> Input | None:
    """The statement of the option ``field`` (``merchantConfig.priceSource``), where it has one."""
    block, _, key = field.rpartition(".")
    return _BY_FIELD.get((block, key))


def _faults(block: str, cfg: Block, model: dict[str, Any] | None) -> list[ValueError]:
    return [i.error() for i in INPUTS if i.block == block and i.when is not None and i.when(cfg, model or {}) and not i.given(cfg)]


def check(block: str, cfg: Block, model: dict[str, Any] | None = None) -> None:
    """Refuse a block in use that lacks an input or holds an unknown choice. The caller knows that it is switched on.

    Raises:
        ValueError: one sentence for each of them.
    """
    if faults := [*unknown_in(block, cfg), *map(str, _faults(block, cfg, model))]:
        raise ValueError(" ".join(faults))


def refuse_unknown(block: str, cfg: Block) -> None:
    """Refuse a block in use that holds an unknown choice or a name it does not have, whatever else it lacks (``ValueError``)."""
    if faults := [*unknown_names_in(block, cfg), *unknown_in(block, cfg)]:
        raise ValueError(" ".join(faults))


def value(block: str, cfg: Block, key: str, why: str = "") -> float:
    """The number of an input that the calculation needs now. Raises ``ValueError`` with its statement when it is blank or no number."""
    found = input_of(block, key)
    if not is_given(cfg.get(key)):
        raise found.error(why=why)
    return required(cfg[key], found.what, found.where, found.verb)


def _in_use(options: dict[str, Any], block: str, switch: str) -> Block | None:
    found: Any = options
    for name in block.split("."):
        found = found.get(name)
        if not isinstance(found, dict) or not (found.get(switch) if switch else found):
            return None
    return found


def missing_inputs(options: dict[str, Any], model: dict[str, Any] | None = None, scenario: dict[str, Any] | None = None) -> list[str]:
    """One sentence for each input that a run with these options needs and does not have, or that holds an unknown choice or a value that is no number it can use (empty = nothing to say).

    Args:
        options: a run's options.
        model: the workbook rows; without them what depends on the model is not asked for.
        scenario: the scenario of the run, for the choices of its constraints.
    """
    out = [*unknown_choices(options, scenario), *wrong_numbers(options, scenario)]
    for block, switch in dict.fromkeys((i.block, i.switch) for i in INPUTS):
        if (cfg := _in_use(options, block, switch)) is not None:
            out += [str(fault) for fault in _faults(block, cfg, model)]
    return out
