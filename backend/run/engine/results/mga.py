"""Modelling-to-Generate-Alternatives (MGA) — the near-optimal capacity space.

A single cost-optimal plan hides the fact that many *structurally different*
systems cost almost the same. MGA maps that ambiguity: for each technology it
asks "how little / how much of this carrier can the system build while staying
within ``slack`` of optimal cost?". The min/max pair per carrier traces the
near-optimal corridor — the decision-relevant spread, not a single point.

We delegate the optimisation to PyPSA's ``n.optimize.optimize_mga`` verbatim
(engine-feature parity). Each direction runs on a fresh ``network.copy()`` of
the *solved* optimum so the budget constraint
(``total_cost <= (1 + slack) * optimal_cost``) is always rebuilt from the true
optimum rather than drifting onto a previous alternative.
"""
from __future__ import annotations

import logging
from functools import partial
from typing import Any

import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.hook_registry.table import use

growth = use("expansion_app.growth")

emission_charges = use("emission_charges.package")
mga_slack = use("engine.mga_slack")

_log = logging.getLogger("pypsa.solver")


def _capacity_by_carrier(network: pypsa.Network) -> dict[str, float]:
    """Optimised generator capacity (MW) summed per carrier."""
    gens = network.generators
    if gens.empty:
        return {}
    grouped = gens.groupby("carrier")["p_nom_opt"].sum()
    return {str(c): round(float(v), 3) for c, v in grouped.items()}


def _priced_copy(network: pypsa.Network) -> pypsa.Network:
    """Scratch copy for an MGA solve, with the carbon price in ``marginal_cost``.

    ``optimize_mga`` builds its own model (without the run's constraints, but for the growth limit) and bounds the cost with
    ``n.statistics`` of the copy, so the carbon-pricing module's scratch-copy form is what keeps the price in
    both the budget and the dispatch. The run's own network is untouched.
    """
    work = network.copy()
    emission_charges.write_marginal_cost_adder(work)
    return work


def _over_periods(value: Any) -> float:
    """One number of a ``n.statistics`` sum: with investment periods it comes per period, each already times its weight."""
    return float(value.sum()) if isinstance(value, pd.Series) else float(value)


def _solution_cost(network: pypsa.Network) -> float:
    r"""Total system cost (capex + opex) of the network's current solution: the objective of the run.

    Algorithm:
        $$ C = \sum_p (K_p + O_p) $$
        ASCII: C = sum over periods p of (K[p] + O[p])

        :math:`K_p`: capital cost of the assets there in period p, times the objective weight of the period (currency); :math:`O_p`: operating cost of
        period p, times the same weight (currency). ``n.statistics`` gives both with the weight in them. A run without investment periods has one term.
    """
    return _over_periods(network.statistics.capex().sum()) + _over_periods(network.statistics.opex().sum())


def _budget_of_the_run(network: pypsa.Network, snapshots: Any, slack: float) -> None:
    r"""The cost limit of the alternatives from the cost of the run, then the growth limit (an ``extra_functionality`` step).

    PyPSA's row ``budget`` for a run with investment periods multiplies ``n.statistics`` by the period weights once more, so with a weight
    below 1 its limit is under the least cost and no alternative exists. This puts the right-hand side of the row again.

    Algorithm:
        Before (PyPSA):  $$ f(x) + \sum_p w_p F_p \le (1 + s) \sum_p w_p (K_p + O_p) $$
        After:           $$ f(x) + \sum_p F_p \le (1 + s) \sum_p (K_p + O_p) $$
        ASCII: f(x) + sum of F[p]  <=  (1 + s) * sum of (K[p] + O[p])

        :math:`f(x)`: objective of the model (currency); :math:`F_p`: capital cost of what stands already, ``installed_capex`` (currency);
        :math:`K_p`, :math:`O_p`: as in :func:`_solution_cost`, all three with the period weight :math:`w_p` in them; :math:`s`: slack (share).
    """
    if "budget" in network.model.constraints:
        fixed = _over_periods(network.statistics.installed_capex().sum())
        network.model.constraints["budget"].rhs = (1.0 + slack) * _solution_cost(network) - fixed
    growth.limit_new_capacity(network, snapshots)


# Component -> (PyPSA static frame attribute, default nominal attribute).
_MGA_COMPONENTS: dict[str, tuple[str, str]] = {
    "Generator": ("generators", "p_nom"),
    "Link": ("links", "p_nom"),
    "Process": ("processes", "p_nom"),
    "StorageUnit": ("storage_units", "p_nom"),
    "Store": ("stores", "e_nom"),
    "Line": ("lines", "s_nom"),
    "Transformer": ("transformers", "s_nom"),
}


def _mga_dimensions(
    network: pypsa.Network, spec: dict[str, Any] | None, default_carriers: list[str], notes: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Low-dimensional space for MGA-in-direction, in PyPSA's ``weights`` structure.

    ``spec`` maps a dimension name to ``{component, attribute?, carriers?}``; with no
    spec there is one ``Generator``/``p_nom`` dimension per extendable carrier.
    Each dimension is the sum of that attribute over the component rows whose
    carrier is listed (all rows when ``carriers`` is omitted); a listed carrier without a row that can expand
    is named in ``notes``.

    Raises:
        ValueError: on an unknown component or an empty dimension.
    """
    if not spec:
        spec = {c: {"component": "Generator", "attribute": "p_nom", "carriers": [c]} for c in default_carriers}
    dims: dict[str, dict[str, Any]] = {}
    for name, item in spec.items():
        comp = str(item.get("component", "Generator"))
        if comp not in _MGA_COMPONENTS:
            raise ValueError(f"MGA dimension {name!r}: unknown component {comp!r}")
        frame_name, default_attr = _MGA_COMPONENTS[comp]
        attr = str(item.get("attribute", default_attr))
        frame = getattr(network, frame_name)
        if frame.empty:
            raise ValueError(f"MGA dimension {name!r}: network has no {frame_name}")
        carriers = item.get("carriers")
        mask = frame["carrier"].astype(str).isin([str(c) for c in carriers]) if carriers else pd.Series(True, index=frame.index)
        if f"{attr}_extendable" in frame.columns:
            mask = mask & frame[f"{attr}_extendable"].astype(bool)
        if not bool(mask.any()):
            raise ValueError(f"MGA dimension {name!r}: no extendable {frame_name} match")
        fixed = [str(c) for c in carriers or [] if not bool((mask & (frame["carrier"].astype(str) == str(c))).any())]
        if fixed and notes is not None:
            notes.append(f"Near-optimal alternatives (MGA), dimension {name!r}: {', '.join(fixed)} left out, no {frame_name} of it can expand.")
        dims[str(name)] = {comp: {attr: mask.astype(float)}}
    return dims


def select_carriers(network: pypsa.Network, requested: list[str] | None) -> tuple[list[str], list[str]]:
    """The carriers to explore: the requested ones that can expand, or every one that can when none is requested.

    Returns:
        ``(carriers, left out)``; the second list says by name and reason which requested carrier takes no part.

    Raises:
        HTTPException: 400 when carriers are requested and none of them can expand.
    """
    gens = network.generators
    names = gens["carrier"].astype(str) if len(gens) else pd.Series(dtype=str)
    grows = gens["p_nom_extendable"].astype(bool) if "p_nom_extendable" in gens.columns else pd.Series(False, index=gens.index)
    can = [c for c in pd.unique(names[grows]) if c]
    asked = list(dict.fromkeys(str(c) for c in requested or [] if str(c)))
    if not asked:
        return can, []
    left_out = [
        f"'{c}' (" + ("no generator has this carrier" if c not in set(names) else "none of its generators is extendable: p_nom_extendable is off") + ")"
        for c in asked if c not in can
    ]
    chosen = [c for c in asked if c in can]
    if not chosen:
        raise HTTPException(status_code=400, detail=(
            f"Near-optimal alternatives (MGA): none of the requested carriers can expand: {'; '.join(left_out)}. "
            f"Carriers that can: {', '.join(can) or 'none'}."))
    return chosen, left_out


def check(network: pypsa.Network, config: dict[str, Any]) -> None:
    """Refuse, before the run is solved, an exploration that could not be made as it was asked for (HTTP 400)."""
    mga_slack(config)
    chosen, _ = select_carriers(network, config.get("carriers"))
    if chosen and config.get("directions"):
        try:
            _direction_table(config, list(_mga_dimensions(network, config.get("dimensions"), chosen)))
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=f"Near-optimal alternatives (MGA): {exc}") from exc


def _direction_table(cfg: dict[str, Any], keys: list[str]) -> pd.DataFrame:
    """Direction vectors as a DataFrame (rows = directions, columns = dimension names)."""
    raw = cfg.get("directions")
    if isinstance(raw, dict):
        if not raw.get("random"):
            raise ValueError("directions as an object needs random: the number of directions")
        from pypsa.optimization.mga import generate_directions_random

        return generate_directions_random(keys, int(raw["random"]), seed=int(raw.get("seed", 0)))
    rows = []
    for item in raw or []:
        weights = {k: v for k, v in (item.get("weights", item) if isinstance(item, dict) else {}).items() if k != "name"}
        unknown = [str(k) for k in weights if k not in keys]
        if unknown:
            raise ValueError(f"a direction names {', '.join(unknown)}, which is no dimension; there are {', '.join(keys)}")
        rows.append({k: float(weights.get(k, 0.0)) for k in keys})
    return pd.DataFrame(rows, columns=keys)


def build_mga_directions(
    network: pypsa.Network,
    config: dict[str, Any],
    *,
    slack: float,
    solver_name: str,
    solver_options: dict[str, Any],
    io_api: str | None,
    multi_investment_periods: bool,
    default_carriers: list[str],
    notes: list[str] | None = None,
) -> dict[str, Any]:
    """MGA in a direction / in several directions (P24).

    Each direction is a vector over user-defined dimensions (default: one per
    extendable-generator carrier); PyPSA maximises the projection of the system
    onto that vector within ``slack`` of optimal cost, and ``project_solved``
    reports where the alternative lands.

    * ``maxParallel`` <= 1 (default): serial ``optimize_mga_in_direction`` on a
      copy of the solved optimum per direction, so cost and capacity mix are
      reported too.
    * ``maxParallel`` > 1: native ``optimize_mga_in_multiple_directions`` (process
      pool; reports coordinates only).

    Returns:
        ``{dimensions, maxParallel, results: [{direction, status, coordinates, cost?,
        costRatio?, capacityByCarrier?}], failed}``.
    """
    spec = config.get("dimensions")
    dimensions = _mga_dimensions(network, spec, default_carriers, notes)
    keys = list(dimensions)
    table = _direction_table(config, keys)
    max_parallel = max(1, int(config.get("maxParallel", 1) or 1))
    optimum_cost = _solution_cost(_priced_copy(network))
    solve_kwargs: dict[str, Any] = {
        "solver_name": solver_name,
        "solver_options": solver_options,
        "extra_functionality": partial(_budget_of_the_run, slack=slack) if multi_investment_periods else growth.limit_new_capacity,
    }
    if io_api:
        solve_kwargs["io_api"] = io_api
    results: list[dict[str, Any]] = []
    failed = 0
    if max_parallel > 1 and len(table) > 1:
        dirs_df, coords_df = _priced_copy(network).optimize.optimize_mga_in_multiple_directions(
            table,
            dimensions,
            multi_investment_periods=multi_investment_periods,
            slack=slack,
            max_parallel=max_parallel,
            **solve_kwargs,
        )
        for (_, drow), (_, crow) in zip(dirs_df.iterrows(), coords_df.iterrows(), strict=False):
            results.append({
                "direction": {k: round(float(v), 6) for k, v in drow.items()},
                "status": "ok",
                "coordinates": {k: round(float(v), 3) for k, v in crow.items()},
            })
        failed = len(table) - len(results)
    else:
        for _, drow in table.iterrows():
            direction = {k: float(v) for k, v in drow.items()}
            try:
                work = _priced_copy(network)
                with pypsa.option_context("params.optimize.include_objective_constant", True):
                    status, _condition, coords = work.optimize.optimize_mga_in_direction(
                        direction=direction,
                        dimensions=dimensions,
                        multi_investment_periods=multi_investment_periods,
                        slack=slack,
                        **solve_kwargs,
                    )
            except Exception as exc:  # noqa: BLE001 - one direction must not sink the rest
                _log.warning("MGA direction %s failed: %s", direction, exc)
                failed += 1
                continue
            if str(status) != "ok" or coords is None:
                failed += 1
                continue
            cost = _solution_cost(work)
            results.append({
                "direction": {k: round(v, 6) for k, v in direction.items()},
                "status": str(status),
                "coordinates": {str(k): round(float(v), 3) for k, v in coords.items()},
                "cost": round(cost, 2),
                "costRatio": round(cost / optimum_cost, 4) if optimum_cost else None,
                "capacityByCarrier": _capacity_by_carrier(work),
            })
    return {
        "dimensions": keys,
        "maxParallel": max_parallel,
        "results": results,
        "failed": failed,
    }


def build_mga(
    network: pypsa.Network,
    *,
    slack: float,
    carriers: list[str] | None,
    currency: str,
    solver_options: dict[str, Any] | None = None,
    io_api: str = "direct",
    multi_investment_periods: bool = False,
    max_carriers: int | None = None,
    solver_name: str = "highs",
    config: dict[str, Any] | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any] | None:
    """Map the near-optimal capacity corridor for each selected carrier.

    Runs ``optimize_mga`` twice (min, max) per carrier on copies of the solved
    optimum and returns the optimum mix plus every alternative's full capacity
    mix and cost. Returns ``None`` when there is nothing meaningful to explore
    (unsolved network, no extendable generators) — never raises into the run.

    Args:
        network: A network already solved by ``n.optimize()``.
        slack: Cost relaxation; alternatives stay within ``1 + slack`` of the
            optimal cost (e.g. ``0.05`` = within 5%).
        carriers: Carriers to vary, as requested; one that cannot expand is named in ``notes``.
            ``None``/empty = every extendable-generator carrier.
        currency: Currency symbol for the cost figures (passthrough for the UI).
        solver_options: HiGHS options mirrored from the main solve.
        io_api: linopy IO api, mirrored from the main solve.
        multi_investment_periods: Pass-through for pathway (multi-period) runs.
        max_carriers: Most carriers explored, two solves each (Settings > Limits > Near-optimal carriers);
            ``None`` = all. The ones left out are in ``droppedCarriers``.
        solver_name: linopy solver for the MGA solves (the main solve's solver).
        config: the ``mgaConfig`` block. Beyond ``slack``/``carriers`` it may carry
            ``minMax`` (default true; false skips the per-carrier min/max pairs),
            ``dimensions``, ``directions`` and ``maxParallel`` (see
            :func:`build_mga_directions`).
        notes: the run's notes; what was left out or found no solution is added.

    Returns:
        ``{slack, currency, optimum: {cost, capacityByCarrier},
        carriers, alternatives: [{carrier, sense, status, cost, costRatio,
        capacityByCarrier}], droppedCarriers}`` or ``None``.
    """
    if not getattr(network, "is_solved", False):
        return None

    notes = notes if notes is not None else []
    gens = network.generators
    # MGA only moves *extendable* capacity; carriers with no extendable
    # generator have a fixed p_nom and cannot vary in the near-optimal space.
    selected, left_out = select_carriers(network, carriers)
    if not selected:
        notes.append("Near-optimal alternatives (MGA): no generator with a carrier can expand (p_nom_extendable), so there is nothing to explore.")
        return None
    if left_out:
        notes.append(f"Near-optimal alternatives (MGA): explored {', '.join(selected)}. Requested and left out: {'; '.join(left_out)}.")
    dropped = [] if max_carriers is None else selected[max_carriers:]
    selected = selected[:len(selected) - len(dropped)]
    if dropped:
        _log.warning(
            "MGA: exploring %d carriers (cap=%d); dropped %d: %s",
            len(selected), max_carriers, len(dropped), dropped,
        )

    config = config or {}
    min_max = config.get("minMax", True) is not False
    # ``network.copy()`` refuses while a solver model is attached; detach it first.
    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001 — best effort; copy() will report if it still fails
        pass
    optimum_cost = _solution_cost(_priced_copy(network))
    optimum_mix = _capacity_by_carrier(network)

    # ``network.copy()`` refuses while a solver model is attached; detach it once
    # on the base. The app recomputes every reported number from solved
    # dataframes, never from the live solver model, so this is side-effect-free
    # for the rest of the run.
    try:
        if network.model is not None:
            network.model.solver_model = None
    except Exception:  # noqa: BLE001 — best effort; copy() will report if it still fails
        pass

    solver_options = solver_options or {}
    alternatives: list[dict[str, Any]] = []
    for carrier in selected:
        weights = {
            "Generator": {
                "p_nom": pd.Series(
                    [1.0 if str(c) == carrier else 0.0 for c in gens["carrier"]],
                    index=gens.index,
                )
            }
        }
        for sense in (("min", "max") if min_max else ()):
            try:
                work = _priced_copy(network)
                status, condition = work.optimize.optimize_mga(
                    weights=weights,
                    sense=sense,
                    slack=slack,
                    multi_investment_periods=multi_investment_periods,
                    # include_objective_constant stays True here (passed explicitly:
                    # PyPSA 1.4 warns when unset), however tempting it is to match
                    # the main solve's False. PyPSA's budget
                    # constraint is written to pair with the constant INCLUDED:
                    #
                    #     objective + installed_capex <= (1 + slack) * (capex + opex)
                    #
                    # With the constant in, the objective is (capex + opex) minus
                    # the installed capex, so the two sides balance. Take it out
                    # and the left-hand side gains that installed capex twice —
                    # on this course's expanded year, 25.6M + 7.5M against a
                    # budget of 26.9M — so EVERY direction came back infeasible
                    # and the whole study returned nothing at all.
                    include_objective_constant=True,
                    solver_name=solver_name,
                    solver_options=solver_options,
                    io_api=io_api,
                    extra_functionality=partial(_budget_of_the_run, slack=slack) if multi_investment_periods else growth.limit_new_capacity,  # the growth limit of the run, not PyPSA's, which the optimum may break
                )
            except Exception as exc:  # noqa: BLE001 — one direction failing must not sink the table
                _log.warning("MGA %s/%s failed: %s", carrier, sense, exc)
                notes.append(f"Near-optimal alternatives (MGA): no result for {sense} {carrier}: {exc}")
                continue
            if str(status) != "ok":
                _log.warning("MGA %s/%s non-optimal: %s/%s", carrier, sense, status, condition)
                notes.append(f"Near-optimal alternatives (MGA): no result for {sense} {carrier}: {condition}.")
                continue
            cost = _solution_cost(work)
            alternatives.append(
                {
                    "carrier": carrier,
                    "sense": sense,
                    "status": str(status),
                    "cost": round(cost, 2),
                    "costRatio": round(cost / optimum_cost, 4) if optimum_cost else None,
                    "capacityByCarrier": _capacity_by_carrier(work),
                }
            )

    directions: dict[str, Any] | None = None
    if config.get("directions"):
        directions = build_mga_directions(
            network,
            config,
            slack=slack,
            solver_name=solver_name,
            solver_options=solver_options,
            io_api=io_api,
            multi_investment_periods=multi_investment_periods,
            default_carriers=selected,
            notes=notes,
        )
    if directions and directions["failed"]:
        notes.append(f"Near-optimal alternatives (MGA): {directions['failed']} direction(s) found no solution.")
    if not alternatives and not (directions and directions["results"]):
        return None
    _log.info("MGA: %d alternatives across %d carriers (slack=%.3f)", len(alternatives), len(selected), slack)
    return {
        "directions": directions,
        "slack": float(slack),
        "currency": currency,
        "optimum": {"cost": round(optimum_cost, 2), "capacityByCarrier": optimum_mix},
        "carriers": selected,
        "alternatives": alternatives,
        "droppedCarriers": dropped,
    }
