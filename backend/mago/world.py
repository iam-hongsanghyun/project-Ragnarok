"""A built PyPSA network as the world tables of the power pack's ``power_market`` model (bid mode ``profit``).

Bid mode ``cost``, the default, goes another way: :mod:`.tables` and :mod:`.pool`.

Ragnarok builds the network from the workbook as for a PyPSA solve (so every build step, the carbon
price and the time-unit handling apply), then this module writes it in the words of mago's ``power``
pack (``mago_ragnarok``: ``bus0``, ``bus1``, ``s_nom``, ``p_nom``, ``p_set``, ``snapshots``):

    buses        one row per active bus
    lines        every active line and transformer, with its per-unit reactance (``x_pu_eff``)
    exchanges    one exchange every generator and load trades on (a uniform price)
    units        the deciding units: one per owner (company) of a generator
    fuels        one per generator carrier, at price 0 (a generator's cost is all in running_cost)
    generators   p_nom, running_cost = the time-mean of marginal cost plus the carbon adder,
                 emission = carrier CO2 / efficiency (t/MWh of electricity), markup
    consumers    one per load, p_set = its largest p_set, flex = threshold = 0
    profiles     per snapshot, the share of p_nom (p_max_pu) or of p_set a varying element has

Element ids are Ragnarok's own short ids (``g0``, ``b3`` ...): mago makes names from ids by
replacing every character outside ``[A-Za-z0-9_]``, so two Ragnarok names (or any two Korean names)
could fall on one. :class:`World` keeps the map back.

What mago's power library cannot model yet (storage, links, several periods or scenarios) is refused
with the component named; what it models differently is written to ``notes``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.carbon_pricing.term import effective_marginal_cost, emission_factors

PACK = "power"
MODEL = "power_market"
_DEFAULTS_FILE = Path(__file__).with_name("defaults.json")
_EPS = 1e-9


class MagoUnsupported(ValueError):
    """The network holds something mago's power library cannot run."""


def defaults() -> dict[str, Any]:
    """The backend's default settings (``defaults.json``), each with its value, unit and status."""
    return json.loads(_DEFAULTS_FILE.read_text(encoding="utf-8"))


def settings(config: dict[str, Any] | None) -> dict[str, Any]:
    """The run's settings: ``options.magoConfig`` over the defaults' values."""
    out = {k: v["value"] for k, v in defaults()["parameters"].items()}
    for k, v in (config or {}).items():
        if k in out and v not in (None, ""):
            out[k] = v
    return out


@dataclass
class World:
    """The world tables and scenario sent to mago, and the map from mago's ids to Ragnarok's names."""

    world_tables: dict[str, list[dict[str, Any]]]
    scenario: dict[str, Any]
    names: dict[str, dict[str, str]]  # table -> {mago id: Ragnarok name}
    notes: list[str] = field(default_factory=list)

    def ids(self, table: str) -> list[str]:
        return list(self.names.get(table, {}))


def _active(frame: pd.DataFrame) -> pd.DataFrame:
    if "active" in frame.columns:
        return frame[frame["active"].astype(bool)]
    return frame


def refuse_unsupported(network: pypsa.Network) -> None:
    """Raise :class:`MagoUnsupported` for what the power library cannot run yet."""
    if isinstance(network.snapshots, pd.MultiIndex):
        raise MagoUnsupported("The mago backend runs one period: a multi-investment pathway cannot run on it yet.")
    if getattr(network, "has_scenarios", False):
        raise MagoUnsupported("The mago backend runs one scenario: a stochastic network cannot run on it yet.")
    held = []
    for label, frame in (("storage unit", network.storage_units), ("store", network.stores), ("link", network.links)):
        names = list(_active(frame).index)
        if names:
            shown = ", ".join(map(str, names[:5])) + (" ..." if len(names) > 5 else "")
            held.append(f"{len(names)} {label}(s) ({shown})")
    if held:
        raise MagoUnsupported(
            "The mago backend has no storage or links yet: the model holds " + "; ".join(held)
            + ". Remove or deactivate them, or run it on PyPSA."
        )
    # The pack clears every bus on one exchange, so power would cross where nothing connects.
    parts = separate_parts(network)
    if len(parts) > 1:
        shown = "; ".join(", ".join(p[:3]) + (" ..." if len(p) > 3 else "") for p in parts[1:4]) + (" ..." if len(parts) > 4 else "")
        raise MagoUnsupported(
            f"The mago backend runs one connected network: no line or transformer joins {len(parts) - 1} part(s) of this "
            f"model to the rest (buses {shown}). Connect them, deactivate their generators and loads, or run it on PyPSA."
        )


def separate_parts(network: pypsa.Network) -> list[list[str]]:
    """The buses of each part of the network that no active line or transformer joins to the others.

    Only parts with an active generator or load count; the largest comes first.
    """
    buses = [str(b) for b in _active(network.buses).index]
    part = {b: b for b in buses}

    def root(b: str) -> str:
        while part[b] != b:
            part[b] = part[part[b]]
            b = part[b]
        return b

    for frame in (network.lines, network.transformers):
        rows = _active(frame)
        for a, b in zip(rows["bus0"].astype(str), rows["bus1"].astype(str), strict=True):
            if a in part and b in part:
                part[root(a)] = root(b)
    used = {root(b) for frame in (network.generators, network.loads) for b in _active(frame)["bus"].astype(str) if b in part}
    groups: dict[str, list[str]] = {}
    for b in buses:
        if root(b) in used:
            groups.setdefault(root(b), []).append(b)
    return sorted(groups.values(), key=len, reverse=True)


def approximation_notes(network: pypsa.Network) -> list[str]:
    """What of the network mago runs differently from PyPSA, whatever the bid mode."""
    notes: list[str] = []
    for frame in (network.lines, network.transformers):
        if "s_nom_extendable" in frame.columns and _active(frame)["s_nom_extendable"].astype(bool).any():
            notes.append("mago backend: extendable branches run at their built s_nom (mago does not invest).")
            break
    gens = _active(network.generators)
    if len(gens) and "p_min_pu" in gens.columns:
        pmin = network.get_switchable_as_dense("Generator", "p_min_pu").reindex(columns=gens.index)
        if float(pmin.max().max()) > _EPS:
            notes.append("mago backend: p_min_pu (must-run) is not modelled; generators offer from 0.")
    if "p_nom_extendable" in gens.columns and gens["p_nom_extendable"].astype(bool).any():
        notes.append("mago backend: extendable generators run at their built p_nom (mago does not invest).")
    return notes


def _profile_rows(element: str, shares: np.ndarray) -> list[dict[str, Any]]:
    return [{"element": element, "from": t, "to": t + 1, "share": float(s)} for t, s in enumerate(shares)]


def _workbook_column(rows: list[dict[str, Any]] | None, column: str) -> dict[str, Any]:
    """``{name: value}`` of one column of the workbook's generator rows (the network drops columns PyPSA lacks)."""
    return {str(r.get("name")): r.get(column) for r in rows or [] if r.get("name") not in (None, "")}


def world_from_network(
    network: pypsa.Network,
    *,
    model: dict[str, list[dict[str, Any]]] | None = None,
    owner_column: str = "owner",
    config: dict[str, Any] | None = None,
) -> World:
    """The network as mago power-pack world tables.

    Args:
        network: A built (unsolved) network from :func:`backend.pypsa.network.build_network`.
        model: The workbook the network was built from: its generator rows give each generator's owner
            and markup, which the network does not keep.
        owner_column: The generator column naming its owner (company), the deciding unit.
        config: ``options.magoConfig`` (priceCap, priceFloor, markup, unassignedUnit, exchange).

    Raises:
        MagoUnsupported: For storage, links, several periods or scenarios, a negative load, or a
            branch without a positive reactance.
    """
    refuse_unsupported(network)
    cfg = settings(config)
    notes = approximation_notes(network)
    network.calculate_dependent_values()
    snapshots = network.snapshots
    T = len(snapshots)
    source = "Ragnarok workbook"

    buses = _active(network.buses)
    bus_id = {str(b): f"b{i}" for i, b in enumerate(buses.index)}

    lines: list[dict[str, Any]] = []
    line_names: dict[str, str] = {}
    for kind, frame in (("line", network.lines), ("transformer", network.transformers)):
        for name, row in _active(frame).iterrows():
            x = float(row.get("x_pu_eff", 0.0) or 0.0)
            if not x > 0:
                raise MagoUnsupported(f"{kind} {name} has no positive reactance (x); the DC load flow needs one.")
            lid = f"l{len(lines)}"
            line_names[lid] = str(name)
            lines.append({"id": lid, "bus0": bus_id[str(row["bus0"])], "bus1": bus_id[str(row["bus1"])],
                          "s_nom": float(row["s_nom"]), "reactance": x, "source": source})

    gens = _active(network.generators)
    gen_id = {str(g): f"g{i}" for i, g in enumerate(gens.index)}
    unassigned = str(cfg["unassignedUnit"])
    rows = (model or {}).get("generators")
    owner_of = _workbook_column(rows, owner_column)
    markup_of = _workbook_column(rows, "markup")
    owners = pd.Series({g: str(owner_of.get(str(g)) or "").strip() for g in gens.index}, dtype=object)
    owners = owners.where(owners != "", unassigned)
    unit_id = {o: f"u{i}" for i, o in enumerate(dict.fromkeys(owners))}
    carriers = gens["carrier"].fillna("").astype(str) if len(gens) else pd.Series(dtype=str)
    fuel_id = {c: f"f{i}" for i, c in enumerate(dict.fromkeys(carriers))}

    cost = effective_marginal_cost(network).reindex(columns=gens.index).fillna(0.0) if len(gens) else None
    if cost is not None and len(cost) and float((cost.max() - cost.min()).abs().max()) > _EPS:
        notes.append("mago backend: a time-varying marginal cost (or carbon price) offers at its mean over the run.")
    ef = emission_factors(network) if len(gens) else pd.Series(dtype=float)
    eta = (pd.to_numeric(gens["efficiency"], errors="coerce").fillna(1.0) if "efficiency" in gens.columns
           else pd.Series(1.0, index=gens.index))
    pmax = network.get_switchable_as_dense("Generator", "p_max_pu").reindex(columns=gens.index).clip(lower=0.0)
    generators: list[dict[str, Any]] = []
    profiles: list[dict[str, Any]] = []
    for name, row in gens.iterrows():
        gid = gen_id[str(name)]
        e = float(eta.get(name, 1.0) or 1.0)
        markup = pd.to_numeric(pd.Series([markup_of.get(str(name))]), errors="coerce").iloc[0]
        generators.append({
            "id": gid, "bus": bus_id[str(row["bus"])], "exchange": "x0", "unit": unit_id[owners[name]],
            "fuel": fuel_id[carriers[name]], "p_nom": float(row["p_nom"]), "heat_rate": 0.0,
            "running_cost": float(cost[name].mean()) if cost is not None and T else 0.0,
            "emission": float(ef.get(name, 0.0)) / (e if e > _EPS else 1.0),
            "markup": float(cfg["markup"]) if pd.isna(markup) else float(markup), "source": source,
        })
        shares = pmax[name].to_numpy(dtype=float)
        if T and np.abs(shares - 1.0).max() > _EPS:
            profiles += _profile_rows(gid, shares)

    loads = _active(network.loads)
    load_id = {str(name): f"c{i}" for i, name in enumerate(loads.index)}
    p_set = network.get_switchable_as_dense("Load", "p_set").reindex(columns=loads.index).fillna(0.0)
    consumers: list[dict[str, Any]] = []
    for name, row in loads.iterrows():
        cid = load_id[str(name)]
        series = p_set[name].to_numpy(dtype=float)
        if T and series.min() < -_EPS:
            raise MagoUnsupported(f"load {name} has a negative p_set; the mago backend takes demand only.")
        peak = float(series.max()) if T else 0.0
        consumers.append({"id": cid, "bus": bus_id[str(row["bus"])], "exchange": "x0", "p_set": peak,
                          "flex": 0.0, "threshold": 0.0, "source": source})
        if peak > _EPS and np.abs(series / peak - 1.0).max() > _EPS:
            profiles += _profile_rows(cid, series / peak)

    cheapest = min((g["running_cost"] for g in generators), default=0.0)
    floor = min(float(cfg["priceFloor"]), cheapest)
    world_tables: dict[str, list[dict[str, Any]]] = {
        "world": [{"name": "Ragnarok network", "source": source}],
        "parameters": [
            {"name": "period", "value": max(T, 1), "source": "snapshot count"},
            {"name": "price_floor", "value": floor, "source": "magoConfig.priceFloor"},
            {"name": "price_cap", "value": float(cfg["priceCap"]), "source": "magoConfig.priceCap"},
            {"name": "time_step", "value": 1, "source": "one step a snapshot"},
            {"name": "saveper", "value": 1, "source": "one step a snapshot"},
        ],
        "buses": [{"id": i, "source": source} for i in bus_id.values()],
        "lines": lines,
        "exchanges": [{"id": "x0", "source": source}],
        "units": [{"id": i, "level": "company", "source": source} for i in unit_id.values()],
        "fuels": [{"id": i, "price": 0.0, "source": source} for i in fuel_id.values()],
        "generators": generators,
        "consumers": consumers,
        "profiles": profiles,
    }
    names = {
        "buses": {v: k for k, v in bus_id.items()},
        "lines": line_names,
        "exchanges": {"x0": str(cfg["exchange"])},
        "units": {v: k for k, v in unit_id.items()},
        "fuels": {v: k for k, v in fuel_id.items()},
        "generators": {v: k for k, v in gen_id.items()},
        "consumers": {v: k for k, v in load_id.items()},
    }
    scenario = {"name": "ragnarok", "snapshots": T, "seed": 0}
    return World(world_tables, scenario, names, notes)
