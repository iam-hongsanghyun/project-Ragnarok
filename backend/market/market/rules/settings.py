"""What the settings of the market simulation say: checked, and named where a part of them does nothing. Read by the stack and the auction."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use

number = use("utils.number")

_EPS = 1e-9
#: The words a setting knows. A blank one is the first.
CHOICES = {"engine": ("stack", "auction"), "pricing": ("uniform", "payAsBid"), "clearingModel": ("singleSided", "twoSided")}
OFFERS = {"bids": "fixed bid", "markups": "markup", "withheldMw": "withheld capacity"}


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
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            parsed = math.nan
        if not math.isfinite(parsed):
            out.append(f"{key} must be a number, not {value!r}")
        elif key.endswith("Quantile") and not 0 <= parsed <= 1:
            out.append(f"{key} is {parsed:g}: a quantile is the share of the hours that are cheaper, from 0 to 1")
        elif key == "demandElasticFraction" and parsed < 0:
            out.append(f"{key} is {parsed:g}: there is no share of the load below 0")
    return out


def demand_steps(config: dict[str, Any], voll: float) -> list[tuple[float, float]]:
    """``(share of the load, willingness to pay)`` of each elastic step, as entered; none for a single-sided market."""
    if str(config.get("clearingModel") or "singleSided") != "twoSided":
        return []
    steps = [(number(config.get("demandElasticFraction"), 0.0), number(config.get("demandWtp"), voll))]
    steps += [(number(s.get("fraction"), 0.0), number(s.get("wtp"), 0.0)) for s in config.get("demandBids") or []]
    return [s for s in steps if s[0] > _EPS]


def notes(config: dict[str, Any], names: list[str], available: np.ndarray) -> list[str]:
    """What of the settings does nothing, or not what one would expect. ``available``: (T, G) MW before anything is withheld."""
    from .simulation import DEFAULT_VOLL

    out = []
    if config.get("voll") in (None, ""):
        out.append(f"No value of lost load is stated: unserved energy is priced at {DEFAULT_VOLL:,.0f} per MWh.")
    stated = {key: {str(n) for n, v in (config.get(key) or {}).items() if v not in (None, "")} for key in OFFERS}
    for key, what in OFFERS.items():
        if unknown := sorted(stated[key] - set(names)):
            out.append(f"The {what} of {', '.join(unknown)} is not used: this run has no such generator.")
    if both := sorted(stated["bids"] & stated["markups"] & set(names)):
        out.append(f"{', '.join(both)}: a fixed bid and a markup are stated. The markup is used.")
    most = dict(zip(names, available.max(axis=0, initial=0.0), strict=True))
    if over := [n for n in names if n in stated["withheldMw"] and float(config["withheldMw"][n]) > most[n] + 1e-6]:
        out.append(f"{', '.join(over)}: more is withheld than the unit can give, so it offers nothing.")
    if (total := sum(f for f, _ in demand_steps(config, 0.0))) > 1.0 + _EPS:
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
    if unknown := sorted(set(wanted) - set(network.buses["carrier"].astype(str))):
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
