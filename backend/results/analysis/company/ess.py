"""ESS business-case builder (DW3) — is a battery viable, and at what size?

Sweep storage power sizes; for each, optimise a price-taker battery against the
system marginal price (energy arbitrage — charge cheap, discharge dear) and turn
its revenue into project finance: NPV, IRR, payback. Report the sweep and the
NPV-maximising size.

Arbitrage is priced against the *base* run's LMP, i.e. the battery is a price
taker — a standard business-case screen. Only the energy-arbitrage revenue
stream is modelled here; capacity value and ancillary/reserve are not.

Basis: the study covers the modelled window of ``H = Σ_t w_t`` represented
hours (on a pathway run, all periods together: the annual figure is the
average over periods), so the arbitrage revenue is a window total. The annual
margin that feeds NPV / IRR / payback is annualised by ``× 8760 / H``:

    $$M = (R_H - v\\,E^{out}_H) \\cdot 8760 / H - o\\,P, \\qquad C_0 = \\frac{(c_P P + c_E E)}{\\mathrm{CRF}(r, L)},
      \\qquad CF_0 = -C_0,\\; CF_{1..L} = M$$
    ASCII: M = (revenue_H - v*discharged_H)*8760/H - fixed_om*P ; C0 = (cP*P + cE*E)/CRF(r,L) ; CF_t = M.

Symbols: ``R_H`` window arbitrage revenue (currency), energy sold at the price less ``sell_deduction`` minus
energy bought at the price plus ``buy_adder``; ``v`` variable cost (currency/MWh discharged); ``E^out_H`` energy
discharged in the window (MWh); 8760 or the hours per year the user states; ``P`` power (MW); ``E = P·max_hours``
energy (MWh); ``c_P`` capital cost per MW **per year** (annualised — the PyPSA
``capital_cost`` convention) and ``c_E`` per MWh **per year**; ``o`` fixed O&M
(currency/MW/yr); ``r`` discount rate; ``L`` lifetime (years); CRF the capital
recovery factor, so the overnight cost ``C_0`` is the annualised cost divided by CRF.

``arbitrageRevenue`` and ``energyMWh`` in the per-size rows stay on the
window basis (what the sweep actually simulated); ``annualArbitrageRevenue``
and ``annualMargin`` are the annualised figures that feed the NPV.

Capex basis: the capital costs here are user inputs on an ANNUAL basis and never
read the base network's ``capital_cost`` (which the builder may have scaled to the
modelled window), so the window-scaling contract does not apply and nothing is
pro-rated twice: capex enters NPV as an overnight amount at year 0.

The battery is simulated in a reduced single-bus network rebuilt from the
base run's snapshot weights and prices (positional snapshots), so pathway
(period, timestep) runs and plain runs take the same path.
"""
from __future__ import annotations

import logging
import math
from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use
from backend.results.analysis import is_given, missing, required
from backend.results.analysis.company.cashflow import AssetFlow, FinanceTerms, yearly_flows
from backend.results.analysis.company.finance import project_irr, rounded_payback

capital_recovery_factor = use("discounting.capital_recovery_factor")
present_value = use("discounting.present_value")
limits = use("project_settings.limits")
electricity_buses = use("utils.electricity_buses")
number = use("utils.number")

_log = logging.getLogger("pypsa.solver")

DEFAULT_STEPS = 6  # sizes of the sweep where ``essConfig.steps`` states none
_MARKET = "__ess_market"
_EPS = 1e-9


#: Inputs that are passed on only where they are stated.
_STATED = {"charge_efficiency": "chargeEfficiency", "discharge_efficiency": "dischargeEfficiency", "buy_adder": "buyAdder", "sell_deduction": "sellDeduction"}


_PLACE = "Results > Company > Storage business case (essConfig.{})"
#: The inputs without which there is no business case.
_NEEDED = {key: (name, _PLACE.format(key)) for key, name in (
    ("maxHours", "The storage duration (h)"), ("maxSizeMW", "The largest size to try (MW)"), ("lifetimeYears", "The lifetime of the storage (years)"),
)}


def check_ess_inputs(cfg: dict[str, Any]) -> None:
    """Refuse a business case without its size, duration, lifetime or cost.

    Raises:
        ValueError: names the input and where to enter it.
    """
    for key, (name, where) in _NEEDED.items():
        required(cfg.get(key), name, where)
    if not is_given(cfg.get("capitalCostPerMW")) and not is_given(cfg.get("capitalCostPerMWh")):
        raise missing("The capital cost of the storage (per MW and year, or per MWh and year)", _PLACE.format("capitalCostPerMW or capitalCostPerMWh"))


def ess_cost_kwargs(cfg: dict[str, Any]) -> dict[str, Any]:
    """Keyword arguments for the cost / lifetime / loss inputs of ``essConfig``.

    The original keys (``bus``, ``maxHours``, ``capitalCostPerMW``, ``minSizeMW``,
    ``maxSizeMW``, ``steps``, ``roundTripEfficiency``) keep their meaning; these
    are additive::

        capitalCostPerMWh   annualised capital cost of energy capacity, per MWh per year
        fixedOmPerMWYear    fixed O&M, per MW per year
        variableCostPerMWh  cost per MWh discharged
        lifetimeYears       project life; required
        standingLoss        fraction of stored energy lost per hour (0-1)
    """
    def _num(key: str) -> float:
        try:
            return float(cfg.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    return {
        "capital_cost_per_mwh": _num("capitalCostPerMWh"),
        "fixed_om_per_mw_year": _num("fixedOmPerMWYear"),
        "variable_cost_per_mwh": _num("variableCostPerMWh"),
        "lifetime_years": _num("lifetimeYears") or None,
        "standing_loss": _num("standingLoss"),
        **{name: number(cfg[key]) for name, key in _STATED.items() if cfg.get(key) not in (None, "")},
        **({} if cfg.get("cyclic") is None else {"cyclic": bool(cfg["cyclic"])}),
    }


def _electricity_candidates(base_network: pypsa.Network, columns: list[str]) -> list[str]:
    """Priced buses that belong to the electricity system (H2/gas/heat buses excluded)."""
    elec = electricity_buses(base_network)
    return [c for c in columns if str(c) in elec]


def build_ess_business_case(
    base_network: pypsa.Network,
    *,
    bus: str,
    max_hours: float,
    capital_cost_per_mw: float,
    min_size_mw: float,
    max_size_mw: float,
    steps: int,
    round_trip_efficiency: float,
    discount_rate: float,
    currency: str,
    solver_options: dict[str, Any] | None = None,
    io_api: str = "direct",
    capital_cost_per_mwh: float = 0.0,
    fixed_om_per_mw_year: float = 0.0,
    variable_cost_per_mwh: float = 0.0,
    lifetime_years: float | None = None,
    standing_loss: float = 0.0,
    max_steps: int | None = None,
    charge_efficiency: float | None = None,
    discharge_efficiency: float | None = None,
    buy_adder: float = 0.0,
    sell_deduction: float = 0.0,
    cyclic: bool = True,
    terms: FinanceTerms | None = None,
    run_notes: list[str] | None = None,
) -> dict[str, Any] | None:
    """Size sweep of a price-taker battery's arbitrage business case.

    Args:
        capital_cost_per_mw: annualised capital cost, currency per MW per year.
        capital_cost_per_mwh: annualised capital cost of energy capacity,
            currency per MWh per year (0 = none).
        fixed_om_per_mw_year: fixed O&M, currency per MW per year.
        variable_cost_per_mwh: cost per MWh discharged (PyPSA ``marginal_cost``).
        lifetime_years: project life; the study has no result without one.
        standing_loss: fraction of stored energy lost per hour (0-1).
        charge_efficiency, discharge_efficiency: replace the square root of the round trip, each where it is stated.
        buy_adder, sell_deduction: currency/MWh on top of the price for charging, off the price for discharging.
        cyclic: the store ends as full as it starts; ``False`` starts it empty.
        terms: tax, growth, salvage and hours per year the user stated for the finance studies.
        run_notes: notes of the run; says there why no case came out.
        max_steps: the user's limit on sweep steps (Settings > Limits); ``None`` = none.

    Returns:
        ``None`` when there are no marginal prices (a non-LP run) or the
        parameters are degenerate. Otherwise the sweep, plus ``notes`` listing
        any default or simplification applied.
    """
    if not getattr(base_network, "is_solved", False):
        return None
    mp = base_network.buses_t.marginal_price
    if mp is None or mp.empty:
        return None
    terms = terms or FinanceTerms()
    notes: list[str] = terms.notes()

    def nothing(why: str) -> None:
        if run_notes is not None:
            run_notes.append(f"ESS business case: no result, {why}.")

    # Default to the most volatile *electricity* bus (best arbitrage) if none/invalid given.
    if not bus or bus not in mp.columns:
        candidates = _electricity_candidates(base_network, [str(c) for c in mp.columns])
        if not candidates:
            return nothing("no electricity bus has a price")
        asked = bus
        bus = str(mp[candidates].std().idxmax())
        if asked:
            notes.append(f"Bus {asked} has no price in this run: {bus} is used, the electricity bus with the most volatile price.")
    if not bus or bus not in mp.columns:
        return None

    max_size_mw = max(0.0, float(max_size_mw))
    min_size_mw = max(0.0, float(min_size_mw))
    if max_size_mw <= 0:
        return nothing("the largest size is 0 MW")
    n_steps = max(1, int(steps))
    if max_steps is not None and n_steps > max_steps:
        notes.append(f"Swept {max_steps} sizes instead of the {n_steps} asked for: {limits.name_of('limitEssSteps')} is {max_steps}.")
        n_steps = max_steps
    eta_in = float(charge_efficiency) if charge_efficiency is not None else math.sqrt(max(0.0, float(round_trip_efficiency)))
    eta_out = float(discharge_efficiency) if discharge_efficiency is not None else math.sqrt(max(0.0, float(round_trip_efficiency)))
    eta = eta_in * eta_out
    if eta_in <= 0 or eta_out <= 0:
        return nothing("an efficiency of 0 or below cannot be solved: the energy taken from the store is the output divided by it")
    if eta > 1:
        notes.append(f"The round-trip efficiency is {eta:.4g}, above 1: the store gives back more than it takes. Used as entered.")
    r = float(discount_rate or 0.0)
    if not lifetime_years or not float(lifetime_years) > 0:
        return nothing(str(missing(*_NEEDED["lifetimeYears"])))
    life = float(lifetime_years)
    loss = float(standing_loss or 0.0)
    if loss > 1:
        return nothing("a standing loss above 1 per hour takes more than the store holds")
    fixed_om = float(fixed_om_per_mw_year or 0.0)
    energy_capex_rate = float(capital_cost_per_mwh or 0.0)
    var_cost = float(variable_cost_per_mwh or 0.0)
    hours_per_mw = float(max_hours)
    price_values = mp[bus].to_numpy(dtype=float)
    w_values = base_network.snapshot_weightings["objective"].to_numpy(dtype=float)
    # Modelled window (represented hours): window revenue × 8760/H = annual.
    H = float(w_values.sum())
    if H <= 0 or len(price_values) != len(w_values):
        return None
    annualize = terms.hours_per_year / H
    buy_values, sell_values = price_values + float(buy_adder or 0.0), price_values - float(sell_deduction or 0.0)
    pathway = isinstance(base_network.snapshots, pd.MultiIndex)
    if pathway:
        notes.append(
            "Pathway run: periods are concatenated into one dispatch; annual figures "
            "are the average over the modelled periods."
        )

    # One reduced network built from scratch: the chosen bus, a price-taker
    # market node and the battery, on positional snapshots carrying the base
    # run's weights. No component copying, so pathway runs are not a special case.
    # Twice the largest battery: more than it can ever trade, so the market is no limit.
    market_mw = 2.0 * max(max_size_mw, min_size_mw)
    try:
        net = pypsa.Network()
        net.set_snapshots(pd.RangeIndex(len(w_values)))
        for col in ("objective", "generators", "stores"):
            if col in base_network.snapshot_weightings.columns:
                net.snapshot_weightings[col] = base_network.snapshot_weightings[col].to_numpy(dtype=float)
        net.add("Bus", bus)
        net.add("Carrier", ["market", "battery"])
        if buy_adder or sell_deduction:  # two prices: one unit sells to the battery, one buys from it
            net.add("Generator", _MARKET, bus=bus, carrier="market", p_nom=market_mw, p_min_pu=0.0, p_max_pu=1.0)
            net.add("Generator", _MARKET + "_out", bus=bus, carrier="market", p_nom=market_mw, p_min_pu=-1.0, p_max_pu=0.0)
            net.generators_t.marginal_cost[_MARKET] = pd.Series(buy_values, index=net.snapshots)
            net.generators_t.marginal_cost[_MARKET + "_out"] = pd.Series(sell_values, index=net.snapshots)
        else:
            net.add("Generator", _MARKET, bus=bus, carrier="market", p_nom=market_mw, p_min_pu=-1.0, p_max_pu=1.0)
            net.generators_t.marginal_cost[_MARKET] = pd.Series(price_values, index=net.snapshots)
        net.add(
            "StorageUnit", "ess", bus=bus, carrier="battery", p_nom=1.0, max_hours=hours_per_mw,
            efficiency_store=eta_in, efficiency_dispatch=eta_out,
            standing_loss=loss, marginal_cost=var_cost, cyclic_state_of_charge=bool(cyclic),
        )
    except Exception as exc:  # noqa: BLE001
        _log.warning("ESS: could not build reduced network: %s", exc)
        return nothing(f"the battery model could not be built: {exc}")
    w = net.snapshot_weightings["objective"].to_numpy()

    sizes: list[dict[str, Any]] = []
    failed: list[str] = []
    for i in range(n_steps):
        size = min_size_mw + (max_size_mw - min_size_mw) * (i / (n_steps - 1)) if n_steps > 1 else max_size_mw
        if size <= 0:
            continue
        net.storage_units.at["ess", "p_nom"] = size
        try:
            if net.model is not None:
                net.model.solver_model = None
        except Exception:  # noqa: BLE001
            pass
        try:
            result = net.optimize(
                solver_name="highs", solver_options=solver_options or {},
                io_api=io_api, include_objective_constant=False,
            )
        except Exception as exc:  # noqa: BLE001
            _log.warning("ESS size %.1f MW failed: %s", size, exc)
            failed.append(f"{size:g} MW ({exc})")
            continue
        status = str(result[0]) if isinstance(result, tuple) else str(result)
        if status not in ("ok", "optimal"):
            failed.append(f"{size:g} MW ({result[1] if isinstance(result, tuple) else status})")
            continue
        pd_ = net.storage_units_t.p_dispatch["ess"].to_numpy()
        pc = net.storage_units_t.p_store["ess"].to_numpy()
        revenue = float(((pd_ * sell_values - pc * buy_values) * w).sum())
        discharged = float((pd_ * w).sum())
        charged = float((pc * w).sum())
        energy_mwh = size * hours_per_mw
        avg_charge = float((pc * buy_values * w).sum()) / charged if charged > _EPS else None
        avg_discharge = float((pd_ * sell_values * w).sum()) / discharged if discharged > _EPS else None
        annualised_capex = capital_cost_per_mw * size + energy_capex_rate * energy_mwh
        overnight = annualised_capex / capital_recovery_factor(r, life) if annualised_capex else 0.0
        annual_revenue = revenue * annualize
        margin = annual_revenue - var_cost * discharged * annualize - fixed_om * size
        cashflows = yearly_flows([AssetFlow(overnight, margin, life)], terms, round(life))
        npv = present_value(r, cashflows)
        irr = project_irr(cashflows)
        sizes.append({
            # energyMWh / arbitrageRevenue / throughputMWh are WINDOW totals
            # (H represented hours), not annual figures.
            "sizeMW": round(size, 2),
            "energyMWh": round(discharged, 1),
            "arbitrageRevenue": round(revenue, 2),
            "annualArbitrageRevenue": round(annual_revenue, 2),
            "annualFixedOm": round(fixed_om * size, 2),
            **({"annualVariableCost": round(var_cost * discharged * annualize, 2)} if var_cost else {}),
            "annualMargin": round(margin, 2),
            "annualisedCapex": round(annualised_capex, 2),
            "npv": round(npv, 2),
            "irr": round(irr, 5) if irr is not None else None,
            "paybackYears": rounded_payback(cashflows),
            "energyCapacityMWh": round(energy_mwh, 2),
            "chargedMWh": round(charged, 1),
            "throughputMWh": round(discharged, 1),
            "equivalentFullCycles": round(discharged / energy_mwh, 2) if energy_mwh > _EPS else 0.0,
            "annualEquivalentFullCycles": round(discharged * annualize / energy_mwh, 1) if energy_mwh > _EPS else 0.0,
            "avgChargePrice": round(avg_charge, 3) if avg_charge is not None else None,
            "avgDischargePrice": round(avg_discharge, 3) if avg_discharge is not None else None,
            "priceSpread": round(avg_discharge - avg_charge, 3)
            if avg_charge is not None and avg_discharge is not None else None,
        })

    if failed:
        notes.append(f"Not solved, so not in the table: {', '.join(failed)}.")
    if not sizes:
        return nothing("no size was solved" + (f": {', '.join(failed)}" if failed else ""))
    if life != round(life):
        notes.append(f"Cash flows are yearly, so the lifetime of {life:g} years is counted as {round(life)}.")
    best = max(sizes, key=lambda s: s["npv"])
    _log.info("ESS business case: %d sizes on bus %r, best %.1f MW (NPV %.0f)", len(sizes), bus, best["sizeMW"], best["npv"])
    return {
        "bus": bus,
        "maxHours": float(max_hours),
        "roundTripEfficiency": eta,
        "standingLoss": loss,
        "discountRate": r,
        "lifetimeYears": life,
        "currency": currency,
        "windowHours": round(H, 2),
        "annualisationFactor": round(annualize, 4),
        "pathway": pathway,
        "notes": notes,
        "sizes": sizes,
        "bestSizeMW": best["sizeMW"],
        "bestNpv": best["npv"],
    }
