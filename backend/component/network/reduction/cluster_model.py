"""Network clustering (spatial reduction).

Methods:
  • ``modularity`` — greedy network-modularity clustering (graph/topology based,
    no extra dependency, no bus coordinates needed). The robust default.
  • ``kmeans`` — spatial k-means on bus x/y (needs scikit-learn and distinct
    coordinates); degrades to a clear error when unavailable.
  • ``single`` — collapse the whole network onto one bus. Topology- and
    coordinate-free, so it always reaches a single node where modularity (which
    floors out at the connected-component count) or k-means may not.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa
from fastapi import HTTPException
from pypsa.clustering.spatial import DEFAULT_BUS_STRATEGIES as _DEFAULT_BUS_STRATEGIES
from pypsa.clustering.spatial import DEFAULT_LINE_STRATEGIES as _DEFAULT_LINE_STRATEGIES

from backend.app.hook_registry.table import use
from backend.app.required_inputs.message import missing as not_given

from .extras import (
    _NUMERIC_STRATEGIES,
    _ONEPORT_ATTRS,
    _busmap_by_column,
    _component_strategies,
    _conflict_strategies,
    _conflicting_attrs,
    _merge_parallel_links,
)

build_components = use("network_engine.build_components")
carry_own_columns = use("network_engine.carry_own_columns")
network_to_model = use("network_engine.network_to_model")
preserved_config_sheets = use("network_engine.preserved_config_sheets")
read_time = use("utils.read_time")


def _restore_workbook_only_columns(
    reduced: dict[str, list[dict[str, Any]]],
    source: dict[str, list[dict[str, Any]]],
) -> None:
    """Re-attach the columns of ``network`` / ``snapshots`` the network cannot hold.

    Both sheets are always re-emitted by the serialiser, so they cannot be carried
    by ``setdefault`` — they need merging:

    * ``network`` — the object round-trips only ``name``; the sheet also carries
      ``srid`` / ``crs`` / ``now``. Source columns are kept and the derived name
      wins (the reduction may have renamed the network).
    * ``snapshots`` — the pathway ``period`` column is only re-emitted when the
      network was built multi-period, so a transform run with the pathway off would
      drop it. A transform never changes the time axis, so the source sheet is
      preferred whenever it still covers every snapshot the reduction carries.
    """
    src_network = source.get("network")
    if isinstance(src_network, list) and src_network:
        merged = [dict(row) for row in src_network if isinstance(row, dict)]
        if merged:
            derived = ((reduced.get("network") or [{}])[0] or {}).get("name")
            if derived:
                merged[0]["name"] = derived
            reduced["network"] = merged

    src_snapshots = source.get("snapshots")
    if isinstance(src_snapshots, list) and src_snapshots:
        derived_axis = _snapshot_label_set(reduced.get("snapshots") or [])
        if derived_axis and derived_axis <= _snapshot_label_set(src_snapshots):
            reduced["snapshots"] = [dict(r) for r in src_snapshots if isinstance(r, dict)]


def _snapshot_label_set(rows: list[dict[str, Any]]) -> set[str]:
    """Normalised snapshot labels, so ``…T00:00:00`` and ``… 00:00:00`` compare equal."""
    out: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("snapshot", "name", "datetime", "timestep", "index"):
            value = row.get(key)
            if value in (None, ""):
                continue
            try:
                out.add(read_time(value).isoformat())
            except (ValueError, TypeError):
                out.add(str(value).strip())
            break
    return out


def _restore_shapes(
    reduced: dict[str, list[dict[str, Any]]],
    source: dict[str, list[dict[str, Any]]],
    busmap: pd.Series,
) -> None:
    """Put the workbook's ``shapes`` sheet back after clustering, in place.

    PyPSA's ``cluster_by_busmap`` drops the ``Shape`` component outright — the
    clustered network comes back with zero shape rows — so the user's region
    geometry, which nothing else in the model can reconstruct, disappeared on every
    reduction. ``preserved_config_sheets`` (in ``backend.run.engine.network.serialize``) cannot cover it either: ``shapes`` IS a
    schema component, so it is excluded there by design. Rows are copied back
    verbatim with a bus-referencing ``idx`` remapped through the busmap, so it names
    the cluster the bus merged into instead of a bus that no longer exists.
    """
    rows = source.get("shapes")
    if not isinstance(rows, list) or not rows:
        return
    if reduced.get("shapes"):
        return  # a future PyPSA that does cluster shapes wins over this fallback
    mapping = {str(k): str(v) for k, v in busmap.to_dict().items()}
    restored: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        new_row = dict(row)
        if str(new_row.get("component", "")).strip().lower() in ("bus", "buses"):
            idx = new_row.get("idx")
            if idx is not None and str(idx) in mapping:
                new_row["idx"] = mapping[str(idx)]
        restored.append(new_row)
    if restored:
        reduced["shapes"] = restored


def _require_cluster_count(busmap: pd.Series, n_clusters: int) -> None:
    """Fail loudly when clustering could not reach the requested cluster count.

    Greedy modularity communities cannot always merge down to ``n_clusters``
    (observed: an edgeless graph — a link-only model — returns one singleton
    community per bus, i.e. NO reduction at all). Returning that as success is
    how a "reduced" model silently comes back unchanged; the achieved count must
    match what the user asked for or the transform is not the one they ordered.
    """
    achieved = int(busmap.nunique())
    if achieved > n_clusters:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Modularity clustering could only reach {achieved} clusters, not the "
                f"requested {n_clusters} — greedy modularity merges along the LINE graph "
                "and cannot always reach a target below its community structure. "
                f"Reduce to at least {achieved} clusters, or use 'kmeans' "
                "(clusters by coordinates, ignoring topology)."
            ),
        )


def _counts(network: pypsa.Network) -> dict[str, int]:
    return {
        "buses": len(network.buses),
        "lines": len(network.lines),
        "transformers": len(network.transformers),
        "links": len(network.links),
        "generators": len(network.generators),
        "loads": len(network.loads),
        "storageUnits": len(network.storage_units),
        "stores": len(network.stores),
        "shuntImpedances": len(network.shunt_impedances),
    }


def cluster_model(
    model: dict[str, list[dict[str, Any]]],
    *,
    n_clusters: int | None,
    method: str = "modularity",
    group_by_column: str | None = None,
    aggregate_components: list[str] | None = None,
    resolve_conflicts: bool = True,
    conflict_strategy: str = "mean",
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    hac_features: list[str] | None = None,
    hac_affinity: str = "euclidean",
    hac_linkage: str = "ward",
    kmeans_seed: int | None = None,
) -> dict[str, Any]:
    """Reduce a workbook model to fewer buses. Pure (no I/O) so it is
    unit-testable; the endpoint is a thin session-loading wrapper.

    Buses are grouped either by ``group_by_column`` (merge buses sharing a
    workbook value, e.g. "province"), all onto one bus (``method="single"``), or
    by ``n_clusters`` using the ``method`` (modularity/kmeans). When
    ``aggregate_components`` is given, the named one-port components are
    additionally collapsed by carrier on each merged bus; ``"Link"`` merges
    parallel transmission-style links per corridor (capacity summed, loss
    capacity-weighted — see ``_merge_parallel_links``).

    Returns ``{model, busmap, method, before, after}`` where ``model`` is the
    reduced workbook model and ``busmap`` maps each original bus to its cluster.
    """
    if conflict_strategy not in _NUMERIC_STRATEGIES:
        raise HTTPException(status_code=400, detail=f"conflictStrategy {conflict_strategy!r} is not one of {', '.join(_NUMERIC_STRATEGIES)}.")
    if unknown := [c for c in aggregate_components or [] if c not in _ONEPORT_ATTRS and c != "Link"]:
        raise HTTPException(status_code=400, detail=f"aggregateComponents: {', '.join(map(repr, unknown))} not one of {', '.join([*_ONEPORT_ATTRS, 'Link'])}.")
    if kmeans_seed is None:
        kmeans_seed = use("project_settings.module_configs").default("networkConfig")["kmeansSeed"]
    scenario = dict(scenario or {})
    # `build_components` is the 1:1 builder: no run-time conversions, no run window or
    # sampling. The network is serialised straight back to the user's workbook, so a carbon
    # adder, load shedding, e_sum scaling or a snapped 1e9 bound would leak into it.
    network, _notes = build_components(model, options)

    n_buses = len(network.buses)
    if n_buses < 2:
        raise HTTPException(
            status_code=400,
            detail="Network has fewer than 2 buses — nothing to cluster.",
        )

    method = method.lower()
    single = method == "single"
    by_column = (not single) and bool(group_by_column and str(group_by_column).strip())
    # "single" always targets one bus; column groups by a value — neither needs a
    # cluster count. The count is only validated for modularity/k-means.
    if not single and not by_column and n_clusters is None:
        raise HTTPException(status_code=400, detail=str(not_given("The number of buses to keep (nClusters)", "Network > Reduction > Reduce / cluster network, or group the buses by a column (groupByColumn)")))
    if not single and not by_column and (n_clusters < 1 or n_clusters >= n_buses):
        raise HTTPException(
            status_code=400,
            detail=f"Target clusters must be between 1 and {n_buses - 1} (network has {n_buses} buses).",
        )

    agg = {
        c for c in (aggregate_components or []) if c in _ONEPORT_ATTRS or c == "Link"
    }
    oneport_agg = agg & set(_ONEPORT_ATTRS)
    try:
        if single:
            # Collapse the ENTIRE network onto one bus, independent of topology or
            # coordinates. Every bus maps to the first bus's name. Unlike
            # modularity (which floors out at the connected-component count) or
            # k-means (which needs distinct coordinates), this always reaches a
            # single node — the robust "1-bus" reduction.
            busmap = pd.Series(str(network.buses.index[0]), index=network.buses.index)
        elif by_column:
            column = str(group_by_column).strip()
            busmap = _busmap_by_column(model, column)
            method = f"column:{column}"
        elif method == "kmeans":
            if network.buses[["x", "y"]].drop_duplicates().shape[0] < 2:
                raise HTTPException(
                    status_code=400,
                    detail="k-means needs distinct bus coordinates (x/y). Use the 'modularity' method, or import spatial data first.",
                )
            weightings = pd.Series(1, index=network.buses.index)
            busmap = network.cluster.spatial.busmap_by_kmeans(
                bus_weightings=weightings, n_clusters=n_clusters, random_state=kmeans_seed
            )
        elif method == "hac":
            # Hierarchical agglomerative clustering on a bus-feature matrix (P36).
            cols = [c for c in (hac_features or ["x", "y"]) if c]
            missing = [c for c in cols if c not in network.buses.columns]
            if missing:
                raise HTTPException(
                    status_code=400,
                    detail=f"HAC feature column(s) not on the buses: {', '.join(missing)}.",
                )
            feature = network.buses[cols].apply(pd.to_numeric, errors="coerce")
            if feature.isna().any().any():
                raise HTTPException(
                    status_code=400,
                    detail="HAC features must be numeric on every bus (found blanks/text).",
                )
            if feature.drop_duplicates().shape[0] < 2:
                raise HTTPException(
                    status_code=400,
                    detail="HAC needs at least two distinct feature rows (e.g. distinct bus coordinates).",
                )
            busmap = network.cluster.spatial.busmap_by_hac(
                n_clusters=n_clusters,
                feature=feature,
                affinity=hac_affinity,
                linkage=hac_linkage,
            )
            busmap = busmap.astype(str)
            method = f"hac:{hac_linkage}"
        elif method == "modularity":
            # Greedy modularity communities are built over the LINE graph only —
            # PyPSA never adds links as edges. On a link-only network (HVDC /
            # transport-model workbooks, e.g. a grid modelled entirely as
            # links) the graph is edgeless, every bus is its own community, and
            # the "reduction" silently returns the network unchanged. Refuse
            # up-front with the actual reason rather than no-op.
            if network.lines.empty:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Modularity clustering groups buses over the LINE graph, and this "
                        "model has no lines (its grid is modelled as links) — the result "
                        "would be no reduction at all. Use the 'kmeans' method (groups by "
                        "bus coordinates), group by a bus column, or 'single'."
                    ),
                )
            busmap = network.cluster.spatial.busmap_by_greedy_modularity(
                n_clusters=n_clusters
            )
            _require_cluster_count(busmap, n_clusters)
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown clustering method '{method}'. Use 'modularity', 'kmeans', 'hac' or 'single'.",
            )

        # Bus attributes that disagree within a cluster and have no PyPSA default
        # aggregation (these are what raise). Surfaced either way — merging
        # AC+DC buses or averaging voltage setpoints is a real change.
        bus_keys = set(_DEFAULT_BUS_STRATEGIES)
        conflicts = _conflicting_attrs(network.buses, busmap, bus_keys)
        if conflicts and not resolve_conflicts:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Buses in a cluster disagree on: "
                    + ", ".join(conflicts)
                    + ". Enable “Merge conflicting attributes” to cluster anyway."
                ),
            )

        kind = conflict_strategy
        strategies: dict[str, Any] = {}
        if resolve_conflicts:
            strategies = {
                "bus_strategies": _conflict_strategies(
                    network.buses, bus_keys, "Bus", kind
                ),
                "line_strategies": _conflict_strategies(
                    network.lines, set(_DEFAULT_LINE_STRATEGIES), "Line", kind
                ),
            }

        # Optionally collapse one-port components by carrier on each merged bus.
        # Generators use the dedicated weighted path; the rest go through
        # aggregate_one_ports. Custom-column strategies avoid "no default" raises.
        if oneport_agg:
            gen_strat, oneport_strat = _component_strategies(
                network, oneport_agg, kind
            )
            if "Generator" in oneport_agg:
                strategies["aggregate_generators_weighted"] = True
                strategies["generator_strategies"] = gen_strat
            other = oneport_agg - {"Generator"}
            if other:
                strategies["aggregate_one_ports"] = other
                strategies["one_port_strategies"] = oneport_strat

        # get_clustering_from_busmap (P36) keeps the line map for disaggregation;
        # its ``.n`` is exactly what cluster_by_busmap returns.
        clustering = network.cluster.spatial.get_clustering_from_busmap(busmap, **strategies)
        clustered = getattr(clustering, "n", clustering)  # Clustering wrapper vs Network
        linemap = getattr(clustering, "linemap", None)

        # Clustering only re-attaches links (dropping intra-cluster loops);
        # merging parallel corridors is our own post-step.
        if "Link" in agg:
            _merge_parallel_links(clustered)
    except HTTPException:
        raise
    except ModuleNotFoundError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"This clustering method needs an optional dependency that isn't installed ({exc}). Try the 'modularity' method.",
        ) from exc
    except Exception as exc:  # noqa: BLE001 — surface as a 400, not a 500
        raise HTTPException(
            status_code=400, detail=f"Clustering failed: {exc}"
        ) from exc

    reduced = network_to_model(clustered)
    # Carry the Ragnarok config sheets (pathway, sampling, rolling, scenarios,
    # custom DSL, carbon schedules) across the network round-trip — the
    # serialiser only knows PyPSA components. `setdefault` so anything the
    # serialiser did produce still wins.
    for sheet, rows in preserved_config_sheets(model).items():
        reduced.setdefault(sheet, rows)
    _restore_shapes(reduced, model, busmap)
    _restore_workbook_only_columns(reduced, model)
    merged: dict[str, dict[str, list[str]]] = {"buses": {}, "lines": {}}
    for sheet, joined in (("buses", busmap), ("lines", linemap)):
        for old, new in joined.items() if joined is not None else ():
            merged[sheet].setdefault(str(new), []).append(str(old))
    # Units joined by carrier are new units: nothing says what their owner or outage rate is. A joined link has a new name already.
    merged |= {network.components[component].list_name: {} for component in oneport_agg}
    carry_own_columns(reduced, model, merged)

    return {
        "model": reduced,
        "busmap": {str(k): str(v) for k, v in busmap.to_dict().items()},
        # original line -> clustered line (empty when the clustering kept no map)
        "linemap": (
            {str(k): str(v) for k, v in linemap.to_dict().items()} if linemap is not None else {}
        ),
        "method": method,
        "groupByColumn": group_by_column if by_column else None,
        "aggregatedComponents": sorted(agg),
        "before": _counts(network),
        "after": _counts(clustered),
        "resolvedConflicts": conflicts if resolve_conflicts else [],
    }
