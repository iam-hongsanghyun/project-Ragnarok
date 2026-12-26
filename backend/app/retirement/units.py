r"""Economic retirement: today's units become sizes between 0 and what is installed, charged only what they cost to keep.

Algorithm:
    For every unit :math:`i` that may retire:

    $$ P_i^{min} \le P_i \le \bar P_i, \qquad \text{objective} \mathrel{+}= f_i\, y\, P_i, \qquad \text{retired}_i = \bar P_i - P_i $$
    ASCII: p_nom_min[i] <= P[i] <= p_nom[i];  objective += f[i] * y * P[i];  retired[i] = p_nom[i] - P[i]

    With whole units:

    $$ P_i = n_i u_i, \qquad n_i \in \{0, 1, \dots\} $$
    ASCII: P[i] = n[i] * u[i], n[i] a whole number

    :math:`P_i`: capacity kept (MW), :math:`\bar P_i`: capacity installed today, ``p_nom`` (MW), :math:`P_i^{min}`: ``p_nom_min`` (MW),
    :math:`f_i`: fixed cost that ends with the unit, ``fom_cost``, else ``retirement_fixed_cost`` (currency per MW and year), :math:`y`: length of the run (years, sum of the
    objective weights / 8760), :math:`u_i`: size of one unit (MW).

    A unit therefore stays as long as what it earns per MW, over its running costs and with its capacity income, covers :math:`f_i\,y`.

The investment of an existing unit is sunk: ``capital_cost`` and ``overnight_cost`` are neither charged for what stays nor saved by what goes, so the run
leaves them out. The workbook is not changed. PyPSA does the rest: to it, these are extendable assets with an upper limit.

The assets come from the parts (:mod:`.parts`): each part has its own rows and may have its own settings.

The run chooses a size for the period it models. It does not say in which year a unit closes.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
from pypsa.constants import PYPSA_DATA_DIR

from backend.app.hook_registry.table import use

from . import closings, parts, rule
from .config import COMPONENTS, FLAG_COLUMN, OPTION_KEY, Config, parse
from .fixed_cost import FOM_COLUMN, cost_column, number, one_length, per_year, run_years

matching_names = use("selectors.matching_names")
electric_buses = use("utils.electric_buses")
electric_share = use("utils.electric_share")
is_shedding = use("utils.is_shedding")

META_KEY = "ragnarok_retirement"
PERIOD_NOTE = "The capacity kept is the least-cost choice for the modelled period. It is not a year of closure."
AGE_NOTE = "These units reach the end of their lifetime (build_year + lifetime) within the investment periods. The run chose none of them."
_LIMITS = ("tech_capacity_expansion_limit", "transmission_expansion_cost_limit", "transmission_volume_expansion_limit")
_EPS = 1e-6


def _bounded_by_curve(n: Any, component: str, name: str) -> str | None:
    """The cost curve of a unit that PyPSA cannot combine with a chosen size."""
    here = n.components[component]
    for row in pd.read_csv(PYPSA_DATA_DIR / "piecewise.csv").itertuples(index=False):  # PyPSA's own list of the curves it takes
        if row.component == here.name and (not row.allow_extendable or row.y == "capital_cost") and here.has_piecewise(row.y) \
                and name in here.piecewise[row.y].columns.get_level_values(0):
            return str(row.y)
    return None


def plan(n: Any, model: dict[str, Any], config: Config) -> dict[str, Any]:
    """Which units may retire, and why the others may not.

    Args:
        n: the network of the run, before the solve.
        model: its workbook, with the columns PyPSA does not know.
        config: the settings.

    Returns:
        ``{units: [{part, component, name, carrier, before, floor, fixedCostPerYear, sunkPerYear, unitMw}], left: [{part, component, name, reason}], years}``.
        MW; currency per MW and year. ``units`` holds only numbers and texts, so it can stay with the network (``n.meta``).

    Raises:
        ValueError: a cell or a rule that cannot be used, or no unit that may retire.
    """
    electric = electric_buses(n)
    years = float(n.nyears)
    named, own = named_rows(model, config)
    fixed = {k: v for p in parts.parts() if p.fixed_sizes for k, v in p.fixed_sizes(model).items()}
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
            part = parts.part_of(component, row)
            if part is None or not (mine := config.of(part.id)).enabled:
                continue
            chosen = rule.allowed(row) is True or (component, name) in named or (component, name) in own.get(part.id, ())
            if rule.allowed(row) is False or not (chosen or mine.every):
                continue
            size, floor = float(s["p_nom"]), max(0.0, float(s["p_nom_min"]))
            cost = per_year(row)
            if cost is not None and cost < 0:
                raise ValueError(f"{component} {name}: {cost_column(row)} = {cost:g} must not be below 0.")
            on_grid = (s["bus"] in electric) if component == "storage_units" else electric_share(n, component, name, electric) > 0
            reason = why_not(sized=bool(s["p_nom_extendable"]), size=size, floor=floor, cost=cost, off_grid=not chosen and not on_grid, fixed=fixed.get((component, name)))
            if reason is None and (curve := _bounded_by_curve(n, component, name)):
                reason = f"its cost curve ({curve}) needs a fixed size"
            if reason:
                left.append({"part": part.id, "component": component, "name": name, "reason": reason})
                continue
            unit = None
            if mine.whole:
                unit = next((u for column in ("p_nom_mod", "outage_unit_mw") if (u := number(row.get(column))) and u > 0), size)
                if abs(size / unit - round(size / unit)) > 1e-6:
                    raise ValueError(f"{component} {name}: {size:g} MW is not a whole number of units of {unit:g} MW. "
                                     "Correct p_nom, p_nom_mod or outage_unit_mw, or switch whole units off.")
            units.append({
                "part": part.id, "component": component, "name": name, "carrier": str(s.get("carrier") or ""), "before": size, "floor": floor,
                "fixedCostPerYear": cost, "costColumn": cost_column(row),
                "sunkPerYear": (number(capital.get(name)) or 0.0) / years, "unitMw": unit,
            })
    if not units:
        some = "; ".join(f"{r['component']} {r['name']}: {r['reason']}" for r in left[:4])
        raise ValueError("no unit may retire. " + (f"{some}{'; ...' if len(left) > 4 else ''}." if left else
                         f"Set {FLAG_COLUMN} = true on a unit, add a rule, or let all units retire."))
    _check_limits(n, units)
    return {"units": units, "left": left, "years": years}


def why_not(*, sized: bool, size: float, floor: float, cost: float | None, off_grid: bool, fixed: str | None) -> str | None:
    """Why a unit that the settings let retire cannot; ``None`` when it can.

    Args:
        sized: the run already chooses its size.
        size: MW installed.
        floor: MW that must stay.
        cost: fixed cost (currency per MW and year), ``None`` = not stated.
        off_grid: it gives no power to the electric system and nothing names it.
        fixed: what a part says against a chosen size.
    """
    if sized:
        return "the run may already choose its size (p_nom_extendable)"
    if not size > 0:
        return "it has no capacity today"
    if off_grid:
        return "it gives no power to the electric system; name it in a rule if it may retire"
    if cost is None:
        return f"no avoidable fixed cost is stated ({FOM_COLUMN})"
    if floor >= size - _EPS:
        return f"p_nom_min = {floor:g} MW keeps all of it"
    return fixed


def named_rows(model: dict[str, Any], config: Config) -> tuple[set[tuple[str, str]], dict[str, set[tuple[str, str]]]]:
    """``(component, name)`` that the common rules name, and those that a part's own rules name among its assets. A rule that finds nothing is a ``ValueError``."""
    def names(r: Any) -> set[tuple[str, str]]:
        return {(r.component, name) for name in matching_names(model, r)}

    named: set[tuple[str, str]] = set()
    for r in config.rules:
        if not (found := names(r)):
            raise ValueError(f"no row of {r.component} has {r.column} = {' or '.join(r.values)}.")
        named |= found
    own: dict[str, set[tuple[str, str]]] = {}
    for part_id, mine in config.parts.items():
        for r in mine.own_rules if mine.enabled else ():
            theirs = {(r.component, str(row.get("name"))) for row in model.get(r.component) or [] if isinstance(row, dict) and parts.get(part_id).owns(r.component, row)}
            if not (found := names(r) & theirs):
                raise ValueError(f"no row of {r.component} that belongs to {part_id} has {r.column} = {' or '.join(r.values)}.")
            own.setdefault(part_id, set()).update(found)
    return named, own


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
            "part": u.get("part"), "component": u["component"], "name": u["name"], "carrier": u["carrier"], "beforeMw": u["before"], "keptMw": kept, "retiredMw": gone,
            "minimumMw": u["floor"], "unitMw": u["unitMw"], "fixedCostPerMwYear": u["fixedCostPerYear"], "costColumn": u["costColumn"],
            "fixedCostKept": u["fixedCostPerYear"] * kept, "fixedCostSaved": u["fixedCostPerYear"] * gone, "sunkCostPerYear": u["sunkPerYear"] * u["before"],
        })
    keys = ("beforeMw", "keptMw", "retiredMw", "fixedCostKept", "fixedCostSaved", "sunkCostPerYear")
    return {
        "rows": sorted(rows, key=lambda r: -r["retiredMw"]), "left": made["left"], "years": made["years"], "wholeUnits": config.whole or any(c.enabled and c.whole for c in config.parts.values()),
        "totals": {k: sum(r[k] for r in rows) for k in keys}, "note": PERIOD_NOTE, "from": None,
        "closings": [closings.entry(year=_year(n), component=r["component"], name=r["name"], carrier=r["carrier"], mw=r["retiredMw"], rule=closings.ECONOMICS,
                                    per_mw=r["fixedCostPerMwYear"], part=r["part"]) for r in sorted(rows, key=lambda r: -r["retiredMw"]) if r["retiredMw"] > 0],
    }


def _year(n: Any) -> int | None:
    """The calendar year a run models; ``None`` when it covers more than one or its snapshots are no dates."""
    years = set(getattr(n.snapshots, "year", ()))
    return int(years.pop()) if len(years) == 1 else None


def report_age(n: Any, model: dict[str, Any]) -> dict[str, Any] | None:
    """Result block ``retirement`` of a run with investment periods: the units whose lifetime ends within it. ``None`` when there are none.

    The run chooses nothing here, so ``rows`` is empty and only ``closings`` speaks."""
    if not getattr(n, "has_investment_periods", False):
        return None
    years = run_years(n) if one_length(n) else None  # unequal periods have no one length, and a cost per year was refused with them
    given = {c: {str(r.get("name")): r for r in model.get(c) or [] if isinstance(r, dict)} for c in COMPONENTS}
    found = []
    for component in COMPONENTS:
        static = n.components[component].static
        for name, s in static.iterrows():
            row = {**given[component].get(str(name), {}), "name": str(name), "carrier": s.get("carrier"), "build_year": s.get("build_year"), "lifetime": s.get("lifetime")}
            if bool(s.get("active", True)) and not (component == "generators" and is_shedding(str(name), s.get("carrier"))):
                found.append((component, row, float(s["p_nom_opt"] if s["p_nom_extendable"] else s["p_nom"])))

    def cost(component: str, row: dict[str, Any]) -> float:
        # without the workbook (a result read again) the network has the cost times the years of a period
        stated = per_year(row)
        return stated if stated is not None else (number(n.components[component].static.at[row["name"], FOM_COLUMN]) or 0.0) / (years or 1.0)

    out = closings.by_age(found, [int(p) for p in n.investment_periods], cost)
    if not out:
        return None
    for e in out:
        part = parts.part_of(e["component"], {"carrier": e["carrier"]})
        e["part"] = part.id if part else None
    zero = dict.fromkeys(("beforeMw", "keptMw", "retiredMw", "fixedCostKept", "fixedCostSaved", "sunkCostPerYear"), 0.0)
    return {"rows": [], "left": [], "years": years, "wholeUnits": False, "totals": zero, "note": AGE_NOTE, "from": None, "closings": out}


def refuse_modes(options: dict[str, Any]) -> list[str]:
    """Run modes that cannot choose what retires, by their names on the screen."""
    STUDIES_WITHOUT_RUN_LIMITS = use("hook_registry.STUDIES_WITHOUT_RUN_LIMITS")

    modes = {
        "pathwayConfig": "investment periods (a unit has one size for all periods, so a year of retirement cannot come out)", **STUDIES_WITHOUT_RUN_LIMITS,
        "securityConstrainedConfig": "security-constrained (N-1)", "powerFlowConfig": "power flow", "contingencyConfig": "contingency",
        "iterativeExpansion": "iterative transmission expansion", "twoStage": "two-stage solve",
    }
    return [label for key, label in modes.items() if isinstance(options.get(key), dict) and options[key].get("enabled")]


def check(options: dict[str, Any], *, sizes: bool | None = None) -> None:
    """Everything about a run that can be said before it is built; a reason to stop is a ``ValueError``.

    Args:
        options: the run's options.
        sizes: for a chain, whether its LT stage chooses capacities; ``None`` = a single run.
    """
    parse(options.get(OPTION_KEY))
    if sizes is False:
        raise ValueError("it needs the LT stage of the chain, which chooses the sizes. Switch LT on.")
    if sizes is None and (options.get("rollingConfig") or {}).get("enabled"):
        raise ValueError("a rolling run solves one window after the other and cannot choose a size for all of them. Switch rolling off, or use a chain with LT.")
