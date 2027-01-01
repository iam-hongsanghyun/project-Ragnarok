"""Bid-strategy simulator (Tier 2) — does bidding above cost pay off?

A price-taker bids at marginal cost. A firm with market power bids *above* cost:
if it is pivotal (needed to meet load), raising its offer lifts the clearing
price on all its output; if it is not, it just loses dispatch. This simulates a
user-chosen markup: raise the selected owner's offers, re-clear the whole
market, and compare the owner's profit to the price-taker baseline.

Profit is always evaluated at the owner's *true* marginal cost — the markup is
only the offer used for clearing. A positive delta means the markup pays off
(the firm has market power); a negative delta means the market is competitive
enough that withholding backfires.
"""
from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

emission_charges = use("emission_charges.package")
freeze_expansion = use("results_engine.freeze_expansion")
electricity_bus_scope = use("results_engine.electricity_bus_scope")
system_average_price = use("results_engine.system_average_price")

_log = logging.getLogger("pypsa.solver")


def system_avg_price(network: pypsa.Network) -> float | None:
    """The average price of the run, by the same definition as in its summary (``runMeta.averageSystemPrice``)."""
    found = system_average_price(network, electricity_bus_scope(network))
    return None if found is None else round(found, 2)


def _owner_generators(model: dict[str, list[dict[str, Any]]], owner: str, column: str) -> list[str]:
    want = owner.strip()
    return [
        str(r.get("name", "")).strip()
        for r in model.get("generators", []) or []
        if str(r.get("name", "")).strip() and str(r.get(column) or "").strip() == want
    ]


def _true_marginal_cost(network: pypsa.Network, gens: list[str]) -> pd.DataFrame:
    """Per-snapshot TRUE marginal cost (currency/MWh) for ``gens``.

    Dense frame: PyPSA's ``marginal_cost`` (the time-varying series where
    present, else the static column) plus the carbon-pricing module's adder —
    the cost the system was dispatched against.
    """
    return emission_charges.effective_marginal_cost(network)[gens]


def _apply_offer(
    work: pypsa.Network,
    gens: list[str],
    mc_true: pd.DataFrame,
    markup_type: str,
    markup: float,
) -> None:
    """Write the marked-up offers into ``work``'s time-varying cost frame.

    PyPSA prefers ``generators_t.marginal_cost`` over the static column when
    both exist, so the offer must land in the time-varying frame — a static
    write is silently ignored for any generator that already carries a cost
    series (e.g. under a carbon-price schedule), making the markup a no-op.
    """
    mc_t = work.generators_t.marginal_cost
    for g in gens:
        base = mc_true[g].reindex(work.snapshots).fillna(0.0)
        mc_t[g] = base * (1.0 + markup) if markup_type == "percent" else base + markup


def _profit(network: pypsa.Network, gens: list[str], mc_true: pd.DataFrame) -> dict[str, float]:
    """Owner profit / energy / revenue at the network's clearing prices.

    ``mc_true`` is the dense per-snapshot TRUE marginal cost (see
    ``_true_marginal_cost``): profit is measured snapshot by snapshot against
    the true cost — a marked-up offer changes the price, never the cost.
    """
    mp = network.buses_t.marginal_price
    w = network.snapshot_weightings["objective"]
    energy = revenue = cost = 0.0
    for g in gens:
        if g not in network.generators_t.p.columns:
            continue
        bus = str(network.generators.at[g, "bus"])
        p = network.generators_t.p[g]
        e = float((p * w).sum())
        energy += e
        mc = mc_true[g].reindex(p.index).fillna(0.0)
        cost += float((mc * p * w).sum())
        if bus in mp.columns:
            revenue += float((p * mp[bus] * w).sum())
    return {
        "profit": round(revenue - cost, 2),
        "revenue": round(revenue, 2),
        "energyMWh": round(energy, 2),
        "capturePrice": round(revenue / energy, 2) if energy > 1e-9 else None,
    }


def build_bid_strategy(
    network: pypsa.Network,
    model: dict[str, list[dict[str, Any]]],
    *,
    owner: str,
    owner_column: str,
    markup_type: str,
    markup: float,
    currency: str,
    solver_options: dict[str, Any] | None = None,
    io_api: str = "direct",
    run_notes: list[str] | None = None,
) -> dict[str, Any] | None:
    """Compare an owner's profit under a markup strategy vs the price-taker baseline.

    Returns ``None`` when there is nothing to simulate (unsolved network, no
    prices, owner has no generators) or the strategic re-solve fails; ``run_notes`` then says why.
    """
    if not getattr(network, "is_solved", False):
        return None
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty:
        return None
    def nothing(why: str) -> None:
        if run_notes is not None:
            run_notes.append(f"Bid strategy: no result, {why}.")

    column = (owner_column or "owner").strip() or "owner"
    gens = [g for g in _owner_generators(model, owner, column) if g in network.generators.index]
    if not gens:
        return nothing(f"no generator has {owner!r} in column {column}")

    mc_true = _true_marginal_cost(network, gens)
    baseline = _profit(network, gens, mc_true)
    sys_price_base = system_avg_price(network)

    # Strategic re-solve: raise the owner's offers by the markup and re-clear.
    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001
        pass
    try:
        work = network.copy()
        # The counterfactual is "the same fleet offers differently", so capacity
        # must not be re-decided by the strategic re-solve — see
        # market.freeze_expansion.
        freeze_expansion(work)
        # The offers below REWRITE marginal_cost (true cost incl. carbon x markup), and the other
        # owners must still pay the carbon price: the module's scratch-copy form.
        emission_charges.write_marginal_cost_adder(work)
        _apply_offer(work, gens, mc_true, markup_type, markup)
        result = work.optimize(
            solver_name="highs",
            solver_options=solver_options or {},
            io_api=io_api,
            include_objective_constant=False,
        )
    except Exception as exc:  # noqa: BLE001 — never sink the run over the extra solve
        _log.warning("bid-strategy re-solve failed for owner %r: %s", owner, exc)
        return nothing(f"the market with the markup could not be solved: {exc}")
    status = str(result[0]) if isinstance(result, tuple) else str(result)
    if status not in ("ok", "optimal"):
        _log.warning("bid-strategy re-solve non-optimal for owner %r: %s", owner, status)
        return nothing(f"the market with the markup has no solution ({result[1] if isinstance(result, tuple) else status})")

    strategic = _profit(work, gens, mc_true)  # profit at TRUE cost, new clearing
    sys_price_strat = system_avg_price(work)

    delta = round(strategic["profit"] - baseline["profit"], 2)
    _log.info(
        "bid-strategy: owner=%r markup=%s%s Δprofit=%.1f", owner, markup, markup_type, delta,
    )
    return {
        "owner": owner,
        "markupType": markup_type,
        "markup": markup,
        "currency": currency,
        "generatorCount": len(gens),
        "baseline": baseline,
        "strategic": strategic,
        "deltaProfit": delta,
        "systemAvgPrice": {"baseline": sys_price_base, "strategic": sys_price_strat},
    }
