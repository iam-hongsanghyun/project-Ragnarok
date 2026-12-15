"""Run a network as a cost-based pool on the power pack's ``cost_pool`` model (bid mode ``cost``).

Ragnarok hands the pack the network's input tables (:mod:`.tables`) and reads the results back as
tables in its own names. Every conversion in between (ids, distribution factors, the carbon price as a
toll) is the pack's:

    model_world_build({pack, model, data_tables})     input tables -> the pack's world
    model_read({pack, model, world_tables, scenario}, reading)   one result table

Algorithm:
    Each snapshot t clears offers (q_g, o_g) against demand at one price:

    $$ o_{g,t} = c_{g,t} + \\tau_t e_g, \\qquad
       \\pi_t = \\min\\{P \\in [\\underline{P}, \\overline{P}] : \\sum_l d_{l,t} \\le \\sum_g q_{g,t}\\,[P \\ge o_{g,t}]\\} $$

    o[g,t] = c[g,t] + tau[t] * e[g]; pi[t] = lowest P in [floor, cap] at which the offers at or below P
    cover the demand. The market's rules come from ``magoConfig.marketRules``: with ``offer_declared`` q is
    what each generator declares; ``redispatch`` moves generators after the clearing so that lines keep
    their limits and leaves pi as it is; settlement rules change what a generator is paid, not pi. Symbols: q_{g,t} = p_nom_g * p_max_pu_{g,t} (MW), c_{g,t} marginal cost without
    carbon (currency/MWh), tau_t carbon price (currency/tCO2), e_g emission (tCO2/MWh), d_{l,t} demand (MW).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.carbon_pricing.term import effective_marginal_cost

from .tables import input_tables
from .world import (
    PACK,
    MagoUnsupported,
    _active,
    approximation_notes,
    refuse_unsupported,
    with_names,
)

MODEL = "cost_pool"
_EPS = 1e-9


@dataclass
class Outcome:
    """What a run on mago gives back, in Ragnarok's names; every array is per snapshot and unweighted."""

    model: str
    price: np.ndarray
    dispatch: dict[str, np.ndarray]
    served: dict[str, np.ndarray]
    lines: dict[str, np.ndarray]
    transformers: dict[str, np.ndarray]
    cost: dict[str, np.ndarray]  # one MWh of each generator, the carbon charge in it
    offer: dict[str, np.ndarray]  # the price each generator offers at
    markup: dict[str, float]
    owner: dict[str, str]
    sums: dict[str, dict[str, float]]  # generator -> energy_mwh, revenue, cost_paid, toll_paid, emission_t, settled (weighted)
    decisions: list[dict[str, Any]]
    decisions_dropped: int = 0
    notes: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    moved: dict[str, np.ndarray] = field(default_factory=dict)  # generator -> MW redispatch raised it by
    shed: dict[str, np.ndarray] = field(default_factory=dict)  # load -> MW redispatch shed
    paid: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)  # settlement rule -> generator -> currency/h
    storages: dict[str, Storage] = field(default_factory=dict)
    links: dict[str, Link] = field(default_factory=dict)


@dataclass
class Storage:
    """What one storage unit or store did: ``power`` above 0 gives (MW), ``level`` held at each snapshot's end (MWh)."""

    table: str  # storage_units or stores
    power: np.ndarray
    level: np.ndarray
    spill: np.ndarray
    sums: dict[str, float]  # energy_mwh, revenue, settled, discharged_mwh, charged_mwh (weighted), level_change_mwh


@dataclass
class Link:
    """What one link carried: ``p0`` taken at bus0 and ``p1`` at bus1 (MW, PyPSA's signs)."""

    p0: np.ndarray
    p1: np.ndarray
    sums: dict[str, float]  # carried_mwh, lost_mwh, and cost_paid where the link has a cost (weighted)


# what the pack says in provenance that the user should read
_TELLING = ("below the price floor", "not used", " acts on ", "losses")
SETTLEMENT_RULES = ("settle_constrained", "pay_capacity", "adjust_settlement")


def _records(table: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]]


def _wide(table: dict[str, Any]) -> dict[str, np.ndarray]:
    frame = pd.DataFrame(table["rows"], columns=table["columns"])
    return {str(c): frame[c].to_numpy(dtype=float) for c in table["columns"] if c != "snapshot"}


def run_pool(
    network: pypsa.Network,
    *,
    model: dict[str, list[dict[str, Any]]] | None,
    owner_column: str,
    cfg: dict[str, Any],
) -> Outcome:
    """Run ``network`` as a cost-based pool and read the results.

    Raises:
        MagoUnsupported: For what the pack cannot run yet, naming it.
    """
    from mago import ops

    refuse_unsupported(network)
    tables = input_tables(network, model=model, owner_column=owner_column, config=cfg)
    p_set = network.get_switchable_as_dense("Load", "p_set")
    for name in _active(network.loads).index:
        if len(p_set) and float(p_set[name].min()) < -_EPS:
            raise MagoUnsupported(f"load {name} has a negative p_set; the mago backend takes demand only.")

    notes = approximation_notes(network)
    if any(g.pop("markup", None) for g in tables["generators"]):
        notes.append("mago backend: the generators' markups are not applied in cost mode (bidMode = profit applies them).")

    bus_names: dict[str, str] = {}  # the pack's ids, known once the world is built

    def call(fn: Any, *args: Any) -> dict[str, Any]:
        try:
            return fn(*args)
        except ValueError as exc:  # NoData is one: the pack names the table, row or rule at fault
            raise MagoUnsupported(f"mago's power pack cannot run this model: {with_names(str(exc), bus_names)}") from exc

    built = call(ops.model_world_build, {"pack": PACK, "model": MODEL, "data_tables": tables})
    world = {t["name"].removeprefix("world_"): _records(t) for t in built["tables"]}
    bus_names |= {str(r["id"]): str(r["name"]) for r in world["names"] if r["table"] == "buses"}
    notes += [f"mago backend: {r['note']}" for r in world.get("provenance", []) if any(s in str(r["note"]) for s in _TELLING)]
    run = {"pack": PACK, "model": MODEL, "world_tables": world,
           "scenario": {"name": "ragnarok", "length": len(network.snapshots), "seed": 0}}

    def read(reading: str) -> dict[str, Any]:
        return call(ops.model_read, run, reading)["tables"][0]

    generators = {g["name"]: g for g in tables["generators"]}
    cost = {str(g): v.to_numpy(dtype=float) for g, v in effective_marginal_cost(network)[list(generators)].items()}
    prices = _wide(read("buses_t.marginal_price"))
    decided = _records(read("decisions"))
    rules = [r["rule"] for r in tables["market_rules"]]
    moves = "redispatch" in rules
    keep = int(cfg["decisionRows"])
    totals = _records(read("totals"))

    def summed(kind: str) -> dict[str, dict[str, float]]:
        return {r["name"]: {k: v for k, v in r.items() if v is not None and k not in ("kind", "name", "weighted")}
                for r in totals if r["kind"] == kind}

    storages: dict[str, Storage] = {}
    for table, level in (("storage_units", "state_of_charge"), ("stores", "e")):
        if table in tables:
            power, held = _wide(read(f"{table}_t.p")), _wide(read(f"{table}_t.{level}"))
            spill = _wide(read("storage_units_t.spill")) if table == "storage_units" else {}
            of = summed(table.removesuffix("s"))
            for name, p_mw in power.items():
                storages[name] = Storage(table, p_mw, held[name], spill.get(name, np.zeros(len(p_mw))), of[name])
    links: dict[str, Link] = {}
    if "links" in tables:
        p0, p1, of = _wide(read("links_t.p0")), _wide(read("links_t.p1")), summed("link")
        links = {name: Link(p0[name], p1[name], of[name]) for name in p0}
    return Outcome(
        model=MODEL,
        price=next(iter(prices.values())),
        dispatch=_wide(read("generators_t.p")),
        served=_wide(read("loads_t.p")) if tables["loads"] else {},
        lines=_wide(read("lines_t.p0")) if tables["lines"] else {},
        transformers=_wide(read("transformers_t.p0")) if tables.get("transformers") else {},
        cost=cost,
        offer=cost,
        markup=dict.fromkeys(generators, 0.0),
        owner={n: g["owner"] or str(cfg["unassignedUnit"]) for n, g in generators.items()},
        sums=summed("generator"),
        decisions=decided[:keep],
        decisions_dropped=max(len(decided) - keep, 0),
        notes=notes,
        rules=rules,
        storages=storages,
        links=links,
        moved=_wide(read("generators_t.redispatch")) if moves else {},
        shed=_wide(read("loads_t.shed")) if moves else {},
        paid={r: _wide(read(f"generators_t.{r}")) for r in SETTLEMENT_RULES if r in rules},
    )
