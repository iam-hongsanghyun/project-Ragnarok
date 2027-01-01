"""Grid analysis of the topology (P38): PTDF, BODF, cycle matrix, adjacency, incidence and sub-networks."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix

from backend.app.hook_registry.table import use

limits = use("project_settings.limits")
build_plain = use("network_engine.build_plain")

ANALYSIS_PARTS = ("subnetworks", "ptdf", "bodf", "cycles", "adjacency", "incidence")


def _matrix(frame: pd.DataFrame, digits: int = 6) -> dict[str, Any]:
    return {
        "rows": [str(r) for r in frame.index],
        "columns": [str(c) for c in frame.columns],
        "data": np.round(frame.to_numpy(dtype=float), digits).tolist(),
    }


def network_analysis(
    model: dict[str, list[dict[str, Any]]],
    *,
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    include: list[str] | None = None,
    cycle_basis_method: str = "bfs-refined",
    max_branches: int | None = None,
) -> dict[str, Any]:
    """Grid-analysis outputs of the network topology (no solve).

    ``subnetworks`` lists each synchronous sub-network with its slack bus
    (``determine_network_topology``); ``ptdf`` / ``bodf`` are the per-sub-network
    power-transfer and branch-outage distribution factors
    (``sub_network.calculate_PTDF/BODF``); ``cycles`` the cycle matrix
    (``n.cycle_matrix``); ``adjacency`` / ``incidence`` the bus-bus and bus-branch
    graphs. Matrices larger than ``max_branches`` per side are omitted with a
    reason rather than returned whole; ``None`` returns every matrix.
    """
    def omitted(*sizes: int) -> str | None:
        if max_branches is None or max(sizes) <= max_branches:
            return None
        return (f"{max(sizes)} branches/buses, more than {max_branches}; raise maxBranches or "
                f"{limits.name_of('limitMatrixBranches')}, or analyse a cluster")

    if unknown := [p for p in include or [] if p not in ANALYSIS_PARTS]:
        raise ValueError(f"include has no part {', '.join(map(repr, unknown))}; it takes {', '.join(ANALYSIS_PARTS)}.")
    parts = list(include or ANALYSIS_PARTS)
    network = build_plain(model, scenario, options)
    network.determine_network_topology(cycle_basis_method=cycle_basis_method)
    out: dict[str, Any] = {"parts": parts, "cycleBasisMethod": cycle_basis_method}
    subs = list(network.c.sub_networks.static.obj)

    if "subnetworks" in parts or "ptdf" in parts or "bodf" in parts:
        listing: list[dict[str, Any]] = []
        for sub in subs:
            branches = sub.branches_i()
            entry: dict[str, Any] = {
                "name": str(sub.name),
                "carrier": str(network.c.sub_networks.static.at[sub.name, "carrier"]),
                "buses": [str(b) for b in sub.buses_i()],
                "branches": [f"{c}:{n}" for c, n in branches],
                "slackBus": str(getattr(sub, "slack_bus", "")),
                "slackGenerator": str(getattr(sub, "slack_generator", "")),
            }
            for what, calc in (("ptdf", "calculate_PTDF"), ("bodf", "calculate_BODF")):
                if what not in parts:
                    continue
                if why := omitted(len(branches), len(entry["buses"])):
                    entry[what] = {"omitted": why}
                    continue
                try:
                    getattr(sub, calc)()
                    arr = getattr(sub, what.upper())
                    cols = entry["buses"] if what == "ptdf" else entry["branches"]
                    entry[what] = {
                        "rows": entry["branches"],
                        "columns": cols,
                        "data": np.round(np.asarray(arr, dtype=float), 6).tolist(),
                    }
                except Exception as exc:  # noqa: BLE001 - e.g. a sub-network without branches
                    entry[what] = {"error": str(exc)}
            listing.append(entry)
        out["subNetworks"] = listing
    if "cycles" in parts:
        try:
            cm = network.cycle_matrix(cycle_basis_method=cycle_basis_method)
            out["cycleMatrix"] = {"omitted": why} if (why := omitted(*cm.shape)) else _matrix(cm)
        except Exception as exc:  # noqa: BLE001
            out["cycleMatrix"] = {"error": str(exc)}
    if "adjacency" in parts:
        adj = network.adjacency_matrix(return_dataframe=True)
        out["adjacency"] = {"omitted": why} if (why := omitted(len(adj))) else _matrix(adj, 4)
    if "incidence" in parts:
        buses = list(network.buses.index)
        # PyPSA cannot put together the incidence of no branch at all: it is a matrix without columns.
        inc = network.incidence_matrix() if len(network.branches()) else csr_matrix((len(buses), 0))
        out["incidence"] = (
            {"shape": list(inc.shape), "omitted": why} if (why := omitted(*inc.shape)) else
            {"shape": list(inc.shape), "rows": [str(b) for b in buses], "data": inc.toarray().astype(int).tolist()}
        )
    return out
