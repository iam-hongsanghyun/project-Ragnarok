"""Load-shedding backstop: PyPSA's ``n.optimize.add_load_shedding``, sized by the system peak.

Shedding is a high-priced generator at every energy bus (value of lost load, VOLL; see :func:`energy_buses`). PyPSA already provides it
(``Network.optimize.add_load_shedding``, one ``"<bus> load shedding"`` generator per bus), so the builder calls
that and only adds what PyPSA does not: the size and the label. The generators carry the shedding carrier
(``app/utils/shedding.py``), which is how every result path tells them from supply; runs stored before build version 4 hold
per-bus generators named ``load_shedding_<bus>``, which the same helper still recognises.

Algorithm:
    Each shedding generator may cover the whole demand at any snapshot, so

    $$ P^{shed} = \\max\\left(1,\\ \\max_t \\sum_{l} p^{set}_{l,t}\\right) $$

    where :math:`p^{set}_{l,t}` is the load's time series when it has one and its static ``p_set`` otherwise (a bus
    with both kinds of load counts both). ASCII: p_nom = max(1, max_t sum_l p_set[l, t]); MW.

    What a bus states about itself wins: ``buses.load_shedding`` (true or false: may load be shed there) and
    ``buses.load_shedding_cost`` (its value of lost load, currency/MWh). Blank = the rule and the cost of the run.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

number = use("utils.number")
load_system_defaults = use("project_settings.load_system_defaults")
SUFFIX = use("utils.SUFFIX")
shed_carrier = use("utils.shed_carrier")


def system_peak_load(network: pypsa.Network) -> float:
    """``max_t sum_l p_set[l, t]`` in MW: time series where a load has one, its static ``p_set`` elsewhere."""
    loads = network.loads
    if loads.empty:
        return 0.0
    dense = pd.DataFrame(
        {name: float(p) for name, p in pd.to_numeric(loads["p_set"], errors="coerce").fillna(0.0).items()},
        index=network.snapshots,
    )
    dynamic = network.loads_t.p_set
    for name in dynamic.columns:
        if name in dense.columns:
            dense[name] = dynamic[name].reindex(network.snapshots).fillna(0.0).to_numpy()
    return float(dense.sum(axis=1).max()) if len(dense) else 0.0


def bus_settings(rows: list[dict[str, Any]] | None, notes: list[str]) -> tuple[dict[str, bool], dict[str, float]]:
    """``(may shed, cost)`` by bus, from the columns ``load_shedding`` and ``load_shedding_cost`` of the buses sheet; only what is stated.
    A cell that cannot be read is named in ``notes`` and counts as blank."""
    may: dict[str, bool] = {}
    cost: dict[str, float] = {}
    bad: list[str] = []
    for row in rows or []:
        name = str(row.get("name", "")).strip() if isinstance(row, dict) else ""
        if not name:
            continue
        flag, price = row.get("load_shedding"), row.get("load_shedding_cost")
        word = "" if flag is None else str(flag).strip().lower()
        if word in ("true", "1", "1.0", "yes"):
            may[name] = True
        elif word in ("false", "0", "0.0", "no"):
            may[name] = False
        elif word not in ("", "nan"):
            bad.append(f"{name}.load_shedding {flag!r}")
        if price is not None and str(price).strip() != "":
            value = number(price, None)
            if value is None:
                bad.append(f"{name}.load_shedding_cost {price!r}")
            else:
                cost[name] = float(value)
    if bad:
        notes.append(f"Warning: buses sheet, not readable and taken as blank: {', '.join(bad)}.")
    return may, cost


def energy_buses(network: pypsa.Network) -> pd.Index:
    """Every bus but those whose ``unit`` is a volume (``m3``): a water bus of a hydro cascade.

    A shedding generator there would be bought water, not unserved load: a high dam turns one unit of it into several MWh, so
    it would undercut the value of lost load.
    """
    if "unit" not in network.buses.columns:
        return network.buses.index
    return network.buses.index[~network.buses["unit"].astype(str).str.contains("m3", regex=False)]


def add_load_shedding(
    network: pypsa.Network,
    load_totals: dict[str, float] | None,
    notes: list[str],
    *,
    currency: str,
    enable_load_shedding: bool = False,
    load_shedding_cost: float | None = None,
    bus_rows: list[dict[str, Any]] | None = None,
) -> None:
    """Add PyPSA's load-shedding generators to every energy bus when ``enable_load_shedding`` is True.

    Args:
        network: the PyPSA network (buses and loads already added).
        load_totals: unused, kept for the call signature (the size is :func:`system_peak_load`).
        notes: run-narrative collector.
        enable_load_shedding: toggle from Settings.
        load_shedding_cost: VOLL in the selected currency per MWh (default ``system_defaults.json``).
        currency: currency symbol for the narrative note.
        bus_rows: rows of the buses sheet, for what a bus states itself (:func:`bus_settings`).
    """
    del load_totals
    if not enable_load_shedding:
        notes.append("Load shedding disabled — infeasibility will surface as a solver error.")
        return
    ls_cfg = load_system_defaults()["load_shedding"]
    cost = float(load_shedding_cost) if load_shedding_cost is not None else float(ls_cfg["marginal_cost"])
    p_nom = max(system_peak_load(network), 1.0)
    may, own_cost = bus_settings(bus_rows, notes)
    usual = set(energy_buses(network))
    buses = pd.Index([b for b in network.buses.index if may.get(str(b), b in usual)])
    if not len(buses):
        notes.append("Load shedding is on, and no bus may shed load (buses.load_shedding is false): infeasibility will surface as a solver error.")
        return
    network.optimize.add_load_shedding(suffix=SUFFIX, buses=buses, sign=1, marginal_cost=cost, p_nom=p_nom)
    added = pd.Index([f"{bus}{SUFFIX}" for bus in buses])  # PyPSA names them "<bus><suffix>" (it returns nothing)
    # PyPSA labels the generators carrier "load" and registers a different carrier; use the one name every
    # Ragnarok result path (and the carrier table) knows.
    carrier = shed_carrier()
    network.generators.loc[added, "carrier"] = carrier
    own = {b: own_cost[str(b)] for b in buses if str(b) in own_cost}
    for bus, value in own.items():
        network.generators.loc[f"{bus}{SUFFIX}", "marginal_cost"] = value
    if carrier not in network.carriers.index:
        network.add("Carrier", carrier)
    if own:
        notes.append(f"Load shedding at a cost of its own ({currency}/MWh, buses.load_shedding_cost): " + ", ".join(f"{b} {v:g}" for b, v in own.items()) + ".")
    if skipped := [str(b) for b in network.buses.index if may.get(str(b)) is False]:
        notes.append(f"No load shedding at (buses.load_shedding is false): {', '.join(skipped)}.")
    notes.append(
        f"Load shedding (PyPSA add_load_shedding): {len(added)} generator(s), one per {'energy ' if len(added) < len(network.buses) else ''}bus, carrier {carrier}, at {cost:g} {currency}/MWh "
        f"(value of lost load), p_nom {p_nom:.6g} MW = the system peak of static and time-series loads."
    )
