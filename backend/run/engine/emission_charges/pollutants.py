r"""Pollutants other than CO2 (SOx, NOx, dust ...): factors, prices, yearly limits and abatement equipment.

The rules are three model sheets, saved with the project. CO2 keeps its own places (``carriers.co2_emissions``, the carbon price,
``global_constraints``) and is refused here, so that no number is stated twice.

``RAGNAROK_Pollutants`` (a pollutant exists when it has a row)

==========  ==========================================================================================
``name``    the pollutant
``year``    the row holds from this year on; blank = always. Before the first stated year there is no price and no limit
``price``   currency per tonne emitted; blank = not stated by this row
``limit``   tonnes per year, all generators together; blank = not stated by this row
==========  ==========================================================================================

``RAGNAROK_EmissionFactors``

==============  ======================================================================================
``pollutant``   a name of the first sheet
``carrier``     every generator of the carrier, or
``generator``   one generator; it replaces the value of the carrier
``factor``      emission before abatement equipment, in ``unit``; blank = not known
``unit``        ``g/MWh_fuel``, ``kg/MWh_fuel``, ``t/MWh_fuel``, ``g/MWh_electric``, ``kg/MWh_electric`` or ``t/MWh_electric``
==============  ======================================================================================

``RAGNAROK_Abatement`` (one row per equipment, target and pollutant)

====================  ================================================================================
``equipment``         name of the equipment
``carrier``           every generator of the carrier, or
``generator``         one generator; it replaces the carrier's row of the same equipment
``pollutant``         what it removes
``removal``           removed part, 0 to 1
``variable_cost``     currency per MWh of electricity
``efficiency_loss``   part of the electric output the equipment uses, 0 to 1 (0.02 = 2 % less electricity from the same fuel)
====================  ================================================================================

Algorithm:
    $$ \eta'_{g,t} = \eta_{g,t} L_g, \quad L_g = \prod_k (1-\ell_{g,k}), \quad K_{g,j} = \prod_k (1-r_{g,k,j}), \quad
       a_{g,j,t} = K_{g,j}\left(\frac{f_{g,j}}{\eta'_{g,t}} \;\text{or}\; \frac{e_{g,j}}{L_g}\right) $$
    ASCII: eta' = eta * L;  L = prod_k(1 - loss);  K = prod_k(1 - removal);  a = K * f / eta'  (factor per MWh of fuel)
           or  a = K * e / L  (factor per MWh of electricity)

    a: emission of pollutant j (t per MWh of electricity delivered); f: factor (t per MWh of fuel); e: factor (t per MWh of electricity, stated
    without the equipment); eta: efficiency of the workbook; r: removal and l: efficiency loss of equipment k.

``eta'`` is written into the built network, so the CO2 factor and the fuel cost of the Fuel costs module follow it. A ``marginal_cost`` typed in the
workbook does not. The equipment always runs, and the capacity (MW) stays as stated.

A factor nobody gave stays unknown: the generator is listed as not counted, never taken as 0. A wrong row raises ``ValueError`` with every problem.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from .accounting import column_names, first_scenario, fuel_rate_frame, static_efficiency

shedding_names = use("utils.shedding_names")

SHEET = "RAGNAROK_Pollutants"
SHEET_FACTORS = "RAGNAROK_EmissionFactors"
SHEET_ABATEMENT = "RAGNAROK_Abatement"
SHEETS = (SHEET, SHEET_FACTORS, SHEET_ABATEMENT)
PLAN_KEY = "ragnarok_pollutants"

FUEL, ELECTRIC = "fuel", "electric"
#: MWh in one GJ and in one MMBtu (10^6 Btu of 1055.05585262 J).
MWH_PER_GJ, MWH_PER_MMBTU = 1.0 / 3.6, 1055.05585262e6 / 3.6e9
#: unit -> (basis, t per MWh in one of it): f [t/MWh] = f [unit] * tonnes of the mass / MWh of the energy
UNITS: dict[str, tuple[str, float]] = {
    f"{mass}/{energy}_{basis}": (basis, tonnes / mwh)
    for energy, mwh in (("MWh", 1.0), ("GJ", MWH_PER_GJ), ("MMBtu", MWH_PER_MMBTU))
    for basis in (FUEL, ELECTRIC) for mass, tonnes in (("g", 1e-6), ("kg", 1e-3), ("t", 1.0), ("lb", 0.45359237e-3))
}
_CO2 = ("co2", "co2e", "co₂", "co₂e", "co2_emissions")


@dataclass(frozen=True)
class Pollutant:
    """``prices`` (currency/t) and ``limits`` (t per year): ``(year, value)``, each from its year on, sorted; year 0 = always."""

    name: str
    prices: tuple[tuple[int, float], ...] = ()
    limits: tuple[tuple[int, float], ...] = ()


@dataclass(frozen=True)
class Factor:
    pollutant: str
    target: str  # "carrier" | "generator"
    of: str
    basis: str  # FUEL | ELECTRIC
    tonnes: float  # t per MWh of the basis


@dataclass(frozen=True)
class Equipment:
    """One equipment on one target, over all pollutants it removes. ``None``: not stated."""

    name: str
    target: str
    of: str
    removal: tuple[tuple[str, float], ...]
    variable_cost: float | None
    loss: float | None


@dataclass(frozen=True)
class Rules:
    pollutants: tuple[Pollutant, ...]
    factors: tuple[Factor, ...]
    equipment: tuple[Equipment, ...]


# ── reading the sheets ───────────────────────────────────────────────────────


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and math.isnan(value))


def _text(value: Any) -> str:
    return "" if _blank(value) else str(value).strip()


def _rows(model: dict[str, Any] | None, sheet: str) -> Iterator[tuple[str, dict[str, Any]]]:
    for i, row in enumerate((model or {}).get(sheet) or []):
        if isinstance(row, dict) and any(not _blank(v) for v in row.values()):
            yield f"{sheet} row {i + 1}", row


def has_rows(model: dict[str, Any] | None) -> bool:
    return any(True for sheet in SHEETS for _ in _rows(model, sheet))


class _Problems(list[str]):
    def number(self, where: str, column: str, value: Any, *, lower: float = 0.0, upper: float = math.inf, open_end: bool = False, hint: str = "") -> float | None:
        """A blank is ``None``. Anything but a number from ``lower`` to ``upper`` is a problem (and ``None``)."""
        if _blank(value):
            return None
        try:
            out = float("nan") if isinstance(value, bool) else float(value)
        except (TypeError, ValueError):
            out = float("nan")
        if math.isfinite(out) and lower <= out <= upper and not (open_end and out == upper):
            return out
        bound = "" if lower == -math.inf else " 0 or more" if upper == math.inf else f" from 0 to {'less than ' if open_end else ''}{upper:g}"
        self.append(f"{where}: {column} {value!r} is not a number{bound}{hint}")
        return None

    def target(self, where: str, row: dict[str, Any]) -> tuple[str, str] | None:
        carrier, generator = _text(row.get("carrier")), _text(row.get("generator"))
        if bool(carrier) == bool(generator):
            self.append(f"{where}: state a carrier or a generator, {'not both' if carrier else 'one of the two is needed'}")
            return None
        return ("generator", generator) if generator else ("carrier", carrier)


def read_rules(model: dict[str, Any] | None) -> Rules | None:
    """The three sheets, or ``None`` without a row in any of them.

    Raises:
        ValueError: names every row that cannot be read or that contradicts another.
    """
    if not has_rows(model):
        return None
    problems = _Problems()
    steps: dict[str, dict[int, tuple[float | None, float | None]]] = {}
    for where, row in _rows(model, SHEET):
        name = _text(row.get("name"))
        if not name:
            problems.append(f"{where}: no name")
            continue
        if name.lower() in _CO2:
            problems.append(f"{where}: CO2 has its own places (carriers.co2_emissions, the carbon price, a CO2 limit in global_constraints)")
            continue
        if name.lower() == "abatement":
            problems.append(f"{where}: 'abatement' names the equipment cost in the results. Use another name")
            continue
        twin = next((n for n in steps if n.lower() == name.lower() and n != name), None)
        if twin:
            problems.append(f"{where}: '{name}' and '{twin}' differ only in upper and lower case")
            continue
        year = 0
        if not _blank(row.get("year")):
            try:
                stated = float(row["year"])
                year = int(stated) if stated == int(stated) and 1000 <= stated <= 9999 else -1
            except (TypeError, ValueError, OverflowError):
                year = -1
            if year < 0:
                problems.append(f"{where}: year {row['year']!r} is not a year such as 2030")
                continue
        if year in steps.setdefault(name, {}):
            problems.append(f"{where}: {name} already has a row {f'for {year}' if year else 'without a year'}")
            continue
        steps[name][year] = (problems.number(where, "price", row.get("price"), lower=-math.inf), problems.number(where, "limit", row.get("limit"), lower=-math.inf))
    names = set(steps)

    def pollutant(where: str, row: dict[str, Any]) -> str | None:
        name = _text(row.get("pollutant"))
        if name in names:
            return name
        problems.append(f"{where}: pollutant '{name}' has no row in {SHEET}" if name else f"{where}: no pollutant")
        return None

    factors: dict[tuple[str, str, str], Factor] = {}
    seen: set[tuple[str, str, str]] = set()
    for where, row in _rows(model, SHEET_FACTORS):
        name, target = pollutant(where, row), problems.target(where, row)
        if name is None or target is None:
            continue
        key = (name, *target)
        if key in seen:
            problems.append(f"{where}: {name} of {target[0]} '{target[1]}' is stated twice")
            continue
        seen.add(key)
        value = problems.number(where, "factor", row.get("factor"), lower=-math.inf)  # below 0: the unit removes it
        if value is None:
            continue
        unit = _text(row.get("unit"))
        if unit not in UNITS:
            problems.append(f"{where}: unit {unit or 'is blank'}{' is not known' if unit else ''}. Use one of {', '.join(UNITS)}")
            continue
        basis, tonnes = UNITS[unit]
        factors[key] = Factor(name, *target, basis, value * tonnes)

    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for where, row in _rows(model, SHEET_ABATEMENT):
        equipment = _text(row.get("equipment"))
        if not equipment:
            problems.append(f"{where}: no equipment name")
            continue
        name, target = pollutant(where, row), problems.target(where, row)
        if name is None or target is None:
            continue
        one = found.setdefault((equipment, *target), {"removal": {}, "variable_cost": None, "loss": None})
        if name in one["removal"]:
            problems.append(f"{where}: {equipment} of {target[0]} '{target[1]}' has two rows for {name}")
            continue
        fraction = ". State a fraction: 0.9 is 90 %"
        if _blank(row.get("removal")):
            problems.append(f"{where}: no removal")
        one["removal"][name] = problems.number(where, "removal", row.get("removal"), upper=1.0, hint=fraction)
        for key, column, value in (
            ("variable_cost", "variable_cost", problems.number(where, "variable_cost", row.get("variable_cost"), lower=-math.inf)),
            ("loss", "efficiency_loss", problems.number(where, "efficiency_loss", row.get("efficiency_loss"), upper=1.0, open_end=True, hint=fraction)),
        ):
            if value is not None and one[key] is not None and value != one[key]:
                problems.append(f"{where}: {column} {value:g}, but another row of {equipment} on {target[0]} '{target[1]}' says {one[key]:g}")
            elif value is not None:
                one[key] = value
    if problems:
        raise ValueError("; ".join(problems))
    return Rules(
        pollutants=tuple(Pollutant(n, _steps(s, 0), _steps(s, 1)) for n, s in steps.items()),
        factors=tuple(factors.values()),
        equipment=tuple(Equipment(k[0], k[1], k[2], tuple(v["removal"].items()), v["variable_cost"], v["loss"]) for k, v in found.items()),
    )


def _steps(rows: dict[int, tuple[float | None, float | None]], column: int) -> tuple[tuple[int, float], ...]:
    return tuple((year, value) for year, pair in sorted(rows.items()) if (value := pair[column]) is not None)


def in_force(steps: Iterable[Iterable[float]], year: int) -> float | None:
    """The value of the latest step at or before ``year``; ``None`` before the first."""
    value = None
    for start, v in steps:
        if start <= year:
            value = float(v)
    return value


def of_year(model: dict[str, Any], year: int) -> list[dict[str, Any]]:
    """The rows of ``RAGNAROK_Pollutants`` as they hold in ``year``, without the year: what the single year of a pathway gets."""
    rules = read_rules({SHEET: model.get(SHEET)})
    out = []
    for p in rules.pollutants if rules else ():
        price, limit = in_force(p.prices, year), in_force(p.limits, year)
        out.append({"name": p.name, **({} if price is None else {"price": price}), **({} if limit is None else {"limit": limit})})
    return out


def without(model: dict[str, Any], generators: set[str]) -> dict[str, Any]:
    """The factor and abatement sheets without the rows of ``generators`` (those that do not exist in a year of a pathway)."""
    return {s: [r for r in model[s] if _text(r.get("generator")) not in generators] for s in (SHEET_FACTORS, SHEET_ABATEMENT) if model.get(s)}


# ── the rules on a network ───────────────────────────────────────────────────


def _pick(rows: list[Any], generators: pd.DataFrame) -> dict[str, Any]:
    """Generator -> the row that holds for it: its own, else its carrier's."""
    out = {}
    by_carrier = {r.of: r for r in rows if r.target == "carrier"}
    own = {r.of: r for r in rows if r.target == "generator"}
    for name, carrier in generators["carrier"].astype(str).items():
        row = own.get(str(name)) or by_carrier.get(carrier)
        if row is not None:
            out[str(name)] = row
    return out


def _losses(rules: Rules | None, generators: pd.DataFrame) -> dict[str, float]:
    """Generator -> L, the part of its output that is left after all its equipment; only where it is below 1."""
    out: dict[str, float] = {}
    for equipment in dict.fromkeys(e.name for e in rules.equipment) if rules else ():
        for g, row in _pick([e for e in rules.equipment if e.name == equipment], generators).items():
            if row.loss:
                out[g] = out.get(g, 1.0) * (1.0 - row.loss)
    return out


def check_targets(rules: Rules, carriers: set[str], generators: set[str], used: set[str]) -> None:
    """Raise ``ValueError`` for rows that name a carrier (in ``carriers`` or ``used`` by a generator) or a generator the model does not have."""
    known = {"carrier": carriers | used, "generator": generators}
    missing = [f"{sheet}: no {r.target} '{r.of}' in the model" for sheet, rows in ((SHEET_FACTORS, rules.factors), (SHEET_ABATEMENT, rules.equipment))
               for r in rows if r.of not in known[r.target]]
    if missing:
        raise ValueError("; ".join(dict.fromkeys(missing)))


def make_plan(network: pypsa.Network, rules: Rules) -> dict[str, Any]:
    """The rules resolved to generator names, as plain data for ``network.meta``.

    ``pollutants``: ``{name, prices, limits, fuel, electric, keep, notCounted}`` with ``fuel`` in t per MWh of fuel and ``electric`` in t per MWh
    delivered, both before removal, and ``keep`` the part that leaves the stack. ``loss``: generator -> L. ``abatement``: one entry per
    equipment and target.

    Raises:
        ValueError: a row names a carrier or generator that is not in the model.
    """
    gens = first_scenario(network.generators)
    gens = gens.drop(index=[g for g in shedding_names(gens) if g in gens.index])
    check_targets(rules, {str(c) for c in first_scenario(network.carriers).index}, {str(g) for g in gens.index}, set(gens["carrier"].astype(str)))
    loss = _losses(rules, gens)
    keep: dict[str, dict[str, float]] = {p.name: {} for p in rules.pollutants}
    fitted: dict[tuple[str, str, str], list[str]] = {}
    for equipment in dict.fromkeys(e.name for e in rules.equipment):
        for g, row in _pick([e for e in rules.equipment if e.name == equipment], gens).items():
            fitted.setdefault((equipment, row.target, row.of), []).append(g)
            for name, removal in row.removal:
                keep[name][g] = keep[name].get(g, 1.0) * (1.0 - removal)
    out = []
    for p in rules.pollutants:
        of = _pick([f for f in rules.factors if f.pollutant == p.name], gens)
        out.append({
            "name": p.name, "prices": [list(s) for s in p.prices], "limits": [list(s) for s in p.limits],
            "fuel": {g: f.tonnes for g, f in of.items() if f.basis == FUEL},
            "electric": {g: f.tonnes / loss.get(g, 1.0) for g, f in of.items() if f.basis == ELECTRIC},
            "keep": keep[p.name], "notCounted": [str(g) for g in gens.index if str(g) not in of],
        })
    return {
        "pollutants": out, "loss": loss,
        "abatement": [{
            "equipment": e.name, e.target: e.of, "generators": fitted.get((e.name, e.target, e.of), []),
            "removal": dict(e.removal), "variableCost": e.variable_cost, "efficiencyLoss": e.loss,
        } for e in rules.equipment],
    }


def apply_to_network(network: pypsa.Network, model: dict[str, Any] | None) -> dict[str, Any] | None:
    """Record the plan on ``network`` and lower the efficiency of the generators whose equipment uses part of the output.

    Call it once, on a freshly built network. ``None`` (and no change) without a pollutant sheet."""
    rules = read_rules(model)
    if rules is None:
        return None
    plan = make_plan(network, rules)
    if plan["loss"]:
        left = pd.Series(plan["loss"], dtype=float)
        network.generators.loc[left.index, "efficiency"] = static_efficiency(network)[left.index] * left
        series = network.generators_t.efficiency
        for g in left.index.intersection(series.columns):
            series[g] = series[g] * left[g]
    network.meta[PLAN_KEY] = plan
    return plan


def with_equipment(model: dict[str, Any]) -> dict[str, Any]:
    """A stored model with the efficiency its run used, for figures read from the rows instead of a network."""
    if not any(True for _ in _rows(model, SHEET_ABATEMENT)):
        return model
    rows = [r for r in model.get("generators") or [] if isinstance(r, dict)]
    gens = pd.DataFrame({"carrier": [_text(r.get("carrier")) for r in rows]}, index=[_text(r.get("name")) for r in rows])
    try:
        left = _losses(read_rules(model), gens)
    except ValueError:  # such a run was refused
        return model

    def lowered(row: dict[str, Any]) -> dict[str, Any]:
        eta = pd.to_numeric(row.get("efficiency"), errors="coerce")
        base = 1.0 if pd.isna(eta) else float(eta)
        return {**row, "efficiency": base * left[_text(row.get("name"))]}

    return {**model, "generators": [lowered(r) if _text(r.get("name")) in left else r for r in rows]}


def plan_of(network: pypsa.Network) -> dict[str, Any] | None:
    meta = getattr(network, "meta", None)
    return meta.get(PLAN_KEY) if isinstance(meta, dict) else None


def clear(network: pypsa.Network) -> None:
    """Forget the rules (a scratch copy that has the charges in ``marginal_cost``). The lower efficiency stays."""
    network.meta.pop(PLAN_KEY, None)


def without_charges(network: pypsa.Network) -> None:
    """Forget prices and the variable cost of equipment (they are in ``marginal_cost``), and keep the rates, by which a limit counts."""
    if plan := plan_of(network):
        network.meta[PLAN_KEY] = {
            **plan, "pollutants": [{**p, "prices": []} for p in plan["pollutants"]], "abatement": [{**e, "variableCost": 0.0} for e in plan["abatement"]],
        }


# ── rates ────────────────────────────────────────────────────────────────────


def _constant_frame(network: pypsa.Network, values: dict[str, float]) -> pd.DataFrame:
    """A value per generator name on every snapshot, with the network's own columns; zeros are left out."""
    columns = network.generators.index
    picked = [(c, values[n]) for c, n in zip(columns, column_names(columns), strict=True) if values.get(n)]
    if not picked:
        return pd.DataFrame(index=network.snapshots, dtype=float)
    out = pd.DataFrame([[v for _, v in picked]] * len(network.snapshots), index=network.snapshots, dtype=float)
    names = [c for c, _ in picked]
    out.columns = pd.MultiIndex.from_tuples(names, names=columns.names) if isinstance(columns, pd.MultiIndex) else pd.Index(names, name=columns.name)
    return out


def rate_frame(network: pypsa.Network, pollutant: dict[str, Any], *, part: str = "emitted") -> pd.DataFrame:
    """Snapshots x generators, t per MWh of electricity (``a`` of the module docstring). ``part``: ``emitted``, or ``removed`` by the equipment."""
    share = {g: pollutant["keep"].get(g, 1.0) for g in (*pollutant["fuel"], *pollutant["electric"])}
    if part == "removed":
        share = {g: 1.0 - k for g, k in share.items()}
    fuel = fuel_rate_frame(network, {g: f * share[g] for g, f in pollutant["fuel"].items()})
    electric = _constant_frame(network, {g: f * share[g] for g, f in pollutant["electric"].items()})
    return electric if fuel.empty else fuel if electric.empty else pd.concat([fuel, electric], axis=1)


def static_rates(network: pypsa.Network, name: str) -> pd.Series:
    """Emission of one pollutant per generator (t per MWh of electricity) at the static efficiency, for a limit."""
    p = next(p for p in (plan_of(network) or {"pollutants": []})["pollutants"] if p["name"] == name)
    eta = static_efficiency(network)
    rates = {g: f / float(eta[g]) for g, f in p["fuel"].items()} | p["electric"]
    return pd.Series({g: r * p["keep"].get(g, 1.0) for g, r in rates.items()}, dtype=float)


def abatement_frame(network: pypsa.Network, equipment: list[dict[str, Any]] | None = None) -> pd.DataFrame:
    """Variable cost per MWh of electricity (currency/MWh), snapshots x generators, of all ``equipment`` of the plan or of some entries."""
    cost: dict[str, float] = {}
    for e in (plan_of(network) or {}).get("abatement", []) if equipment is None else equipment:
        for g in e["generators"] if e["variableCost"] else []:
            cost[g] = cost.get(g, 0.0) + e["variableCost"]
    return _constant_frame(network, cost)
