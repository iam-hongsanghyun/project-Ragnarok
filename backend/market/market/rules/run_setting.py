"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
is_given = use("required_inputs.is_given")
when = use("required_inputs.when")

Block = dict[str, Any]

_SIMULATION = "Market > Rules > Market simulation"


def _one_elastic_step(cfg: Block, _model: dict[str, Any]) -> bool:
    return cfg.get("clearingModel") == "twoSided" and (not cfg.get("demandBids") or any(is_given(cfg.get(k)) for k in ("demandElasticFraction", "demandWtp")))


def _auction() -> dict[str, Any]:
    return {
        "network": "single",
        "zoneColumn": "zone",
        "zoneLimits": "lines",
        "hours": 24,
        "unitCommitment": False,
        "ramps": False,
        "storage": "rule",
        "blockLoss": "mark",
        "makeWhole": False,
        "mipGap": 0.0001,
    }


def _default() -> dict[str, Any]:
    return {
        "enabled": False,
        "pricing": "uniform",
        "voll": None,
        "chargeQuantile": None,
        "dischargeQuantile": None,
        "clearingModel": "singleSided",
        "demandElasticFraction": None,
        "demandWtp": None,
        "demandBids": [],
        "engine": "stack",
        "auction": _auction(),
    }


SETTINGS = (
    RunSetting(
        "marketSimConfig", "marketsim", "market simulation",
        default=_default,
        clone=lambda c: {**_default(), **deepcopy(c), "auction": {**_auction(), **(c.get("auction") or {})}},
        text="Market clearing instead of the cost optimisation: {enabled, engine: stack|auction, pricing, voll, auction: {network: single|zones|nodes, "
             "zoneColumn, zoneLimits, hours, unitCommitment, ramps, storage, blockLoss, makeWhole, mipGap}, ...}. ",
        meaning="Market clearing instead of a cost optimisation: a merit-order stack on one zone, or an auction with blocks, zones, reserve and settlement. It takes the place of the solve, so it cannot be combined with dayAheadConfig.",
        reader="backend/run/engine/results/market.py, strategic.py",
        fields={
            "busCarriers": ("string[]", None, "Only the buses of these carriers are in the market, e.g. AC; empty = all."),
            "enabled": ("boolean", None, "Run the market simulation."),
            "pricing": ("string", None, "Settlement: all dispatched units paid the clearing price, or their own bid.", ["uniform", "payAsBid"]),
            "voll": ("number", "currency/MWh", "Price applied to unserved energy."),
            "chargeQuantile": ("number", "quantile 0-1", "Storage charges at or below this price quantile."),
            "dischargeQuantile": ("number", "quantile 0-1", "Storage discharges at or above this price quantile."),
            "clearingModel": ("string", None, "singleSided = fixed demand merit order; twoSided = part of demand bids a willingness to pay.", ["singleSided", "twoSided"]),
            "demandElasticFraction": ("number", "fraction 0-1", "Share of demand that is price-elastic (twoSided)."),
            "demandWtp": ("number", "currency/MWh", "Elastic demand's willingness to pay (twoSided)."),
            "demandBids[]": ("object[]", None, "Extra stepped demand curve (twoSided): {fraction, wtp} steps."),
            "demandBids[].fraction": ("number", "fraction 0-1", "Share of load in this step."),
            "demandBids[].wtp": ("number", "currency/MWh", "Willingness to pay of this step."),
            "bids": ("object", "currency/MWh", "Fixed offers: {generator: bid}, the same in every snapshot. A generator not named offers its cost of each snapshot."),
            "markups": ("object", "currency/MWh", "{generator: adder}: it offers its cost of each snapshot plus the adder. Wins over a fixed bid of the same generator."),
            "withheldMw": ("object", "MW", "{generator: MW} kept out of the market in every snapshot."),
            "engine": ("string", None, "stack = each hour from the cheapest offer up, one zone; auction = offers accepted for the largest welfare, with blocks, zones, unit limits and the reserve products of reserveConfig (fields below; rows: set_auction_inputs).", ["stack", "auction"]),
            "auction": ("object", None, "Settings of the auction engine (fields below)."),
            "auction.network": ("string", None, "single = no network limits; zones = one price per zone, a transport limit between zones; nodes = one price per bus, linear power flow.", ["single", "zones", "nodes"]),
            "auction.zoneColumn": ("string", None, "Column of the buses sheet with the zone (zones)."),
            "auction.zoneLimits": ("string", None, "Capacity between zones: lines = sum of the lines, transformers and links; sheet = RAGNAROK_AuctionLimits.", ["lines", "sheet"]),
            "auction.hours": ("number", "hours", "Hours cleared together, from the first snapshot on; 0 = the whole run. A block must fit in one auction."),
            "auction.unitCommitment": ("boolean", None, "Start-up, shut-down and stand-by cost, minimum output and minimum times inside the clearing."),
            "auction.ramps": ("boolean", None, "Ramp limits inside the clearing."),
            "auction.storage": ("string", None, "rule = the price quantiles above; cleared = the auction decides charge and discharge (needed for storage that holds reserve and for electric vehicles).", ["rule", "cleared"]),
            "auction.blockLoss": ("string", None, "Accepted block that loses at the price: mark = keep and show it; drop = reject the largest loser and clear again; exact = the best result in which no block loses (not with unitCommitment).", ["mark", "drop", "exact"]),
            "auction.makeWhole": ("boolean", None, "Pay units what their energy and reserve revenue misses of their offers and start-up costs, per auction."),
            "auction.mipGap": ("number", "fraction", "Relative gap at which the block and commitment decisions may stop; 0 = proven best."),
            "strategic": ("object", None, "Optional price-maker analysis riding the simulation (fields below); omit to skip."),
            "strategic.enabled": ("boolean", None, "Run the strategic sweep."),
            "strategic.owner": ("string", None, "Owner (value in the owner column) acting strategically."),
            "strategic.strategy": ("string", None, "Bid adder or capacity withholding.", ["markup", "withhold"]),
            "strategic.maxAdder": ("number", "currency/MWh", "Grid top for the bid adder (markup)."),
            "strategic.maxWithholdPct": ("number", "fraction 0-1", "Grid top for the withheld capacity share (withhold)."),
            "strategic.steps": ("integer", "grid points", "Points on the sweep."),
            "strategic.rivalOwner": ("string", None, "Optional second strategic owner (alternating best responses ~ Nash); '' = none."),
            "strategic.rounds": ("integer", "rounds", "Best-response rounds with a rival."),
        },
        optional=("bids", "markups", "strategic", "withheldMw"),
        required=(
            Input("marketSimConfig", ("voll",), "The value of lost load (currency/MWh)", _SIMULATION, None),
            Input("marketSimConfig", ("chargeQuantile",), "The charge quantile of the storage rule", _SIMULATION, None),
            Input("marketSimConfig", ("dischargeQuantile",), "The discharge quantile of the storage rule", _SIMULATION, None),
            Input("marketSimConfig", ("demandElasticFraction",), "The share of the demand that follows the price", _SIMULATION, _one_elastic_step),
            Input("marketSimConfig", ("demandWtp",), "The price that elastic demand is willing to pay (currency/MWh)", _SIMULATION, _one_elastic_step),
            Input("marketSimConfig.strategic", ("owner",), "The company whose bids are searched", _SIMULATION),
            Input("marketSimConfig.strategic", ("maxAdder",), "The highest adder on the bids (currency/MWh)", _SIMULATION, lambda c, _: c.get("strategy") != "withhold"),
            Input("marketSimConfig.strategic", ("maxWithholdPct",), "The largest share of the capacity to withhold", _SIMULATION, when.one_of("strategy", "withhold")),
        ),
        solves_again=True,
        other_problem=True,
        not_one_problem=True,
        not_built=True,
    ),
)
