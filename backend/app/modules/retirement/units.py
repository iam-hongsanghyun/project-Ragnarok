r"""Economic retirement: today's units become sizes between 0 and what is installed, charged only what they cost to keep.

Algorithm:
    For every unit :math:`i` that may retire:

    $$ P_i^{min} \le P_i \le \bar P_i, \qquad \text{objective} \mathrel{+}= f_i\, y\, P_i, \qquad \text{retired}_i = \bar P_i - P_i $$
    ASCII: p_nom_min[i] <= P[i] <= p_nom[i];  objective += f[i] * y * P[i];  retired[i] = p_nom[i] - P[i]

    With whole units:

    $$ P_i = n_i u_i, \qquad n_i \in \{0, 1, \dots\} $$
    ASCII: P[i] = n[i] * u[i], n[i] a whole number

    :math:`P_i`: capacity kept (MW), :math:`\bar P_i`: capacity installed today, ``p_nom`` (MW), :math:`P_i^{min}`: ``p_nom_min`` (MW),
    :math:`f_i`: avoidable fixed cost, ``retirement_fixed_cost`` (currency per MW and year), :math:`y`: length of the run (years, sum of the
    objective weights / 8760), :math:`u_i`: size of one unit (MW).

    A unit therefore stays as long as what it earns per MW, over its running costs and with its capacity income, covers :math:`f_i\,y`.

The investment of an existing unit is sunk: ``capital_cost`` and ``overnight_cost`` are neither charged for what stays nor saved by what goes, so the run
leaves them out. The workbook is not changed. PyPSA does the rest: to it, these are extendable assets with an upper limit.

The run chooses a size for the period it models. It does not say in which year a unit closes.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

from backend.app.modules.control_panel import matching_names
from backend.pypsa.network.cost_basis import horizon_years
from backend.pypsa.network.piecewise import has_piecewise, piecewise_catalog
from backend.pypsa.utils.shedding import is_shedding

from .config import COMPONENTS, COST_COLUMN, FLAG_COLUMN, OPTION_KEY, Config, parse

META_KEY = "ragnarok_retirement"
PERIOD_NOTE = "The capacity kept is the least-cost choice for the modelled period. It is not a year of closure."
_LIMITS = ("tech_capacity_expansion_limit", "transmission_expansion_cost_limit", "transmission_volume_expansion_limit")
_EPS = 1e-6
_FOM_WINDOW = ("{what} states its fixed cost as fom_cost, which is for the whole time axis of the model, and this run covers another length ({years:.4g} years). "
               f"State {COST_COLUMN} (currency per MW and year) instead, which is scaled to the run.")


def number(value: Any) -> float | None:
    """A cell as a number; ``None`` for blank or text."""
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) else out


def _flag(value: Any) -> bool | None:
    text = str(value if value is not None else "").strip().lower()
    return None if text in ("", "nan", "none") else text in ("true", "1", "1.0", "yes", "y", "t", "on")


def window_years(model: dict[str, Any], options: dict[str, Any]) -> float:
    """Length of the run window (years), by the weights of the workbook."""
    rows = [r for r in model.get("snapshots") or [] if isinstance(r, dict)]
    first = int(options.get("snapshotStart") or 0)
    last = int(options.get("snapshotEnd") or (first + int(options["snapshotCount"]) if options.get("snapshotCount") else len(rows)))
    return horizon_years({"snapshots": rows[first:last]})


def _bounded_by_curve(n: Any, component: str, name: str) -> str | None:
    """The cost curve of a unit that PyPSA cannot combine with a chosen size."""
    for row in piecewise_catalog():
        attr = row["attribute"]
        if row["list_name"] == component and (not row["allow_extendable"] or attr == "capital_cost") and has_piecewise(n, component, attr) \
                and name in n.components[component].piecewise[attr].columns.get_level_values(0):
            return str(attr)
    return None


def plan(n: Any, model: dict[str, Any], config: Config) -> dict[str, Any]:
    """Which units may retire, and why the others may not.

    Args:
        n: the network of the run, before the solve.
        model: its workbook, with the columns PyPSA does not know.
        config: the settings.

    Returns:
        ``{units: [{component, name, carrier, before, floor, fixedCostPerYear, sunkPerYear, unitMw}], left: [{component, name, reason}], years}``.
        MW; currency per MW and year. ``units`` holds only numbers and texts, so it can stay with the network (``n.meta``).

    Raises:
        ValueError: a cell or a rule that cannot be used, or no unit that may retire.
    """
    from backend.app.model.plants.configurations_solve import resolve_plans
    from backend.app.run.chain.maintenance import electric_buses, electric_share

    electric = electric_buses(n)
    years = float(n.nyears)
    whole_horizon = abs(horizon_years(model) - years) <= 1e-6 * max(1.0, years)
    named: dict[str, set[str]] = {c: set() for c in COMPONENTS}
    for rule in config.rules:
        found = matching_names(model, rule)
        if not found:
            raise ValueError(f"no row of {rule.component} has {rule.column} = {' or '.join(rule.values)}.")
        named[rule.component] |= set(found)
    configured = {str(p.link) for p in resolve_plans(model)}
    units: list[dict[str, Any]] = []
    left: list[dict[str, str]] = []
    for component in COMPONENTS:
        static = n.components[component].static
        rows = {str(r.get("name")): r for r in model.get(component) or [] if isinstance(r, dict)}
        capital = n.components[component].capital_cost if len(static) else {}
        for name, s in static.iterrows():
            row, name = rows.get(str(name)), str(name)
            if row is None or not bool(s.get("active", True)) or (component == "generators" and is_shedding(name, s.get("carrier"))):
                continue
            allowed = _flag(row.get(FLAG_COLUMN))
            chosen = allowed is True or name in named[component]
            if allowed is False or not (chosen or config.every):
                continue
            size, floor = float(s["p_nom"]), max(0.0, float(s["p_nom_min"]))
            stated, fom = number(row.get(COST_COLUMN)), number(row.get("fom_cost"))
            if stated is not None and stated < 0:
                raise ValueError(f"{component} {name}: {COST_COLUMN} = {stated:g} must not be below 0.")
            on_grid = (s["bus"] in electric) if component == "storage_units" else electric_share(n, component, name, electric) > 0
            reason = None
            if bool(s["p_nom_extendable"]):
                reason = "the run may already choose its size (p_nom_extendable)"
            elif not size > 0:
                reason = "it has no capacity today"
            elif not chosen and not on_grid:
                reason = "it gives no power to the electric system; name it in a rule if it may retire"
            elif stated is None and fom is None:
                reason = f"no avoidable fixed cost is stated ({COST_COLUMN}, or fom_cost)"
            elif floor >= size - _EPS:
                reason = f"p_nom_min = {floor:g} MW keeps all of it"
            elif component == "links" and name in configured:
                reason = "a plant with operating configurations needs a fixed size"
            elif curve := _bounded_by_curve(n, component, name):
                reason = f"its cost curve ({curve}) needs a fixed size"
            if reason:
                left.append({"component": component, "name": name, "reason": reason})
                continue
            if stated is None and not whole_horizon:
                raise ValueError(_FOM_WINDOW.format(what=f"{component} {name}", years=years))
            unit = None
            if config.whole:
                unit = next((u for column in ("p_nom_mod", "outage_unit_mw") if (u := number(row.get(column))) and u > 0), size)
                if abs(size / unit - round(size / unit)) > 1e-6:
                    raise ValueError(f"{component} {name}: {size:g} MW is not a whole number of units of {unit:g} MW. "
                                     "Correct p_nom, p_nom_mod or outage_unit_mw, or switch whole units off.")
            units.append({
                "component": component, "name": name, "carrier": str(s.get("carrier") or ""), "before": size, "floor": floor,
                "fixedCostPerYear": stated if stated is not None else fom / years, "costColumn": COST_COLUMN if stated is not None else "fom_cost",
                "sunkPerYear": (number(capital.get(name)) or 0.0) / years, "unitMw": unit,
            })
    if not units:
        some = "; ".join(f"{r['component']} {r['name']}: {r['reason']}" for r in left[:4])
        raise ValueError("no unit may retire. " + (f"{some}{'; ...' if len(left) > 4 else ''}." if left else
                         f"Set {FLAG_COLUMN} = true on a unit, add a rule, or let all units retire."))
    _check_limits(n, units)
    return {"units": units, "left": left, "years": years}


def _check_limits(n: Any, units: list[dict[str, Any]]) -> None:
    """Investment limits of PyPSA add up every asset with a chosen size, so today's units would use up what is meant for new ones."""
    carriers = {u["carrier"] for u in units}
    clash: set[str] = set()
    for name, row in n.global_constraints.iterrows():
        if row["type"] in _LIMITS and carriers & {c.strip() for c in str(row["carrier_attribute"]).split(",")}:
            clash.add(f"global constraint {name}")
    for column in n.buses.columns:
        for kind in ("nom_max_", "nom_min_"):
            limits = pd.to_numeric(n.buses[column], errors="coerce") if str(column).startswith(kind) else None
            if limits is not None and any(str(column)[len(kind):] == c or str(column)[len(kind):].startswith(f"{c}_") for c in carriers) and (limits.notna() & (limits.abs() < math.inf)).any():
                clash.add(f"buses column {column}")
    if clash:
        raise ValueError(f"{', '.join(sorted(clash))} limits new capacity of a carrier whose units may retire, and PyPSA would count those too. "
                         "Use a capacity limit of Settings > Constraints instead, which counts all capacity.")


def apply(n: Any, made: dict[str, Any]) -> None:
    """Hand the plan to PyPSA: see the module docstring. ``made``: from :func:`plan`."""
    for u in made["units"]:
        static = n.components[u["component"]].static
        name = u["name"]
        static.loc[name, "p_nom_extendable"] = True
        static.loc[name, "p_nom_min"] = u["floor"]
        static.loc[name, "p_nom_max"] = u["before"]
        if u["unitMw"]:
            static.loc[name, "p_nom_mod"] = u["unitMw"]
    charge(n, made["units"])
    n.meta[META_KEY] = made


def charge(n: Any, units: list[dict[str, Any]]) -> None:
    """The avoidable fixed cost is what these units cost in this run; their investment is sunk."""
    for u in units:
        static = n.components[u["component"]].static
        static.loc[u["name"], "capital_cost"] = 0.0
        static.loc[u["name"], "overnight_cost"] = float("nan")
        static.loc[u["name"], "fom_cost"] = u["fixedCostPerYear"] * float(n.nyears)


def report(n: Any, made: dict[str, Any], config: Config) -> dict[str, Any]:
    """Result block ``retirement`` of a solved run. MW; currency per year, and for the run (``...Run``)."""
    rows = []
    for u in made["units"]:
        static = n.components[u["component"]].static
        kept = min(u["before"], max(0.0, float(static.at[u["name"], "p_nom_opt"])))
        kept = u["before"] if u["before"] - kept < _EPS else 0.0 if kept < _EPS else kept
        gone = u["before"] - kept
        rows.append({
            "component": u["component"], "name": u["name"], "carrier": u["carrier"], "beforeMw": u["before"], "keptMw": kept, "retiredMw": gone,
            "minimumMw": u["floor"], "unitMw": u["unitMw"], "fixedCostPerMwYear": u["fixedCostPerYear"], "costColumn": u["costColumn"],
            "fixedCostKept": u["fixedCostPerYear"] * kept, "fixedCostSaved": u["fixedCostPerYear"] * gone, "sunkCostPerYear": u["sunkPerYear"] * u["before"],
        })
    keys = ("beforeMw", "keptMw", "retiredMw", "fixedCostKept", "fixedCostSaved", "sunkCostPerYear")
    return {
        "rows": sorted(rows, key=lambda r: -r["retiredMw"]), "left": made["left"], "years": made["years"], "wholeUnits": config.whole,
        "totals": {k: sum(r[k] for r in rows) for k in keys}, "note": PERIOD_NOTE, "from": None,
    }


def refuse_modes(options: dict[str, Any]) -> list[str]:
    """Run modes that cannot choose what retires, by their names on the screen."""
    from backend.app.core.hook_registry.module_hooks import STUDIES_WITHOUT_RUN_LIMITS

    modes = {
        "pathwayConfig": "investment periods (a unit has one size for all periods, so a year of retirement cannot come out)", **STUDIES_WITHOUT_RUN_LIMITS,
        "securityConstrainedConfig": "security-constrained (N-1)", "powerFlowConfig": "power flow", "contingencyConfig": "contingency",
        "iterativeExpansion": "iterative transmission expansion", "twoStage": "two-stage solve",
    }
    return [label for key, label in modes.items() if isinstance(options.get(key), dict) and options[key].get("enabled")]


def check(model: dict[str, Any], options: dict[str, Any], *, sizes: bool | None = None) -> None:
    """Everything about a run that can be said before it is built; a reason to stop is a ``ValueError``.

    Args:
        model: the whole workbook, before a stage of the chain takes its window from it.
        options: the run's options.
        sizes: for a chain, whether its LT stage chooses capacities; ``None`` = a single run.
    """
    parse(options.get(OPTION_KEY))
    if sizes is False:
        raise ValueError("it needs the LT stage of the chain, which chooses the sizes. Switch LT on.")
    if sizes is None and (options.get("rollingConfig") or {}).get("enabled"):
        raise ValueError("a rolling run solves one window after the other and cannot choose a size for all of them. Switch rolling off, or use a chain with LT.")
    if abs(window_years(model, options) - horizon_years(model)) > 1e-9:  # the build of LT no longer sees the whole time axis
        for component in COMPONENTS:
            for row in model.get(component) or []:
                if isinstance(row, dict) and number(row.get("fom_cost")) and number(row.get(COST_COLUMN)) is None and _marked(model, component, row, options):
                    raise ValueError(_FOM_WINDOW.format(what=f"{component} {row.get('name')}", years=window_years(model, options)))


def _marked(model: dict[str, Any], component: str, row: dict[str, Any], options: dict[str, Any]) -> bool:
    config, flag = parse(options.get(OPTION_KEY)), _flag(row.get(FLAG_COLUMN))
    if flag is False or _flag(row.get("p_nom_extendable")) or not number(row.get("p_nom")):
        return False
    return config.every or flag is True or any(r.component == component and str(row.get("name")) in matching_names(model, r) for r in config.rules)
