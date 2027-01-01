"""The carbon price as a declared objective term, and the numbers read back from it.

PyPSA has no carbon price (its CO2 instrument is the ``primary_energy`` GlobalConstraint). This
module sends PyPSA the price as ONE extra term of the objective, added by ``extra_functionality``
after PyPSA has built its model. ``marginal_cost`` is left exactly as the workbook states it, so
``n.statistics.opex`` is the fuel (and every other operating) cost and the carbon cost is this
term, evaluated from the solution.

Algorithm:
    For every generator :math:`g` whose carrier has ``co2_emissions`` :math:`e_c \ne 0` (below 0: the unit earns the price):

    $$ \\min \\quad \\ldots + \\sum_{t} w_t\\,\\omega_{p(t)}\\,\\pi_t \\sum_{g}
         \\frac{e_{c(g)}}{\\eta_{g,t}}\\,p_{g,t} $$

    ASCII: objective += sum_t w[t] * omega[period(t)] * price[t] * sum_g co2[carrier g] / eta[g,t] * p[g,t]

    :math:`w_t` objective snapshot weighting (h), :math:`\\omega_p` investment-period objective
    weighting (1 outside a pathway run), :math:`\\pi_t` carbon price (currency/tCO2, see
    :func:`.price.price_series`), :math:`e_c` carrier ``co2_emissions`` (tCO2/MWh of fuel),
    :math:`\\eta_{g,t}` the generator's efficiency (static, or its time series; a blank / non-positive
    value falls back to the static one, then to 1), :math:`p_{g,t}` dispatch (MW). In a stochastic
    run the term is weighted by the scenario probabilities, as PyPSA weights its own costs.

    This is the same quantity as the ``primary_energy`` accounting (``sum w p / eta * e``) priced at
    :math:`\\pi_t`: emissions stay at the generator that burns the fuel. A Link that converts a fuel
    bus (gas -> electricity) carries none: the fuel-supply generator upstream already does, at
    efficiency 1, so nothing is counted twice.

The other pollutants (:mod:`.pollutants`) are charged by the same rule, each with its own price
:math:`\\pi_{j,t}` and rate :math:`a_{g,j,t}` (t/MWh of electricity), and abatement equipment with its variable cost
:math:`v_g` (currency/MWh). The coefficient of :math:`p_{g,t}` is then the sum (:func:`charge_frame`):

    $$ \\kappa_{g,t} = \\pi_t \\frac{e_{c(g)}}{\\eta_{g,t}} + \\sum_j \\pi_{j,t}\\,a_{g,j,t} + v_g $$

    ASCII: kappa[g,t] = price[t] * co2 / eta[g,t] + sum_j price[j,t] * a[g,j,t] + v[g]

The same coefficient is what the module writes into ``marginal_cost`` of a SCRATCH COPY for the
studies that overwrite marginal costs themselves or build the model through a PyPSA entry point with
no ``extra_functionality`` hook (modelling-to-generate-alternatives, strategic bidding): see
:func:`write_marginal_cost_adder`. The network a run is built and solved on never has it.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pandas as pd
import pypsa
import xarray as xr

from . import pollutants
from .accounting import carrier_emission_factors, column_names, first_scenario, fuel_rate_frame
from .price import (
    PLAN_KEY,
    CarbonPriceConfig,
    CarbonPriceScheduleEntry,
    early_snapshots,
    from_meta,
    price_series,
)

# ── the plan a built network carries ──────────────────────────────────────────────

def set_plan(network: pypsa.Network, config: CarbonPriceConfig | None) -> None:
    """Record the price a network was built for (``network.meta``); ``None`` clears it."""
    if config is None or not config.enabled:
        network.meta.pop(PLAN_KEY, None)
        return
    network.meta[PLAN_KEY] = config.to_meta()


def plan_of(network: pypsa.Network) -> CarbonPriceConfig | None:
    """The price recorded on ``network``, ``None`` when it carries none."""
    return from_meta(getattr(network, "meta", {}).get(PLAN_KEY))


def emission_factors(
    network: pypsa.Network,
    carrier_factors: Mapping[str, Any] | None = None,
) -> pd.Series:
    """``co2_emissions`` of each generator's carrier (tCO2/MWh of fuel), indexed by generator name.

    The carrier factors come from the one shared source, :func:`.accounting.carrier_emission_factors`
    (the map a run also puts on ``RunContext.emissions_factors``); pass that map as ``carrier_factors`` when it is
    at hand, otherwise it is read from ``network`` with the same function. A blank or non-numeric factor counts as 0.
    """
    gens = first_scenario(network.generators)
    if gens.empty:
        return pd.Series(dtype=float)
    raw = carrier_emission_factors(network) if carrier_factors is None else carrier_factors
    ef = pd.to_numeric(pd.Series(raw, dtype=object), errors="coerce").fillna(0.0).astype(float)
    return gens["carrier"].map(lambda c: float(ef.get(str(c), 0.0))).astype(float)


#: Key of the equipment cost next to the pollutant names in :func:`pollutant_costs`.
ABATEMENT = "abatement"


# ── the coefficient: currency per MWh of electricity ──────────────────────────────

def adder_frame(
    network: pypsa.Network,
    config: CarbonPriceConfig | None = None,
    *,
    carrier_factors: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    """Carbon cost per MWh of generator output, ``price_t * co2_emissions / eta_t`` (currency/MWh).

    Rows are ``network.snapshots``; columns the emitting generators (``(scenario, name)`` pairs of a
    stochastic network). An empty frame when nothing is priced. ``carrier_factors`` is the shared carrier
    map (``RunContext.emissions_factors``); without it the same map is read from ``network``.
    """
    cfg = config if config is not None else plan_of(network)
    empty = pd.DataFrame(index=network.snapshots, dtype=float)
    if cfg is None or not cfg.is_active or network.generators.empty:
        return empty
    ef = emission_factors(network, carrier_factors)
    return _priced(price_series(cfg, network.snapshots), fuel_rate_frame(network, ef.to_dict()))


def _priced(price: pd.Series, rate: pd.DataFrame) -> pd.DataFrame:
    """``price_t x rate_g,t`` (currency/MWh): one price times one pollutant's rate. Empty when nothing is priced."""
    if rate.empty or (price == 0).all():
        return pd.DataFrame(index=price.index, dtype=float)
    return rate.mul(price.to_numpy(), axis=0)


# ── every charge on emissions: CO2, the other pollutants, abatement equipment ─────


def pollutant_frames(network: pypsa.Network) -> dict[str, pd.DataFrame]:
    """What the pollutant rules of the run cost per MWh of generator output (currency/MWh), by pollutant, priced ones only."""
    plan = pollutants.plan_of(network)
    out: dict[str, pd.DataFrame] = {}
    for p in (plan or {}).get("pollutants", []):
        price = price_series(_schedule(p["prices"]), network.snapshots)
        frame = _priced(price, pollutants.rate_frame(network, p)) if (price != 0).any() else pd.DataFrame()
        if not frame.empty:
            out[p["name"]] = frame
    return out


def _schedule(steps: list[list[float]]) -> CarbonPriceConfig:
    """A pollutant's price steps as a schedule. Before the first stated year the price is 0."""
    entries = [CarbonPriceScheduleEntry(year=int(y), price=float(v)) for y, v in steps]
    if not entries or entries[0].year > 0:
        entries.insert(0, CarbonPriceScheduleEntry(year=0, price=0.0))
    return CarbonPriceConfig(scalar=0.0, schedule=tuple(entries))


def charge_frame(network: pypsa.Network, *, carrier_factors: Mapping[str, Any] | None = None) -> pd.DataFrame:
    """All charges on one MWh of generator output (currency/MWh): carbon, every other priced pollutant, and the variable cost of
    abatement equipment. This is the coefficient the run adds to the objective; without pollutant rules it is the carbon adder."""
    carbon = adder_frame(network, carrier_factors=carrier_factors)
    others = pollutant_charge_frame(network)
    return carbon if others.empty else others if carbon.empty else carbon.add(others, fill_value=0.0)


def pollutant_charge_frame(network: pypsa.Network) -> pd.DataFrame:
    """:func:`charge_frame` without carbon. Empty when the run has no pollutant rules, or none that costs anything."""
    total = pd.DataFrame(index=network.snapshots, dtype=float)
    if pollutants.plan_of(network) is None:
        return total
    for f in (*pollutant_frames(network).values(), pollutants.abatement_frame(network)):
        if not f.empty:
            total = f if total.empty else total.add(f, fill_value=0.0)
    return total


def is_charged(network: pypsa.Network) -> bool:
    """Whether the run adds a carbon price, a pollutant price or an abatement cost to the objective."""
    cfg = plan_of(network)
    return (cfg is not None and cfg.is_active) or not pollutant_charge_frame(network).empty


def objective_weights(network: pypsa.Network, snapshots: pd.Index, *, multi_invest: bool) -> pd.Series:
    """``w_t * omega_p(t)``: the weight PyPSA gives an operating cost at each snapshot."""
    w = network.snapshot_weightings["objective"].reindex(snapshots).fillna(1.0).astype(float)
    if multi_invest and isinstance(snapshots, pd.MultiIndex) and "period" in (snapshots.names or []):
        omega = network.investment_period_weightings["objective"]
        w = w * omega.reindex(snapshots.get_level_values("period")).fillna(1.0).to_numpy()
    return w


# ── the objective term ────────────────────────────────────────────────────────────

def _expression(p: Any, coef: pd.DataFrame) -> Any:
    names = [c for c in coef.columns if c in set(p.indexes["name"])]
    coef = coef[names]
    da = xr.DataArray(
        coef.to_numpy(),
        coords={"snapshot": coef.index, "name": pd.Index(names, name="name")},
        dims=("snapshot", "name"),
    )
    return (p.sel(name=names) * da).sum(["name", "snapshot"])


def extra_functionality(
    n: pypsa.Network,
    snapshots: Any = None,
    *,
    carrier_factors: Mapping[str, Any] | None = None,
) -> None:
    """Add the charges on emissions (:func:`charge_frame`) to ``n.model``'s objective (a PyPSA ``extra_functionality`` hook).

    A no-op when the network carries no price and no abatement cost. Call it once per model (PyPSA does, from
    ``extra_functionality``): a second call would add the term twice. ``carrier_factors`` is the run's
    shared carrier map (``RunContext.emissions_factors``, from
    :func:`.accounting.carrier_emission_factors`); without it the same function reads ``n``.
    """
    m = n.model
    if "Generator-p" not in m.variables:
        return
    p = m["Generator-p"]
    idx = p.indexes["snapshot"]
    adder = charge_frame(n, carrier_factors=carrier_factors)
    if adder.empty:
        return
    weight = objective_weights(n, idx, multi_invest=bool(getattr(n, "_multi_invest", False)))
    if n.has_scenarios:
        parts = []
        for scenario, probability in n.scenario_weightings["weight"].items():
            coef = adder.xs(scenario, level="scenario", axis=1).reindex(idx).mul(weight, axis=0)
            parts.append(_expression(p.sel(scenario=scenario, drop=True), coef) * float(probability))
        term = sum(parts[1:], parts[0])
    else:
        term = _expression(p, adder.reindex(idx).mul(weight, axis=0))
    m.objective.expression = m.objective.expression + term


# ── the numbers read back from the solution ───────────────────────────────────────

def carbon_cost_by_generator(
    network: pypsa.Network,
    config: CarbonPriceConfig | None = None,
    *,
    period_weighted: bool = True,
    per_scenario: bool = False,
) -> pd.Series:
    """Carbon cost of each generator, ``sum_t w_t omega_p pi_t p_t e / eta_t`` (currency), from the solved dispatch.

    This is the objective term evaluated at the solution: the same weights, price and efficiency.
    Expected value over scenarios in a stochastic run. ``period_weighted=False`` leaves out the
    investment-period objective weighting (a per-modelled-window figure, as the company statement
    reports). Indexed by generator name; ``per_scenario=True`` keeps a stochastic run's
    ``(scenario, name)`` index with each scenario's own cost (no probability weighting), the
    shape ``n.statistics.opex(groupby=False)`` has.
    """
    cfg = config if config is not None else plan_of(network)
    return _cost_by_generator(network, adder_frame(network, cfg), period_weighted=period_weighted, per_scenario=per_scenario)


def _cost_by_generator(network: pypsa.Network, adder: pd.DataFrame, *, period_weighted: bool, per_scenario: bool) -> pd.Series:
    """One charge (currency/MWh) times the solved dispatch, with the weights of the objective."""
    if adder.empty:
        return pd.Series(dtype=float)
    snaps = network.snapshots
    pathway = isinstance(snaps, pd.MultiIndex) and "period" in (snaps.names or [])
    weight = objective_weights(network, snaps, multi_invest=pathway and period_weighted)
    p = network.generators_t.p.reindex(snaps)
    cols = [c for c in adder.columns if c in p.columns]
    if not cols:
        return pd.Series(dtype=float)
    cost = (p[cols].fillna(0.0) * adder[cols]).mul(weight, axis=0).sum(axis=0)
    if per_scenario:
        return cost.astype(float)
    if isinstance(cost.index, pd.MultiIndex) and "scenario" in (cost.index.names or []):
        probability = network.scenario_weightings["weight"]
        cost = cost.mul(probability.reindex(cost.index.get_level_values("scenario")).to_numpy(), axis=0)
        cost = cost.groupby(level="name").sum()
    return cost.astype(float)


def pollutant_costs(network: pypsa.Network, *, period_weighted: bool = True, per_scenario: bool = False) -> dict[str, pd.Series]:
    """Cost of each generator by pollutant, and of its equipment under :data:`ABATEMENT` (currency), as :func:`carbon_cost_by_generator`."""
    frames = {**pollutant_frames(network), ABATEMENT: pollutants.abatement_frame(network)}
    return {k: _cost_by_generator(network, f, period_weighted=period_weighted, per_scenario=per_scenario) for k, f in frames.items() if not f.empty}


def equipment_cost(network: pypsa.Network, equipment: dict[str, Any]) -> float:
    """Variable cost of one abatement entry of the plan (currency), from the solved dispatch."""
    return float(_cost_by_generator(network, pollutants.abatement_frame(network, [equipment]), period_weighted=True, per_scenario=False).sum())


def pollutant_cost_by_generator(network: pypsa.Network, *, period_weighted: bool = True, per_scenario: bool = False) -> pd.Series:
    """The same over all pollutants and the equipment together. CO2 is not in it. Empty without pollutant rules."""
    parts = [s for s in pollutant_costs(network, period_weighted=period_weighted, per_scenario=per_scenario).values() if len(s)]
    if not parts:
        return pd.Series(dtype=float)
    total = parts[0]
    for part in parts[1:]:
        total = total.add(part, fill_value=0.0)
    return total


def carbon_cost(network: pypsa.Network, config: CarbonPriceConfig | None = None, *, period_weighted: bool = True) -> float:
    """Total carbon cost of the solved network (currency), the module's declared term at the solution."""
    return float(carbon_cost_by_generator(network, config, period_weighted=period_weighted).sum())


def add_adder(network: pypsa.Network, marginal_cost: pd.DataFrame) -> pd.DataFrame:
    """``marginal_cost`` (a dense snapshot x generator frame) plus every charge on emissions."""
    adder = charge_frame(network)
    if adder.empty:
        return marginal_cost
    return marginal_cost.add(adder.reindex(index=marginal_cost.index, columns=marginal_cost.columns), fill_value=0.0)


def overlay_piecewise_marginal_cost(network: pypsa.Network, mc_dense: pd.DataFrame) -> pd.DataFrame:
    """Replace the scalar cost of curve-priced generators by their realised average.

    ``get_switchable_as_dense("Generator", "marginal_cost")`` returns the scalar
    cost, which PyPSA ignores for a generator that has a curve (so reporting built
    on it prices that generator at 0). The solved ``marginal_cost_piecewise_opt``
    is the per-snapshot average cost per MWh, so ``opt * p * w`` reproduces the
    LP's operating cost for the generator exactly.

    Returns:
        A copy of ``mc_dense`` with those columns overwritten (unchanged when no
        generator has a curve or the network is unsolved).
    """
    gens = network.components["generators"]
    if not gens.has_piecewise("marginal_cost"):
        return mc_dense
    opt = gens.dynamic.get("marginal_cost_piecewise_opt")
    if opt is None or opt.empty:
        return mc_dense
    out = mc_dense.copy()
    for name in gens.piecewise["marginal_cost"].columns.unique("name"):
        if name in opt.columns and name in out.columns:
            out[name] = opt[name].reindex(out.index).astype(float).fillna(0.0)
    return out


def effective_marginal_cost(network: pypsa.Network) -> pd.DataFrame:
    """Per-snapshot cost of one MWh of each generator: PyPSA's ``marginal_cost`` (with the solved
    piecewise-curve cost) plus the charges on emissions. What dispatch is priced at; for merit order,
    finance and the bidding studies."""
    mc = overlay_piecewise_marginal_cost(network, network.get_switchable_as_dense("Generator", "marginal_cost"))
    return add_adder(network, mc)


def carbon_adder_series(network: pypsa.Network, name: str) -> pd.Series:
    """The carbon adder of one generator over the snapshots (zeros when it is not priced)."""
    adder = adder_frame(network)
    if name in adder.columns:
        return adder[name]
    return pd.Series(0.0, index=network.snapshots)


# ── the scratch-copy form ─────────────────────────────────────────────────────────

def write_marginal_cost_adder(network: pypsa.Network, config: CarbonPriceConfig | None = None) -> int:
    """Write the charges on emissions into ``marginal_cost`` of ``network`` and drop their plans.

    ONLY for a scratch copy (``network.copy()``) that a study re-solves where the objective hook is
    unavailable or the study rewrites marginal costs itself (MGA, strategic bidding). The result is
    the old "price inside marginal_cost" network, so those studies reproduce their numbers. The
    run's own network is never touched.

    Returns:
        Number of generators that received an adder.

    Raises:
        ValueError: an emitting generator has a piecewise ``marginal_cost`` curve (a curve ignores
            the scalar / series cost, so the adder would be lost).
    """
    if config is not None:
        set_plan(network, config)
    adder = charge_frame(network)
    set_plan(network, None)
    pollutants.clear(network)
    if adder.empty:
        return 0
    comp = network.components["generators"]
    if comp.has_piecewise("marginal_cost"):
        curved = set(comp.piecewise["marginal_cost"].columns.unique("name"))
        hit = sorted(curved & set(column_names(adder.columns)))
        if hit:
            raise ValueError(
                f"emission charges on generator(s) {', '.join(hit)} with a piecewise marginal_cost curve cannot be "
                "written into a scratch copy: remove the curve or the charge for this study."
            )
    dense = network.get_switchable_as_dense("Generator", "marginal_cost")
    mc_t = network.generators_t.marginal_cost
    for col in adder.columns:
        base = dense[col] if col in dense.columns else 0.0
        mc_t[col] = base + adder[col]
    return int(adder.shape[1])


# ── what the user is told ─────────────────────────────────────────────────────────

def _unpriced_note(network: pypsa.Network) -> list[str]:
    """Links and processes whose carrier has ``co2_emissions``: the price is not on them, which is not to be seen from the result."""
    factors = pd.to_numeric(pd.Series(carrier_emission_factors(network), dtype=object), errors="coerce").fillna(0.0)
    found: list[str] = []
    for frame in (network.links, network.processes):
        rows = first_scenario(frame)
        if not rows.empty and "carrier" in rows.columns:
            found += [str(n) for n, c in rows["carrier"].items() if float(factors.get(str(c), 0.0)) != 0.0]
    if not found:
        return []
    named = f"{', '.join(found[:5])}{' and others' if len(found) > 5 else ''}"
    return [f"The carbon price is charged on generators only. {named}: a link or process whose carrier has co2_emissions, which pays nothing itself. "
            "Its fuel is priced when a generator of an emitting carrier supplies it; for fuel from a store or another source nothing is paid."]


def build_notes(network: pypsa.Network, config: CarbonPriceConfig, currency: str) -> list[str]:
    """Notes of a build: what price the module will send, and to how many generators."""
    if not config.is_active:
        return []
    notes: list[str] = []
    ef = emission_factors(network)
    n_emitting, n_removing = int((ef > 0).sum()), int((ef < 0).sum())
    notes += _unpriced_note(network)
    if n_emitting + n_removing == 0:
        return ["Carbon price set but no generator's carrier has co2_emissions other than 0: nothing is priced.", *notes]
    if n_removing:
        notes.append(f"{n_removing} generator(s) have a carrier with co2_emissions below 0: they earn the carbon price for what they remove.")
    if config.is_scheduled and config.scalar:
        notes.append(f"The carbon price schedule is used, not the flat price of {config.scalar:g}. Remove the schedule to use the flat price.")
    n_early = early_snapshots(config, network.snapshots)
    if n_early:
        notes.append(
            f"{n_early} snapshot(s) precede the first carbon-price schedule year "
            f"({config.schedule[0].label}) and are priced at that entry ({config.schedule[0].price:g}). For no price before it, add an earlier row with price 0."
        )
    if config.is_scheduled and len({e.price for e in config.schedule}) > 1:
        summary = ", ".join(f"{e.label}→{e.price:g}" for e in config.schedule)
        notes.append(
            f"Carbon price schedule [{summary}] {currency}/t is added to the objective for {n_emitting} "
            "emitting generator(s): price × co2_emissions ÷ efficiency × output (marginal_cost is unchanged)."
        )
    else:
        flat = config.schedule[0].price if config.is_scheduled else config.scalar
        notes.append(
            f"Carbon price {flat:.2f} {currency}/t is added to the objective for {n_emitting} "
            "emitting generator(s): price × co2_emissions ÷ efficiency × output (marginal_cost is unchanged)."
        )
    return notes
