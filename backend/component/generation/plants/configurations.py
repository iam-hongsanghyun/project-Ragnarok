r"""Operating configurations of a combined-cycle plant: what the user states, checked, and the numbers derived from it.

A plant such as "1 GT open cycle, 1 GT + ST, 2 GT + ST" has its own output range, heat rate and times in each configuration, and may only move
between them along stated transitions. Two tables of the plant hold them, ``configurations`` and ``transitions``; the plant stays ONE Link, so its
capacity, fuel, emissions, outages and contracts are counted once. The rows of the solve are in :mod:`.configurations_solve`.

A plant without the tables is built as before. A plant with ONE configuration, and nothing that needs a row of its own (fuel, time or output of a
transition, reserve), is built as the plain plant with those numbers (:func:`plain_parameters`), so its result is today's.

Algorithm (heat-rate line of configuration :math:`k`, two-point line of :mod:`.partload`):
    $$ F_k(P) = F^0_k + b_k P, \qquad b_k = \frac{\overline P_k/\eta_k - \underline P_k/\eta^{min}_k}{\overline P_k - \underline P_k},
       \qquad F^0_k = \overline P_k/\eta_k - b_k \overline P_k $$
    ASCII: F[k](P) = F0[k] + b[k]*P;  b = (Pmax/eta - Pmin/eta_min)/(Pmax - Pmin);  F0 = Pmax/eta - b*Pmax
    One efficiency at every load (:math:`\eta^{min}` blank): :math:`F^0 = 0,\ b = 1/\eta`. A heat rate :math:`HR` (GJ/MWh) is :math:`\eta = 3.6/HR`.

    The Link: rated fuel :math:`\overline F = \max_k F_k(\overline P_k)` (MW_th, ``p_nom``) and efficiency :math:`\overline P/\overline F` with the
    capacity :math:`\overline P = \max_k \overline P_k`, so ``p_nom * efficiency`` is the net electric capacity.
    ASCII: p_nom = max_k F[k](Pmax[k]);  efficiency = max_k Pmax[k] / p_nom

Units: P in MW_el, F in MW_th (LHV), eta per unit, HR in GJ/MWh_el, transition fuel in MWh_th, times in hours, ramps in MW per minute.
"""
from __future__ import annotations

import math
from typing import Any

from backend.app.hook_registry.table import use

from . import partload as pl

PlantError = use("composites.registry_PlantError")

#: The state of a plant that is not running; a transition names it to start or to shut down.
OFF = "off"
#: Plant types whose main component is a turbine Link.
TYPES = ("ccgt", "cofiring_network")
FIELDS = ("configurations", "transitions", "startConfiguration", "availabilityBasis", "configurationReserve")
#: Fields of the plant that a stated configuration replaces.
REPLACED = {"minLoadEfficiency": "state the efficiency at minimum output per configuration",
            "startUpMinutes": "state the time of the start transition", "shutDownMinutes": "state the time of the shutdown transition"}
BASES = ("plant", "configuration")
MJ_PER_KWH = 3.6


def _n(row: dict[str, Any], key: str, what: str, *, above: bool = False) -> float | None:
    """A number of a table row, ``None`` when blank. Not below 0 (``above``: more than 0)."""
    raw = row.get(key)
    if raw is None or raw == "" or (isinstance(raw, float) and math.isnan(raw)):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = float("nan")
    if isinstance(raw, bool) or not math.isfinite(value):
        raise PlantError(f"{what}: {key} must be a number, got {raw!r}.")
    if value < 0 or (above and value == 0):
        raise PlantError(f"{what}: {key} must be {'above 0' if above else '0 or more'}, got {value:g}.")
    return value


def _efficiency(row: dict[str, Any], eta: str, rate: str, what: str) -> float | None:
    """An efficiency given as such or as a heat rate in GJ/MWh; not both."""
    a, b = _n(row, eta, what, above=True), _n(row, rate, what, above=True)
    if a is not None and b is not None:
        raise PlantError(f"{what}: give {eta} or {rate}, not both.")
    value = MJ_PER_KWH / b if b is not None else a
    if value is not None and value > 1:
        raise PlantError(f"{what}: {'heat rate below 3.6 GJ/MWh' if b is not None else 'efficiency above 1'} ({b if b is not None else a:g}).")
    return value


def _mode(row: dict[str, Any], names: set[str], ramp_default: float) -> dict[str, Any]:
    name = str(row.get("name") or "").strip()
    if not name:
        raise PlantError("Every configuration needs a name.")
    if name.lower() == OFF:
        raise PlantError(f"A configuration cannot be named {name!r}: that is the plant standing still.")
    if name in names:
        raise PlantError(f"Two configurations are named {name!r}.")
    names.add(name)
    what = f"Configuration {name!r}"
    low, high = _n(row, "minMw", what), _n(row, "maxMw", what, above=True)
    if high is None or low is None:
        raise PlantError(f"{what}: state its minimum and maximum output (MW); 0 is allowed as a minimum.")
    if low > high:
        raise PlantError(f"{what}: the minimum output {low:g} MW is above the maximum {high:g} MW.")
    eta = _efficiency(row, "efficiency", "heatRateGjPerMwh", what)
    if eta is None:
        raise PlantError(f"{what}: state its efficiency or its heat rate at maximum output.")
    eta_min = _efficiency(row, "minLoadEfficiency", "minLoadHeatRateGjPerMwh", what)
    if eta_min is None:
        b, f0 = 1.0 / eta, 0.0
    elif not 0.0 < low < high:
        raise PlantError(f"{what}: an efficiency at minimum output needs a minimum above 0 and below the maximum.")
    else:
        try:
            curve = pl.heat_rate_curve(high, low / high, eta, eta_min)
        except PlantError as exc:
            raise PlantError(f"{what}: {exc}") from exc
        b, f0 = curve["incrementalHeatRate"], curve["noLoadFuelMw"]
    ramp = _n(row, "rampMwPerMin", what, above=True)
    counts = {k: _n(row, k, what) for k in ("gasTurbines", "steamTurbines")}
    return {
        "name": name, **{k: None if v is None else int(v) if v == int(v) else v for k, v in counts.items()}, "minMw": low, "maxMw": high,
        "efficiency": eta, "heatRateGjPerMwh": MJ_PER_KWH / eta, "minLoadEfficiency": eta_min, "noLoadFuelMw": f0, "incrementalHeatRate": b,
        "fuelAtMinMw": f0 + b * low, "fuelAtMaxMw": f0 + b * high, "vom": _n(row, "vom", what),
        "minUpHours": _n(row, "minUpHours", what) or 0.0, "minDownHours": _n(row, "minDownHours", what) or 0.0,
        "rampMwPerMin": ramp_default if ramp is None else ramp, "rampAssumed": ramp is None,
    }


def _transition(row: dict[str, Any], modes: dict[str, dict[str, Any]], seen: set[tuple[str, str]], capacity: float) -> dict[str, Any]:
    a, b = (str(row.get(k) or "").strip() for k in ("from", "to"))
    a, b = (OFF if x.lower() == OFF else x for x in (a, b))
    what = f"Transition {a or '?'} -> {b or '?'}"
    for x in (a, b):
        if x != OFF and x not in modes:
            raise PlantError(f"{what}: {x!r} is no configuration of this plant ({', '.join([OFF, *modes])}).")
    if a == b:
        raise PlantError(f"{what}: a transition leads to another configuration.")
    if (a, b) in seen:
        raise PlantError(f"{what} is stated twice.")
    seen.add((a, b))
    hours, out = _n(row, "hours", what) or 0.0, _n(row, "outputMw", what)
    if out and not hours:
        raise PlantError(f"{what}: an output during the transition needs a time above 0.")
    ends = [modes[x] for x in (a, b) if x != OFF]
    given = out is not None
    if not given:
        out = min(m["minMw"] for m in ends) if hours and len(ends) == 2 else 0.0
    if out > capacity:  # type: ignore[operator]
        raise PlantError(f"{what}: the output {out:g} MW is above the capacity of the plant ({capacity:g} MW).")
    of = ends[0]  # the configuration it leaves, or for a start the one it enters
    rate = of["fuelAtMinMw"] / of["minMw"] if of["minMw"] > 0 else of["incrementalHeatRate"]
    return {"from": a, "to": b, "cost": _n(row, "cost", what) or 0.0, "fuelMwhTh": _n(row, "fuelMwhTh", what) or 0.0, "hours": hours,
            "outputMw": out, "outputAssumed": bool(hours) and not given, "outputFuelMw": out * rate}  # type: ignore[operator]


def _warnings(modes: list[dict[str, Any]], moves: list[dict[str, Any]], start: str | None) -> list[str]:
    out = []
    into, left = {m["to"] for m in moves}, {m["from"] for m in moves}
    if never := [m["name"] for m in modes if m["name"] not in into and m["name"] != start]:
        out.append(f"No transition leads to {', '.join(never)}: the plant can only be there from the start of the run.")
    if stuck := [m["name"] for m in modes if m["name"] not in left]:
        out.append(f"No transition leaves {', '.join(stuck)}: once there, the plant stays.")
    if OFF not in into:
        out.append("No transition leads to off: the plant cannot be shut down.")
    if OFF not in left:
        out.append("No transition starts from off: a plant that stands still stays so.")
    if ramps := [m["name"] for m in modes if m["rampAssumed"]]:
        out.append(f"Ramp of {', '.join(ramps)}: blank, so the ramp rate of the technology data times the capacity is used "
                   f"({modes[0]['rampMwPerMin'] if modes[0]['rampAssumed'] else next(m['rampMwPerMin'] for m in modes if m['rampAssumed']):g} MW/min).")
    if held := [f"{m['from']} -> {m['to']} {m['outputMw']:g} MW" for m in moves if m["outputAssumed"]]:
        out.append(f"Output during a transition: blank, so the lower of the two minimum outputs, and 0 for a start or shutdown ({', '.join(held)}).")
    return out


def is_stated(spec: dict[str, Any]) -> bool:
    return bool(spec.get("configurations"))


def drop_unused(spec: dict[str, Any]) -> None:
    """Take the fields of this module out of a spec that states no configuration, so an older plant is stored and derived as before."""
    if is_stated(spec):
        return
    if spec.get("transitions"):
        raise PlantError("Transitions are stated without configurations. State the configurations they connect, or clear them.")
    for key in FIELDS:
        spec.pop(key, None)


def capacity_of(spec: dict[str, Any]) -> float:
    """The largest maximum output (MW_el): the capacity of the plant."""
    rows = spec.get("configurations")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise PlantError("configurations must be a list of rows.")
    return max(_n(r, "maxMw", f"Configuration {str(r.get('name') or '?')!r}", above=True) or 0.0 for r in rows)


def resolve(spec: dict[str, Any], P: dict[str, float], warnings: list[str]) -> dict[str, Any] | None:
    """The checked configurations of a plant with everything derived from them; ``None`` when it states none.

    Args:
        spec: the flat plant spec (``configurations``, ``transitions``, ``startConfiguration``, ``availabilityBasis``, ``configurationReserve``).
        P: the technology parameters; ``ramp_rate`` (percent of the capacity per minute) fills a blank ramp.
        warnings: gets what the user should know.

    Returns:
        ``{capacityMw, fuelNominalMw, modes, transitions, start, basis, reserve, plain}``; ``plain`` when the plant is built as the plain one.

    Raises:
        PlantError: a value that cannot be, an unknown name, or a field of the plant that configurations replace.
    """
    if not is_stated(spec):
        return None
    if spec.get("extendable"):
        raise PlantError("Configurations need a plant of fixed size: their outputs are MW, and a size chosen by the solver would leave them without meaning. "
                         "Untick 'Let the solver size it'.")
    for key, instead in REPLACED.items():
        if spec.get(key) not in (None, ""):
            raise PlantError(f"{key} cannot be combined with configurations: {instead}, and leave this field blank.")
    capacity, names = capacity_of(spec), set()  # type: tuple[float, set[str]]
    modes = [_mode(r, names, P["ramp_rate"] / 100.0 * capacity) for r in spec["configurations"]]
    by_name = {m["name"]: m for m in modes}
    rows = spec.get("transitions") or []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise PlantError("transitions must be a list of rows.")
    if not rows and len(modes) > 1:
        raise PlantError("State the transitions between the configurations, and those from and to off: without one the plant can never change.")
    seen: set[tuple[str, str]] = set()
    moves = [_transition(r, by_name, seen, capacity) for r in rows]
    start = str(spec.get("startConfiguration") or "").strip() or None
    if start and start.lower() == OFF:
        start = OFF
    if start and start != OFF and start not in by_name:
        raise PlantError(f"Configuration before the start: {start!r} is no configuration of this plant ({', '.join([OFF, *by_name])}).")
    basis = str(spec.get("availabilityBasis") or BASES[0])
    if basis not in BASES:
        raise PlantError(f"availabilityBasis must be one of {BASES}, got {basis!r}.")
    reserve = bool(spec.get("configurationReserve"))
    plain = len(modes) == 1 and not reserve and not any(m["fuelMwhTh"] or m["hours"] for m in moves) and start in (None, OFF) and (
        not rows or seen == {(OFF, modes[0]["name"]), (modes[0]["name"], OFF)})
    if rows:
        warnings.extend(_warnings(modes, moves, start))
    elif modes[0]["rampAssumed"]:
        warnings.extend(_warnings(modes, [{"from": OFF, "to": modes[0]["name"], "outputAssumed": False}, {"from": modes[0]["name"], "to": OFF, "outputAssumed": False}], start))
    if not spec.get("committable"):
        warnings.append("Configurations are on/off decisions, so the plant is written with unit commitment.")
    return {"capacityMw": capacity, "fuelNominalMw": max(m["fuelAtMaxMw"] for m in modes), "modes": modes, "transitions": moves, "start": start,
            "basis": basis, "reserve": reserve, "plain": plain}


def plain_parameters(found: dict[str, Any], P: dict[str, float], spec: dict[str, Any]) -> tuple[dict[str, float], dict[str, Any], float]:
    """A plant with one configuration as the plain plant: ``(parameters, spec, shutdown cost)``. Costs are in currency per MW as the technology data's."""
    mode, size = found["modes"][0], found["capacityMw"]
    costs = {(m["from"] == OFF): m["cost"] for m in found["transitions"]}
    out = {**P, "efficiency": mode["efficiency"], "min_load": mode["minMw"] / size, "min_up_time": max(P["min_up_time"], mode["minUpHours"]),
           "min_down_time": max(P["min_down_time"], mode["minDownHours"]), "ramp_rate": mode["rampMwPerMin"] / size * 100.0}
    if mode["vom"] is not None:
        out["vom"] = mode["vom"]
    if True in costs:
        out["start_up_cost"] = costs[True] / size
    return out, {**spec, "committable": True, "pNom": size, "minLoadEfficiency": mode["minLoadEfficiency"]}, costs.get(False, 0.0)


def patch_rows(field: str, stored: Any, patch: Any) -> Any:
    """``patch`` for one of the two tables as a full list. A list replaces it; a mapping edits, adds or (``None``) drops rows by name.

    A configuration is named by its name, a transition by ``"from -> to"``.
    """
    if not isinstance(patch, dict):
        return patch

    def key(row: dict[str, Any]) -> str:
        return str(row.get("name")) if field == "configurations" else f"{row.get('from')} -> {row.get('to')}"

    rows = {key(r): dict(r) for r in stored or []}
    for name, change in patch.items():
        if field == "transitions":
            ends = [x.strip() for x in str(name).split("->")]
            if len(ends) != 2 or not all(ends):
                raise PlantError(f"transitions[{name!r}]: name a transition 'from -> to', e.g. 'off -> {next(iter(rows), 'x').split(' -> ')[-1]}'.")
            name, blank = " -> ".join(ends), {"from": ends[0], "to": ends[1]}
        else:
            blank = {"name": name}
        if change is None:
            if name not in rows:
                raise PlantError(f"No row {name!r} in {field}; it has: {', '.join(rows) or 'none'}.")
            del rows[name]
        elif isinstance(change, dict):
            rows[name] = {**rows.get(name, blank), **change}
        else:
            raise PlantError(f"{field}[{name!r}] must be an object of fields to change, or null to remove the row.")
    return list(rows.values())


def patch_tables(stored: dict[str, Any], patch: dict[str, Any]) -> None:
    """Turn mappings given for the two tables into full lists (:func:`patch_rows`), in place. Transitions follow a configuration that is renamed so."""
    change = patch.get("configurations")
    if "configurations" in patch and not change:
        patch.setdefault("transitions", [])          # without configurations there is nothing to go between
    moves = stored.get("transitions")
    if isinstance(change, dict):
        renamed = {old: str(c["name"]) for old, c in change.items() if isinstance(c, dict) and c.get("name") and str(c["name"]) != old}
        patch["configurations"] = patch_rows("configurations", stored.get("configurations"), change)
        if renamed and moves:
            moves = [{**r, **{k: renamed.get(str(r.get(k)), r.get(k)) for k in ("from", "to")}} for r in moves]
            patch.setdefault("transitions", moves)
            if "startConfiguration" not in patch and stored.get("startConfiguration") in renamed:
                patch["startConfiguration"] = renamed[stored["startConfiguration"]]
    if isinstance(patch.get("transitions"), dict):
        patch["transitions"] = patch_rows("transitions", moves, patch["transitions"])
