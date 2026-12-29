r"""What flexible demand is worth to the one who buys its power, and to the system.

The buyer takes the prices of a stored run as they are and buys for a set of loads and ``serve`` resources. Each form of purchase is priced twice:
with the reference schedule, which uses no flexibility, and with the schedule of least cost. Both come from
:mod:`backend.component.demand.flexible.flex_alone`, so they keep the same limits. The value is the difference.

Prices: ``lmp``, each bus its own price; ``single``, one price in all places. The single price is the mean of the bus prices weighted by the loads
of the run in that hour, so all loads together pay the same as with ``lmp``.

Forms: ``spot``, everything at the price of the hour; ``ppa``, with a contract for the output of a plant; ``matched``, with a price on every MWh
that own clean energy does not cover in the same hour.

Algorithm:
    $$ \text{cost} = \sum_t w_t \Big( \sum_b P_{b,t}\, d_{b,t} + K C_t - P^c_t\, o_t - R_t (C_t - o_t) + \nu\,(D_t - o_t) \Big) + c $$
    $$ D_t = \sum_b d_{b,t}, \quad o_t = \min(D_t, C_t), \quad R_t = \sigma \max(P^c_t, 0) + \min(P^c_t, 0), \quad V = \text{cost}_{ref} - \text{cost}_{flex} $$
    ASCII: cost = sum_t w[t]*(sum_b P[b,t]*d[b,t] + K*C[t] - Pc[t]*o[t] - R[t]*(C[t]-o[t]) + nu*(D[t]-o[t])) + c;
           o[t] = min(D[t], C[t]);  R[t] = sigma*max(Pc[t],0) + min(Pc[t],0);  V = cost_ref - cost_flex

    P: price (currency/MWh), d: draw (MW), D: draw at all buses (MW), C: output of the contract (MW), K: its price (currency/MWh), Pc: price where it
    feeds in (currency/MWh), o: output used in the hour it is made (MW), sigma: share of the price paid for output beyond the own use, nu: price of a
    MWh that is not matched (currency/MWh), c: costs the resources state (currency), w: hours, V: value of the flexibility (currency).

    A covered MWh is worth :math:`\rho_t = P^c_t - R_t + \nu = (1 - \sigma)\max(P^c_t, 0) + \nu \ge 0` more than one that is not. With sigma = 1 and
    nu = 0 it is 0: the contract is then a purely financial one and changes no schedule, so its value of flexibility is that of ``spot``.

    Matching: by the hour :math:`\sum w_t o_t / \sum w_t D_t`, over the whole run :math:`\min(1, \sum w_t C_t / \sum w_t D_t)`.
    ASCII: hourly = sum(w*o)/sum(w*D);  over the run = min(1, sum(w*C)/sum(w*D))

To the system the value is the difference of total cost between a run whose flexible demand stands still (``options.flexDemandFixed``) and one with it.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use
from backend.component.demand.flexible import flex, flex_alone
from backend.component.demand.flexible.flex_windows import objective_weights

build_stored_network = use("network_engine.build_stored_network")
total_cost = use("results_engine.total_cost")
_attach_outputs = use("results_engine._attach_outputs")

_log = logging.getLogger(__name__)

SINGLE, LMP = "single", "lmp"
#: Share of the bill within which two schedules cost the same: the tolerance of the solver.
_NOTHING = 1e-9
#: Run options that belong to the solve or to other studies: the network is built only for its loads and its time axis.
_NOT_BUILT = ("mgaConfig", "merchantConfig", "bidStrategyConfig", "assetSwapConfig", "essConfig", "marketSimConfig", "powerFlowConfig", "contingencyConfig",
              "rollingConfig", "securityConstrainedConfig", "demandResponseConfig", "flexDemandFixed")


@dataclass(frozen=True)
class Contract:
    """A purchase contract for the output of a plant, and the price of what stays unmatched."""

    #: Price per MWh; needed for a contract of more than 0 MW.
    strike: float | None = None
    #: Size; ``None``: no contract.
    mw: float | None = None
    #: Generator of the run whose available output the contract follows; blank for the same output in every hour.
    generator: str = ""
    #: Share of the price paid for output beyond the own use (0 to 1); needed for a contract of more than 0 MW.
    excess_share: float | None = None
    #: Price of a MWh not covered by own output in its hour; ``None``: no matching.
    unmatched_price: float | None = None


def _run_network(bundle: dict[str, Any]) -> tuple[pypsa.Network, list[flex.FlexResource]]:
    """The run's network without its flexible demand, with the prices of the run, and the resources."""
    options, outputs = dict(bundle.get("options") or {}), (bundle.get("result") or {}).get("outputs") or {}
    if (options.get("pathwayConfig") or {}).get("enabled") or (options.get("stochasticConfig") or {}).get("enabled"):
        raise ValueError("The value of flexibility is worked out for one series of prices. This run has several investment periods or scenarios; choose a run without them.")
    model = {k: v for k, v in (bundle.get("model") or {}).items() if k not in (flex.SHEET, flex.SHEET_MIN, flex.SHEET_MAX)}
    resources = flex.read(bundle.get("model"))
    network, _ = build_stored_network(model, dict(bundle.get("scenario") or {}), {k: v for k, v in options.items() if k not in _NOT_BUILT})
    prices = {"series": {"buses-marginal_price": ((outputs.get("series") or {}).get("buses-marginal_price") or [])}, "static": {}}
    _attach_outputs(network, prices)
    if not network.buses_t.marginal_price.to_numpy(float).any():
        raise ValueError("This run has no prices (all are 0), as a run with on/off decisions has none. Choose a run without unit commitment and without limits on calls, or one with Force LP.")
    return network, resources


def _prices(network: pypsa.Network) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Price of every bus, and their mean weighted by the loads (all buses alike in an hour without load)."""
    lmp = network.buses_t.marginal_price
    load = network.get_switchable_as_dense("Load", "p_set").reindex(network.snapshots).clip(lower=0)
    where = [flex_alone.bus_of(network, str(name)) for name in load.columns]
    known = [k for k, bus in enumerate(where) if bus in lmp.columns]
    weight = load.to_numpy(float)[:, known]
    paid = (weight * lmp[[where[k] for k in known]].to_numpy(float)).sum(axis=1)
    total = weight.sum(axis=1)
    single = np.where(total > 0, paid / np.where(total > 0, total, 1.0), lmp.mean(axis=1).to_numpy(float))
    return {str(b): lmp[b].to_numpy(float) for b in lmp.columns}, single


def _output(network: pypsa.Network, contract: Contract) -> tuple[np.ndarray, str]:
    """The contract's output by hour (MW) and the bus it feeds in at ("" for none)."""
    if not contract.generator:
        return np.full(len(network.snapshots), contract.mw), ""
    if contract.generator not in network.generators.index:
        raise ValueError(f"The run has no generator {contract.generator!r} for the contract to follow.")
    available = network.get_switchable_as_dense("Generator", "p_max_pu")[contract.generator].reindex(network.snapshots).to_numpy(float)
    return contract.mw * available, str(network.generators.at[contract.generator, "bus"])


class _Buyer:
    """The bill of a schedule for one set of prices and one form of purchase."""

    def __init__(self, hours: np.ndarray, prices: dict[str, np.ndarray], own_mw: np.ndarray, own_price: np.ndarray, strike: float, share: float, unmatched: float) -> None:
        self.hours, self.prices, self.own, self.own_price = hours, prices, own_mw, own_price
        self.strike, self.unmatched = strike, unmatched
        self.excess = share * np.clip(own_price, 0, None) + np.clip(own_price, None, 0)

    @property
    def worth(self) -> np.ndarray:
        return self.own_price - self.excess + self.unmatched

    def bill(self, s: flex_alone.Schedule) -> dict[str, Any]:
        w, drawn = self.hours, s.total()
        used = np.minimum(drawn, self.own)
        energy = float(sum((self.prices[bus] * mw) @ w for bus, mw in s.by_bus().items()))
        contract = float((self.strike * self.own - self.own_price * used - self.excess * (self.own - used)) @ w)
        unmatched = self.unmatched * float((drawn - used) @ w)
        mwh, made = float(drawn @ w), float(self.own @ w)
        total = energy + contract + unmatched + s.own_cost
        return {
            "energyMWh": mwh, "energyCost": energy, "contractCost": contract, "unmatchedCost": unmatched, "flexibilityCost": s.own_cost, "totalCost": total,
            "averageCost": total / mwh if mwh > 0 else None, "peakMW": float(drawn.max()), "notServedMWh": s.given_up_mwh, "movedMWh": s.moved_mwh,
            **({"matchedByHour": float(used @ w) / mwh, "matchedOverRun": min(1.0, made / mwh)} if made > 0 and mwh > 0 else {}),
        }


def _tidy(value: Any) -> Any:
    """Rounded for the answer; what the solver leaves of a zero becomes one."""
    if isinstance(value, dict):
        return {k: _tidy(v) for k, v in value.items()}
    return round(value, 4) + 0.0 if isinstance(value, float) else value


def _stated(contract: Contract) -> Contract:
    """The contract with 0 for the terms that no output makes use of. Raises ``ValueError`` for one that is needed and missing."""
    def need(missing: bool, what: str) -> None:
        if missing:
            raise ValueError(f"Value of flexible demand: {what}. Enter it with the PPA.")

    need(contract.mw is None and (contract.strike is not None or bool(contract.generator)), "mw (the size of the contract, MW) is required")
    need(bool(contract.mw) and contract.strike is None, "strike (the price of the contract per MWh) is required")
    need(bool(contract.mw) and contract.excess_share is None, "excessShare (share of the price paid for output beyond the own use, 0 to 1) is required")
    return replace(contract, mw=contract.mw or 0.0, strike=contract.strike or 0.0, excess_share=contract.excess_share or 0.0)


def value_of_flexibility(bundle: dict[str, Any], *, loads: list[str] | None = None, contract: Contract | None = None) -> dict[str, Any]:
    """The bill of the buyer with and without flexibility, by price and form of purchase.

    Args:
        bundle: a stored run with its model, options and outputs.
        loads: loads and ``serve`` resources the buyer pays for. Blank: every one that a flexible demand resource belongs to.
        contract: ``None`` or an output of 0 MW without a price for unmatched energy leaves only ``spot``.

    Raises:
        ValueError: a name that does not exist, a run without prices or with several periods or scenarios, a contract that cannot be read.
    """
    network, everything = _run_network(bundle)
    lmp, single = _prices(network)
    serves = {r.name for r in everything if r.kind == flex.SERVE}
    # Loads without demand response draw what the run states; sites follow the demand they serve.
    names = list(dict.fromkeys(n.strip() for n in loads or [] if n.strip())) or list(dict.fromkeys([*(r.load for r in everything if r.load), *(r.name for r in everything if r.kind == flex.SERVE)]))
    if unknown := [n for n in names if n not in serves and n not in network.loads.index]:
        raise ValueError(f"The run has no load or serve resource {', '.join(map(repr, unknown))}.")
    if not names:
        raise ValueError(f"The run has no flexible demand ({flex.SHEET} is empty). Name the loads to buy for, or add resources.")
    resources = [r for r in everything if (r.load or r.name) in names]
    plain = [n for n in names if n not in serves]
    contract = _stated(contract or Contract())
    for value, what in ((contract.strike, "price"), (contract.mw, "size"), (contract.excess_share, "share for excess output"), (contract.unmatched_price or 0.0, "price of unmatched energy")):
        if not math.isfinite(value):
            raise ValueError(f"The {what} of the contract is not a number.")
    if contract.mw < 0 or (contract.unmatched_price or 0.0) < 0 or not 0 <= contract.excess_share <= 1:
        raise ValueError("The contract needs a size and a price of unmatched energy of 0 or more, and a share for excess output from 0 to 1.")
    hours = objective_weights(network, network.snapshots)
    made, feeds_in = _output(network, contract)
    nothing = np.zeros(len(hours))
    forms: list[tuple[str, np.ndarray, float]] = [("spot", nothing, 0.0)]
    if contract.mw > 0:
        forms.append(("ppa", made, 0.0))
    if contract.unmatched_price is not None:
        forms.append(("matched", made, contract.unmatched_price))

    base = flex_alone.reference(network, resources, loads=plain)
    cases, series = [], []
    for price in (SINGLE, LMP):
        at = lmp if price == LMP else dict.fromkeys(lmp, single)
        for form, own, unmatched in forms:
            buyer = _Buyer(hours, at, own, at[feeds_in] if feeds_in else single, contract.strike, contract.excess_share, unmatched)
            best = flex_alone.against_prices(network, resources, at, loads=plain, own_mw=own, own_worth=buyer.worth) if resources else base
            without, with_ = buyer.bill(base), buyer.bill(best)
            if without["totalCost"] - with_["totalCost"] <= _NOTHING * max(1.0, abs(without["energyCost"])):  # nobody moves for nothing: equal prices leave the reference
                best, with_ = base, without
            value = without["totalCost"] - with_["totalCost"]
            case = {"price": price, "form": form, "without": without, "with": with_, "value": value, "valuePct": 100 * value / abs(without["totalCost"]) if abs(without["totalCost"]) > 1e-9 else None}
            if price == SINGLE and form == "spot":  # what this schedule saves where it draws
                nodal = _Buyer(hours, lmp, nothing, single, 0.0, 1.0, 0.0)
                case["valueAtLmp"] = nodal.bill(base)["totalCost"] - nodal.bill(best)["totalCost"]
            cases.append(_tidy(case))
            series.append((f"{price}:{form}", best.total()))
    drawn = {"without": base.total(), **dict(series)}
    _log.info("value of flexibility: %d resource(s), %d case(s), %d snapshots", len(resources), len(cases), len(hours))
    return {
        "buys": names, "resources": [{"name": r.name, "kind": r.kind} for r in resources], "hours": float(hours.sum()), "cases": cases,
        "series": [
            {"snapshot": str(t), "singlePrice": round(float(single[i]), 4), "contractMW": round(float(made[i]), 4), **{k: round(float(v[i]), 4) for k, v in drawn.items()}}
            for i, t in enumerate(network.snapshots)
        ],
        "notes": _notes(bundle, everything, int((network.buses_t.marginal_price == 0).all(axis=1).sum())),
    }


def _notes(bundle: dict[str, Any], resources: list[flex.FlexResource], free: int) -> list[str]:
    out = ["The buyer knows all prices of the run and does not change them."]
    options = bundle.get("options") or {}
    if free:
        out.append(f"In {free} snapshot(s) the price is 0 at every bus. That is right where power is free, but windows with on/off decisions also store 0.")
    if resources and not options.get("flexDemandFixed"):
        out.append("The prices are those of a run that already used the flexibility. They are flatter than without it, so the value is on the low side: a run without flexibility "
                   "(flexDemandFixed) gives the prices before it.")
    if (options.get("rollingConfig") or {}).get("enabled"):
        out.append("The run was solved in windows; the buyer here plans over the whole of it.")
    return out


def system_value(one: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """Total cost of the system in two stored runs, one of them with ``flexDemandFixed``, and what the flexibility saves.

    Raises:
        ValueError: the runs are not such a pair, or cover different hours.
    """
    still = [bool((b.get("options") or {}).get("flexDemandFixed")) for b in (one, other)]
    if still[0] == still[1]:
        raise ValueError("To see the value to the system, one of the two runs has to be solved with flexDemandFixed (Flexible demand stands still) and the other without it. "
                         f"Both have it {'on' if still[0] else 'off'}.")
    without, with_ = (one, other) if still[0] else (other, one)

    def of(bundle: dict[str, Any]) -> dict[str, float]:
        result = bundle.get("result") or {}
        cost, _ = total_cost(result)
        if cost is None:
            raise ValueError("One of the runs stores no cost breakdown.")
        meta = result.get("runMeta") or {}
        return {"totalCost": cost, "averagePrice": meta.get("averageSystemPrice"), "hours": meta.get("modeledHours")}

    a, b = of(without), of(with_)
    if a["hours"] != b["hours"]:
        raise ValueError(f"The two runs cover different times ({a['hours']} h and {b['hours']} h).")
    return _tidy({"without": a, "with": b, "value": a["totalCost"] - b["totalCost"]})


def system_notes(one: dict[str, Any], other: dict[str, Any]) -> list[str]:
    """What to know about :func:`system_value` of the two runs."""
    if all(total_cost(b.get("result") or {})[1] for b in (one, other)):
        return []
    return [("The value to the system is not exact: at least one of the two runs was stored without its exact total cost, so its cost lines were added up, "
             "each rounded to a whole currency unit. Solve that run again for the exact value.")]
