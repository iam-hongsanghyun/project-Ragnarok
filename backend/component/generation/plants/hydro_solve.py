r"""What a hydro cascade needs at solve time beyond its rows: water already in the river, and the end level of a reservoir.

The travel time itself is PyPSA's own Link ``delay`` (``cyclic_delay`` False): water put into a river reach at ``t`` arrives at ``t + delay``. PyPSA
looks only at the snapshots it solves, so it lets nothing arrive in the first ``delay`` hours of a solve. This module adds what was released
before: the user's "release before the start" when the run begins, and the solved releases of the earlier windows in a rolling run.
A cascade without travel time and without an end level adds nothing.

Algorithm (arrivals at the dam below river reach ``r`` in the window ``W`` starting at ``t_W``):
    $$ a_{r,t} = \begin{cases} q_{r,\,t-\tau_r} & t-\tau_r \ge t_W \quad\text{(PyPSA, variable)}\\
                               q^{*}_{r,\,t-\tau_r} & t_0 \le t-\tau_r < t_W \quad\text{(earlier window, constant)}\\
                               q^{0}_r & t-\tau_r < t_0 \quad\text{(before the run, constant)} \end{cases} $$
    ASCII: a[r,t] = q[r,t-tau] if t-tau >= t_W; = solved q*[r,t-tau] if t0 <= t-tau < t_W; = q0[r] if t-tau < t0
    ``q`` release into the reach (thousand m3/h), ``tau`` travel time (h), ``t0`` start of the run (of each investment period in a pathway run), ``q0``
    the release before the start. The two constants ``c`` move to the right-hand side of the water balance of the dam below:
    $$ i_t + \sum_r q_{r,t-\tau_r} - u_t - s_t - \frac{e_t - e_{t-1}}{w_t} = -\sum_r c_{r,t} $$
    ASCII: i[t] + sum_r q[r,t-tau] - u[t] - s[t] - (e[t]-e[t-1])/w[t] = -sum_r c[r,t]
    ``i`` inflow, ``u`` turbined and ``s`` spilled water (thousand m3/h), ``e`` reservoir content (thousand m3), ``w`` snapshot length (h).

Algorithm (end level of reservoir ``s``):
    $$ e_{s,T} \ge E^{end}_s $$
    ASCII: e[s, last snapshot of the run] >= E_end[s], in thousand m3; only in the solve that contains the last snapshot of the run.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from .hydro import TYPE_ID, flow_factor, units, volume_internal

registry_plants = use("composites.registry_plants")

Model = dict[str, list[dict[str, Any]]]


def resolve_plan(model: Model) -> dict[str, Any] | None:
    """River reaches with a travel time and reservoirs with an end level, or ``None`` when no cascade has either.

    Raises:
        ValueError: a row the cascade needs is no longer in the model.
    """
    links = {str(r.get("name")): r for r in model.get("links") or []}
    stores = {str(r.get("name")) for r in model.get("stores") or []}
    reaches: list[dict[str, Any]] = []
    ends: list[dict[str, Any]] = []
    for plant in registry_plants(model):
        if plant.get("type") != TYPE_ID:
            continue
        pid = plant["plantId"]
        for dam in (plant.get("hydro") or {}).get("dams") or []:
            if dam["travelTimeH"] > 0:
                row = links.get(dam["river"])
                if row is None:
                    raise ValueError(f"Hydro cascade {pid!r}: river link {dam['river']!r} is not in the model any more. Edit the plant to build it again.")
                reaches.append({"plantId": pid, "dam": dam["name"], "link": dam["river"], "bus": str(row.get("bus1")),
                                "before": float(dam["releaseBeforeM3s"]) * flow_factor()})
            if dam.get("endVolumeM3") is not None and dam.get("reservoir"):
                if dam["reservoir"] not in stores:
                    raise ValueError(f"Hydro cascade {pid!r}: reservoir {dam['reservoir']!r} is not in the model any more. Edit the plant to build it again.")
                m3 = float(dam["endVolumeM3"])
                ends.append({"plantId": pid, "dam": dam["name"], "store": dam["reservoir"], "level": volume_internal(units().Quantity(m3, "m^3")), "m3": m3})
    return {"reaches": reaches, "ends": ends} if reaches or ends else None


def _delay(n: Any, link: str) -> int:
    return int(n.components.links.static.at[link, "delay"])


def _check_steps(n: Any, plan: dict[str, Any]) -> None:
    """A delayed flow keeps its volume only when every snapshot lasts equally long."""
    weights = n.snapshot_weightings["generators"].to_numpy(dtype=float)
    if plan["reaches"] and weights.size and not np.allclose(weights, weights[0]):
        raise ValueError("A hydro cascade with a travel time needs snapshots of equal length (the snapshot weightings differ): a flow released in a long "
                         "snapshot and arriving in a short one would lose water. Use an even time step, or set the travel times to 0.")


def _source(n: Any, snapshots: Any, delay: int) -> tuple[np.ndarray, np.ndarray]:
    """``(position of the source snapshot, has one)`` per snapshot, by PyPSA's own delay rule."""
    weights = n.snapshot_weightings["generators"].loc[snapshots]
    return n.components.links.get_delay_source_indexer(snapshots, weights, delay, False)


def known_arrivals(n: Any, reach: dict[str, Any], snapshots: Any) -> np.ndarray:
    """Water arriving in the window ``snapshots`` that was released before it (thousand m3/h, one value per snapshot)."""
    delay = _delay(n, reach["link"])
    _, inside = _source(n, snapshots, delay)
    src, in_run = _source(n, n.snapshots, delay)
    at = n.snapshots.get_indexer(snapshots)
    solved = n.components.links.dynamic["p0"]
    past = solved[reach["link"]].reindex(n.snapshots).fillna(0.0).to_numpy(dtype=float) if reach["link"] in solved.columns else np.zeros(len(n.snapshots))
    earlier = np.where(in_run[at], past[src[at]], reach["before"])
    return np.where(inside, 0.0, earlier)


def last_releases(n: Any, plan: dict[str, Any], start: int) -> dict[str, float]:
    """Water still in each river at snapshot ``start``, as the mean release over its travel time before that (thousand m3/h, by river link).

    A run that starts there has it as its ``release before the start``. The amount is exact; within the travel time it arrives evenly.
    """
    out = {}
    for reach in plan["reaches"]:
        released = known_arrivals(n, reach, n.snapshots[start:])
        _, inside = _source(n, n.snapshots[start:], _delay(n, reach["link"]))
        out[reach["link"]] = float(released[~inside].mean()) if (~inside).any() else reach["before"]
    return out


def apply_constraints(n: Any, plan: dict[str, Any], snapshots: Any, notes: list[str]) -> None:
    """Add the known arrivals and the end levels to ``n.model`` (called inside ``extra_functionality``, once per window).

    Raises:
        ValueError: snapshots of unequal length with a travel time.
    """
    import xarray as xr

    if len(snapshots) == 0:
        return
    _check_steps(n, plan)
    arrivals: dict[str, np.ndarray] = {}
    for reach in plan["reaches"]:
        known = known_arrivals(n, reach, snapshots)
        if known.any():
            arrivals[reach["bus"]] = arrivals.get(reach["bus"], np.zeros(len(snapshots))) + known
    for name in [c for c in n.model.constraints if str(c).endswith("nodal_balance")]:
        con = n.model.constraints[name]
        here = [b for b in arrivals if b in con.rhs.indexes["name"]]
        if here:
            extra = xr.DataArray(np.column_stack([arrivals[b] for b in here]),
                                 coords={"snapshot": con.rhs.indexes["snapshot"], "name": here}, dims=["snapshot", "name"])
            con.update(rhs=con.rhs - extra.reindex(name=con.rhs.indexes["name"], fill_value=0.0))
    if snapshots[0] == n.snapshots[0] and plan["reaches"]:
        step = float(n.snapshot_weightings["generators"].iloc[0])
        for reach in plan["reaches"]:
            delay = _delay(n, reach["link"])
            rounded = float(np.ceil(delay / step - 1e-9) * step)
            text = f"Hydro cascade {reach['plantId']}: water released at {reach['dam']} arrives downstream after {delay} h"
            if rounded != delay:
                text += f" (taken as {rounded:g} h, the next whole step of {step:g} h)"
            notes.append(f"{text}; before the run starts it releases {reach['before'] / flow_factor():g} m3/s.")
    if snapshots[-1] == n.snapshots[-1]:
        for end in plan["ends"]:
            level = n.model["Store-e"].sel(name=end["store"], drop=True).isel(snapshot=-1, drop=True)
            n.model.add_constraints(level >= end["level"], name=f"hydro_end_level_{end['store']}")
            notes.append(f"Hydro cascade {end['plantId']}: reservoir {end['dam']} ends the run with at least {end['m3']:g} m3.")


def restore_arrivals(n: Any, plan: dict[str, Any]) -> None:
    """Write the arrivals of the whole run into the solved ``links_t.p1`` of the river reaches.

    PyPSA fills ``p1`` window by window and puts 0 where the source lies before the window; the solve used the known arrivals there. The bus
    balance ``buses_t.p`` of the dam below gets the same correction.
    """
    links, buses = n.components.links.dynamic, n.components.buses.dynamic
    for reach in plan["reaches"]:
        link = reach["link"]
        if link not in links["p0"].columns or link not in links["p1"].columns:
            continue
        src, in_run = _source(n, n.snapshots, _delay(n, link))
        released = links["p0"][link].to_numpy(dtype=float)
        arrived = np.where(in_run, released[src], reach["before"])
        change = arrived + links["p1"][link].to_numpy(dtype=float)
        links["p1"][link] = -arrived
        if reach["bus"] in buses["p"].columns:
            buses["p"][reach["bus"]] = buses["p"][reach["bus"]].to_numpy(dtype=float) + change
