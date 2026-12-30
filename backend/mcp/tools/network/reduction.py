"""Network-reduction tools: clustering and slice.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``cluster_network`` / ``cluster_network_hac`` - WRITE/GATE: fewer buses.
* ``slice_model`` - WRITE/GATE: keep a window or a bus subset.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _apply_model, _needs_confirm, _outcome, get_client, mcp


@mcp.tool(
    annotations=_MUT,
    description="Keep only part of the model, e.g. the first week of snapshots or a subset of buses. Snapshot window (start/end: integer positions, end exclusive, or ISO labels, inclusive) and/or a bus subset (buses) of the working model via n.slice_network. Without confirm=true it returns the counts before and after; nothing is written.",
)
async def slice_model(start: int | str | None = None, end: int | str | None = None, buses: list[str] | None = None, confirm: bool = False) -> Any:
    args = {"start": start, "end": end, "buses": buses}
    resp = await get_client().slice_network(**{k: v for k, v in args.items() if v is not None})
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome("Slice the working model to a window / bus subset.", args, resp)
    return await _apply_model(get_client(), resp)


@mcp.tool(
    annotations=_MUT,
    description="Hierarchical agglomerative (HAC) spatial clustering to n_clusters buses (needed, no default) on numeric bus columns (features, default ['x','y']), linkage ward|complete|average|single, affinity euclidean|l1|l2|manhattan|cosine (ward needs euclidean). aggregate_components, resolve_conflicts and conflict_strategy as in cluster_network. Returns the busmap and the line map back to the original grid. Without confirm=true it returns the result without writing it.",
)
async def cluster_network_hac(
    n_clusters: int | None = None,
    features: list[str] | None = None,
    linkage: str = "ward",
    affinity: str = "euclidean",
    aggregate_components: list[str] | None = None,
    confirm: bool = False,
    resolve_conflicts: bool | None = None,
    conflict_strategy: str | None = None,
) -> Any:
    client = get_client()
    args = {"method": "hac", "resolveConflicts": resolve_conflicts, "conflictStrategy": conflict_strategy, "hacFeatures": features, "hacLinkage": linkage, "hacAffinity": affinity,
            "aggregateComponents": aggregate_components}
    resp = await client.cluster_network(n_clusters, **args)
    if _needs_confirm(cheap=False) and not confirm:
        return _outcome(f"HAC-cluster the network to {n_clusters} buses.", {"nClusters": n_clusters, **args}, resp)
    await client.save_model(resp["model"])
    return {"status": "applied", "method": resp.get("method"), "before": resp.get("before"),
            "after": resp.get("after"), "busmap": resp.get("busmap"), "linemap": resp.get("linemap")}


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Cluster/reduce the network to fewer buses (method: modularity|kmeans|single; n_clusters is needed for modularity and kmeans and has no default; the seed of kmeans is the run setting networkConfig.kmeansSeed) or merge buses sharing a column value (group_by_column, e.g. 'country'). aggregate_components additionally merges one-port components by carrier per merged bus (any of Generator, StorageUnit, Store, Load, ShuntImpedance, Link). When buses/lines in a cluster disagree on an attribute, resolve_conflicts=true (default) merges them using conflict_strategy (mean|max|min|zero|default); set resolve_conflicts=false to fail instead and surface the disagreement. Without confirm=true it returns the counts before and after; nothing is written.",
)
async def cluster_network(
    n_clusters: int | None = None,
    method: str = "modularity",
    group_by_column: str | None = None,
    aggregate_components: list[str] | None = None,
    resolve_conflicts: bool | None = None,
    conflict_strategy: str | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args: dict[str, Any] = {
        "method": method,
        "groupByColumn": group_by_column,
        "aggregateComponents": aggregate_components,
        "resolveConflicts": resolve_conflicts,
        "conflictStrategy": conflict_strategy,
    }
    resp = await client.cluster_network(n_clusters, **args)
    if _needs_confirm(cheap=False) and not confirm:
        eff = (
            f"Cluster by column {group_by_column!r}."
            if group_by_column
            else f"Cluster network to {n_clusters} buses ({method})."
        )
        return _outcome(eff, {"nClusters": n_clusters, **args}, resp)
    await client.save_model(
        resp["model"]
    )  # cluster returns a full reduced model → replace
    return {
        "status": "applied",
        "method": resp.get("method"),
        "before": resp.get("before"),
        "after": resp.get("after"),
        "resolvedConflicts": resp.get("resolvedConflicts"),
    }


# Tool areas (see catalogue.py).
declare_areas({
    "slice_model": "transforms",
    "cluster_network_hac": "transforms",
    "cluster_network": "transforms",
})
