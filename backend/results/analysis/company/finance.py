"""Company-level financial model (F2) — project finance per owner.

Turns dispatch + capacity results into the metrics an investor actually asks
for: NPV, IRR, simple and discounted payback, and (when debt is specified)
DSCR. Builds a per-company annual cashflow from each asset's overnight capex at
year 0 and its operating margin over its lifetime, then discounts. The margin is level and before tax
unless the user states otherwise (``cashflow.FinanceTerms``).

The optimiser reports an *annualised* capital cost (the app convention, shared
with F0). We reconstruct the overnight capex from it via the inverse capital
recovery factor — ``C = a · (1 − (1+r)^−L) / r`` — so the year-0 outflow is
explicit and standard IRR / payback fall out of the cashflow. The formulas of discounting, IRR,
payback and the capital recovery factor are in ``backend/app/discounting``.

Basis: dispatch and prices cover only the modelled window of
``H = Σ_t w_t`` represented hours (the build path scales snapshot weightings
to the window, not to 8760 h). Every recurring cashflow here is **annual**, so
the window operating margin is annualised by ``× Y / H`` before it enters
the cashflow, NPV, IRR, payback and DSCR. ``Y`` is 8760 or the hours per year the user states; the solve
charges the window ``H / 8760`` of a yearly cost, so what is stated per year of 8760 h (fixed cost, investment,
other income) counts ``Y / 8760``, and with ``Y = H`` margin and charge are those of the window.

Algorithm:
    $$M = \\left(\\text{revenue}_H - \\text{opex}_H\\right) \\cdot
      \\frac{Y}{H} - F \\frac{Y}{8760}, \\quad
      C = \\frac{a}{\\mathrm{CRF}(r, L)} \\frac{Y}{8760}, \\quad
      \\mathrm{NPV} = \\sum_{t=0}^{T} \\frac{CF_t}{(1+r)^t}, \\quad
      CF_0 = -C,\\; CF_{1..L} = M$$
    ASCII: M = (revenue_H - opex_H) * Y/H - F * Y/8760 ; C = a / CRF(r, L) * Y/8760 ; NPV = sum_t CF_t / (1+r)^t ;
    CF_0 = -C ; CF_t = M.

    Symbols: r = discount rate [-], L = asset lifetime [yr], C = overnight
    capex [currency], H = modelled window [h], Y = hours per year [h], revenue_H / opex_H = window
    totals [currency], F = fixed cost of keeping the asset, ``fom_cost`` times its
    capacity [currency/yr], M = annual operating margin [currency/yr], a =
    annualised capital cost [currency/yr], IRR = rate solving NPV(IRR)=0 [-].
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pypsa

from backend.app.hook_registry.table import use
from backend.results.analysis.company.cashflow import (
    AssetFlow,
    FinanceTerms,
    cover_ratios,
    debt_service,
    yearly_flows,
)

required_inputs = use("required_inputs.package")
effective_marginal_cost = use("emission_charges.effective_marginal_cost")
limits = use("project_settings.limits")

electricity_buses = use("reliability.electricity_buses")
store_link_pairs = use("reliability.store_link_pairs")
capital_recovery_factor = use("discounting.capital_recovery_factor")
internal_rate_of_return = use("discounting.internal_rate_of_return")
payback_years = use("discounting.payback_years")
present_value = use("discounting.present_value")

process_assets = use("results_engine.process_assets")
fixed_cost_of = use("results_engine.fixed_cost_of")
fixed_cost_table = use("results_engine.fixed_cost_table")
overnight_capex_table = use("results_engine.overnight_capex_table")

_log = logging.getLogger("pypsa.solver")


def project_irr(cashflows: list[float]) -> float | None:
    """Rate of return of yearly flows, looked for from -90 % up to 1e9 (a tiny capex beside a full-year margin earns far above 1000 %).

    It stops once the present value is within 1e-6 currency of 0, so it is rough for a project of less than about 1 currency.
    """
    return internal_rate_of_return(cashflows, lowest=-0.9, highest=10.0, highest_tried=1e9, tolerance=1e-6)


def rounded_payback(cashflows: list[float], discount_rate: float = 0.0) -> float | None:
    """Payback in years with 2 decimals, simple or discounted; ``None`` if it is not paid back."""
    years = payback_years(cashflows, discount_rate)
    return None if years is None else round(years, 2)


def _stated_lifetime(df, name: str) -> float | None:
    """The asset's own finite lifetime, ``None`` where it is blank, infinite or not above 0."""
    if "lifetime" in df.columns:
        try:
            v = float(df.at[name, "lifetime"])
            if v > 0 and v != float("inf") and v == v:  # finite, positive, non-NaN
                return v
        except (TypeError, ValueError):
            pass
    return None


def _lifetime(df, name: str, default: float | None = None) -> float:
    """The asset's own lifetime, else the one the user stated for all (``default``); infinite when neither is given."""
    stated = _stated_lifetime(df, name)
    return stated if stated is not None else math.inf if default is None else default


#: Where a lifetime is entered.


def unit_numbers(model: dict[str, list[dict[str, Any]]], sheet: str, column: str) -> dict[str, float]:
    """The numbers of a column the user named, by asset; a blank cell and a text are left out."""
    out: dict[str, float] = {}
    for row in (model.get(sheet) or []) if column else []:
        try:
            out[str(row.get("name", "")).strip()] = float(row[column])
        except (KeyError, TypeError, ValueError):
            continue
    return {k: v for k, v in out.items() if k and v == v}


def named(names: Iterable[str]) -> str:
    """Names for a note, in order."""
    return ", ".join(sorted(set(names)))


@dataclass(frozen=True)
class LinkAsset:
    """One owned link that is no charger or discharger of a store: window revenue and cost, installed MW at bus0."""

    name: str
    capacity_mw: float
    energy_mwh: float
    revenue: float
    variable_cost: float
    unpriced: tuple[str, ...]


def link_assets(network: pypsa.Network, price_of: Callable[[str], np.ndarray | None], weights: np.ndarray, names: Iterable[str]) -> list[LinkAsset]:
    r"""Revenue and operating cost of links, on the rule of a process: every port at the price of its bus.

    Algorithm:
        $$ R = \sum_t w_t \sum_i -p_{i,t}\,\pi_{b_i,t}, \qquad C = \sum_t w_t\, c_t\, p_{0,t} $$
        ASCII: R = sum_t w * sum_i(-p_i * price_i); C = sum_t w * mc * p0

        Symbols: w weight [h]; p_i flow into the link at port i, negative where it delivers [MW]; pi price of the bus [currency/MWh];
        c marginal cost [currency/MWh of p0].

    The links that charge or discharge a store are left out: they are part of the store.
    """
    links, T = network.links, len(network.snapshots)
    wanted = [n for n in names if n in links.index]
    if not wanted:
        return []
    of_stores = {ln for pair in store_link_pairs(network).values() for ln in (*pair.charge, *pair.discharge)}
    ports = sorted(int(c[3:]) for c in links.columns if c.startswith("bus") and c[3:].isdigit())
    out: list[LinkAsset] = []
    for name in wanted:
        if name in of_stores:
            continue
        p0 = _flow(network.links_t.p0, name, T)
        revenue, unpriced = 0.0, []
        for i in ports:
            bus = str(links.at[name, f"bus{i}"] or "")
            frame = network.links_t.get(f"p{i}")
            if bus in ("", "nan") or frame is None or name not in frame.columns:
                continue
            pi = price_of(bus)
            if pi is None:
                unpriced.append(bus)
                continue
            revenue -= float((_flow(frame, name, T) * pi * weights).sum())
        size = float(links.at[name, "p_nom_opt"]) if "p_nom_opt" in links.columns else float(links.at[name, "p_nom"])
        cost = float((_component_series(network, "Link", "marginal_cost", name) * p0 * weights).sum())
        out.append(LinkAsset(str(name), size, float((np.clip(p0, 0.0, None) * weights).sum()), revenue, cost, tuple(unpriced)))
    return out


@dataclass(frozen=True)
class StorageAsset:
    """One storage resource's window economics, on the single shared rule.

    ``revenue`` and ``op_cost`` are window totals (currency, weighted by the
    snapshot weights); ``capex_annual`` is the fixed charge PER YEAR that ``n.statistics`` reports
    (``(capex + fom) / n.nyears``, currency/yr; installed and expanded capacity alike) and
    ``fom_annual`` the ``fom_cost`` part of it; ``overnight`` the ``n.statistics.overnight_cost`` of the asset (currency; NaN when PyPSA cannot
    resolve it). ``capex_sunk`` / ``capex_expanded`` split the horizon capex into what was already
    built and what the solve added.
    """

    name: str
    sheet: str  # model sheet the owner tag lives on: "storage_units" | "stores"
    bus: str
    carrier: str
    capacity_mw: float
    energy_mwh: float
    capex_annual: float
    lifetime: float
    revenue: float
    op_cost: float
    discharged_mwh: float
    charged_mwh: float
    overnight: float = float("nan")
    capex_sunk: float = 0.0
    capex_expanded: float = 0.0
    fom_annual: float = 0.0


_STATIC_FRAME = {"StorageUnit": "storage_units", "Store": "stores", "Link": "links"}


def _component_series(network: pypsa.Network, component: str, attr: str, name: str) -> np.ndarray:
    """Per-snapshot value of ``attr`` (series over static), 0 when the attribute is absent."""
    T = len(network.snapshots)
    try:
        dense = network.get_switchable_as_dense(component, attr)
        if name in dense.columns:
            return dense[name].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — attribute not registered on this component
        pass
    frame = getattr(network, _STATIC_FRAME[component])
    value = float(frame.at[name, attr]) if attr in frame.columns else 0.0
    return np.full(T, value)


def _flow(frame: Any, name: str, T: int) -> np.ndarray:
    return frame[name].to_numpy(dtype=float) if name in frame.columns else np.zeros(T)


def storage_assets(
    network: pypsa.Network,
    price_of: Callable[[str], np.ndarray | None],
    weights: np.ndarray,
    *,
    storage_units: Iterable[str] = (),
    stores: Iterable[str] = (),
    default_lifetime: float | None = None,
) -> list[StorageAsset]:
    """Window revenue / cost / capex of the named storage, one rule for every consumer.

    Finance, the company statement, the company breakdown and the merchant study
    all read storage through here, so they cannot drift apart.

    * ``StorageUnit``: revenue = Σ w (p_dispatch − p_store) π; cost =
      Σ w (marginal_cost·p_dispatch + marginal_cost_storage·soc + spill_cost·spill).
    * ``Store`` + ``Link``: revenue at the electricity side of the chargers and
      dischargers (a Store sitting on an electricity bus is injected directly);
      cost = Σ w (marginal_cost·p + marginal_cost_storage·e) plus the links'
      ``marginal_cost · p0``. Links serving several stores are split pro rata.
    * Capex and overnight cost are read from ``n.statistics`` (store: its own plus its links' pro-rata
      share), never recomputed from ``capital_cost``.

    Assets whose market bus has no price (``price_of`` returns ``None``) are skipped.
    """
    T = len(network.snapshots)
    out: list[StorageAsset] = []
    fixed = fixed_cost_table(network, ["StorageUnit", "Store", "Link"])
    overnight_all = overnight_capex_table(network, ["StorageUnit", "Store", "Link"])

    su = network.storage_units
    for s in storage_units:
        if s not in su.index:
            continue
        bus = str(su.at[s, "bus"])
        pi = price_of(bus)
        t = network.storage_units_t
        if pi is None or s not in t.p_dispatch.columns or s not in t.p_store.columns:
            continue
        pd_ = t.p_dispatch[s].to_numpy(dtype=float)
        pc = t.p_store[s].to_numpy(dtype=float)
        mc = _component_series(network, "StorageUnit", "marginal_cost", str(s))
        mcs = _component_series(network, "StorageUnit", "marginal_cost_storage", str(s))
        spill_cost = _component_series(network, "StorageUnit", "spill_cost", str(s))
        soc = _flow(t.state_of_charge, s, T)
        spill = _flow(t.spill, s, T)
        fc = fixed_cost_of(fixed, "StorageUnit", str(s))
        power = float(su.at[s, "p_nom_opt"]) if "p_nom_opt" in su.columns else float(su.at[s, "p_nom"])
        hours = float(su.at[s, "max_hours"]) if "max_hours" in su.columns else 1.0
        out.append(StorageAsset(
            name=str(s), sheet="storage_units", bus=bus,
            carrier=str(su.at[s, "carrier"]) if "carrier" in su.columns else "",
            capacity_mw=power, energy_mwh=power * hours,
            capex_annual=fc["annual"],
            overnight=float(overnight_all.get(("StorageUnit", str(s)), float("nan"))),
            capex_sunk=fc["capex_sunk"], capex_expanded=fc["capex_expanded"], fom_annual=fc["fom_annual"],
            lifetime=_lifetime(su, s, default_lifetime),
            revenue=float(((pd_ - pc) * pi * weights).sum()),
            op_cost=float(((mc * pd_ + mcs * soc + spill_cost * spill) * weights).sum()),
            discharged_mwh=float((pd_ * weights).sum()),
            charged_mwh=float((pc * weights).sum()),
        ))

    st = network.stores
    wanted = [s for s in stores if s in st.index]
    if wanted:
        pairs = store_link_pairs(network)
        elec = electricity_buses(network)
        links = network.links
        for s in wanted:
            bus = str(st.at[s, "bus"])
            e_nom = float(st.at[s, "e_nom_opt"]) if "e_nom_opt" in st.columns else float(st.at[s, "e_nom"])
            e_max = float(st.at[s, "e_max_pu"]) if "e_max_pu" in st.columns else 1.0
            mc = _component_series(network, "Store", "marginal_cost", str(s))
            mcs = _component_series(network, "Store", "marginal_cost_storage", str(s))
            e_flow = _flow(network.stores_t.e, s, T)
            p_store = _flow(network.stores_t.p, s, T)
            op = float(((mc * p_store + mcs * e_flow) * weights).sum())
            fc = fixed_cost_of(fixed, "Store", str(s))
            capex, fom = fc["annual"], fc["fom_annual"]
            sunk, expanded = fc["capex_sunk"], fc["capex_expanded"]
            over = float(overnight_all.get(("Store", str(s)), float("nan")))
            revenue = discharged = charged = capacity = 0.0
            market_bus = bus
            pair = pairs.get(str(s))
            if pair is not None:
                market_bus = str(links.at[pair.discharge[0], "bus1"])
                for ln in pair.discharge + pair.charge:
                    p0 = _flow(network.links_t.p0, ln, T)
                    p1 = _flow(network.links_t.p1, ln, T)
                    link_mc = _component_series(network, "Link", "marginal_cost", ln)
                    op += float((link_mc * p0 * weights).sum()) * pair.share
                    lfc = fixed_cost_of(fixed, "Link", str(ln))
                    l_size = float(links.at[ln, "p_nom_opt"]) if "p_nom_opt" in links.columns else float(links.at[ln, "p_nom"])
                    capex += lfc["annual"] * pair.share
                    fom += lfc["fom_annual"] * pair.share
                    sunk += lfc["capex_sunk"] * pair.share
                    expanded += lfc["capex_expanded"] * pair.share
                    l_over = float(overnight_all.get(("Link", str(ln)), float("nan")))
                    over = (0.0 if over != over else over) + (0.0 if l_over != l_over else l_over) * pair.share
                    if ln in pair.discharge:
                        pi_l = price_of(str(links.at[ln, "bus1"]))
                        if pi_l is None:
                            continue
                        injected = -p1 * pair.share
                        revenue += float((injected * pi_l * weights).sum())
                        discharged += float((np.clip(injected, 0.0, None) * weights).sum())
                        eff = float(links.at[ln, "efficiency"]) if "efficiency" in links.columns else 1.0
                        capacity += l_size * eff * pair.share
                    else:
                        pi_l = price_of(str(links.at[ln, "bus0"]))
                        if pi_l is None:
                            continue
                        drawn = p0 * pair.share
                        revenue -= float((drawn * pi_l * weights).sum())
                        charged += float((np.clip(drawn, 0.0, None) * weights).sum())
            elif bus in elec and price_of(bus) is not None:
                pi_b = price_of(bus)
                revenue = float((p_store * pi_b * weights).sum())
                discharged = float((np.clip(p_store, 0.0, None) * weights).sum())
                charged = float((np.clip(-p_store, 0.0, None) * weights).sum())
            else:
                continue
            out.append(StorageAsset(
                name=str(s), sheet="stores", bus=market_bus,
                carrier=str(st.at[s, "carrier"]) if "carrier" in st.columns else "",
                capacity_mw=capacity, energy_mwh=e_nom * e_max,
                capex_annual=capex, lifetime=_lifetime(st, s, default_lifetime),
                revenue=revenue, op_cost=op, discharged_mwh=discharged, charged_mwh=charged,
                overnight=over, capex_sunk=sunk, capex_expanded=expanded, fom_annual=fom,
            ))
    return out


def build_company_finance(
    network: pypsa.Network,
    model: dict[str, list[dict[str, Any]]],
    *,
    owner_column: str,
    discount_rate: float,
    currency: str,
    debt: dict[str, Any] | None = None,
    max_years: int | None = None,
    capacity: dict[tuple[str, str], float] | None = None,
    avoidable: set[tuple[str, str]] | None = None,
    terms: FinanceTerms | None = None,
    run_notes: list[str] | None = None,
) -> dict[str, Any] | None:
    """Per-company project-finance metrics from the solved network.

    Args:
        network: A solved network with marginal prices (an LP run).
        model: Raw model dict — source of the owner tags.
        owner_column: Which model column holds the owner tag.
        discount_rate: Discount rate r (fraction) for NPV / overnight capex.
        currency: Currency symbol (passthrough).
        debt: Optional ``{gearing, interestRate, tenorYears}`` for DSCR. Gearing
            0 (default) ⇒ all-equity, DSCR omitted.
        max_years: The user's limit on the cash-flow horizon (Settings > Limits);
            ``None`` = the assets' full lifetimes. When it cuts one, ``notes`` says so.
        capacity: income of each unit in the capacity market, ``(sheet, name) -> currency per year``; it is part of the annual margin.
        avoidable: units that could have retired, ``(sheet, name)``. Their investment is sunk, so it is no cash flow here, and what they cost to keep is
            paid every year out of the margin.
        terms: What the user stated about tax, growth, salvage, timing, prices and the repayment; ``None`` = nothing.
        run_notes: notes of the run; names the assets without a lifetime when no company is left to show.

    Returns:
        ``{ownerColumn, currency, discountRate, companies: [...]}`` or ``None``
        when no owner-tagged asset has both capex and revenue to finance.
        Each company's ``annualMargin`` (and hence the cashflow, NPV, IRR,
        payback and DSCR) is the modelled-window margin annualised by
        ``× 8760 / H`` (H = Σ snapshot weights, the represented hours), less the yearly fixed cost (``fom_cost``).
    """
    if not getattr(network, "is_solved", False):
        return None
    column = (owner_column or "owner").strip() or "owner"
    mp = network.buses_t.marginal_price
    if mp is None or mp.empty:
        return None  # no price signal ⇒ no revenue ⇒ no finance
    weights = network.snapshot_weightings["objective"].to_numpy()
    # Modelled window (represented hours). Window money × Y/H = annual.
    H = float(weights.sum())
    if H <= 0:
        return None
    terms = terms or FinanceTerms()
    annualize, share = terms.hours_per_year / H, terms.year_share
    r = float(discount_rate or 0.0)

    gearing = float((debt or {}).get("gearing", 0.0) or 0.0)
    interest = float((debt or {}).get("interestRate", 0.0) or 0.0)
    tenor = float((debt or {}).get("tenorYears", 0.0) or 0.0)
    use_debt = gearing > 0 and tenor > 0

    def _owner(sheet: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for row in model.get(sheet, []) or []:
            n = str(row.get("name", "")).strip()
            o = str(row.get(column) or "").strip()
            if n and o:
                out[n] = o
        return out

    gen_owner = _owner("generators")
    sto_owner = _owner("storage_units")
    store_owner = _owner("stores")
    process_owner = _owner("processes")
    link_owner = _owner("links")
    if not gen_owner and not sto_owner and not store_owner and not process_owner and not link_owner:
        return None

    assets: dict[str, list[AssetFlow]] = {}
    no_price: list[str] = []
    no_life: list[str] = []
    endless: dict[str, list[str]] = {}  # assets of a company without a lifetime: no yearly cash flow can end
    part_life: list[str] = []
    own_price = unit_numbers(model, "generators", terms.price_column)
    built: dict[tuple[str, str], int] = {}
    if terms.by_build_year:
        for sheet, owners in (("generators", gen_owner), ("storage_units", sto_owner), ("stores", store_owner), ("processes", process_owner), ("links", link_owner)):
            built.update({(sheet, n): round(y) for n, y in unit_numbers(model, sheet, "build_year").items() if n in owners and y > 0})
    first_year = min(built.values(), default=0)
    income = dict(capacity or {})
    other_income = {(sheet, n): v for sheet in ("generators", "storage_units", "stores", "processes", "links")
                    for n, v in unit_numbers(model, sheet, terms.income_column).items()}
    gen_fixed = fixed_cost_table(network, ["Generator", "Process", "Link"])
    overnight_gp = overnight_capex_table(network, ["Generator", "Process", "Link"])

    def _add(company: str, annual_capex: float, margin: float, life: float, overnight: float = float("nan"), *, fom: float = 0.0, key: tuple[str, str]) -> None:
        """``key``: ``(sheet, name)`` of the asset. ``annual_capex``: its fixed charge per year; ``fom``: the ``fom_cost`` part of it, which is no
        investment: it is paid every year out of the margin.

        Overnight capex is PyPSA's ``n.statistics.overnight_cost``. Where PyPSA cannot resolve it
        (a capital_cost row with no discount_rate / lifetime) it is the rest of the per-year charge over the
        capital recovery factor of ``r`` and ``life`` - the only place a conversion is made, and the one that
        needs the PROJECT discount rate."""
        annual_capex, fom, overnight = annual_capex * share, fom * share, overnight * share
        margin += (income.pop(key, 0.0) + other_income.pop(key, 0.0)) * share - fom
        if _stated_lifetime(network.components[key[0]].static, key[1]) is None:
            no_life.append(key[1])
            if not math.isfinite(life):
                endless.setdefault(company, []).append(key[1])
        elif life != round(life):
            part_life.append(key[1])
        annual_capex -= fom
        if key in (avoidable or ()):
            margin, overnight = margin - annual_capex, 0.0
        if overnight == overnight:
            c = overnight
        else:
            c = annual_capex / capital_recovery_factor(r, life) if annual_capex > 0 and math.isfinite(life) else 0.0
        assets.setdefault(company, []).append(AssetFlow(c, margin, life, max(0, built.get(key, first_year) - first_year)))

    # Dense marginal cost: a time-varying series (workbook `generators-
    # marginal_cost`, or a varying carbon-price schedule writing its adder to
    # generators_t only) is invisible in the static column.
    mc_dense = effective_marginal_cost(network)

    for g in network.generators.index:
        company = gen_owner.get(str(g))
        if not company:
            continue
        bus = str(network.generators.at[g, "bus"])
        if bus not in mp.columns and str(g) not in own_price:
            no_price.append(str(g))
            continue
        p = network.generators_t.p[g].to_numpy() if g in network.generators_t.p.columns else None
        if p is None:
            continue
        pi = np.full(len(p), own_price[str(g)]) if str(g) in own_price else mp[bus].to_numpy()
        revenue = float((p * pi * weights).sum())
        mc = mc_dense[g].to_numpy(dtype=float)
        opex = float((mc * p * weights).sum())
        fc = fixed_cost_of(gen_fixed, "Generator", str(g))
        _add(company, fc["annual"], (revenue - opex) * annualize, _lifetime(network.generators, g, terms.default_lifetime),
             float(overnight_gp.get(("Generator", str(g)), float("nan"))), fom=fc["fom_annual"], key=("generators", str(g)))

    # Storage (StorageUnit and Store + Link) through the one shared rule.
    def _price(bus: str) -> np.ndarray | None:
        return mp[bus].to_numpy() if bus in mp.columns else None

    counted: set[tuple[str, str]] = set()
    for a in storage_assets(
        network, _price, weights, storage_units=list(sto_owner), stores=list(store_owner), default_lifetime=terms.default_lifetime,
    ):
        counted.add((a.sheet, a.name))
        company = (sto_owner if a.sheet == "storage_units" else store_owner).get(a.name)
        if company:
            _add(company, a.capex_annual, (a.revenue - a.op_cost) * annualize, a.lifetime, a.overnight, fom=a.fom_annual, key=(a.sheet, a.name))

    no_price += [n for n in sto_owner if n in network.storage_units.index and ("storage_units", n) not in counted]
    no_price += [n for n in store_owner if n in network.stores.index and ("stores", n) not in counted]

    # Processes (P29): net port value at the nodal prices less marginal cost; capex from
    # n.statistics — the same rule as generator economics.
    if process_owner:
        for pa in process_assets(network, _price, weights, names=list(process_owner)):
            _add(
                process_owner[pa.name], pa.capex_annual,
                (pa.revenue - pa.variable_cost) * annualize,
                _lifetime(network.processes, pa.name, terms.default_lifetime),
                float(overnight_gp.get(("Process", pa.name), float("nan"))), fom=fixed_cost_of(gen_fixed, "Process", pa.name)["fom_annual"], key=("processes", pa.name),
            )

    for la in link_assets(network, _price, weights, list(link_owner)):
        no_price += [f"{la.name} at {bus}" for bus in la.unpriced]
        fc = fixed_cost_of(gen_fixed, "Link", la.name)
        _add(link_owner[la.name], fc["annual"], (la.revenue - la.variable_cost) * annualize, _lifetime(network.links, la.name, terms.default_lifetime),
             float(overnight_gp.get(("Link", la.name), float("nan"))), fom=fc["fom_annual"], key=("links", la.name))

    # Units with capacity income whose energy these results do not count (the links of a store).
    owners = {sheet: _owner(sheet) for sheet in {sheet for sheet, _ in income}}
    for (sheet, name), _paid in list(income.items()):
        if company := owners[sheet].get(name):
            _add(company, 0.0, 0.0, _lifetime(network.components[sheet].static, name, terms.default_lifetime), 0.0, key=(sheet, name))

    companies: list[dict[str, Any]] = []
    notes: list[str] = terms.notes()
    if no_life and terms.default_lifetime is not None:
        notes.append(f"Lifetime of {terms.default_lifetime:g} years, stated for all, used for: {named(no_life)}.")
    if endless:
        lacking = (f"{required_inputs.input_of('financeConfig', 'defaultLifetimeYears').error(of=named(n for v in endless.values() for n in v))} "
                   f"No NPV, IRR, payback or DSCR for: {named(endless)}.")
        notes.append(lacking)
        if run_notes is not None:
            run_notes.append(f"Company finance: {lacking}")
        for company in endless:
            assets.pop(company, None)
    if part_life:
        notes.append(f"Cash flows are yearly, so the lifetime is rounded to whole years: {named(part_life)}.")
    if no_price:
        notes.append(f"No price at the bus, so not counted: {named(no_price)}.")
    if own_price and (priced := set(own_price) & set(gen_owner)):
        notes.append(f"Revenue at the price of column {terms.price_column}, not at the nodal price: {named(priced)}.")
    longest = max((a.start + round(a.life) for rows in assets.values() for a in rows), default=0)
    if max_years is not None and longest > max_years:
        notes.append(f"Cash flows stop after {max_years} years (longest asset lifetime {longest}): {limits.name_of('limitFinanceYears')} is {max_years}.")
    for company, rows in assets.items():
        capex_total = sum(a.capex for a in rows)
        margin_total = sum(a.margin for a in rows)
        horizon = max((a.start + round(a.life) for a in rows), default=0)
        if max_years is not None:
            horizon = min(horizon, max_years)
        if horizon <= 0:
            continue
        cashflows = yearly_flows(rows, terms, horizon)
        npv = present_value(r, cashflows)
        irr = project_irr(cashflows)
        entry: dict[str, Any] = {
            "company": company,
            "overnightCapex": round(capex_total, 2),
            "annualMargin": round(margin_total, 2),
            "horizonYears": horizon,
            "npv": round(npv, 2),
            "irr": round(irr, 5) if irr is not None else None,
            "paybackYears": rounded_payback(cashflows),
            "discountedPaybackYears": rounded_payback(cashflows, r),
            "dscr": None,
        }
        if use_debt and capex_total > 0:
            debt_amount = gearing * capex_total
            if terms.level and terms.repayment == "annuity" and not terms.grace_years and not terms.balloon:
                service = debt_amount * capital_recovery_factor(interest, tenor)
                entry["dscr"] = round(margin_total / service, 3) if service > 1e-9 else None
            else:
                # The investment itself is no flow that serves the loan, whatever the year it falls in.
                available = [f + sum(a.capex for a in rows if a.start == t) for t, f in enumerate(cashflows)][1:]
                try:
                    ratios = cover_ratios(available, debt_service(debt_amount, interest, tenor, terms, available))
                except ValueError as exc:
                    notes.append(f"{company}: no DSCR, {exc}")
                    ratios = []
                if ratios:
                    entry["dscr"], entry["dscrAverage"] = round(min(ratios), 3), round(sum(ratios) / len(ratios), 3)
        companies.append(entry)

    if not companies and not endless:
        return None  # nobody owns anything; otherwise the block says in its notes why it has no figures
    companies.sort(key=lambda c: (c["npv"] if c["npv"] is not None else 0.0), reverse=True)
    _log.info("company finance: %d companies (r=%.3f, debt=%s)", len(companies), r, use_debt)
    return {
        "ownerColumn": column,
        "currency": currency,
        "discountRate": r,
        "companies": companies,
        "notes": notes,
    }
