from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.hook_registry.table import use

per_generator_emission_factor = use("emission_charges.per_generator_emission_factor")
add_limit = use("engine.add_limit")
share_of = use("engine.share_of")
total_mw = use("utils.total_mw")
shedding_names = use("utils.shedding_names")


class ConstraintSkipped(ValueError):
    """A constraint whose selector matches nothing in this model.

    There is no component to bind, so it is skipped with a note — unlike a
    genuine compile failure, which must stop the run (see
    :func:`raise_on_compile_failures`).
    """


def raise_on_compile_failures(failures: list[str]) -> None:
    """Fail the run when any constraint could not be compiled.

    A constraint the user asked for but that never reached the LP silently
    loosens the study (a cap that is not there), so it is an error, not a note.
    """
    if failures:
        raise HTTPException(
            status_code=400,
            detail=(
                "Custom constraint(s) could not be compiled, so the run was stopped rather "
                "than solved without them: " + "; ".join(failures)
            ),
        )


@dataclass
class ModelContext:
    """Shared linopy building blocks for custom + DSL constraints.

    Built once per solve (or once per rolling-horizon *window*) from the
    assembled network so both the structured custom-constraint path and the
    free-text DSL compile against the same variables and weights.

    ``weights`` / ``modeled_hours`` are scoped to the snapshots currently being
    optimised — i.e. the rolling-horizon window, not the full horizon — so the
    dispatch variable (``gen_p``, which PyPSA builds over the window) and the
    RHS use the *same* time span. ``full_horizon_hours`` keeps the whole-run
    span so absolute (MWh) budgets can be apportioned to the window.
    """

    network: pypsa.Network
    gen_p: Any
    dim: str
    weights: Any
    supply_gens: list[str]
    shed_gens: list[str]
    modeled_hours: float
    full_horizon_hours: float
    cap_var: Any | None
    cap_dim: str | None
    emissions_factors: dict[str, float]
    # Hours of the window's rows that this window COMMITS (rolling horizon with
    # overlap: the first ``horizon - overlap`` rows; later windows re-solve the
    # rest). ``None`` ⇒ the whole window is committed (no overlap / no rolling).
    committed_hours: float | None = None
    # Real time only: MWh of each generator in the rows of the day-ahead window that are not solved now (:class:`backend.run.engine.rolling.Share`).
    # ``modeled_hours`` and ``committed_hours`` are those of that window then, so a limit holds over it and not over every interval by itself.
    known: pd.Series | None = None
    #: The same rows (bool, one per snapshot of the run), for terms on other components.
    known_rows: Any | None = None
    workbook: dict[str, Any] | None = None

    def energy(self, names: list[str]) -> Any:
        """Weighted energy (MWh) of ``names`` over the window: a linear expression."""
        total = (self.gen_p.sel({self.dim: names}) * self.weights).sum()
        return total if self.known is None else total + float(self.known.reindex(names).fillna(0.0).sum())

    @property
    def window_fraction(self) -> float:
        """Share of a whole-run (MWh) budget this window may spend.

        Algorithm:
            $$f = H_\\mathrm{commit} / H_\\mathrm{run}$$
            ASCII: f = committed_hours / full_horizon_hours
            where H_commit is the hours (h, snapshot-weighted) of the rows the
            window commits and H_run the whole run's hours. The per-window
            shares of a rolling run therefore sum to exactly 1, with or without
            overlap; 1.0 outside rolling horizon.
        """
        if self.full_horizon_hours <= 0:
            return 1.0
        hours = self.modeled_hours if self.committed_hours is None else self.committed_hours
        return hours / self.full_horizon_hours


#: ``n.meta`` key of a run over the rest of another one: the hours of that whole run, which a whole-run budget is for.
META_RUN_HOURS = "ragnarok_run_hours"


def modelled_generators(gen_p: Any, dim: str) -> set[str]:
    """Generators with a dispatch variable; PyPSA makes none for one that is not active in a single-period run."""
    return set(gen_p.coords[dim].to_index())


def build_model_context(
    n: pypsa.Network,
    emissions_factors: dict[str, float],
    snapshots: Any | None = None,
) -> ModelContext:
    """Capture the reusable locals needed to express constraints on ``n.model``.

    Args:
        snapshots: the snapshots currently being optimised (the rolling-horizon
            window). When given, weights/hours are restricted to it so the RHS
            matches ``gen_p``'s time span. ``None`` ⇒ the full horizon.
    """
    gen_p = n.model["Generator-p"]
    # PyPSA/linopy uses 'name' as the generator dimension, not 'Generator'
    dim = next(d for d in gen_p.dims if d != "snapshot")
    full_weights = n.snapshot_weightings["generators"]
    weights = full_weights
    if snapshots is not None:
        weights = full_weights.loc[snapshots]
    shed_gens = shedding_names(n.generators)
    modelled = modelled_generators(gen_p, dim)
    supply_gens = [g for g in n.generators.index if g not in set(shed_gens) and g in modelled]
    modeled_hours = float(weights.sum())
    full_horizon_hours = float((n.meta or {}).get(META_RUN_HOURS) or full_weights.sum())
    committed_hours: float | None = None
    known: pd.Series | None = None
    known_rows = None
    if snapshots is not None and isinstance(n.meta, dict) and n.meta.get("ragnarok_rolling_step"):
        window = share_of(n, pd.Index(snapshots))
        committed_hours = float(full_weights.iloc[window.first:window.committed].sum())
        if window.has():
            modeled_hours = float(full_weights.iloc[window.rows].sum())
            known_rows = window.known
            known = n.generators_t.p[window.known].mul(full_weights[window.known], axis=0).sum()
    try:
        cap_var = n.model["Generator-p_nom"]
        cap_dim = cap_var.dims[0]
    except Exception:
        cap_var = None
        cap_dim = None
    return ModelContext(
        network=n,
        gen_p=gen_p,
        dim=dim,
        weights=weights,
        supply_gens=supply_gens,
        shed_gens=shed_gens,
        modeled_hours=modeled_hours,
        full_horizon_hours=full_horizon_hours,
        cap_var=cap_var,
        cap_dim=cap_dim,
        emissions_factors=emissions_factors,
        committed_hours=committed_hours,
        known=known,
        known_rows=known_rows,
    )


def apply_custom_constraints(
    n: pypsa.Network,
    constraints: list[dict[str, Any]],
    emissions_factors: dict[str, float],
    notes: list[str],
    snapshots: Any | None = None,
    skip: frozenset[int] = frozenset(),
) -> None:
    """Apply all enabled custom constraints to the linopy model.

    ``skip`` holds the list indices already written as native ``GlobalConstraint`` rows
    (:mod:`.native_routing`); they are not added again.

    Called inside extra_functionality, so n.model is available. ``snapshots`` is
    the window being optimised (rolling horizon) — weights/hours are scoped to
    it, and absolute (MWh) budgets are apportioned by the window's hour-share so
    a whole-run cap isn't applied in full to every window.

    A constraint whose selector matches nothing is skipped with a note; one that
    fails to compile raises HTTP 400 after every constraint has been tried.
    """
    if not constraints:
        return

    ctx = build_model_context(n, emissions_factors, snapshots)
    gen_p = ctx.gen_p
    dim = ctx.dim
    supply_gens = ctx.supply_gens
    shed_gens = ctx.shed_gens
    modeled_hours = ctx.modeled_hours
    cap_var = ctx.cap_var
    modelled = modelled_generators(gen_p, dim)

    failures: list[str] = []
    for i, c in enumerate(constraints):
        if "enabled" not in c:
            notes.append(f"Constraint '{c.get('label', c.get('metric', ''))}' does not say 'enabled', so it is off.")
        if not c.get("enabled", False) or i in skip:
            continue

        metric: str = c.get("metric", "")
        carrier: str = c.get("carrier", "")
        label: str = c.get("label", metric)
        cname = f"cc_{i}_{metric}"

        try:
            if c.get("value") in (None, ""):
                raise ValueError("it has no value; enter one (0 is a value too) or switch it off")
            try:
                value: float = float(c["value"])
            except (TypeError, ValueError):
                raise ValueError(f"its value {c['value']!r} is not a number") from None
            # ── CO₂ emission intensity cap (tCO₂/MWh) ───────────────────────
            # Constraint: Σ(co2_factor_g × dispatch_g) ≤ value × Σ(dispatch_g), a factor below 0 with its sign
            # where the sum runs over all non-shedding generators. The UI
            # value is in tCO₂/MWh — the same unit PyPSA stores in
            # carriers.co2_emissions, so no conversion is needed.
            if metric == "co2_cap":
                value_tco2 = value
                # Per-generator co2_emissions / η (thermal basis, M3): the cap is
                # on emissions per MWh_electrical delivered, so a lower-efficiency
                # emitter counts more against it.
                eff_ef = per_generator_emission_factor(n, emissions_factors)
                emitters = [
                    (g, float(eff_ef.get(g, 0.0))) for g in n.generators.index if g in modelled
                ]
                emitters = [(g, co2) for g, co2 in emitters if co2 != 0]
                if not emitters:
                    notes.append(f"Constraint '{label}': no generators with a CO₂ factor found — skipped.")
                    continue
                if not supply_gens:
                    notes.append(f"Constraint '{label}': no supply generators found — skipped.")
                    continue
                total_emissions = sum(co2 * ctx.energy([g]) for g, co2 in emitters)
                total_dispatch = ctx.energy(supply_gens)
                # total_emissions [tCO₂] ≤ value_tco2 [tCO₂/MWh] × total_dispatch [MWh]
                add_limit(n, total_emissions - value_tco2 * total_dispatch, "<=", 0.0, cname, label=label, per_mwh=max(abs(co2) for _, co2 in emitters))
                notes.append(f"Constraint '{label}': CO₂ intensity ≤ {value} tCO₂/MWh added.")

            # ── Maximum load shedding ────────────────────────────────────────
            elif metric == "max_load_shed":
                if not shed_gens:
                    notes.append(f"Constraint '{label}': no load-shedding generators — skipped.")
                    continue
                total_shed = ctx.energy(shed_gens)
                cap_value = value * ctx.window_fraction
                add_limit(n, total_shed, "<=", cap_value, cname, label=label)
                msg = f"Constraint '{label}': load shedding ≤ {value} MWh added."
                if ctx.window_fraction < 1.0:
                    msg += f" (apportioned to {cap_value:.4g} MWh for this rolling-horizon window)"
                notes.append(msg)

            # ── Carrier generation cap / floor (MWh) ─────────────────────────
            elif metric in ("carrier_max_gen", "carrier_min_gen"):
                cgens = [g for g in n.generators.index[n.generators.carrier == carrier] if g in modelled]
                if not cgens:
                    notes.append(f"Constraint '{label}': no generators with carrier '{carrier}' — skipped.")
                    continue
                total = ctx.energy(cgens)
                budget = value * ctx.window_fraction
                window_note = (
                    f" (apportioned to {budget:.4g} MWh for this rolling-horizon window)"
                    if ctx.window_fraction < 1.0 else ""
                )
                if metric == "carrier_max_gen":
                    add_limit(n, total, "<=", budget, cname, label=label)
                    notes.append(f"Constraint '{label}': {carrier} generation ≤ {value} MWh added.{window_note}")
                else:
                    add_limit(n, total, ">=", budget, cname, label=label)
                    notes.append(f"Constraint '{label}': {carrier} generation ≥ {value} MWh added.{window_note}")

            # ── Carrier dispatch share cap / floor (%) ───────────────────────
            elif metric in ("carrier_max_share", "carrier_min_share"):
                cgens = [g for g in n.generators.index[n.generators.carrier == carrier] if g in modelled]
                if not cgens or not supply_gens:
                    notes.append(f"Constraint '{label}': carrier '{carrier}' or supply gens missing — skipped.")
                    continue
                carrier_total = ctx.energy(cgens)
                all_total = ctx.energy(supply_gens)
                frac = value / 100.0
                if metric == "carrier_max_share":
                    add_limit(n, carrier_total - frac * all_total, "<=", 0.0, cname, label=label)
                    notes.append(f"Constraint '{label}': {carrier} share ≤ {value}% added.")
                else:
                    add_limit(n, carrier_total - frac * all_total, ">=", 0.0, cname, label=label)
                    notes.append(f"Constraint '{label}': {carrier} share ≥ {value}% added.")

            # ── Carrier weighted-average capacity factor cap / floor (%) ─────
            elif metric in ("carrier_max_cf", "carrier_min_cf"):
                cgens = [g for g in n.generators.index[n.generators.carrier == carrier] if g in modelled]
                if not cgens:
                    notes.append(f"Constraint '{label}': no generators with carrier '{carrier}' — skipped.")
                    continue
                if modeled_hours <= 0:
                    notes.append(f"Constraint '{label}': modeled hours are zero — skipped.")
                    continue

                carrier_total = ctx.energy(cgens)
                capacity_total = total_mw(n.generators, cgens, cap_var)

                frac = value / 100.0
                rhs = frac * capacity_total * modeled_hours
                if metric == "carrier_max_cf":
                    add_limit(n, carrier_total - rhs, "<=", 0.0, cname, label=label)
                    notes.append(f"Constraint '{label}': {carrier} capacity factor ≤ {value}% added.")
                else:
                    add_limit(n, carrier_total - rhs, ">=", 0.0, cname, label=label)
                    notes.append(f"Constraint '{label}': {carrier} capacity factor ≥ {value}% added.")

            # ── Carrier total capacity cap / floor (MW) ──────────────────────
            # Constraint on the carrier's total nameplate capacity (fixed p_nom
            # plus any extendable capacity variable). Capacity is a stock (MW),
            # so there is no snapshot weighting and no rolling-horizon
            # apportioning. If the carrier has no extendable capacity the LHS is
            # a pure constant (no decision variable) and the constraint is
            # skipped with a note rather than added as an infeasible literal.
            elif metric in ("carrier_max_cap", "carrier_min_cap"):
                cgens = [g for g in n.generators.index[n.generators.carrier == carrier] if g in modelled]
                if not cgens:
                    notes.append(f"Constraint '{label}': no generators with carrier '{carrier}' — skipped.")
                    continue
                cap = total_mw(n.generators, cgens, cap_var)
                if isinstance(cap, (int, float)):
                    notes.append(
                        f"Constraint '{label}': carrier '{carrier}' has no extendable capacity "
                        f"(fixed at {float(cap):.4g} MW) — nothing to optimise, skipped."
                    )
                    continue
                if metric == "carrier_max_cap":
                    n.model.add_constraints(cap <= value, name=cname)
                    notes.append(f"Constraint '{label}': {carrier} capacity ≤ {value} MW added.")
                else:
                    n.model.add_constraints(cap >= value, name=cname)
                    notes.append(f"Constraint '{label}': {carrier} capacity ≥ {value} MW added.")

            # ── Carrier capacity share cap / floor (% of total MW) ───────────
            # Share of the carrier's capacity in the fleet's total capacity:
            #   carrier_cap − (value/100)·total_cap  {≤,≥}  0
            # total_cap includes the carrier itself, matching the dispatch-share
            # convention above. Skipped (no decision variable) if all capacity in
            # the ratio is fixed.
            elif metric in ("carrier_max_cap_share", "carrier_min_cap_share"):
                cgens = [g for g in n.generators.index[n.generators.carrier == carrier] if g in modelled]
                if not cgens or not supply_gens:
                    notes.append(f"Constraint '{label}': carrier '{carrier}' or supply gens missing — skipped.")
                    continue
                carrier_cap = total_mw(n.generators, cgens, cap_var)
                total_cap = total_mw(n.generators, supply_gens, cap_var)
                frac = value / 100.0
                combined = carrier_cap - frac * total_cap
                if isinstance(combined, (int, float)):
                    notes.append(
                        f"Constraint '{label}': capacity share for '{carrier}' has no extendable "
                        f"capacity (all fixed) — nothing to optimise, skipped."
                    )
                    continue
                if metric == "carrier_max_cap_share":
                    n.model.add_constraints(combined <= 0, name=cname)
                    notes.append(f"Constraint '{label}': {carrier} capacity share ≤ {value}% added.")
                else:
                    n.model.add_constraints(combined >= 0, name=cname)
                    notes.append(f"Constraint '{label}': {carrier} capacity share ≥ {value}% added.")

            else:
                raise ValueError(f"unknown metric '{metric}'")

        except ConstraintSkipped as exc:
            notes.append(f"Constraint '{label}' could not be added: {exc}")
        except Exception as exc:
            notes.append(f"Constraint '{label}' could not be added: {exc}")
            failures.append(f"'{label}' ({exc})")
    raise_on_compile_failures(failures)
