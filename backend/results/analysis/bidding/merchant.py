"""Merchant / price-taker optimisation (B1) — most-profitable for one owner.

The system solve answers *least-cost for the whole system*. An investor asks a
different question: given a price signal, how should **my** assets dispatch (and
how much should I build) to maximise **my** profit? That is the merchant /
price-taker model.

Two stages:

1. **Price** — π(t). Either the system locational marginal price from the
   stage-1 cost-min run (``buses_t.marginal_price``) — the standard
   merchant-investor model — or a user-supplied exogenous price.
2. **Owner optimise** — a reduced network holding only the owner's assets, each
   connected to a *price-taker market node* (a generator priced at π(t) with
   ``p_min_pu = -1`` so the owner can both sell into and buy from the market).
   Minimising ``Σ mc·p + Σ π·p_market`` over that network is exactly maximising
   the owner's profit, because the market term equals ``−(revenue − purchase)``.

Single-level LP/MILP on the existing PyPSA + linopy + HiGHS stack — no new
solver. Storage arbitrage, hydro and build-vs-retire timing all fall out of the
LP; an unconstrained single generator degenerates to the threshold rule
(dispatch when π > marginal cost).
"""
from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use

required_inputs = use("required_inputs.package")
emission_charges = use("emission_charges.package")
electricity_buses = use("utils.electricity_buses")
store_link_pairs = use("utils.store_link_pairs")
freeze_expansion = use("results_engine.freeze_expansion")
fixed_cost_of = use("results_engine.fixed_cost_of")
fixed_cost_table = use("results_engine.fixed_cost_table")

_log = logging.getLogger("pypsa.solver")

_MARKET_PREFIX = "__market_"


def owner_assets_from_model(
    model: dict[str, list[dict[str, Any]]], owner: str, *, column: str = "owner",
) -> dict[str, list[str]]:
    """Names of the generators / storage units / stores whose ``column`` equals ``owner``.

    The owner tag lives on the model rows (a user-chosen column — ``owner``,
    ``Company``, ``operator``, …); PyPSA drops unknown columns at build time, so
    we read ownership from the model, not the network.
    """
    want = owner.strip()
    out: dict[str, list[str]] = {"generators": [], "storage_units": [], "stores": []}
    for sheet, key in (("generators", "generators"), ("storage_units", "storage_units"), ("stores", "stores")):
        for row in model.get(sheet, []) or []:
            name = str(row.get("name", "")).strip()
            if name and str(row.get(column) or "").strip() == want:
                out[key].append(name)
    return out


def refuse_unknown_owner(model: dict[str, list[dict[str, Any]]], owner: Any, column: str, sheets: tuple[str, ...], where: str) -> None:
    """Raise ``ValueError`` when no row of ``sheets`` has ``owner`` in ``column``; a blank owner is left to the check of the required inputs."""
    column, want = (column or "owner").strip() or "owner", str(owner or "").strip()
    known = {str(r.get(column) or "").strip() for sheet in sheets for r in model.get(sheet) or []} - {""}
    if want and want not in known:
        has = f"It has: {', '.join(sorted(known))}" if known else "It is empty or not there"
        raise ValueError(f"The owner {want!r} is in no row of the column {column} ({', '.join(sheets)}). {has}. Correct the owner in {where}, or the column in ownerColumn.")


def _market_mw(work: pypsa.Network) -> float:
    """More power than the owner's assets can ever trade together (MW), so the market node is no limit."""
    total = 1.0
    for component, sheet in (("Generator", work.generators), ("StorageUnit", work.storage_units), ("Link", work.links)):
        if len(sheet):
            peak = max(float(work.get_switchable_as_dense(component, a).abs().max().max()) for a in ("p_max_pu", "p_min_pu"))
            total += float(sheet["p_nom"].sum()) * max(1.0, peak)
    if len(work.stores):  # a store has no power limit of its own: all its energy within the shortest step
        total += float(work.stores["e_nom"].sum()) / float(work.snapshot_weightings["stores"].min() or 1.0)
    return 2.0 * total


def _price_by_bus(
    network: pypsa.Network,
    buses: list[str],
    *,
    price_source: str,
    flat_price: float | None,
    price_series: list[float] | None,
    owner: str,
) -> dict[str, list[float]] | None:
    """π(t) per owner bus. ``None`` if LMPs were requested but unavailable.

    Raises:
        ValueError: the source of the price is not stated or unknown, a price of the user's own was chosen and none is given, or the
            series has another length than the run.
    """
    n_snap = len(network.snapshots)
    required_inputs.check("merchantConfig", {"owner": owner, "priceSource": price_source, "flatPrice": flat_price, "priceSeries": price_series})
    if price_source == "series":
        if price_series and len(price_series) != n_snap:
            raise ValueError(f"the price series has {len(price_series)} values and the run {n_snap} snapshots. Correct it in {required_inputs.input_of('merchantConfig', 'priceSeries').where}.")
        series = [float(v) for v in price_series] if price_series else [float(flat_price)] * n_snap  # type: ignore[arg-type]
        return {bus: list(series) for bus in buses}
    # LMP: the shadow price of each bus's energy balance from stage 1.
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty:
        return None
    out: dict[str, list[float]] = {}
    for bus in buses:
        if bus not in mp.columns:
            return None
        out[bus] = [float(v) for v in mp[bus].to_numpy()]
    return out


def build_merchant(
    network: pypsa.Network,
    model: dict[str, list[dict[str, Any]]],
    *,
    owner: str,
    owner_column: str = "owner",
    price_source: str,
    flat_price: float | None,
    price_series: list[float] | None,
    currency: str,
    solver_options: dict[str, Any] | None = None,
    io_api: str = "direct",
    run_notes: list[str] | None = None,
) -> dict[str, Any] | None:
    """Optimise one owner's assets against a price signal; return their economics.

    Args:
        network: A network already solved by ``n.optimize()`` (stage 1).
        model: The raw model dict — source of the owner tags.
        owner: Which owner value to analyse.
        owner_column: Which model column holds the owner tag (``owner``,
            ``Company``, …).
        price_source: ``"lmp"`` (stage-1 marginal price) or ``"series"`` (exogenous).
        flat_price: Flat price for ``"series"`` mode (per MWh, run currency).
        price_series: Optional hourly price overriding ``flat_price`` in series mode.
        currency: Currency symbol (passthrough for the UI).
        solver_options: HiGHS options mirrored from the main solve.
        io_api: linopy IO api mirrored from the main solve.
        run_notes: notes of the run; says there why no result came out.

    Returns:
        ``{owner, priceSource, currency, priceStats, assets, totals, notes}`` or
        ``None`` when there is nothing to analyse (owner has no assets, network
        unsolved, or LMPs requested but unavailable).

    Basis: the reported economics are a **window P&L** over the modelled
    ``H = Σ_t w_t`` represented hours. Revenue and operating cost are window
    totals; the capital charge is what PyPSA charged over the same horizon
    (``n.statistics.capex + n.statistics.fom``, read before the freeze), so ``profit``
    subtracts like from like:

    $$\\text{profit} = R_H - O_H - (\\text{capex}^{stat}_H + \\text{fom}^{stat}_H)$$
    ASCII: profit = revenue_H - opex_H - (statistics.capex + statistics.fom).
    """
    if not getattr(network, "is_solved", False):
        return None
    column = (owner_column or "owner").strip() or "owner"
    assets = owner_assets_from_model(model, owner, column=column)
    own_gens = [g for g in assets["generators"] if g in network.generators.index]
    own_storage = [s for s in assets["storage_units"] if s in network.storage_units.index]
    # A Store trades through its Links (or directly, on an electricity bus); a
    # store with neither has no market access and is left out.
    store_pairs = store_link_pairs(network)
    elec = electricity_buses(network)
    own_stores: list[str] = []
    store_buses: set[str] = set()
    own_links: set[str] = set()
    for s in assets["stores"]:
        if s not in network.stores.index:
            continue
        pair = store_pairs.get(s)
        if pair is not None:
            own_links.update(pair.discharge + pair.charge)
            store_buses.update(str(network.links.at[ln, "bus1"]) for ln in pair.discharge)
            store_buses.update(str(network.links.at[ln, "bus0"]) for ln in pair.charge)
        elif str(network.stores.at[s, "bus"]) in elec:
            store_buses.add(str(network.stores.at[s, "bus"]))
        else:
            continue
        own_stores.append(s)
    if not own_gens and not own_storage and not own_stores:
        return None

    buses = sorted({
        *(str(network.generators.at[g, "bus"]) for g in own_gens),
        *(str(network.storage_units.at[s, "bus"]) for s in own_storage),
        *store_buses,
    })
    try:
        price = _price_by_bus(
            network, buses,
            price_source=price_source, flat_price=flat_price, price_series=price_series, owner=owner,
        )
    except ValueError as exc:
        if run_notes is not None:
            run_notes.append(f"Merchant study: no result, {exc}")
        return None
    if price is None:
        _log.warning("merchant: LMPs unavailable for owner %r — skipping", owner)
        if run_notes is not None:
            run_notes.append("Merchant study: no result, this run has no price at the buses of the owner's assets.")
        return None

    weights = network.snapshot_weightings["objective"].to_numpy()
    # Modelled window (represented hours); annual capex × H/8760 = window share.
    H = float(weights.sum())
    if H <= 0:
        return None
    # ``copy()`` refuses with a solver model attached; the app reads every number
    # from solved dataframes, so detaching is side-effect-free downstream.
    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001
        pass

    # Fixed charge (capex + fom) over the modelled horizon, read from n.statistics on the SOLVED
    # system network before the freeze below: installed and expanded capacity alike, exactly what
    # PyPSA charged. No pro-rating - the statistics are already on the horizon.
    fixed = fixed_cost_table(network, ["Generator", "StorageUnit"])
    capex_horizon: dict[tuple[str, str], float] = {}
    for comp in ("Generator", "StorageUnit"):
        for name in (n_ for (c_, n_) in fixed.index if c_ == comp):
            fc = fixed_cost_of(fixed, comp, str(name))
            capex_horizon[(comp, str(name))] = fc["capex_horizon"] + fc["fom_horizon"]

    def _price_of(bus: str) -> np.ndarray | None:
        return np.asarray(price[bus], dtype=float) if bus in price else None

    # Store capex (energy + its links) from the same rule finance uses, read
    # off the solved system network before the freeze. That rule reports per YEAR, so
    # n.nyears (PyPSA's horizon) turns it back into the horizon charge.
    storage_assets = use("company.storage_assets")  # here: every run loads this file, the company statement need not be there
    store_capex = {
        a.name: a.capex_annual * float(network.nyears)
        for a in storage_assets(network, _price_of, weights, stores=own_stores)
    }

    work = network.copy()
    # Strip everything that is not the owner's assets: the owner trades only with
    # the price-taker market node, not with the rest of the system.
    drop_gens = [g for g in work.generators.index if g not in own_gens]
    if drop_gens:
        work.remove("Generator", drop_gens)
    drop_storage = [s for s in work.storage_units.index if s not in own_storage]
    if drop_storage:
        work.remove("StorageUnit", drop_storage)
    # The owner's Stores and the Links that wire them to the grid stay.
    drop_stores = [s for s in work.stores.index if s not in own_stores]
    if drop_stores:
        work.remove("Store", drop_stores)
    drop_links = [ln for ln in work.links.index if ln not in own_links]
    if drop_links:
        work.remove("Link", drop_links)
    for comp, attr in (("Load", "loads"), ("Line", "lines"), ("Transformer", "transformers")):
        idx = list(getattr(work, attr).index)
        if idx:
            work.remove(comp, idx)

    # Freeze the owner's assets at the capacity the SYSTEM solve gave them.
    # Without this the copied assets are still extendable and the re-solve below
    # sizes them itself, which drives profit to exactly zero by construction —
    # see market.freeze_expansion.
    freeze_expansion(work)
    # Stores carry their size as e_nom, which freeze_expansion does not read.
    if len(work.stores) and "e_nom_extendable" in work.stores.columns:
        ext = work.stores.index[work.stores["e_nom_extendable"].astype(bool)]
        if len(ext) and "e_nom_opt" in work.stores.columns:
            work.stores.loc[ext, "e_nom"] = work.stores.loc[ext, "e_nom_opt"].astype(float)
            work.stores.loc[ext, "e_nom_extendable"] = False

    # One price-taker market node per owner bus: a generator priced at π(t) that
    # can supply (owner buys) or absorb (owner sells, p < 0) any volume.
    market_mw = _market_mw(work)
    for bus in buses:
        name = f"{_MARKET_PREFIX}{bus}"
        work.add("Generator", name, bus=bus, carrier="market",
                 p_nom=market_mw, p_min_pu=-1.0, p_max_pu=1.0)
        work.generators_t.marginal_cost[name] = price[bus]

    try:
        result = work.optimize(
            solver_name="highs",
            solver_options=solver_options or {},
            io_api=io_api,
            include_objective_constant=False,
            extra_functionality=emission_charges.extra_functionality,
        )
    except Exception as exc:  # noqa: BLE001 — never sink the run over the merchant extra
        _log.warning("merchant optimise failed for owner %r: %s", owner, exc)
        return None
    status = str(result[0]) if isinstance(result, tuple) else str(result)
    if status not in ("ok", "optimal"):
        _log.warning("merchant optimise non-optimal for owner %r: %s", owner, status)
        return None

    asset_rows: list[dict[str, Any]] = []
    tot_rev = tot_cost = tot_capex = tot_energy = 0.0

    def _capex(comp: str, name: str) -> float:
        """Window share of the annualised capital charge (× H/8760).

        Sourced from ``n.statistics`` (capex + fom over the horizon), captured off the system network before
        the assets were frozen. Installed (sunk) capacity carries its charge too:
        PyPSA's ``capex`` statistic includes ``p_nom``.
        """
        return capex_horizon.get((comp, str(name)), 0.0)

    # Dense marginal cost — the LP dispatched on the time-varying cost (series
    # workbook column or varying carbon adder), so the report must price the
    # same way; the static column alone would overstate profit.
    mc_dense_gen = emission_charges.add_adder(work, work.get_switchable_as_dense("Generator", "marginal_cost"))
    try:
        mc_dense_su = work.get_switchable_as_dense("StorageUnit", "marginal_cost")
    except Exception:  # noqa: BLE001 — no storage marginal_cost registered
        mc_dense_su = None

    for g in own_gens:
        bus = str(work.generators.at[g, "bus"])
        p = work.generators_t.p[g].to_numpy()
        pi = price[bus]
        energy = float((p * weights).sum())
        revenue = float((p * pi * weights).sum())
        mc = mc_dense_gen[g].to_numpy(dtype=float)
        op_cost = float((mc * p * weights).sum())
        capex = _capex("Generator", g)
        cap = float(work.generators.at[g, "p_nom_opt"])
        asset_rows.append({
            "name": g, "type": "generator", "bus": bus,
            "carrier": str(work.generators.at[g, "carrier"]),
            "capacityMW": round(cap, 3),
            "energyMWh": round(energy, 2),
            "revenue": round(revenue, 2),
            "operatingCost": round(op_cost, 2),
            "capex": round(capex, 2),
            "profit": round(revenue - op_cost - capex, 2),
            "capturePrice": round(revenue / energy, 2) if energy > 1e-9 else None,
        })
        tot_rev += revenue
        tot_cost += op_cost
        tot_capex += capex
        tot_energy += energy

    for s in own_storage:
        bus = str(work.storage_units.at[s, "bus"])
        pd_ = work.storage_units_t.p_dispatch[s].to_numpy()
        pc = work.storage_units_t.p_store[s].to_numpy()
        pi = price[bus]
        net = pd_ - pc
        energy = float((pd_ * weights).sum())  # energy sold
        revenue = float((net * pi * weights).sum())
        if mc_dense_su is not None and s in mc_dense_su.columns:
            mc = mc_dense_su[s].to_numpy(dtype=float)
        else:
            mc = float(work.storage_units.at[s, "marginal_cost"]) if "marginal_cost" in work.storage_units.columns else 0.0
        op_cost = float((mc * pd_ * weights).sum())
        capex = _capex("StorageUnit", s)
        cap = float(work.storage_units.at[s, "p_nom_opt"])
        asset_rows.append({
            "name": s, "type": "storage", "bus": bus,
            "carrier": str(work.storage_units.at[s, "carrier"]),
            "capacityMW": round(cap, 3),
            "energyMWh": round(energy, 2),
            "revenue": round(revenue, 2),
            "operatingCost": round(op_cost, 2),
            "capex": round(capex, 2),
            "profit": round(revenue - op_cost - capex, 2),
            "capturePrice": round(revenue / energy, 2) if energy > 1e-9 else None,
        })
        tot_rev += revenue
        tot_cost += op_cost
        tot_capex += capex
        tot_energy += energy

    # Stores (+ Links) on the shared storage rule; capex from the pre-freeze read.
    for a in storage_assets(work, _price_of, weights, stores=own_stores):
        capex = store_capex.get(a.name, 0.0)
        asset_rows.append({
            "name": a.name, "type": "storage", "bus": a.bus, "carrier": a.carrier,
            "capacityMW": round(a.capacity_mw, 3),
            "energyMWh": round(a.discharged_mwh, 2),
            "revenue": round(a.revenue, 2),
            "operatingCost": round(a.op_cost, 2),
            "capex": round(capex, 2),
            "profit": round(a.revenue - a.op_cost - capex, 2),
            "capturePrice": round(a.revenue / a.discharged_mwh, 2) if a.discharged_mwh > 1e-9 else None,
        })
        tot_rev += a.revenue
        tot_cost += a.op_cost
        tot_capex += capex
        tot_energy += a.discharged_mwh

    flat_prices = [v for series in price.values() for v in series]
    price_stats = {
        "mean": round(sum(flat_prices) / len(flat_prices), 2) if flat_prices else None,
        "min": round(min(flat_prices), 2) if flat_prices else None,
        "max": round(max(flat_prices), 2) if flat_prices else None,
    }
    _log.info(
        "merchant: owner=%r assets=%d profit=%.1f (source=%s)",
        owner, len(asset_rows), tot_rev - tot_cost - tot_capex, price_source,
    )
    return {
        "owner": owner,
        "ownerColumn": column,
        "priceSource": price_source,
        "currency": currency,
        "priceStats": price_stats,
        "assets": asset_rows,
        "totals": {
            "revenue": round(tot_rev, 2),
            "operatingCost": round(tot_cost, 2),
            "capex": round(tot_capex, 2),
            "profit": round(tot_rev - tot_cost - tot_capex, 2),
            "energyMWh": round(tot_energy, 2),
        },
    }
