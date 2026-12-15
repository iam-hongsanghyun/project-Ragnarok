"""A built PyPSA network as the input tables of mago's power pack.

The power pack (``mago_ragnarok``, its own repository) is the converter from a PyPSA-shaped model to
what mago runs. This module is Ragnarok's side of that hand-over: it writes the network in PyPSA's own
words and leaves every conversion (ids, profiles, tolls, market rules) to the pack. Nothing here knows
one market or one country.

    parameters                  name, value: price_floor, price_cap (currency/MWh); carbon_price
                                (currency/tCO2) when the price is the same in every snapshot;
                                redispatch_tolerance (MW) when the market has redispatch, balance_tolerance
                                (MW) when it has none
    snapshots                   snapshot, weight (h); hours, how long it lasts (PyPSA's ``stores``
                                weighting), only when the network has storage
    buses                       name, carrier
    lines, transformers         name, bus0, bus1, s_nom (MVA, times s_max_pu), reactance (per unit, PyPSA's
                                x_pu_eff; between DC buses its r_pu_eff, which its load flow takes there)
    generators                  name, bus, owner, carrier, p_nom (MW), marginal_cost (currency/MWh,
                                WITHOUT a carbon adder; null for a generator that has a cost series), emission (tCO2 per MWh of electricity);
                                markup only when the workbook gives one
    loads                       name, bus, p_set (MW; null for a load that has a series); shed_price
                                (currency/MWh) only when the workbook gives one
    storage_units, stores,      every attribute PyPSA has of them, and owner; a link's marginal_cost only when the
    links                       workbook gives one (redispatch asks for it, and PyPSA's 0 is a default, not data)
    storage_units_t.*, ...      wide, every series of theirs (the pack refuses, by name, one it does not run)
    generators_t.p_max_pu       wide: snapshot, then one column per generator whose value varies
    generators_t.marginal_cost  wide, the same
    loads_t.p_set               wide, the same
    carbon_price                snapshot, value: only when the price varies over the snapshots
    market_rules                rule, values (the name of the rule's value table, null without one),
                                source: the rules the market applies, from the project's preset
                                (magoConfig.marketRules)
    a table market_rules names  from magoConfig.marketTables as given; one with a snapshot column is cut
                                to the run's snapshots

Algorithm:
    $$ e_g = \\frac{e_{c(g)}}{\\eta_g} $$

    ASCII: emission[g] = co2_emissions[carrier g] / efficiency[g]

    :math:`e_g` emission of generator :math:`g` (tCO2 per MWh of electricity), :math:`e_c` its carrier's
    ``co2_emissions`` (tCO2 per MWh of fuel), :math:`\\eta_g` its static efficiency (a blank or
    non-positive value counts as 1). The carbon price is handed over on its own, so the pack charges
    ``price * emission`` as a toll and reports it apart from the running cost.

A feature the network does not use has no column and no table: there are no placeholder zeros. A wide
table past :data:`MAX_COLUMNS` element columns is split into ``<name>``, ``<name>.2``, ``<name>.3`` ...,
each with the snapshot column, to be joined again on snapshot.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.carbon_pricing.config import price_series
from backend.app.carbon_pricing.term import emission_factors, plan_of
from backend.mago.world import (
    MagoUnsupported,
    _active,
    _workbook_column,
    branch_limit,
    branch_reactance,
    settings,
)

Table = list[dict[str, Any]]

MAX_COLUMNS = 2000
_EPS = 1e-9
# The rules a run applies when the project has no market preset: every generator offers at its cost and
# the market clears in merit order at one price. The rule names are the power pack's; the pack itself has
# no default, so these rows are Ragnarok's assumption and say so.
DEFAULT_MARKET_RULES: tuple[str, ...] = ("offer_at_cost", "clear_merit_order")

# The network's table names, whether this run writes them or not: a rule's value table may take none of them.
NETWORK_TABLES = frozenset({
    "parameters", "snapshots", "buses", "lines", "transformers", "generators", "loads", "storage_units", "stores",
    "links", "carbon_price", "market_rules"})


def _is_network_table(name: str) -> bool:
    """Whether ``name`` is one of the network's own tables: a static one, a series, or a split part of one."""
    return name.split(".")[0].removesuffix("_t") in NETWORK_TABLES


def _refuse(network: pypsa.Network) -> None:
    if isinstance(network.snapshots, pd.MultiIndex):
        raise MagoUnsupported("The mago backend runs one period: a multi-investment pathway cannot run on it yet.")
    if getattr(network, "has_scenarios", False):
        raise MagoUnsupported("The mago backend runs one scenario: a stochastic network cannot run on it yet.")


def _labels(snapshots: pd.Index) -> list[str]:
    if isinstance(snapshots, pd.DatetimeIndex):
        return [t.isoformat() for t in snapshots]
    return [str(t) for t in snapshots]


def _wide(name: str, labels: list[str], frame: pd.DataFrame) -> dict[str, Table]:
    """``frame`` (snapshots x elements) as wide tables, split past :data:`MAX_COLUMNS` columns."""
    out: dict[str, Table] = {}
    columns = [str(c) for c in frame.columns]
    values = frame.to_numpy(dtype=float)
    for part, start in enumerate(range(0, len(columns), MAX_COLUMNS), start=1):
        chunk = columns[start:start + MAX_COLUMNS]
        block = values[:, start:start + MAX_COLUMNS]
        key = name if part == 1 else f"{name}.{part}"
        out[key] = [{"snapshot": labels[t], **{c: float(v) for c, v in zip(chunk, block[t], strict=True)}}
                    for t in range(len(labels))]
    return out


def _varying(network: pypsa.Network, component: str, attr: str, names: pd.Index) -> pd.DataFrame:
    """The time series of ``attr`` the network holds, for the active elements only."""
    frame = getattr(network, f"{component}_t")[attr]
    return frame.loc[:, [c for c in frame.columns if c in set(names)]]


def rule_tables(market_rules: Table, given: dict[str, Table], snapshots: pd.Index) -> dict[str, Table]:
    """The value tables ``market_rules`` names, ready for the pack.

    A table with a ``snapshot`` column may cover more than the run: its times are read as the network's
    are and only the run's snapshots are kept, in their order. A table by period goes as it is.

    Raises:
        MagoUnsupported: If a named table is not given, or has the name of one of the network's tables.
    """
    out: dict[str, Table] = {}
    for rule in market_rules:
        name = rule["values"]
        if not name:
            continue
        if _is_network_table(name):
            raise MagoUnsupported(f"magoConfig.marketTables: {name} is the name of one of the network's tables; give it another.")
        if name not in given:
            raise MagoUnsupported(f"magoConfig.marketRules: {rule['rule']} takes its values from {name}, "
                                  "which magoConfig.marketTables does not have.")
        rows = [dict(r) for r in given[name]]
        if rows and "snapshot" in rows[0]:
            at: dict[str, dict[str, Any]] = {}
            for r in rows:
                try:
                    label = (pd.Timestamp(r["snapshot"]).isoformat() if isinstance(snapshots, pd.DatetimeIndex)
                             else str(r["snapshot"]))
                except (KeyError, ValueError) as exc:
                    raise MagoUnsupported(f"magoConfig.marketTables: {name} has a row with no readable snapshot.") from exc
                if label in at:
                    raise MagoUnsupported(f"magoConfig.marketTables: {name} has two rows for {label}.")
                at[label] = {**r, "snapshot": label}
            rows = [at[label] for label in _labels(snapshots) if label in at]
        out[name] = rows
    return out


def _branches(network: pypsa.Network, frame: pd.DataFrame) -> Table:
    rows: Table = []
    for name, row in _active(frame).iterrows():
        rows.append({"name": str(name), "bus0": str(row["bus0"]), "bus1": str(row["bus1"]),
                     "s_nom": branch_limit(row), "reactance": branch_reactance(network, row)})
    return rows


def input_tables(
    network: pypsa.Network,
    *,
    model: dict[str, list[dict[str, Any]]] | None = None,
    owner_column: str = "owner",
    config: dict[str, Any] | None = None,
    market_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Table]:
    """The network as the power pack's input tables.

    Args:
        network: A built (unsolved) network from :func:`backend.pypsa.network.build_network`.
        model: The workbook the network was built from: its generator rows give each generator's owner
            and markup, which the network does not keep.
        owner_column: The generator column naming its owner (the deciding unit).
        config: ``options.magoConfig`` (priceCap, priceFloor, marketRules, marketTables, redispatchTolerance).
        market_rules: The rows (rule, values, source) of the market, over ``config``'s. Without either,
            :data:`DEFAULT_MARKET_RULES` with source ``assumed``.

    Returns:
        Table name to rows. Storage units, stores and links are written as they are when present; the
        pack refuses, by name, what it cannot run yet.

    Raises:
        MagoUnsupported: For several investment periods or scenarios, or a rule's table that is missing.
    """
    _refuse(network)
    cfg = settings(config)
    network.calculate_dependent_values()
    labels = _labels(network.snapshots)
    weights = network.snapshot_weightings["objective"].to_numpy(dtype=float)

    parameters: Table = [
        {"name": "price_floor", "value": float(cfg["priceFloor"])},
        {"name": "price_cap", "value": float(cfg["priceCap"])},
    ]
    tables: dict[str, Table] = {
        "parameters": parameters,
        "snapshots": [{"snapshot": s, "weight": float(w)} for s, w in zip(labels, weights, strict=True)],
        "buses": [{"name": str(b), "carrier": str(r["carrier"]) if pd.notna(r["carrier"]) else None}
                  for b, r in _active(network.buses).iterrows()],
        "lines": _branches(network, network.lines),
    }
    transformers = _branches(network, network.transformers)
    if transformers:
        tables["transformers"] = transformers

    gens = _active(network.generators)
    rows = (model or {}).get("generators")
    owner_of = _workbook_column(rows, owner_column)
    markup_of = _workbook_column(rows, "markup")
    ef = emission_factors(network) if len(gens) else pd.Series(dtype=float)
    eta = (pd.to_numeric(gens["efficiency"], errors="coerce") if "efficiency" in gens.columns
           else pd.Series(1.0, index=gens.index))
    # A generator with a cost series has no static cost of its own (PyPSA's 0 there is a default, not data).
    cost_series = set(_varying(network, "generators", "marginal_cost", gens.index).columns)
    generators: Table = []
    for name, row in gens.iterrows():
        e = float(eta.get(name, 1.0))
        e = e if np.isfinite(e) and e > _EPS else 1.0
        out: dict[str, Any] = {
            "name": str(name), "bus": str(row["bus"]),
            "owner": str(owner_of.get(str(name)) or "").strip() or None,
            "carrier": str(row["carrier"]) if pd.notna(row.get("carrier")) and str(row["carrier"]) else None,
            "p_nom": float(row["p_nom"]),
            "marginal_cost": None if name in cost_series else float(row["marginal_cost"]),
            "emission": float(ef.get(name, 0.0)) / e,
        }
        markup = pd.to_numeric(pd.Series([markup_of.get(str(name))]), errors="coerce").iloc[0]
        if pd.notna(markup):
            out["markup"] = float(markup)
        generators.append(out)
    tables["generators"] = generators

    loads = _active(network.loads)
    # A load with a series has no static value of its own (PyPSA's 0 there is a default, not data).
    with_series = set(_varying(network, "loads", "p_set", loads.index).columns)
    tables["loads"] = [{"name": str(n), "bus": str(r["bus"]), "p_set": None if n in with_series else float(r["p_set"])}
                       for n, r in loads.iterrows()]
    shed_price_of = _workbook_column((model or {}).get("loads"), "shed_price")
    for out in tables["loads"]:
        shed_price = pd.to_numeric(pd.Series([shed_price_of.get(out["name"])]), errors="coerce").iloc[0]
        if pd.notna(shed_price):
            out["shed_price"] = float(shed_price)

    for key, component, attr, names in (
        ("generators_t.p_max_pu", "generators", "p_max_pu", gens.index),
        ("generators_t.marginal_cost", "generators", "marginal_cost", gens.index),
        ("loads_t.p_set", "loads", "p_set", loads.index),
    ):
        frame = _varying(network, component, attr, names)
        if frame.shape[1]:
            tables.update(_wide(key, labels, frame))

    plan = plan_of(network)
    if plan is not None and plan.is_active:
        price = price_series(plan, network.snapshots).to_numpy(dtype=float)
        if len(price) and float(np.ptp(price)) > _EPS:
            tables["carbon_price"] = [{"snapshot": s, "value": float(v)} for s, v in zip(labels, price, strict=True)]
        elif len(price) and float(price[0]) > 0:
            parameters.append({"name": "carbon_price", "value": float(price[0])})

    for key, frame in (("storage_units", network.storage_units), ("stores", network.stores), ("links", network.links)):
        active = _active(frame)
        if len(active):
            tables[key] = [{"name": str(n), **{k: (None if pd.isna(v) else v.item() if hasattr(v, "item") else v)
                                              for k, v in r.items()}} for n, r in active.iterrows()]
            rows = (model or {}).get(key)
            owners = _workbook_column(rows, owner_column)
            for out in tables[key]:
                owner = str(owners.get(out["name"]) or "").strip()
                if owner:
                    out["owner"] = owner
            if key == "links":
                costs = _workbook_column(rows, "marginal_cost")
                for out in tables[key]:
                    if pd.isna(pd.to_numeric(pd.Series([costs.get(out["name"])]), errors="coerce").iloc[0]):
                        out.pop("marginal_cost", None)
            for attr in getattr(network, f"{key}_t"):
                series = _varying(network, key, attr, active.index)
                if attr == "inflow":  # one value for every snapshot: the pack reads inflow as a series only
                    steady = [n for n in active.index if n not in series.columns and float(active.at[n, "inflow"])]
                    series = series.assign(**{str(n): float(active.at[n, "inflow"]) for n in steady}).reindex(network.snapshots)
                if series.shape[1]:
                    tables.update(_wide(f"{key}_t.{attr}", labels, series))
    if "storage_units" in tables or "stores" in tables:
        lasting = network.snapshot_weightings["stores"].to_numpy(dtype=float)
        for out, hours in zip(tables["snapshots"], lasting, strict=True):
            out["hours"] = float(hours)

    market = market_rules or cfg["marketRules"]
    if market:
        rules = [{"rule": str(r["rule"]), "values": str(r["values"]) if r.get("values") else None,
                  "source": str(r["source"]) if r.get("source") else None} for r in market]
    else:
        rules = [{"rule": r, "values": None, "source": "assumed"} for r in DEFAULT_MARKET_RULES]
    tables["market_rules"] = rules
    if any(r["rule"] == "redispatch" for r in rules):
        parameters.append({"name": "redispatch_tolerance", "value": float(cfg["redispatchTolerance"])})
    else:
        parameters.append({"name": "balance_tolerance", "value": float(cfg["balanceTolerance"])})
    tables.update(rule_tables(rules, cfg["marketTables"], network.snapshots))
    return tables
