"""What the settings of the market simulation say: checked, and named where a part of them does nothing. Read by the stack and the auction."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use

from .auction_engine import AuctionError

number = use("utils.number")
required_inputs = use("required_inputs.package")
input_of = use("required_inputs.input_of")

_EPS = 1e-9
#: The words a setting knows. A blank one is the first.
CHOICES = {"engine": ("stack", "auction"), "pricing": ("uniform", "payAsBid"), "clearingModel": ("singleSided", "twoSided")}
OFFERS = {"bids": "fixed bid", "markups": "markup", "withheldMw": "withheld capacity"}


def missing(key: str, why: str = "") -> AuctionError:
    """The error for a number that the calculation needs and nobody stated."""
    return AuctionError(str(input_of("marketSimConfig", key).error(why=why)))


def stated(config: dict[str, Any], key: str) -> float | None:
    """The number as entered; ``None`` where none is."""
    return None if config.get(key) in (None, "") else number(config[key])


def required(config: dict[str, Any], key: str, why: str = "") -> float:
    """The number as entered. Raises :class:`AuctionError` with the field where none is."""
    if (value := stated(config, key)) is None:
        raise missing(key, why)
    return value


def quantiles(config: dict[str, Any], storage: list[str]) -> tuple[float, float]:
    """The two shares of the hours that the price rule of the storage units reads; needed with storage units only."""
    if not storage:
        return 0.0, 1.0
    why = f"the price rule of the storage units needs it ({', '.join(map(str, storage))})"
    return required(config, "chargeQuantile", why), required(config, "dischargeQuantile", why)


def problems(config: dict[str, Any]) -> list[str]:
    """What cannot be read. An unusual number is no problem: it is used as entered."""
    out = []
    for key, known in CHOICES.items():
        if config.get(key) not in (None, "", *known):
            out.append(f"{key} {config[key]!r} is not one of {', '.join(known)}")
    for key in ("voll", "chargeQuantile", "dischargeQuantile", "demandElasticFraction", "demandWtp"):
        value = config.get(key)
        if value in (None, ""):
            continue
        if (parsed := _finite(value)) is None:
            out.append(f"{key} must be a number, not {value!r}")
        elif key.endswith("Quantile") and not 0 <= parsed <= 1:
            out.append(f"{key} is {parsed:g}: a quantile is the share of the hours that are cheaper, from 0 to 1")
        elif key == "demandElasticFraction" and parsed < 0:
            out.append(f"{key} is {parsed:g}: there is no share of the load below 0")
    for key, what in OFFERS.items():
        for name, value in (config.get(key) or {}).items():
            if value in (None, ""):
                continue
            if (parsed := _finite(value)) is None:
                out.append(f"{key}.{name} (the {what} of generator {name}) must be a number, not {value!r}")
            elif key == "withheldMw" and parsed < 0:
                out.append(f"{key}.{name} is {parsed:g}: a generator cannot withhold less than 0 MW")
    if str(config.get("clearingModel") or "singleSided") == "twoSided":
        for i, step in enumerate(config.get("demandBids") or [], start=1):
            for key in ("fraction", "wtp"):
                value = step.get(key)
                if value in (None, ""):
                    continue
                if (parsed := _finite(value)) is None:
                    out.append(f"demandBids, step {i}: {key} must be a number, not {value!r}")
                elif key == "fraction" and parsed < 0:
                    out.append(f"demandBids, step {i}: fraction is {parsed:g}: there is no share of the load below 0")
    return out


def strategic(config: dict[str, Any], model: dict[str, Any], owner_column: str) -> None:
    """Refuse a search for strategic bids (``marketSimConfig.strategic``, switched on) whose companies own no generator or whose numbers cannot be used
    (``ValueError``)."""
    block = "marketSimConfig.strategic"
    required_inputs.check(block, config, model)
    highest = required_inputs.value(block, config, key := "maxWithholdPct" if config.get("strategy") == "withhold" else "maxAdder")
    if key == "maxWithholdPct" and not 0 <= highest <= 1:
        raise ValueError(f"{block}.{key} is {highest:g}: it is a share of the capacity, from 0 to 1.")
    for name, least in (("steps", 2), ("rounds", 1)):
        value = config.get(name)
        if value not in (None, "") and ((parsed := _finite(value)) is None or parsed < least or parsed != int(parsed)):
            raise ValueError(f"{block}.{name} must be a whole number of {least} or more, not {value!r}.")
    column = (owner_column or "owner").strip() or "owner"
    owners = sorted({str(r.get(column) or "").strip() for r in model.get("generators") or [] if isinstance(r, dict)} - {""})
    owner, rival = (str(config.get(k) or "").strip() for k in ("owner", "rivalOwner"))
    for name, who in (("owner", owner), ("rivalOwner", rival)):
        if who and who not in owners:
            raise ValueError(f"{block}.{name}: no generator belongs to {who!r} (column {column} of the generators). "
                             f"{'The owners are ' + ', '.join(owners) if owners else 'No generator has an owner'}.")
    if rival and rival == owner:
        raise ValueError(f"{block}.rivalOwner is the owner itself ({owner}). Name another company, or leave it blank.")


def _finite(value: Any) -> float | None:
    """The number in ``value``; ``None`` where it is none."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def demand_steps(config: dict[str, Any]) -> list[tuple[float, float]]:
    """``(share of the load, willingness to pay)`` of each elastic step, as entered; none for a single-sided market.

    A two-sided market needs at least one step, and each step both of its numbers (:class:`AuctionError`)."""
    if str(config.get("clearingModel") or "singleSided") != "twoSided":
        return []
    bids = config.get("demandBids") or []
    steps = []
    if not bids or any(stated(config, key) is not None for key in ("demandElasticFraction", "demandWtp")):
        steps = [(required(config, "demandElasticFraction"), required(config, "demandWtp"))]
    steps += [(number(s.get("fraction"), 0.0), number(s.get("wtp"), 0.0)) for s in bids]
    return [s for s in steps if s[0] > _EPS]


def notes(config: dict[str, Any], names: list[str], available: np.ndarray) -> list[str]:
    """What of the settings does nothing, or not what one would expect. ``available``: (T, G) MW before anything is withheld."""
    out = []
    stated = {key: {str(n) for n, v in (config.get(key) or {}).items() if v not in (None, "")} for key in OFFERS}
    for key, what in OFFERS.items():
        if unknown := sorted(stated[key] - set(names)):
            out.append(f"The {what} of {', '.join(unknown)} is not used: this run has no such generator.")
    if both := sorted(stated["bids"] & stated["markups"] & set(names)):
        out.append(f"{', '.join(both)}: a fixed bid and a markup are stated. The markup is used.")
    most = dict(zip(names, available.max(axis=0, initial=0.0), strict=True))
    if over := [n for n in names if n in stated["withheldMw"] and float(config["withheldMw"][n]) > most[n] + 1e-6]:
        out.append(f"{', '.join(over)}: more is withheld than the unit can give, so it offers nothing.")
    if (total := sum(f for f, _ in demand_steps(config))) > 1.0 + _EPS:
        out.append(f"The elastic demand steps add up to {total:g} of the load: no demand is firm, and up to {total:g} times the load is bought at a low price.")
    return out


def not_in_the_stack(network: pypsa.Network) -> list[str]:
    """Limits of the units that the merit-order stack does not hold."""
    g, series = network.generators, network.generators_t
    held = []
    if (g["p_min_pu"] > 0).any() or (series.p_min_pu > 0).any(axis=None):
        held.append("minimum output")
    if g[["ramp_limit_up", "ramp_limit_down"]].notna().any(axis=None) or len(series.ramp_limit_up.columns) or len(series.ramp_limit_down.columns):
        held.append("ramp limits")
    if g["committable"].astype(bool).any():
        held.append("start-up costs and minimum times")
    out = [f"The merit-order stack does not hold the {', '.join(held)} of the generators. Choose the auction, with unit commitment and ramps, to use them."] if held else []
    if len(network.stores):
        out.append(f"Stores are not in the market: {', '.join(map(str, network.stores.index))}.")
    return out


def on_carriers(network: pypsa.Network, config: dict[str, Any]) -> tuple[pypsa.Network, list[str]]:
    """``network`` with the buses of ``busCarriers`` only, and what is left out. The same object where the setting is empty (every bus takes part)."""
    wanted = [str(c).strip() for c in config.get("busCarriers") or [] if str(c).strip()]
    if not wanted:
        carriers = sorted({str(c) for c in network.buses["carrier"]})
        return network, ([f"Buses of several carriers are one market: {', '.join(c or '(blank)' for c in carriers)}. State busCarriers to clear only some of them."]
                         if len(carriers) > 1 and str(((config.get("auction") or {}).get("network") if config.get("engine") == "auction" else "") or "single") == "single" else [])
    said = []
    if unknown := sorted(set(wanted) - (there := set(network.buses["carrier"].astype(str)))):
        if not there & set(wanted):
            raise AuctionError(f"No bus has the carrier {', '.join(unknown)}, so the market has no demand and no supply. The carriers of the buses are "
                               f"{', '.join(sorted(c or '(blank)' for c in there))}. Correct it in Market > Rules > Market simulation (marketSimConfig.busCarriers)")
        said.append(f"Market of the bus carriers {', '.join(wanted)}: no bus has the carrier {', '.join(unknown)}.")
    gone = set(network.buses.index[~network.buses["carrier"].astype(str).isin(wanted)])
    if not gone:
        return network, said
    out = network.copy()
    for c in network.components:
        if c.name == "Bus" or not len(c.static):
            continue
        ports = [p for p in c.static.columns if p == "bus" or (p.startswith("bus") and p[3:].isdigit())]
        if not ports:
            continue
        if names := list(c.static.index[c.static[ports].isin(gone).any(axis=1)]):
            out.remove(c.name, names)
            said.append(f"Not in the market of {', '.join(wanted)}: {c.list_name} {', '.join(map(str, names))}.")
    out.remove("Bus", sorted(gone))
    return out, said
