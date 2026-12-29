r"""PPA contract modeler (PP1) — value a power purchase agreement against a run.

Attach a PPA to an owner's generation (or a flat MW block, or a block with a shape by hour of the day) and value it against the
run's spot price (LMP): the energy, the spot value, the contract value at the strike, and the net settlement from both sides. The
physical energy still clears at spot; the contract is the financial hedge on top.

Algorithm:
    $$ S = \sum_t w_t\,q_t\,h(\pi_t), \qquad
       h(\pi) = K - \pi \;(\text{cfd}), \quad \max(K-\pi, 0) \;(\text{floor}), \quad -\max(\pi-C, 0) \;(\text{cap}), \quad
       \max(K-\pi,0) - \max(\pi-C,0) \;(\text{collar}) $$
    ASCII: S = sum over t of w*q*h(price); cfd h = K - p; floor h = max(K-p,0); cap h = -max(p-C,0); collar = floor + cap

    Symbols: S payment to the seller [currency]; w_t hours of the snapshot [h]; q_t contracted power [MW]; pi_t settlement price
    [currency/MWh]; K strike price; C cap price [currency/MWh].

Composes with the owner column (F1/B1).
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use
from backend.results.analysis import is_given, required

_owner_generators = use("bidding._owner_generators")
electricity_bus_scope = use("results_engine.electricity_bus_scope")
system_price_series = use("results_engine.system_price_series")
number = use("utils.number")

_log = logging.getLogger("pypsa.solver")

STRUCTURES = ("cfd", "floor", "cap", "collar")
SETTLEMENTS = ("default", "bus", "system")


@dataclass(frozen=True)
class PpaTerms:
    """The stated terms of ``options.ppaConfig`` beyond owner, volume and strike; the defaults are the contract without them."""

    structure: str = "cfd"
    cap_price: float | None = None
    settlement: str = "default"
    settlement_bus: str = ""
    include_storage: bool = False
    #: 24 factors on the block, one for each hour of the day; empty = the same block all day.
    shape: tuple[float, ...] = ()
    shape_weekdays: bool = False
    #: Share of the hours in the peak block of the comparison; ``None`` = not stated, no peak block.
    peak_share: float | None = None


def ppa_terms(config: dict[str, Any] | None) -> PpaTerms:
    """The terms of a run's ``ppaConfig``. What has no meaning is refused with its reason; nothing is taken in its place."""
    cfg = config or {}
    structure, settlement = str(cfg.get("structure") or "cfd"), str(cfg.get("settlement") or "default")
    if structure not in STRUCTURES:
        raise ValueError(f"ppaConfig.structure {structure!r} is not one of {', '.join(STRUCTURES)}.")
    if settlement not in SETTLEMENTS:
        raise ValueError(f"ppaConfig.settlement {settlement!r} is not one of {', '.join(SETTLEMENTS)}.")
    cap, shape = cfg.get("capPrice"), tuple(number(v) for v in cfg.get("shape") or ())
    if structure in ("cap", "collar") and cap in (None, ""):
        raise ValueError(f"A PPA with the structure {structure} needs ppaConfig.capPrice.")
    if settlement == "bus" and not str(cfg.get("settlementBus") or "").strip():
        raise ValueError("A PPA settled at a named bus needs ppaConfig.settlementBus.")
    if shape and len(shape) != 24:
        raise ValueError(f"ppaConfig.shape has {len(shape)} values: it needs 24, one for each hour of the day.")
    share = number(cfg["peakShare"]) if is_given(cfg.get("peakShare")) else None
    if share is not None and not 0 < share <= 1:
        raise ValueError(f"ppaConfig.peakShare is {share:g}: it is a share of the hours, above 0 and at most 1.")
    return PpaTerms(
        structure=structure, cap_price=None if cap in (None, "") else number(cap), settlement=settlement,
        settlement_bus=str(cfg.get("settlementBus") or "").strip(), include_storage=bool(cfg.get("includeStorage")),
        shape=shape, shape_weekdays=bool(cfg.get("shapeWeekdaysOnly")), peak_share=share,
    )


def check_ppa_inputs(cfg: dict[str, Any]) -> float:
    """The strike price, once everything the contract needs is there.

    Raises:
        ValueError: names the missing input and where to enter it.
    """
    place = "Results > Contracts > PPA (ppaConfig.{})"
    if str(cfg.get("volumeType") or "generation") == "flat":
        required(cfg.get("flatMW"), "The block of the contract (MW)", place.format("flatMW"))
    if str(cfg.get("structure") or "cfd") == "cap" and not is_given(cfg.get("strikePrice")):
        return 0.0  # a cap pays above capPrice only: the strike is no part of it
    return required(cfg.get("strikePrice"), "The strike price (per MWh)", place.format("strikePrice"))


def seller_payment(price: np.ndarray, strike: float, terms: PpaTerms) -> np.ndarray:
    """Payment to the seller for 1 MWh at each settlement price (formula in the module docstring)."""
    floor, cap = np.maximum(strike - price, 0.0), np.maximum(price - (terms.cap_price or 0.0), 0.0)
    return {"cfd": strike - price, "floor": floor, "cap": -cap, "collar": floor - cap}[terms.structure]


def settlement_price(network: pypsa.Network, terms: PpaTerms) -> np.ndarray | None:
    """The one price a contract settles at, by snapshot; ``None`` = the default (own bus of a unit, mean of all buses for a block)."""
    mp = network.buses_t.marginal_price
    if terms.settlement == "bus":
        if terms.settlement_bus not in mp.columns:
            raise ValueError(f"the settlement bus {terms.settlement_bus!r} has no price in this run")
        return mp[terms.settlement_bus].to_numpy(dtype=float)
    if terms.settlement == "system":
        load = network.get_switchable_as_dense("Load", "p_set")
        return system_price_series(network, electricity_bus_scope(network), load).to_numpy(dtype=float)
    return None


def block_shape(network: pypsa.Network, shape: Sequence[float], weekdays_only: bool) -> np.ndarray:
    """The factor on the block in each snapshot, from 24 factors by hour of the day."""
    index = network.snapshots
    times = index.get_level_values(-1) if isinstance(index, pd.MultiIndex) else index
    if not (shape or weekdays_only):
        return np.ones(len(index))
    if not isinstance(times, pd.DatetimeIndex):
        raise ValueError("a block by hour of the day needs snapshots with a date and time")
    out = np.asarray(shape, dtype=float)[times.hour] if shape else np.ones(len(index))
    return np.where(times.dayofweek < 5, out, 0.0) if weekdays_only else out


def build_ppa(
    network: pypsa.Network,
    model: dict[str, list[dict[str, Any]]],
    *,
    owner: str,
    owner_column: str,
    volume_type: str,
    flat_mw: float,
    strike_price: float,
    currency: str,
    terms: PpaTerms | None = None,
    run_notes: list[str] | None = None,
) -> dict[str, Any] | None:
    """Value a PPA against the run's LMP. ``None`` if not valuable; ``run_notes`` then says why.

    ``volume_type``: ``generation`` = the owner's hourly output (priced at its own bus); ``flat`` = a ``flat_mw`` block (priced at
    the mean LMP), with the shape of ``terms`` where one is stated. A negative ``flat_mw`` is a block the other way round.
    """
    terms = terms or PpaTerms()

    def nothing(why: str) -> None:
        if run_notes is not None:
            run_notes.append(f"PPA: no result, {why}.")

    if not getattr(network, "is_solved", False):
        return None
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty:
        return nothing("the run has no prices")
    w = network.snapshot_weightings["objective"].to_numpy(dtype=float)
    strike = float(strike_price or 0.0)
    notes: list[str] = []
    parts: list[tuple[np.ndarray, np.ndarray]] = []  # (MW, price) of each leg
    try:
        one_price = settlement_price(network, terms)
        if volume_type == "generation":
            column = (owner_column or "owner").strip() or "owner"
            units = [(network.generators, network.generators_t.p, g) for g in _owner_generators(model, owner, column)]
            if terms.include_storage:
                units += [(network.storage_units, network.storage_units_t.p, str(r.get("name", "")).strip())
                          for r in model.get("storage_units") or [] if str(r.get(column, "")).strip() == owner.strip()]
            unpriced = []
            for static, flows, name in units:
                if name not in static.index or name not in flows.columns:
                    continue
                bus = str(static.at[name, "bus"])
                if one_price is None and bus not in mp.columns:
                    unpriced.append(name)
                    continue
                parts.append((flows[name].to_numpy(dtype=float), mp[bus].to_numpy(dtype=float) if one_price is None else one_price))
            if unpriced:
                notes.append(f"No price at the bus, so not counted: {', '.join(unpriced)}.")
            if not parts:
                return nothing(f"nothing of {owner!r} in column {column} has output and a price")
        else:
            block = float(flat_mw or 0.0)
            if block == 0:
                return nothing("the block is 0 MW")
            mean = mp.mean(axis=1).to_numpy(dtype=float) if one_price is None else one_price
            parts.append((block * block_shape(network, terms.shape, terms.shape_weekdays), mean))
            if one_price is None and electricity_bus_scope(network) is not None:
                notes.append("The settlement price is the mean of all buses, those of heat, hydrogen or other carriers too. Choose the system price or a bus for electricity only.")
    except ValueError as exc:
        return nothing(str(exc))

    energy = sum(float((q * w).sum()) for q, _ in parts)
    if abs(energy) <= 1e-9:
        return nothing("the contracted energy is 0")
    spot_value = sum(float((q * p * w).sum()) for q, p in parts)
    settlement = sum(float((q * seller_payment(p, strike, terms) * w).sum()) for q, p in parts)
    contract_value = spot_value + settlement  # what the seller has in all; strike x energy for a cfd
    avg_spot = spot_value / energy

    _log.info(
        "PPA: %s vol=%s %s strike=%.1f energy=%.0f settlement=%.0f",
        owner or "flat", volume_type, terms.structure, strike, energy, settlement,
    )
    return {
        "owner": owner,
        "volumeType": volume_type,
        "currency": currency,
        "strikePrice": round(strike, 2),
        **({} if terms.cap_price is None or terms.structure not in ("cap", "collar") else {"capPrice": round(terms.cap_price, 2)}),
        "structure": terms.structure,
        "energyMWh": round(energy, 2),
        "avgSpotPrice": round(avg_spot, 2),
        "spotValue": round(spot_value, 2),
        "contractValue": round(contract_value, 2),
        "sellerNet": round(settlement, 2),
        "buyerNet": round(-settlement, 2),
        "notes": notes,
    }
